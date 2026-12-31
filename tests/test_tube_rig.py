"""blendertk.rig_utils.tube_rig — TubeRig engine + the 3 strategies, headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_tube_rig.py

Each strategy builds a valid rig on a cylinder and DEFORMS the mesh when its control moves (the
real invariant): Spline IK (hook a curve control → bones refit → mesh follows), Anchor (move an
anchor → the bone stretches), FK (rotate a bone → descendants + mesh follow). Plus the registry +
per-strategy option declarations (the build defaults), and the selection API tentacle's shared Tube
Rig panel drives: the mode table, Steps 1/2/3 and the end anchors read from the selection.
"""

import math
import sys
import os
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import math
    from mathutils import Matrix, Vector
    import blendertk as btk
    from blendertk.rig_utils.tube_rig import (
        TubeRig,
        TubeStrategy,
        TUBE_STRATEGIES,
        SplineIKStrategy,
    )

    # ---- surface: classes exposed, register is a classmethod (no flat register_strategy)
    check(
        "tube_rig classes exposed; register is class-only (no flat register_strategy)",
        btk.TubeRig is TubeRig
        and btk.TubeStrategy is TubeStrategy
        and callable(TubeStrategy.register)
        and not hasattr(btk, "register_strategy"),
    )

    def reset():
        if (
            bpy.context.view_layer.objects.active
            and bpy.context.view_layer.objects.active.mode != "OBJECT"
        ):
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def tube(name="Tube", radius=0.5, depth=8.0, segs=12, rings=10):
        """A capped cylinder along Z subdivided into `rings` loops (so it deforms when bent)."""
        import bmesh

        me = bpy.data.meshes.new(f"{name}_mesh")
        bm = bmesh.new()
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            segments=segs,
            radius1=radius,
            radius2=radius,
            depth=depth,
        )
        # subdivide along the length so a bend actually shows
        bmesh.ops.subdivide_edges(
            bm, edges=bm.edges[:], cuts=rings, use_grid_fill=False
        )
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(o)
        bpy.context.view_layer.update()
        return o

    def eval_bounds(obj):
        """Evaluated (deformed) world-space bbox min/max as Vectors."""
        depsgraph = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(depsgraph)
        me = ev.to_mesh()
        try:
            mw = obj.matrix_world
            ws = [mw @ v.co for v in me.vertices]
            mn = Vector(
                (min(p.x for p in ws), min(p.y for p in ws), min(p.z for p in ws))
            )
            mx = Vector(
                (max(p.x for p in ws), max(p.y for p in ws), max(p.z for p in ws))
            )
            return mn, mx
        finally:
            ev.to_mesh_clear()

    # ============================ registry + option declarations ============================
    check(
        "registry has the 3 built-in strategies",
        set(TUBE_STRATEGIES) == {"spline", "anchor", "fk"},
        f"{sorted(TUBE_STRATEGIES)}",
    )
    spec = SplineIKStrategy()
    check(
        "strategy declares Qt-free option dicts (AttributeSpec kwargs)",
        all(isinstance(o, dict) and "key" in o and "kind" in o for o in spec.options),
    )
    check(
        "defaults derive from the option dicts",
        spec.defaults()["num_joints"] == 12
        and spec.defaults()["enable_stretch"] is True,
    )
    check(
        "resolve overrides defaults",
        spec.resolve({"num_joints": 20})["num_joints"] == 20
        and spec.resolve({"num_joints": 20})["num_controls"] == 3,
    )

    # ============================ SPLINE IK ============================
    reset()
    t = tube("Hose", depth=8.0)
    rig = TubeRig(t, rig_name="hose")
    bundle = rig.build("spline", num_joints=12, num_controls=3, radius=0.6)
    check(
        "spline: armature + bones built",
        bundle.armature.type == "ARMATURE" and len(bundle.bones) == 11,
        f"{len(bundle.bones)} bones",
    )
    check(
        "spline: armature + curve + controls grouped under the rig root",
        bundle.armature.parent is bundle.root
        and bundle.curve.parent is bundle.root
        and all(c.parent is bundle.root for c in bundle.controls),
    )
    check(
        "spline: driver curve + N controls",
        bundle.curve is not None and len(bundle.controls) == 3,
        f"{len(bundle.controls)} controls",
    )
    check(
        "spline: mesh bound to the armature",
        any(m.type == "ARMATURE" and m.object is bundle.armature for m in t.modifiers),
    )
    check(
        "spline: spline IK constraint on the tip bone",
        any(
            c.type == "SPLINE_IK"
            for c in bundle.armature.pose.bones[bundle.bones[-1]].constraints
        ),
    )
    # DEFORM: move the middle control sideways in X -> the hose bends -> mesh x-extent grows
    _, mx0 = eval_bounds(t)
    mid = bundle.controls[len(bundle.controls) // 2]
    mid.location.x += 4.0
    bpy.context.view_layer.update()
    _, mx1 = eval_bounds(t)
    check(
        "spline: moving a control bends the mesh (x-extent grows)",
        mx1.x > mx0.x + 1.0,
        f"max-x {mx0.x:.2f} -> {mx1.x:.2f}",
    )

    # SQUASH/VOLUME (native Spline IK XZ scale — Maya's squash+volume node systems collapse onto the
    # one XZ enum): stretch the SAME hose under each of the three xz modes and compare the resulting
    # cross-section radius. squash OFF (NONE) keeps it; squash+volume (VOLUME_PRESERVE, XZ=1/sqrtY)
    # thins it; squash without volume (INVERSE_PRESERVE, XZ=1/Y) thins it MORE. Evaluated (deformed) mesh.
    def eval_radius(obj):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(depsgraph)
        me = ev.to_mesh()
        try:
            mw = obj.matrix_world
            ws = [mw @ v.co for v in me.vertices]
            cx = sum(p.x for p in ws) / len(ws)
            cy = sum(p.y for p in ws) / len(ws)
            return sum(((p.x - cx) ** 2 + (p.y - cy) ** 2) ** 0.5 for p in ws) / len(ws)
        finally:
            ev.to_mesh_clear()

    def stretched_radius(squash, volume):
        """Radius before + after a fixed +5 stretch of a fresh hose built with the given toggles."""
        reset()
        tt = tube("SQ", depth=8.0)
        bb = TubeRig(tt, rig_name="sq").build(
            "spline",
            num_joints=12,
            num_controls=3,
            radius=0.6,
            enable_stretch=True,
            enable_squash=squash,
            enable_volume=volume,
        )
        r_before = eval_radius(tt)
        bb.controls[-1].location.z += 5.0  # stretch the hose along its axis
        bpy.context.view_layer.update()
        return r_before, eval_radius(tt)

    r0, r_none = stretched_radius(squash=False, volume=False)
    _, r_vol = stretched_radius(squash=True, volume=True)
    _, r_inv = stretched_radius(squash=True, volume=False)
    check(
        "spline squash off: cross-section stays ~constant on stretch (NONE)",
        abs(r_none - r0) < 0.02,
        f"radius {r0:.3f} -> {r_none:.3f}",
    )
    check(
        "spline squash+volume: stretch shrinks the cross-section (VOLUME_PRESERVE)",
        r_vol < r0 - 0.02,
        f"radius {r0:.3f} -> {r_vol:.3f}",
    )
    check(
        "spline squash w/o volume thins MORE (INVERSE_PRESERVE < VOLUME_PRESERVE)",
        r_inv < r_vol - 0.01,
        f"volume={r_vol:.3f} inverse={r_inv:.3f}",
    )

    # AUTO_BEND: with auto_bend ON, compressing the two ends together bulges the middle out in +Y
    # (distance-driven mid offset — a driver mirror of Maya's setup_auto_bend multiplyDivide).
    reset()
    t = tube("Bend", depth=8.0)
    b = TubeRig(t, rig_name="bend").build(
        "spline",
        num_joints=12,
        num_controls=3,
        radius=0.6,
        enable_stretch=True,
        enable_squash=False,
        enable_auto_bend=True,
    )
    _, mx0 = eval_bounds(t)
    b.controls[-1].location.z -= 4.0  # pull the end toward the start (compression)
    bpy.context.view_layer.update()
    _, mx1 = eval_bounds(t)
    check(
        "spline auto_bend: compressing the ends bulges the middle (+Y)",
        mx1.y > mx0.y + 0.3,
        f"max-y {mx0.y:.2f} -> {mx1.y:.2f}",
    )

    # auto_bend OFF: the same compression does NOT bulge the middle
    reset()
    t = tube("NoBend", depth=8.0)
    b = TubeRig(t, rig_name="nobend").build(
        "spline",
        num_joints=12,
        num_controls=3,
        radius=0.6,
        enable_stretch=True,
        enable_squash=False,
        enable_auto_bend=False,
    )
    _, mx0 = eval_bounds(t)
    b.controls[-1].location.z -= 4.0
    bpy.context.view_layer.update()
    _, mx1 = eval_bounds(t)
    check(
        "spline auto_bend off: compression does not bulge the middle",
        mx1.y < mx0.y + 0.1,
        f"max-y {mx0.y:.2f} -> {mx1.y:.2f}",
    )

    # A scale above the rig: the controls' world distance against a world rest length read
    # a parent scaled down after the build as compression, and bowed the hose at rest. The
    # distance is read in the rig root's space now, as mayatk's reads its rig group's.
    reset()
    t = tube("ScaledBend", depth=8.0)
    b = TubeRig(t, rig_name="scaledbend").build(
        "spline",
        num_joints=12,
        num_controls=3,
        radius=0.6,
        enable_stretch=True,
        enable_squash=False,
        enable_auto_bend=True,
    )
    home = bpy.data.objects.new("ScaledBend_home", None)
    bpy.context.scene.collection.objects.link(home)
    b.controls[0].parent.parent = home
    home.scale = (0.5, 0.5, 0.5)
    bpy.context.view_layer.update()
    mid = b.controls[len(b.controls) // 2]
    rest_bulge = mid.delta_location[1]
    b.controls[-1].location.z -= 4.0  # the same compression, in the rig's own units
    bpy.context.view_layer.update()
    check(
        "spline auto_bend: a parent scaled after the build leaves the hose straight at rest",
        abs(rest_bulge) < 1e-4 and mid.delta_location[1] > 0.3,
        f"rest bulge {rest_bulge:.3f}, compressed {mid.delta_location[1]:.3f}",
    )

    # A root scaled BEFORE the controls are made (the granular workflow: the chain,
    # the rig group scaled, then the controls step) binds them through a scaled
    # parent-inverse; the rest length is read in the space the driver reads (the
    # controls' own channels), so the hose is straight at rest there too.
    reset()
    t = tube("ScaledRoot", depth=8.0)
    rig = TubeRig(t, rig_name="scaledroot")
    armobj, bones = rig.create_joint_chain(rig.resolve_centerline(12), radius=0.3)
    rig._root.scale = (0.5, 0.5, 0.5)
    bpy.context.view_layer.update()
    _curve, controls = rig.attach_spline_rig(
        armobj, bones, num_controls=3, radius=0.6, enable_auto_bend=True
    )
    bpy.context.view_layer.update()
    mid = controls[len(controls) // 2]
    rest_bulge = mid.delta_location[1]
    controls[-1].location.z -= 2.0  # half the scaled hose's length
    bpy.context.view_layer.update()
    check(
        "spline auto_bend: a root scaled before the controls step leaves the hose straight at rest",
        abs(rest_bulge) < 1e-4 and mid.delta_location[1] > 0.3,
        f"rest bulge {rest_bulge:.3f}, compressed {mid.delta_location[1]:.3f}",
    )

    # TWIST (chk_twist): Blender Spline IK ignores the curve's point tilt, so enable_twist builds a
    # roll-control bone + per-bone Copy Rotation (constant 1/N influence) that composes AFTER the solve.
    # Rolling the control twists the hose PROGRESSIVELY — the tip cross-section rotates ~fully, the
    # start barely moves (evaluated mesh cross-section angle, the invariant the ledger called for).
    def ring_vert(obj, top=True):
        zc = (max if top else min)(v.co.z for v in obj.data.vertices)
        ring = [
            (v.index, v.co)
            for v in obj.data.vertices
            if abs(v.co.z - zc) < 0.3 and (v.co.x**2 + v.co.y**2) ** 0.5 > 0.2
        ]
        return max(ring, key=lambda ic: ic[1].x)[0]  # the off-axis vert nearest +x

    def eval_angle(obj, idx):
        dg = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            p = obj.matrix_world @ me.vertices[idx].co
            return math.degrees(math.atan2(p.y, p.x))
        finally:
            ev.to_mesh_clear()

    def roll_bone(arm, bone, deg):
        bpy.context.view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode="POSE")
        pb = arm.pose.bones[bone]
        pb.rotation_mode = "XYZ"
        pb.rotation_euler.y = math.radians(deg)
        bpy.ops.object.mode_set(mode="OBJECT")
        bpy.context.view_layer.update()

    reset()
    t = tube("Twist", depth=8.0)
    b = TubeRig(t, rig_name="tw").build(
        "spline",
        num_joints=12,
        num_controls=3,
        radius=0.6,
        enable_stretch=True,
        enable_squash=False,
        enable_twist=True,
    )
    twist_bone = next(
        (bn.name for bn in b.armature.data.bones if "_twist_ctrl" in bn.name), None
    )
    check("twist: roll-control bone added", twist_bone is not None, f"{twist_bone}")
    # the isolated twist bone is a 2nd parentless root — _ordered_chain must still return the DEFORM
    # chain (11 bones), not mistake the single-bone control for the chain (b004 relies on this too).
    ordered = TubeRig._ordered_chain(b.armature)
    check(
        "twist: _ordered_chain returns the deform chain, not the isolated control bone",
        len(ordered) == 11 and twist_bone not in ordered,
        f"chain len={len(ordered)}",
    )
    # A rig from Maya may hold its chain under a bone that stands for a group: no deform bone,
    # so no part of the chain the tool reads.
    from blendertk.rig_utils._rig_utils import RigUtils as _RigUtils

    held_arm = _RigUtils.create_armature("held_chain", collection=bpy.context.scene.collection)
    bpy.context.view_layer.objects.active = held_arm
    with _RigUtils._active_mode(held_arm, "EDIT"):
        above = None
        for bone_name in ("joints_GRP", "j0", "j1", "j2"):
            made_bone = held_arm.data.edit_bones.new(bone_name)
            made_bone.head, made_bone.tail = (0, 0, len(held_arm.data.edit_bones)), (0, 0, len(held_arm.data.edit_bones) + 1)
            made_bone.parent, above = above, made_bone
    held_arm.data.bones["joints_GRP"].use_deform = False
    check(
        "a chain held under a bone that deforms nothing is read from its first deform bone",
        TubeRig._ordered_chain(held_arm) == ["j0", "j1", "j2"],
        f"{TubeRig._ordered_chain(held_arm)}",
    )
    bpy.data.objects.remove(held_arm)
    # An anchored tube made in Maya has a joint at each end, side by side under their group:
    # no chain to walk, so they are found as Maya's tool finds them, by name (mayatk's
    # ``for_node``). Found 2026-12-19: the tool read the start joint alone.
    ends_arm = _RigUtils.create_armature("piston_RIG_GRP", collection=bpy.context.scene.collection)
    ends_arm[TubeRig.DATA_ATTR] = '{"name": "piston_RIG", "strategy": "anchor"}'
    bpy.context.view_layer.objects.active = ends_arm
    with _RigUtils._active_mode(ends_arm, "EDIT"):
        group_bone = ends_arm.data.edit_bones.new("piston_RIG_joints_GRP")
        group_bone.head, group_bone.tail = (0, 0, 0), (0, 0, 1)
        for at, bone_name in enumerate(("piston_RIG_start_jnt", "piston_RIG_end_jnt")):
            made_bone = ends_arm.data.edit_bones.new(bone_name)
            made_bone.head, made_bone.tail = (at * 4, 0, 0), (at * 4, 0, 1)
            made_bone.parent = group_bone
    ends_arm.data.bones["piston_RIG_joints_GRP"].use_deform = False
    read = TubeRig._from_armature(ends_arm)
    check(
        "an anchored tube from Maya is read by its two end joints, start first",
        read.rig_name == "piston_RIG" and read.joints == ["piston_RIG_start_jnt", "piston_RIG_end_jnt"],
        f"{read.rig_name}: {read.joints}",
    )
    # Bug, fixed 2026-12-25: such a rig lands with its group an object of its own, the record on
    # it, and was read by its armature's name, with no ends.
    group = bpy.data.objects.new("ram_RIG_GRP", None)
    bpy.context.scene.collection.objects.link(group)
    group[TubeRig.DATA_ATTR] = '{"name": "ram_RIG", "strategy": "anchor"}'
    own = _RigUtils.create_armature("own_arm", collection=bpy.context.scene.collection)
    ends_arm.name, ends_arm.parent, own.parent = "ram_RIG_joints_GRP", group, group
    del ends_arm[TubeRig.DATA_ATTR]
    for end in ("start", "end"):
        ends_arm.data.bones[f"piston_RIG_{end}_jnt"].name = f"ram_RIG_{end}_jnt"
    read, other = TubeRig._from_armature(ends_arm), TubeRig._from_armature(own)
    check(
        "and by the record on the group that holds it, which names no other rig hung there",
        (read.rig_name, read.joints, other.rig_name) == ("ram_RIG", ["ram_RIG_start_jnt", "ram_RIG_end_jnt"], "own"),
        f"{read.rig_name}: {read.joints}; {other.rig_name}",
    )
    for made in (own, ends_arm, group):
        bpy.data.objects.remove(made)
    tip_i, start_i = ring_vert(t, top=True), ring_vert(t, top=False)
    tip_a0, start_a0 = eval_angle(t, tip_i), eval_angle(t, start_i)
    roll_bone(b.armature, twist_bone, 90)

    def wrap(d):
        d = abs(d) % 360.0
        return min(d, 360.0 - d)

    tip_d = wrap(eval_angle(t, tip_i) - tip_a0)
    start_d = wrap(eval_angle(t, start_i) - start_a0)
    check(
        "twist: rolling the control twists the tip cross-section",
        tip_d > 45,
        f"tip rotated {tip_d:.0f} deg for a 90 deg roll",
    )
    check(
        "twist: twist is progressive (start rotates far less than the tip)",
        start_d < tip_d - 30,
        f"start {start_d:.0f} vs tip {tip_d:.0f} deg",
    )

    reset()
    t = tube("NoTwist", depth=8.0)
    b = TubeRig(t, rig_name="ntw").build(
        "spline", num_joints=12, num_controls=3, radius=0.6, enable_twist=False
    )
    check(
        "twist off: no roll-control bone built (the toggle gates it)",
        not any("_twist_ctrl" in bn.name for bn in b.armature.data.bones),
    )

    # ============================ END CONSTRAINTS w/ FALLOFF (b004) ============================
    # constrain_end_with_falloff grafts an anchor bone that tracks an external object PLUS a per-vertex
    # distance-falloff weight blend (RigUtils.apply_falloff_weights) so the near-end skin sticks to the
    # anchor and fades to the existing deform by the radius. Bare BOUND chain (no Spline IK competing)
    # isolates the blend — the novel algorithm the parity gap called for.
    from blendertk.rig_utils._rig_utils import RigUtils

    reset()
    t = tube("Anchored", depth=8.0)
    rig = TubeRig(t, rig_name="anch")
    armobj, bones = rig.create_joint_chain(rig.resolve_centerline(6), radius=0.5)
    RigUtils.bind_armature(t, armobj, auto_weights=True)
    mn, mx = eval_bounds(t)

    def empty(name, loc):
        e = bpy.data.objects.new(name, None)
        e.location = loc
        bpy.context.collection.objects.link(e)
        return e

    a_start = empty("A_start", (0, 0, mn.z))
    a_end = empty("A_end", (0, 0, mx.z))
    bpy.context.view_layer.update()

    sb = rig.constrain_end_with_falloff(
        armobj, bones, a_start, t, falloff=3.0, bone_index=0
    )
    eb = rig.constrain_end_with_falloff(
        armobj, bones, a_end, t, falloff=3.0, bone_index=-1
    )
    check(
        "b004: anchor bones grafted for both ends",
        sb in armobj.data.bones and eb in armobj.data.bones,
        f"{sb}, {eb}",
    )
    check(
        "b004: falloff vertex groups created on the mesh",
        sb in t.vertex_groups and eb in t.vertex_groups,
    )

    def eval_vert(obj, idx):
        dg = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            return (obj.matrix_world @ me.vertices[idx].co).copy()
        finally:
            ev.to_mesh_clear()

    zs = [(v.co.z, v.index) for v in t.data.vertices]
    end_idx = max(zs)[1]  # near a_end (top cap)
    mid_idx = min(zs, key=lambda p: abs(p[0]))[1]  # nearest z=0 (beyond either radius)
    pe0, pm0 = eval_vert(t, end_idx), eval_vert(t, mid_idx)
    a_end.location.x += 5.0  # drag the end anchor sideways
    bpy.context.view_layer.update()
    end_shift = (eval_vert(t, end_idx) - pe0).length
    mid_shift = (eval_vert(t, mid_idx) - pm0).length
    check(
        "b004: moving an anchor drags the NEAR-end skin (falloff blend)",
        end_shift > 1.0,
        f"end vertex shift={end_shift:.2f}",
    )
    check(
        "b004: the MIDDLE barely moves (falloff decays to zero by the radius)",
        mid_shift < 0.5,
        f"mid vertex shift={mid_shift:.2f}",
    )
    check(
        "b004: near-end follows the anchor MORE than the middle (monotonic falloff)",
        end_shift > mid_shift + 1.0,
        f"end={end_shift:.2f} mid={mid_shift:.2f}",
    )

    # A TUBE FROM MAYA: its end controls arrive as bones of the rig's armature (RIG_GRAPH
    # 15.24), as a Blender rig keeps its controls; Constrain Ends finds and routes them.
    reset()
    tm = tube("FromMaya", depth=8.0)
    rm = TubeRig(tm, rig_name="maya")
    arm_m, bones_m = rm.create_joint_chain(rm.resolve_centerline(6), radius=0.5)
    RigUtils.bind_armature(tm, arm_m, auto_weights=True)
    lo, hi = eval_bounds(tm)
    bpy.context.view_layer.objects.active = arm_m
    with RigUtils._active_mode(arm_m, "EDIT"):
        for end, z in (("start", lo.z), ("end", hi.z)):
            made = arm_m.data.edit_bones.new(f"maya_{end}_CTRL")
            made.head, made.tail = (0.0, 2.0, z), (0.0, 2.0, z + 1.0)
    found = [rm._end_control(arm_m, bones_m, index) for index in (0, -1)]
    check(
        "a tube from Maya: its end controls are found as the bones they arrived as",
        [getattr(f, "name", None) for f in found] == ["maya_start_CTRL", "maya_end_CTRL"],
        f"{[getattr(f, 'name', None) for f in found]}",
    )
    # What a Maya file's top objects hold: its up axis, so the armature's space is not the world's.
    arm_m.matrix_world = Matrix.Rotation(math.pi / 2, 4, "Z") @ arm_m.matrix_world
    a_far = empty("A_far", (0.0, 0.0, hi.z))
    bpy.context.view_layer.update()
    stood = (arm_m.matrix_world @ arm_m.pose.bones["maya_end_CTRL"].matrix).translation.copy()
    rm.constrain_end_with_falloff(arm_m, bones_m, a_far, tm, falloff=3.0, bone_index=-1)
    bpy.context.view_layer.update()
    held = (arm_m.matrix_world @ arm_m.pose.bones["maya_end_CTRL"].matrix).translation.copy()
    a_far.location.x += 5.0
    bpy.context.view_layer.update()
    followed = (arm_m.matrix_world @ arm_m.pose.bones["maya_end_CTRL"].matrix).translation - held
    check(
        "and Constrain Ends keeps the end control in place, then carries it with the anchor",
        (held - stood).length < 1e-4 and (followed - Vector((5.0, 0.0, 0.0))).length < 1e-4,
        f"held {(held - stood).length:.6f} followed {tuple(round(v, 4) for v in followed)}",
    )

    # CROSSED ANCHOR (mirror of mayatk's test_crossed_anchor_is_reassigned_to_its_own_end).
    # Handing the far end's anchor to bone_index=0 named the anchor bone for -- and hooked it
    # to -- the WRONG end: correct at rest, tears off both ends once the anchor moves. Found in
    # Maya (PROPS_DA 2026-08-25) on 2 of 7 tubes; only the b004 slot un-crossed the selection,
    # so any direct caller of the primitive could build it. The primitive now owns the check.
    reset()
    t5 = tube("Crossed", depth=8.0)
    r5 = TubeRig(t5, rig_name="cx")
    arm5, bones5 = r5.create_joint_chain(r5.resolve_centerline(6), radius=0.5)
    RigUtils.bind_armature(t5, arm5, auto_weights=True)
    mn5, mx5 = eval_bounds(t5)
    a_far = empty("CX_far", (0, 0, mx5.z))  # sits at the +Z (end) cap
    bpy.context.view_layer.update()
    crossed_bone = r5.constrain_end_with_falloff(
        arm5,
        bones5,
        a_far,
        t5,
        falloff=3.0,
        bone_index=0,  # crossed: far anchor, start index
    )
    check(
        "b004 crossed: anchor reassigned to the end it actually sits at",
        crossed_bone == "cx_anchor_end",
        f"got {crossed_bone}, expected cx_anchor_end",
    )
    # A MID-chain index has no opposite end -- the guard must leave it alone.
    mid_i = len(bones5) // 2
    mid_bone = r5.constrain_end_with_falloff(
        arm5, bones5, a_far, t5, falloff=3.0, bone_index=mid_i
    )
    check(
        "b004 crossed: a mid-chain index is never reassigned",
        mid_bone == f"cx_anchor_{mid_i}",
        f"got {mid_bone}, expected cx_anchor_{mid_i}",
    )

    # RE-ANCHOR = REPLACE (mirror of mayatk's test_rerun_replaces_previous_end_anchor). Pre-fix
    # add_bone uniquified the colliding name (…_anchor_end.001) and child_of appended a SECOND
    # CHILD_OF, so a rerun left a dead deform bone painted on the mesh and made the end follow
    # both anchors at once.
    reset()
    t3 = tube("Reanchor", depth=8.0)
    r3 = TubeRig(t3, rig_name="ra")
    arm3, bones3 = r3.create_joint_chain(r3.resolve_centerline(6), radius=0.5)
    RigUtils.bind_armature(t3, arm3, auto_weights=True)
    _, mx3 = eval_bounds(t3)
    a_first = empty("RA_first", (0, 0, mx3.z))
    a_second = empty("RA_second", (0, 0, mx3.z))
    bpy.context.view_layer.update()

    b_first = r3.constrain_end_with_falloff(
        arm3, bones3, a_first, t3, falloff=3.0, bone_index=-1
    )
    b_second = r3.constrain_end_with_falloff(
        arm3, bones3, a_second, t3, falloff=3.0, bone_index=-1
    )
    check(
        "b004 rerun: anchor bone REPLACED, not uniquified to a second one",
        b_second == b_first and b_second in arm3.data.bones,
        f"first={b_first} second={b_second}",
    )
    anchor_bones = [b.name for b in arm3.data.bones if "_anchor_" in b.name]
    check(
        "b004 rerun: exactly one anchor bone survives on the armature",
        len(anchor_bones) == 1,
        f"{anchor_bones}",
    )
    anchor_groups = [g.name for g in t3.vertex_groups if "_anchor_" in g.name]
    check(
        "b004 rerun: exactly one anchor vertex group survives on the mesh",
        len(anchor_groups) == 1,
        f"{anchor_groups}",
    )
    check(
        "b004 rerun: the replacement bone tracks the LATEST anchor",
        any(
            c.type == "CHILD_OF" and c.target is a_second
            for c in arm3.pose.bones[b_second].constraints
        ),
        f"{[(c.type, getattr(c.target, 'name', None)) for c in arm3.pose.bones[b_second].constraints]}",
    )

    # precise redistribution invariant (Blender does NOT normalize raw group weights until deform
    # time, so a raw-sum check is meaningless): at a vertex a KNOWN distance from the falloff center,
    # apply_falloff sets target = 1 - d/r AND scales the vertex's existing influences by (1-w). A
    # broken version that ADDED the weight would leave the others unscaled — this catches that.
    reset()
    t2 = tube("Redist", depth=8.0)
    r2 = TubeRig(t2, rig_name="rd")
    arm2, _ = r2.create_joint_chain(r2.resolve_centerline(6), radius=0.5)
    RigUtils.bind_armature(t2, arm2, auto_weights=True)
    vidx = max((v.co.z, v.index) for v in t2.data.vertices)[1]
    vpos = t2.matrix_world @ t2.data.vertices[vidx].co
    before = sum(g.weight for g in t2.data.vertices[vidx].groups)
    RigUtils.apply_falloff_weights(
        t2, "rd_test", vpos + Vector((0, 0, 1.0)), 4.0
    )  # d=1, r=4 -> w=0.75
    tgt = t2.vertex_groups["rd_test"].index
    gw = {g.group: g.weight for g in t2.data.vertices[vidx].groups}
    w_target = gw.get(tgt, 0.0)
    w_others = sum(v for k, v in gw.items() if k != tgt)
    check(
        "b004: apply_falloff sets target weight = 1 - d/r (linear)",
        abs(w_target - 0.75) < 0.02,
        f"w={w_target:.3f} (expected 0.75)",
    )
    check(
        "b004: apply_falloff scales existing influences by (1-w) (redistribution, not addition)",
        abs(w_others - before * 0.25) < 0.02,
        f"others {before:.3f} -> {w_others:.3f} (want {before * 0.25:.3f})",
    )

    # apply_falloff redistribution touches ONLY deform-bone groups — a cloth
    # pin / selection-set group inside the radius keeps its weights verbatim
    # (mayatk's skinPercent touches skinCluster influences only; pre-fix EVERY
    # vertex group was scaled by (1-w), corrupting non-skin data).
    pin = t2.vertex_groups.new(name="pin_group")
    pin.add([vidx], 0.8, "REPLACE")
    RigUtils.apply_falloff_weights(t2, "rd_test2", vpos + Vector((0, 0, 1.0)), 4.0)
    gw2 = {g.group: g.weight for g in t2.data.vertices[vidx].groups}
    check(
        "b004: apply_falloff leaves non-deform groups untouched (pin keeps 0.8)",
        abs(gw2.get(pin.index, 0.0) - 0.8) < 1e-6,
        f"pin={gw2.get(pin.index)}",
    )

    # The profiles are mayatk's (ptk.MathUtils.resolve_falloff_profile), and an
    # end anchor paints smoothstep by default as mayatk's does: C1 at the
    # radius, where linear leaves a crease ring. Blender hand-rolled 'linear'
    # and 'smooth', and anchored linear. Added: 2026-12-03
    RigUtils.apply_falloff_weights(
        t2, "rd_smooth", vpos + Vector((0, 0, 1.0)), 4.0, profile="smoothstep"
    )  # d=1, r=4 -> smoothstep(0.75) = 0.84375
    gw3 = {g.group: g.weight for g in t2.data.vertices[vidx].groups}
    w_smooth = gw3.get(t2.vertex_groups["rd_smooth"].index, 0.0)
    try:
        RigUtils.apply_falloff_weights(t2, "rd_bad", vpos, 4.0, profile="smooth")
        refused = False
    except ValueError:
        refused = "rd_bad" not in t2.vertex_groups
    check(
        "apply_falloff takes mayatk's profiles: smoothstep(1 - d/r); a name it "
        "does not know is refused before anything is painted",
        abs(w_smooth - 0.84375) < 0.02 and refused,
        (round(w_smooth, 4), refused),
    )
    from unittest import mock as _mock

    painted = []
    real_falloff = RigUtils.apply_falloff_weights

    def _spy(*args, **kwargs):
        painted.append(kwargs.get("profile"))
        return real_falloff(*args, **kwargs)

    with _mock.patch.object(RigUtils, "apply_falloff_weights", _spy):
        r2.constrain_end_with_falloff(
            arm2, list(arm2.data.bones.keys()), empty("A_prof", vpos), t2, falloff=2.0
        )
    check(
        "an end anchor paints smoothstep by default, as mayatk's",
        painted == ["smoothstep"],
        painted,
    )

    # b004 on a SPLINE-BUILT rig: the end CONTROL auto-resolves + routes through
    # the anchor (mirror of Maya's route-through-the-end-control). Pre-fix the
    # `control` parameter was dead — nothing ever passed it — so the falloff
    # blend dragged only near-end skin while the IK curve/control stayed put.
    reset()
    t4 = tube("AnchSpline", depth=8.0)
    b4 = TubeRig(t4, rig_name="asp").build(
        "spline", num_joints=8, num_controls=3, radius=0.6
    )
    bpy.context.view_layer.update()
    mn4, mx4 = eval_bounds(t4)
    a_end2 = empty("A_end2", (0, 0, mx4.z))
    bpy.context.view_layer.update()
    r4 = TubeRig(t4, rig_name="asp")
    r4.constrain_end_with_falloff(
        b4.armature, b4.bones, a_end2, t4, falloff=3.0, bone_index=-1
    )
    end_ctrl4, start_ctrl4 = b4.controls[-1], b4.controls[0]
    check(
        "b004 spline: end control auto-resolved + CHILD_OF-bound to the anchor",
        any(c.type == "CHILD_OF" and c.target is a_end2 for c in end_ctrl4.constraints),
        f"{[c.type for c in end_ctrl4.constraints]}",
    )
    check(
        "b004 spline: start control NOT bound (only the constrained end routes)",
        not any(c.type == "CHILD_OF" for c in start_ctrl4.constraints),
    )
    # moving the anchor carries the whole end assembly (control -> hook -> IK)
    tip_idx4 = max((v.co.z, v.index) for v in t4.data.vertices)[1]
    p0 = eval_vert(t4, tip_idx4)
    a_end2.location.x += 4.0
    bpy.context.view_layer.update()
    p1 = eval_vert(t4, tip_idx4)
    check(
        "b004 spline: moving the anchor carries the tube end with it",
        (p1 - p0).length > 2.0,
        f"shift={(p1 - p0).length:.2f}",
    )

    # ============================ ANCHOR ============================
    reset()
    t = tube("Piston", depth=6.0)
    rig = TubeRig(t, rig_name="piston")
    bundle = rig.build("anchor", radius=0.6, enable_stretch=True)
    check(
        "anchor: 1 bone + 2 controls",
        len(bundle.bones) == 1 and len(bundle.controls) == 2,
        f"bones={len(bundle.bones)} controls={len(bundle.controls)}",
    )
    check(
        "anchor: stretch constraint on the bone",
        any(
            c.type == "STRETCH_TO"
            for c in bundle.armature.pose.bones[bundle.bones[0]].constraints
        ),
    )
    # DEFORM: pull the end anchor further out -> the bone (mesh) stretches along Z
    mn0, mx0 = eval_bounds(t)
    end_ctrl = bundle.controls[-1]
    end_ctrl.location.z += 4.0
    bpy.context.view_layer.update()
    mn1, mx1 = eval_bounds(t)
    check(
        "anchor: pulling the end anchor stretches the mesh",
        (mx1.z - mn1.z) > (mx0.z - mn0.z) + 1.0,
        f"z-len {(mx0.z - mn0.z):.2f} -> {(mx1.z - mn1.z):.2f}",
    )

    # ============================ REVERSE (every strategy) ============================
    # mayatk's Reverse Direction, on the one-click build too: the chain roots at the other end.
    _heads = []
    for _rev in (False, True):
        reset()
        _tr = tube("RevTail", depth=8.0)
        _b = TubeRig(_tr, rig_name="rev").build(
            "fk", num_joints=6, radius=0.6, reverse=_rev
        )
        _heads.append(
            _b.armature.matrix_world @ _b.armature.data.bones[_b.bones[0]].head_local
        )
    check(
        "reverse: the fk root bone starts at the tube's other end",
        (_heads[0] - _heads[1]).length > 6.0,
        f"{tuple(_heads[0])} vs {tuple(_heads[1])}",
    )

    # ============================ FK CHAIN ============================
    reset()
    t = tube("Tail", depth=8.0)
    rig = TubeRig(t, rig_name="tail")
    bundle = rig.build("fk", num_joints=8, radius=0.6)
    check(
        "fk: bones are the controls",
        len(bundle.bones) == 7 and bundle.controls == list(bundle.bones),
        f"{len(bundle.bones)} bones",
    )
    check(
        "fk: each bone has a custom shape",
        all(
            bundle.armature.pose.bones[b].custom_shape is not None for b in bundle.bones
        ),
    )
    _fkshape = bundle.armature.pose.bones[bundle.bones[0]].custom_shape
    check(
        "fk: custom-shape source parented under root (no orphan)",
        _fkshape.parent is bundle.root,
    )
    check("fk: mesh bound", any(m.type == "ARMATURE" for m in t.modifiers))
    # DEFORM: rotate the root pose bone -> descendants + mesh swing (the whole bbox shifts)
    mn0, mx0 = eval_bounds(t)
    arm = bundle.armature
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="POSE")
    pb = arm.pose.bones[bundle.bones[0]]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler.x = math.radians(45)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    mn1, mx1 = eval_bounds(t)
    # a 45° root swing over the tube length moves the tail several units; measure the largest shift
    # across ALL bbox components (the swing direction depends on the bone's local axes).
    delta = max(max(abs(mn1[i] - mn0[i]), abs(mx1[i] - mx0[i])) for i in range(3))
    check(
        "fk: rotating the root bone swings the tail (mesh follows)",
        delta > 1.0,
        f"max bbox shift={delta:.2f}",
    )

    # ============================ SIZES (mayatk's) ============================
    # radius is the bone display radius (Auto = half the tube radius); controls follow the measured
    # tube radius -- what the shared panel's Joint Size (-1 = Auto) means on both hosts.
    reset()
    t = tube("Sized", radius=0.5, depth=8.0)
    rig = TubeRig(t, rig_name="sized")
    joint_r, tube_r = rig.resolve_sizes(rig.resolve_centerline(8))
    check(
        "resolve_sizes: the control size is the measured tube radius, Auto joints half of it",
        abs(tube_r - 0.5) < 0.08 and abs(joint_r - tube_r * 0.5) < 1e-6,
        f"tube {tube_r:.3f} joint {joint_r:.3f}",
    )
    check("resolve_sizes: a typed joint size is kept", rig.resolve_sizes(None, 0.3)[0] == 0.3)

    # ============================ SELECTION API (tentacle's Tube Rig panel) ============================
    # The panel's one Slots class drives these exactly as it drives mayatk's (formerly the
    # tube_rig_slot_check harness, which drove Blender's own panel).
    def select_only(objs, active=None):
        bpy.ops.object.select_all(action="DESELECT")
        for o in objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = active or (objs[0] if objs else None)

    def an_armature():
        return next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)

    def mk_empty(name, loc):
        e = bpy.data.objects.new(name, None)
        e.location = loc
        bpy.context.collection.objects.link(e)
        return e

    check(
        "MODES: the panel's modes name registered strategies, in combo order",
        [m.strategy for m in TubeRig.MODES] == ["spline", "anchor", "fk"]
        and all(m.strategy in TUBE_STRATEGIES for m in TubeRig.MODES),
    )
    check(
        "MODES: FK has no control count to edit (every bone is a control)",
        not TubeRig.MODES[2].num_controls_editable,
    )

    reset()
    a, b2 = tube("BatchA", depth=6.0), tube("BatchB", depth=6.0)
    select_only([a, b2])
    check(
        "selected_tubes: every selected mesh is a build target",
        sorted(o.name for o in TubeRig.selected_tubes()) == ["BatchA", "BatchB"],
    )
    check("selected_edges: none outside Edit Mode", TubeRig.selected_edges() is None)
    first = TubeRig.for_build(a)
    first.create_joints("spline", num_joints=6)
    second = TubeRig.for_build(a)
    check(
        "for_build: an unnamed rig takes an unused <mesh>_RIG name",
        first.rig_name == "BatchA_RIG" and second.rig_name == "BatchA_RIG_01",
        f"{first.rig_name} / {second.rig_name}",
    )
    select_only([])
    check("selected_tubes: nothing selected, nothing to build", TubeRig.selected_tubes() == [])

    # ---- Step 1 -> 2 -> 3 on one hose, each read from the selection as the buttons do
    reset()
    t = tube("StepHose", depth=8.0)
    step_bones = TubeRig.for_build(t, rig_name="step").create_joints("spline", num_joints=12)
    arm = an_armature()
    check(
        "create_joints: a bone chain on the centerline (Step 1)",
        arm is not None and len(arm.data.bones) == 11 and len(step_bones) == 11,
        f"bones={len(step_bones)}",
    )
    check(
        "create_joints: the mesh stays UNBOUND",
        not any(m.type == "ARMATURE" for m in t.modifiers),
    )
    select_only([arm], active=arm)
    kind, chain, controls = TubeRig.create_controls_from_selection(
        "spline", num_controls=3, enable_twist=False, enable_auto_bend=False
    )
    tip = arm.pose.bones[TubeRig._ordered_chain(arm)[-1]]
    check(
        "create_controls_from_selection: Spline IK + 3 hooked controls (Step 2)",
        kind == "Spline IK"
        and len(controls) == 3
        and any(c.type == "SPLINE_IK" for c in tip.constraints),
        f"{kind} {controls}",
    )
    select_only([arm], active=arm)
    try:
        TubeRig.create_controls_from_selection("spline", num_controls=3)
        refused = False
    except ValueError as e:
        refused = "already exist" in str(e)
    check("create_controls_from_selection: a chain that has controls is refused", refused)
    select_only([t, arm], active=arm)
    mesh_name, count, modifier = TubeRig.bind_from_selection()
    check(
        "bind_from_selection: the mesh binds to the chain (Step 3)",
        mesh_name == "StepHose"
        and count == 11
        and any(m.type == "ARMATURE" and m.object == arm for m in t.modifiers),
        f"{mesh_name} {count} {modifier}",
    )
    x0 = eval_bounds(t)[1].x
    mid = bpy.data.objects[controls[len(controls) // 2]]
    mid.location.x += 4.0
    bpy.context.view_layer.update()
    x1 = eval_bounds(t)[1].x
    check(
        "the step-built rig DEFORMS (a control move bends the mesh)",
        x1 > x0 + 1.0,
        f"max-x {x0:.2f} -> {x1:.2f}",
    )

    # ---- end anchors on the step-built rig: two at one end refused, one per end constrained
    bpy.context.view_layer.update()
    mw, db = arm.matrix_world, arm.data.bones
    ch = TubeRig._ordered_chain(arm)
    a_lo = mk_empty("Anchor_lo", mw @ db[ch[0]].head_local)
    a_lo2 = mk_empty("Anchor_lo2", (mw @ db[ch[0]].head_local) + Vector((0.2, 0.0, 0.0)))
    a_hi = mk_empty("Anchor_hi", mw @ db[ch[-1]].tail_local)
    bpy.context.view_layer.update()
    select_only([t, arm, a_lo, a_lo2], active=arm)
    try:
        TubeRig.constrain_ends_from_selection()
        refused = False
    except ValueError as e:
        refused = "Both anchors" in str(e)
    check("constrain_ends_from_selection: two anchors at one end are refused", refused)
    select_only([t, arm, a_lo, a_hi], active=arm)  # the mesh too: never taken for an anchor
    ends = TubeRig.constrain_ends_from_selection()
    check(
        "constrain_ends_from_selection: one anchor bone per end",
        sorted(e for e, _, _ in ends) == ["end", "start"]
        and len([bn for bn in arm.data.bones if "_anchor_" in bn.name]) == 2,
        f"{ends}",
    )
    xb0 = eval_bounds(t)[1].x
    a_hi.location.x += 6.0
    bpy.context.view_layer.update()
    xb1 = eval_bounds(t)[1].x
    check(
        "constrain_ends_from_selection: an anchor drives its end of the mesh",
        xb1 > xb0 + 1.0,
        f"max-x {xb0:.2f} -> {xb1:.2f}",
    )

    # ---- a rig that came from Maya: the panel's end anchors work on it as on its own. Reported
    # on a production module: "the tube rig allows adding/constraining the plug end later, but
    # that was lost". Added: 2026-12-16
    def maya_rig(module=(0.0, 0.0, 0.0)):
        """The shape a pull lands (armature ``<rig>_GRP`` with the rig's own record, the skinned
        ``_jnt_`` chain beside a LONGER hidden proxy chain, ``_start_CTRL`` / ``_end_CTRL``),
        carried to *module* in pose, its mesh and rest left where it was bound."""
        import json

        reset()
        tb = tube("Loom", depth=8.0)
        made, names = TubeRig(tb, rig_name="Loom_RIG").create_joint_chain(
            [(0.0, 0.0, -4.0 + 8.0 * i / 6) for i in range(7)], radius=0.5
        )
        made.name = "Loom_RIG_GRP"
        axes = Matrix.Rotation(math.radians(90.0), 4, "X") @ Matrix.Scale(0.01, 4)
        made.data.transform(axes.inverted())  # Y up and in centimeters, as an FBX from Maya lands it
        made.matrix_world = axes
        bpy.context.view_layer.update()
        for i, n in enumerate(names):
            made.data.bones[n].name = f"Loom_RIG_jnt_{i + 1}"
        with RigUtils._active_mode(made, "EDIT"):
            for eb in made.data.edit_bones:
                eb.use_connect = False  # Maya's joints are moved, not only turned
        RigUtils.bind_armature(tb, made, auto_weights=True)
        made["tubeRigData"] = json.dumps({"name": "Loom_RIG", "strategy": "spline"})
        above = None
        for i in range(9):  # longer than the tube's own chain, and no vertex of it
            at = Vector((0.0, 0.0, -4.0 + i))
            above = RigUtils.add_bone(
                made, f"Loom_RIG_proxy_jnt_{i + 1}", at, at + Vector((0, 0, 0.9)), parent=above, deform=False
            )
        ctl = {}
        for end, z in (("start", -4.0), ("end", 4.0)):
            ctl[end] = mk_empty(f"Loom_RIG_{end}_CTRL", Vector((0.0, 0.0, z)) + Vector(module))
        bpy.context.view_layer.update()
        for i in range(6):
            bone = made.data.bones[f"Loom_RIG_jnt_{i + 1}"]
            rider = mk_empty(f"{bone.name}.bone", (0, 0, 0))
            rider["rig_graph"], rider.parent = "helper", ctl["start" if i < 3 else "end"]
            rider.matrix_world = Matrix.Translation(module) @ made.matrix_world @ bone.matrix_local @ Matrix.Scale(1.02, 4, (0, 1, 0))  # a stretchy rig stands a little stretched
            RigUtils.add_bone_constraint(made, bone.name, "COPY_TRANSFORMS", target=rider)
        bpy.context.view_layer.update()
        stands = (made.matrix_world @ made.pose.bones["Loom_RIG_jnt_1"].head - Vector(module)).z
        assert made.matrix_world.to_scale().x < 0.02 and abs(stands + 4.0) < 1e-3, stands
        return tb, made, ctl

    def plug_mesh(name, at):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=at)
        bpy.context.active_object.name = name
        return bpy.context.active_object

    def verts(o):
        e = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return [e.matrix_world @ v.co for v in e.data.vertices]

    for label, module in (("where it was bound", (0.0, 0.0, 0.0)), ("carried off by its module", (30.0, 0.0, 5.0))):
        lm, la, lc = maya_rig(module)
        base = Vector(module)
        check(
            f"a rig from Maya, {label}: the tube's own chain is read, not the longer hidden one",
            TubeRig._from_armature(la).joints == [f"Loom_RIG_jnt_{i + 1}" for i in range(6)]
            and TubeRig._from_armature(la).rig_name == "Loom_RIG",
            f"{TubeRig._from_armature(la).rig_name}: {TubeRig._from_armature(la).joints}",
        )
        plug = plug_mesh("Plug", base + Vector((0.0, 0.0, 4.3)))
        bpy.context.view_layer.update()
        rest = verts(lm)
        select_only([lm, la, plug], active=la)
        try:
            got = TubeRig.constrain_ends_from_selection()
        except ValueError as e:
            got = [("refused", str(e), None)]
        check(
            f"a rig from Maya, {label}: a plug that is a mesh is an anchor",
            [g[:2] for g in got] == [("end", "Plug")],
            f"{got}",
        )
        bpy.context.view_layer.update()
        jump = max((a - b).length for a, b in zip(verts(lm), rest))
        check(f"a rig from Maya, {label}: anchoring moves nothing", jump < 0.02, f"{jump:.4f}")
        plug.location.x += 3.0
        bpy.context.view_layer.update()
        went = [(b - a).x for a, b in zip(rest, verts(lm))]
        far = [w for w, a in zip(went, rest) if (a - base).z > 3.9]
        near = [w for w, a in zip(went, rest) if (a - base).z < -3.9]
        check(
            f"a rig from Maya, {label}: the plug takes its end of the tube and the control along",
            min(far) > 2.8 and max(map(abs, near)) < 0.3
            and abs(lc["end"].matrix_world.translation.x - base.x - 3.0) < 1e-3,
            f"far {min(far):.2f} near {max(map(abs, near)):.2f} control {lc['end'].matrix_world.translation.x:.2f}",
        )
        plug.rotation_euler.z = 1.0
        bpy.context.view_layer.update()
        turned = lc["end"].matrix_world.to_euler().z
        pose = (la.matrix_world @ la.pose.bones[got[0][2]].matrix).to_3x3() if got[0][2] else Matrix.Identity(3)
        rest_turn = (la.matrix_world @ la.data.bones[got[0][2]].matrix_local).to_3x3() if got[0][2] else pose
        check(
            f"a rig from Maya, {label}: the plug turns its end too, as Maya's anchor does",
            abs(turned - 1.0) < 1e-3 and abs((pose @ rest_turn.inverted()).to_euler().z - 1.0) < 1e-3,
            f"control {turned:.3f} anchor bone {(pose @ rest_turn.inverted()).to_euler().z:.3f}",
        )

    # The anchor Maya gave it gives way to the new one (its bone, its weights, the control's
    # hold), as a second anchor of the tool's own does; the control stays where it stood.
    # It is carried off from its bind, and the vertices at the plug hang on the old anchor alone
    # (as 2 of 7 production tubes' do): losing it, they went back to the bind pose 127 m away.
    off = Vector((30.0, 0.0, 5.0))
    lm, la, lc = maya_rig(off)
    old_plug, new_plug = mk_empty("OldPlug", off + Vector((0, 0, 4.3))), plug_mesh("NewPlug", off + Vector((0, 0, 4.3)))
    held = RigUtils.add_bone(la, "Loom_RIG_anchor_end_jnt", (0, 0, 4.3), (0, 0, 5.0))
    RigUtils.apply_falloff_weights(lm, held, (0, 0, 4.3), 1.0)
    for v in lm.data.vertices:
        if v.co.z > 3.99:
            for g in lm.vertex_groups:
                g.add([v.index], float(g.name == held), "REPLACE")
    riders = []
    for owner, parent, bone in ((la.pose.bones[held], old_plug, None), (lc["end"], la, held)):
        rider = mk_empty("rider.space", off + Vector((0, 0, 4.3 if bone is None else 4.0)))
        rider["rig_graph"] = "space"
        bpy.context.view_layer.update()
        stood = rider.matrix_world.copy()
        rider.parent = parent
        if bone:
            rider.parent_type, rider.parent_bone = "BONE", bone
        bpy.context.view_layer.update()
        rider.matrix_world = stood
        riders.append(rider.name)
        if bone:
            lc["end"].location = (0.0, 0.0, 0.0)  # it stands by its constraints alone
        con = owner.constraints.new("COPY_LOCATION")
        con.target = rider
    bpy.context.view_layer.update()
    rest = verts(lm)
    select_only([la, new_plug], active=la)
    TubeRig.constrain_ends_from_selection()
    bpy.context.view_layer.update()
    jump = max((a - b).length for a, b in zip(verts(lm), rest))
    check("a rig from Maya: anchoring its end again moves nothing", jump < 0.02, f"{jump:.4f}")
    left = [b.name for b in la.data.bones if "_anchor_" in b.name]
    check(
        "a rig from Maya: anchoring its end again replaces the anchor Maya gave it",
        len(left) == 1 and held not in left and held not in lm.vertex_groups
        and not [n for n in riders if n in bpy.data.objects]
        and [c.target for c in lc["end"].constraints] == [new_plug],
        f"{left} {[c.target and c.target.name for c in lc['end'].constraints]}",
    )
    stood = lc["end"].matrix_world.translation.copy()
    old_plug.location.x += 5.0
    bpy.context.view_layer.update()
    check(
        "a rig from Maya: the control stays where it stood, and the old plug moves nothing",
        (stood - off - Vector((0, 0, 4.0))).length < 1e-3
        and (lc["end"].matrix_world.translation - stood).length < 1e-3,
        f"{stood} -> {lc['end'].matrix_world.translation}",
    )

    # ---- Reverse Direction flips Step 1's chain start
    heads = []
    for rev in (False, True):
        reset()
        rt = tube("RevStep", depth=8.0)
        TubeRig.for_build(rt, rig_name="revstep").create_joints(
            "spline", num_joints=12, reverse=rev
        )
        heads.append(an_armature().data.bones[0].head_local.z)
    check(
        "create_joints: Reverse Direction flips the chain's start",
        abs(heads[0] - heads[1]) > 1.0,
        f"{heads}",
    )

    # ---- Anchor and FK Step 2
    reset()
    t = tube("StepPiston", depth=6.0)
    TubeRig.for_build(t, rig_name="steppiston").create_joints("anchor")
    arm = an_armature()
    select_only([arm], active=arm)
    kind, chain, controls = TubeRig.create_controls_from_selection("anchor")
    check(
        "anchor Step 2: one bone, two end controls, a stretch to the end",
        kind == "Anchor"
        and len(chain) == 1
        and len(controls) == 2
        and any(c.type == "STRETCH_TO" for c in arm.pose.bones[chain[0]].constraints),
        f"{kind} {chain} {controls}",
    )
    reset()
    t = tube("StepTail", depth=8.0)
    TubeRig.for_build(t, rig_name="steptail").create_joints("fk", num_joints=6)
    arm = an_armature()
    select_only([arm], active=arm)
    kind, chain, controls = TubeRig.create_controls_from_selection("fk")
    check(
        "fk Step 2: every bone becomes a control (a custom shape each)",
        kind == "FK"
        and controls == chain
        and all(arm.pose.bones[bn].custom_shape is not None for bn in chain),
        f"{kind} {len(chain)}",
    )

    # ---- guards: Step 2 / Step 3 without an armature are refused with the fix
    reset()
    t = tube("Only", depth=6.0)
    select_only([t])
    for label, call in (
        ("create_controls_from_selection", lambda: TubeRig.create_controls_from_selection()),
        ("bind_from_selection", lambda: TubeRig.bind_from_selection()),
    ):
        try:
            call()
            guarded = False
        except ValueError:
            guarded = True
        check(f"{label}: no armature selected is refused", guarded)

    # ============================ dispatch guard + extensibility ============================
    reset()
    t = tube("G")
    raised = False
    try:
        TubeRig(t).build("nope")
    except ValueError:
        raised = True
    check("unknown strategy raises ValueError", raised)

    @TubeStrategy.register
    class _Custom(TubeStrategy):
        name = "custom_test"
        label = "Custom"
        options = [{"key": "radius", "kind": "float", "default": 1.0}]

        def build(self, rig, **opts):
            from blendertk.rig_utils.tube_rig import TubeRigBundle

            root = rig.create_root()
            arm, bones = rig.create_armature([(0, 0, 0), (0, 0, 4)])
            return TubeRigBundle(root, arm, bones)

    # A step refuses a name no strategy registers before it makes anything, as
    # build does: Create Controls built FK for any such name, and Create Joints
    # a chain. Added: 2026-12-03
    reset()
    t = tube("TypoHose", depth=8.0)
    typo_rig = TubeRig.for_build(t, rig_name="typo")
    typo_rig.create_joints("fk", num_joints=6)
    arm = an_armature()
    anchor = mk_empty("TypoAnchor", (0, 0, 0))

    def typo_names():
        return sorted(o.name for o in bpy.data.objects)

    before = typo_names()
    refused = []
    for label, selection, call in (
        ("create_joints", [t], lambda: typo_rig.create_joints("splin")),
        (
            "create_controls_from_selection",
            [arm],
            lambda: TubeRig.create_controls_from_selection("splin"),
        ),
        (
            "bind_from_selection",
            [t, arm],
            lambda: TubeRig.bind_from_selection("splin"),
        ),
        (
            "constrain_ends_from_selection",
            [arm, anchor],
            lambda: TubeRig.constrain_ends_from_selection("splin"),
        ),
    ):
        select_only(selection, active=selection[-1])
        try:
            call()
        except ValueError as e:  # worded as mayatk's: the names joined
            if f"Available: {', '.join(sorted(TUBE_STRATEGIES))}." in str(e):
                refused.append(label)
    check(
        "a step refuses a strategy no one registered, before it makes anything",
        len(refused) == 4 and typo_names() == before,
        f"refused={refused} new={sorted(set(typo_names()) - set(before))}",
    )
    select_only([arm], active=arm)
    try:
        TubeRig.create_controls_from_selection("custom_test")
        refused_custom = ""
    except ValueError as e:
        refused_custom = str(e)
    check(
        "a strategy registered for the one-click build has no Step 2 controls",
        "no step-by-step controls" in refused_custom and typo_names() == before,
        refused_custom,
    )

    # ========================== PROGRESS ===============================
    # A build suspends global undo and redraws nothing until it ends, so a
    # silent panel reads as hung. The engine reports phases indeterminately
    # (the count varies with the strategy and its options, so a percentage
    # would be a fiction) and the slot wires them to the footer.
    reset()
    t = tube("ProgHose", depth=8.0)
    ticks = []
    TubeRig(t, rig_name="proghose").build(
        "spline",
        num_joints=12,
        num_controls=3,
        radius=0.6,
        progress=lambda current, total, message: ticks.append(
            (current, total, message)
        ),
    )
    check(
        "progress: the build reports phases", len(ticks) >= 4, f"{len(ticks)} tick(s)"
    )
    check(
        "progress: ticks are INDETERMINATE (no fabricated percentage)",
        all(c is None and tot == 0 for c, tot, _ in ticks),
        str(ticks[:2]),
    )
    check(
        "progress: the last phase says it finished",
        ticks and "complete" in ticks[-1][2].lower(),
        ticks[-1][2] if ticks else "",
    )

    reset()
    t = tube("NoHookHose", depth=8.0)
    TubeRig(t, rig_name="nohook").build("spline", num_joints=8, num_controls=3)
    check("progress: a build with no hook still succeeds", True)

    reset()
    t = tube("BadHookHose", depth=8.0)

    def _boom(*_a, **_k):
        raise RuntimeError("footer died")

    try:
        b = TubeRig(t, rig_name="badhook").build(
            "spline", num_joints=8, num_controls=3, progress=_boom
        )
        survived = b.armature.type == "ARMATURE"
    except Exception:
        survived = False
    check(
        "progress: a hook that raises is dropped, not allowed to abort the rig",
        survived,
    )

    # ========================== FAILED BUILD ===========================
    # A build that cannot finish raises, and takes down what it made: its root,
    # armature and curve were left behind with no bind, a half rig. The tube is
    # kept. Mirror of mayatk's.
    reset()
    t = tube("HalfHose", depth=8.0)
    real_attach = TubeRig.attach_spline_rig

    def _fail(*_a, **_k):
        raise RuntimeError("controls failed")

    TubeRig.attach_spline_rig = _fail
    try:
        TubeRig(t, rig_name="halfhose").build("spline", num_joints=8, num_controls=3)
        raised = False
    except RuntimeError:
        raised = True
    finally:
        TubeRig.attach_spline_rig = real_attach
    leftover = [o.name for o in bpy.data.objects if "halfhose" in o.name]
    check(
        "failed build: raises and leaves no half rig, the tube kept",
        raised and not leftover and bpy.data.objects.get("HalfHose") is not None,
        f"raised {raised}, leftover {leftover[:4]}",
    )
    # Its armature and curve datablocks stayed behind, unused, until a save.
    orphaned = [
        d.name
        for d in list(bpy.data.armatures) + list(bpy.data.curves)
        if "halfhose" in d.name
    ]
    check(
        "failed build: leaves no datablock of the half rig",
        not orphaned,
        f"orphaned {orphaned[:4]}",
    )

    # A build that fails before it makes its root took down the rig the handle
    # built before.
    reset()
    t = tube("TwiceHose", depth=8.0)
    rig = TubeRig(t, rig_name="twicehose")
    rig.build("fk", num_joints=6)
    first_root, first_arm = rig._root.name, rig.armature.name
    real_resolve = TubeRig.resolve_centerline

    def _no_centerline(*_a, **_k):
        raise ValueError("no centerline")

    TubeRig.resolve_centerline = _no_centerline
    try:
        rig.build("fk", num_joints=6)
        raised = False
    except ValueError:
        raised = True
    finally:
        TubeRig.resolve_centerline = real_resolve
    kept = bpy.data.objects.get(first_root)
    check(
        "failed rebuild: the rig the handle built before stays, and the handle holds it",
        raised
        and kept is not None
        and rig._root == kept
        and getattr(rig.armature, "name", None) == first_arm,
        f"raised {raised}, kept {getattr(kept, 'name', None)}, "
        f"handle root {getattr(rig._root, 'name', None)}",
    )

    # A step that fails once the bind has put the tube under the armature: the tube stays
    # where it stood, unbound (no parent, no Armature modifier, no bone weight groups).
    reset()
    t = tube("HalfBound", depth=8.0)
    world_before = [list(row) for row in t.matrix_world]
    groups_before = {g.name for g in t.vertex_groups}
    real_bind = RigUtils.__dict__["bind_armature"]

    def _bind_then_fail(mesh, armature, auto_weights=True):
        real_bind.__func__(mesh, armature, auto_weights=auto_weights)
        raise RuntimeError("bound, then failed")

    RigUtils.bind_armature = staticmethod(_bind_then_fail)
    try:
        TubeRig(t, rig_name="halfbound").build("fk", num_joints=6)
        raised = False
    except RuntimeError:
        raised = True
    finally:
        RigUtils.bind_armature = real_bind
    t = bpy.data.objects.get("HalfBound")
    leftover = [o.name for o in bpy.data.objects if "halfbound" in o.name]
    moved = t is None or any(
        abs(a - b) > 1e-5
        for row_a, row_b in zip(world_before, t.matrix_world)
        for a, b in zip(row_a, row_b)
    )
    check(
        "failed build after the bind: the tube kept where it stood, unbound",
        raised
        and not leftover
        and not moved
        and t.parent is None
        and not any(m.type == "ARMATURE" for m in t.modifiers)
        and {g.name for g in t.vertex_groups} == groups_before,
        f"raised {raised}, leftover {leftover[:4]}, moved {moved}, "
        f"parent {getattr(t, 'parent', None)}, "
        f"modifiers {[m.type for m in t.modifiers] if t else None}, "
        f"groups {sorted(g.name for g in t.vertex_groups)[:4] if t else None}",
    )

    # The same failure under a parent of the tube's own: the bind's reparent under
    # the armature was undone to no parent at all.
    reset()
    t = tube("HomedHose", depth=8.0)
    home = bpy.data.objects.new("HomedHose_home", None)
    bpy.context.scene.collection.objects.link(home)
    home.location = (3.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    t.parent = home
    t.matrix_parent_inverse = home.matrix_world.inverted()
    bpy.context.view_layer.update()
    world_before = [list(row) for row in t.matrix_world]
    RigUtils.bind_armature = staticmethod(_bind_then_fail)
    try:
        TubeRig(t, rig_name="homedhose").build("fk", num_joints=6)
        raised = False
    except RuntimeError:
        raised = True
    finally:
        RigUtils.bind_armature = real_bind
    bpy.context.view_layer.update()
    t = bpy.data.objects.get("HomedHose")
    moved = t is None or any(
        abs(a - b) > 1e-5
        for row_a, row_b in zip(world_before, t.matrix_world)
        for a, b in zip(row_a, row_b)
    )
    check(
        "failed build after the bind: the tube goes back under its own parent",
        raised and not moved and t.parent == home,
        f"raised {raised}, moved {moved}, parent {getattr(t.parent, 'name', None)}",
    )

    # ============================ UNDO =================================
    # A rig build is one gesture and must be one Ctrl+Z. Before 2026-09-10
    # nothing here pushed a step at all: the armature, curve, hooks, vertex
    # groups and the auto-bend distance driver each landed separately, so
    # backing out a build meant an unbounded number of presses and the driver
    # usually survived them. The Maya twin has been one step per build since
    # 2026-09-01.
    reset()
    t = tube("UndoHose", depth=8.0)
    # Background Blender builds its undo stack at the first push, so push a
    # baseline. ``ed.undo_history`` is a menu operator that returns a status
    # set, never the stack: the step count this used to compare always read
    # equal, so the undo below never ran headless (measured 2026-09-15).
    bpy.ops.ed.undo_push(message="baseline")
    check(
        "undo: build carries a checkpoint decorator",
        hasattr(TubeRig.build, "__wrapped__"),
    )
    TubeRig(t, rig_name="undohose").build(
        "spline", num_joints=12, num_controls=3, radius=0.6
    )
    built = [o.name for o in bpy.data.objects if "undohose" in o.name]
    bpy.ops.ed.undo()
    leftover = [o.name for o in bpy.data.objects if "undohose" in o.name]
    check(
        "undo: one press removes the whole rig and keeps the tube",
        built and not leftover and bpy.data.objects.get("UndoHose") is not None,
        f"built {len(built)}, leftover {leftover[:4]}",
    )
    # ...and hands the tube back as it was. The bind parents the tube and adds its
    # Armature modifier through ``parent_set``; with the step pushed only BEFORE the
    # build, one Undo removed the rig's objects but left the tube bound -- the modifier
    # on, parented to the FREED armature (measured 2026-10-17: parent "undohose_arm",
    # modifiers [ARMATURE]; reading that parent crashed headless Blender). The
    # modifiers are read first so a dangling parent is never touched.
    ut = bpy.data.objects.get("UndoHose")
    mods = [m.type for m in ut.modifiers] if ut else None
    check(
        "undo: the tube comes back unbound and unparented",
        mods == [] and ut.parent is None,
        f"modifiers={mods}",
    )
    bpy.ops.ed.redo()
    redone = [o.name for o in bpy.data.objects if "undohose" in o.name]
    ut = bpy.data.objects.get("UndoHose")
    check(
        "undo: redo brings the whole rig back, the tube bound",
        sorted(redone) == sorted(built)
        and [m.type for m in ut.modifiers] == ["ARMATURE"],
        f"redone {len(redone)}/{len(built)}",
    )

    check(
        "undo: each step of the panel's step workflow is one step",
        all(
            hasattr(getattr(TubeRig, n), "__wrapped__")
            for n in (
                "create_joints",
                "create_controls_from_selection",
                "bind_from_selection",
                "constrain_ends_from_selection",
            )
        ),
    )

    # A batch (the panel's One-Click over several tubes) is ONE step too, and its drivers
    # still evaluate after the step's push (undo_step recompiles them, as undo_checkpoint).
    reset()
    bpy.ops.ed.undo_push(message="baseline batch")
    with TubeRig.undo_step("Tube Rig: Test Batch"):
        for k in range(2):
            TubeRig(tube(f"UndoBatch{k}", depth=6.0), rig_name=f"undobatch{k}").build(
                "fk", num_joints=4
            )
    batch = [o.name for o in bpy.data.objects if o.name.startswith("undobatch")]
    bpy.ops.ed.undo()
    left = [o.name for o in bpy.data.objects if o.name.startswith("undobatch")]
    check(
        "undo_step: one press removes every rig the batch built",
        batch and not left,
        f"built {len(batch)}, left {left[:4]}",
    )

    check(
        "TubeStrategy.register extends the registry", "custom_test" in TUBE_STRATEGIES
    )
    reset()
    t = tube("C")
    b = TubeRig(t, rig_name="c").build("custom_test")
    check("custom registered strategy builds", b.armature.type == "ARMATURE")

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(line.startswith("OK") for line in lines) and lines
print(
    f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for line in lines if line.startswith('OK'))}/{len(lines)})"
)
