"""blendertk.rig_utils.rig_graph_build.RigGraphBuilder -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_build.py

Phase 3 of the rig-transfer stack: a RigGraph (the Maya extractor's output shape)
planned against Blender's capability and BUILT from blendertk's RigUtils
primitives.
"""

import json
import os
import re
import sys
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
    import math

    import bpy
    from mathutils import Quaternion, Vector
    from pythontk import CurveKey, KeyCurve, MathUtils, RigCapability, RigGraph, RigVerify
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.rig_utils._node_switches import NodeSwitches
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection

    def empty(name, loc=(0, 0, 0)):
        o = bpy.data.objects.new(name, None)
        o.location = loc
        coll.objects.link(o)
        return o

    ctrl_a, ctrl_b = empty("ctrl_a", (1, 0, 0)), empty("ctrl_b", (0, 2, 0))
    driven, aimed, up_obj = empty("driven"), empty("aimed"), empty("up_obj", (0, 0, 1))
    ctrl_a["stretch"] = 0.0
    arm = RigUtils.create_armature("rig_skeleton")
    names = RigUtils.add_bone_chain(
        arm, [(0, 0, 0), (0, 2, 1), (0, 4, 0), (0, 6, 0)], prefix="j"
    )  # points are bone ENDPOINTS: four make the three-bone chain the graph names
    cd = bpy.data.curves.new("ik_curve", "CURVE")
    cd.dimensions = "3D"
    sp = cd.splines.new("NURBS")
    sp.points.add(2)
    for pt, co in zip(sp.points, [(0, 0, 0), (0, 2, 1), (0, 4, 0)]):
        pt.co = (co[0], co[1], co[2], 1.0)
    curve = bpy.data.objects.new("ik_curve", cd)
    coll.objects.link(curve)
    imported = [ctrl_a, ctrl_b, driven, aimed, up_obj, arm, curve]

    NODE_IDS = (
        "/rig",
        "/rig/ctrl_a",
        "/rig/ctrl_b",
        "/rig/driven",
        "/rig/aimed",
        "/rig/up_obj",
        "/rig/j_00",
        "/rig/j_00/j_01",
        "/rig/j_00/j_01/j_02",
        "/rig/ik_curve",
        "/rig/ghost",
    )
    graph = {
        "version": 1,
        # Built by hand in Blender's own frame (Z-up meters), not imported: a
        # top-level object holds no import turn or unit scale (`_carried`).
        "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
        "nodes": [{"id": i} for i in NODE_IDS],
        "records": [
            {
                "id": "r_blend",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/rig/driven", "channels": ["translate", "rotate"]},
                "sources": [
                    {"id": "/rig/ctrl_a", "role": "space", "weight": 1.0},
                    {"id": "/rig/ctrl_b", "role": "space", "weight": 0.25},
                ],
                "params": {"compose": "matrix", "maintain_offset": True},
            },
            {
                "id": "r_aim",
                "shape": "transform",
                "op": "aim",
                "target": {"id": "/rig/aimed", "channels": ["rotate"]},
                "sources": [
                    {"id": "/rig/ctrl_a", "role": "target", "weight": 1.0},
                    {"id": "/rig/up_obj", "role": "up"},
                ],
                "params": {
                    "aim_axis": [1.0, 0, 0],
                    "up_axis": [0, 1.0, 0],
                    "up_ref": {"kind": "object", "role": "up"},
                },
            },
            {
                "id": "r_lin",
                "shape": "channel",
                "op": "linear",
                "target": "/rig/aimed.scale.y",
                "sources": [{"plug": "/rig/ctrl_a.stretch", "role": "a"}],
                "params": {"scale": 2.0, "offset": 0.0},
            },
            {
                "id": "r_curve",
                "shape": "channel",
                "op": "curve",
                "target": "/rig/driven.scale.x",
                "sources": [{"plug": "/rig/ctrl_a.stretch", "role": "a"}],
                "params": {"points": [[0, 0, 0, 0], [1, 5, 0, 0]], "interp": "bezier"},
            },
            {
                "id": "r_spline",
                "shape": "transform",
                "op": "spline_ik",
                "target": {
                    "chain": ["/rig/j_00", "/rig/j_00/j_01", "/rig/j_00/j_01/j_02"],
                    "channels": ["rotate"],
                },
                "sources": [{"id": "/rig/ik_curve", "role": "curve"}],
                "params": {
                    "twist": {"distribution": "linear", "start": 0.0, "end": 0.0}
                },
            },
            {
                "id": "r_opaque",
                "shape": "opaque",
                "op": "opaque",
                "target": {"ids": ["/rig/ghost"]},
                "sources": [],
                "params": {
                    "origin": {"app": "maya", "node_type": "multMatrix", "node": "mm1"}
                },
            },
        ],
    }
    check("fixture graph is well formed", RigGraph.from_dict(graph).problems() == [])

    # ---- capability: the ops there is a builder for --------------------------------
    capability = RigCapability.from_dict(RigGraphBuilder.capability())
    check(
        "every op a record may name is built, but what no record says",
        capability.target == "blender" and set(RigGraph.OPS) - set(capability.builds) == {"opaque/opaque"},
        capability.builds,
    )

    # ---- build ---------------------------------------------------------------
    result = RigGraphBuilder().build(graph, imported)
    built, baked = set(result["built"]), set(result["baked"])
    failed = [e for e in result["report"] if e.get("kind") == "failed"]
    check(
        "built the describable records",
        {"r_blend", "r_aim", "r_lin", "r_curve", "r_spline"} <= built,
        f"built={sorted(built)} failed={failed}",
    )
    check(
        "the opaque target is baked, never built",
        "/rig/ghost" in baked and "r_opaque" not in built,
    )
    check(
        "verify attached to every built record (approximate ops)",
        set(result["verify"]) == built,
        str(sorted(result["verify"])),
    )

    # Maya's parentConstraint REPLACES the driven's transform with the space's
    # world matrix through a constant offset; a CHILD_OF composes the space onto
    # the owner's WORLD matrix instead (its animated ancestors included), so the
    # blend is a per-space helper parented to the space holding the offset, and
    # the driven copies the helper's world location and rotation (a parent
    # constraint never writes scale: a COPY_TRANSFORMS carried a stretched
    # space's scale onto what it drove). N spaces stack by influence (1.0,
    # then w_k / sum(w_1..w_k)): a sequential lerp is the mean.
    check(
        "blend -> COPY_LOCATION + COPY_ROTATION from one space helper per space, weights blended",
        [c.type for c in driven.constraints] == ["COPY_LOCATION", "COPY_ROTATION"] * 2
        and sorted(round(c.influence, 3) for c in driven.constraints) == [0.2, 0.2, 1.0, 1.0]
        and [c.target.parent for c in driven.constraints] == [ctrl_a, ctrl_a, ctrl_b, ctrl_b],
        str(
            [
                (c.type, c.target.name if c.target else None, c.influence)
                for c in driven.constraints
            ]
        ),
    )
    tt = [c for c in aimed.constraints if c.type == "TRACK_TO"]
    lt = [c for c in aimed.constraints if c.type == "LOCKED_TRACK"]
    check(
        "aim -> TRACK_TO at the target, then a LOCKED_TRACK about the aim toward the up object",
        len(tt) == 1
        and tt[0].target is ctrl_a
        and len(lt) == 1
        and lt[0].target is up_obj
        and (lt[0].lock_axis, lt[0].track_axis) == ("LOCK_X", "TRACK_Y"),
        str([(c.type, getattr(c, "target", None)) for c in aimed.constraints]),
    )
    drv = {
        (fc.data_path, fc.array_index): fc
        for fc in (aimed.animation_data.drivers if aimed.animation_data else [])
    }
    lin = drv.get(("scale", 1))
    check(
        "linear -> a driver on scale.y reading the control's property",
        lin is not None
        and any(v.targets[0].data_path == '["stretch"]' for v in lin.driver.variables),
        str(
            [
                (k, [v.targets[0].data_path for v in f.driver.variables])
                for k, f in drv.items()
            ]
        ),
    )
    ddrv = {
        (fc.data_path, fc.array_index): fc
        for fc in (driven.animation_data.drivers if driven.animation_data else [])
    }
    cur = ddrv.get(("scale", 0))
    check(
        "curve -> a driver whose F-curve holds the SDK points",
        cur is not None
        and [tuple(round(v, 8) for v in k.co) for k in cur.keyframe_points] == [(0.0, 0.0), (1.0, 5.0)],  # its 0 the least size
        str([tuple(k.co) for k in cur.keyframe_points]) if cur else "no driver",
    )
    # The source chain's JOINTS lie on the curve and its last is the effector,
    # not a bone along it: the constraint sits on the joint before it.
    tip = arm.pose.bones[names[-2]].constraints
    check(
        "spline_ik -> SPLINE_IK on the joint before the effector, spanning the chain",
        any(
            c.type == "SPLINE_IK" and c.target is curve and c.chain_count == 2
            for c in tip
        ),
        str([(c.type, getattr(c, "chain_count", None)) for c in tip]),
    )
    check(
        "a chain starts on its curve where its record does not hold it off",
        [c.use_chain_offset for c in tip if c.type == "SPLINE_IK"] == [False],
        str([getattr(c, "use_chain_offset", None) for c in tip]),
    )

    # ---- what the production module taught (2026-09-17 acceptance run) --------
    # All 217 parentConstraints target or reference JOINTS, which arrive as bones;
    # and on the FBX route the two configs carry identical leaf names.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    bay_a, bay_b = empty("bay_a"), empty("bay_b")
    da, db = empty("driven", (1, 0, 0)), empty("driven", (0, 1, 0))
    da.parent, db.parent = bay_a, bay_b  # Blender renames the second: driven.001
    ctrl = empty("ctrl", (0, 0, 5))
    arm2 = RigUtils.create_armature("skel")
    bones = RigUtils.add_bone_chain(arm2, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="b")
    imported2 = [bay_a, bay_b, da, db, ctrl, arm2]
    graph2 = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [
            {"id": i}
            for i in (
                "/bay_a",
                "/bay_b",
                "/bay_a/driven",
                "/bay_b/driven",
                "/ctrl",
                "/skel",
                "/skel/b_00",
                "/skel/b_00/b_01",
            )
        ],
        "records": [
            {
                "id": "dup_a",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/bay_a/driven", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/ctrl", "role": "space", "weight": 1.0}],
                "params": {},
            },
            {
                "id": "dup_b",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/bay_b/driven", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/ctrl", "role": "space", "weight": 1.0}],
                "params": {},
            },
            {
                "id": "bone_t",
                "shape": "transform",
                "op": "blend",
                "target": {
                    "id": "/skel/b_00/b_01",
                    "channels": ["translate", "rotate"],
                },
                "sources": [{"id": "/ctrl", "role": "space", "weight": 1.0}],
                "params": {},
            },
            {
                "id": "bone_s",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/ctrl", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/skel/b_00", "role": "space", "weight": 1.0}],
                "params": {},
            },
        ],
    }
    r2 = RigGraphBuilder().build(graph2, imported2)
    failed2 = [e for e in r2["report"] if e.get("kind") == "failed"]
    check(
        "FBX route: duplicate leaves resolve by their ancestors (both built, each on its own object)",
        {"dup_a", "dup_b"} <= set(r2["built"])
        and [c.type for c in da.constraints] == ["COPY_LOCATION", "COPY_ROTATION"]
        and [c.type for c in db.constraints] == ["COPY_LOCATION", "COPY_ROTATION"],
        f"built={sorted(r2['built'])} failed={failed2}"[:300],
    )
    pb = arm2.pose.bones[bones[1]]
    check(
        "a joint TARGET builds on the pose bone",
        "bone_t" in r2["built"]
        and any(
            c.type == "COPY_ROTATION" and c.target.parent is ctrl
            for c in pb.constraints
        ),
        str([(c.type, getattr(c, "target", None)) for c in pb.constraints]),
    )
    cc = [c for c in ctrl.constraints if c.type == "CHILD_OF"]  # a parent constraint at the top
    check(
        "a joint SPACE is the armature + bone a top-level node is a child of",
        "bone_s" in r2["built"]
        and len(cc) == len(ctrl.constraints) == 1
        and cc[0].target is arm2
        and cc[0].subtarget == bones[0],
        str(
            [
                (c.type, getattr(c, "target", None), getattr(c, "subtarget", None))
                for c in ctrl.constraints
            ]
        ),
    )

    # ---- the production failure (2026-09-17, 217/217 diverged): a driven node
    # under an ANIMATED ancestor must follow its space rigidly, not ride the
    # ancestor twice. Space and driven share the ancestor; the offset is (1,0,0).
    anc = empty("anc")
    for f, loc in ((1, (0, 0, 0)), (10, (5, 0, 0))):
        anc.location = loc
        anc.keyframe_insert("location", frame=f)
    space, drv = empty("space", (0, 0, 3)), empty("drv", (1, 0, 3))
    space.parent = anc
    drv.parent = anc
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    agraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in ("/anc", "/anc/space", "/anc/drv")],
        "records": [
            {
                "id": "a_blend",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/anc/drv", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/anc/space", "role": "space", "weight": 1.0}],
                "params": {"maintain_offset": True},
            }
        ],
    }
    ab = RigGraphBuilder()
    ar = ab.build(agraph, [anc, space, drv])
    bpy.context.scene.frame_set(10)
    bpy.context.view_layer.update()
    got = tuple(drv.matrix_world.translation)
    check(
        "an animated ancestor moves a blended driven ONCE (space + offset, Maya semantics)",
        "a_blend" in ar["built"]
        and all(abs(a - b) < 1e-4 for a, b in zip(got, (6.0, 0.0, 3.0))),
        f"got {got}, want (6.0, 0.0, 3.0); built={ar['built']} report={ar['report']}"[
            :300
        ],
    )
    helper_names = [o.name for o in bpy.data.objects if o.parent is space]
    ab.remove("a_blend")
    # Bug, fixed 2026-12-23: the collection the helpers were kept in stayed once they were gone.
    kept = bpy.data.collections.get(RigUtils.HELPERS)
    check("a collection of helpers goes with its last one", kept is None or len(kept.all_objects) > 0)
    check(
        "remove() takes the space helper back with the constraint",
        bool(helper_names)
        and all(n not in bpy.data.objects for n in helper_names)
        and not drv.constraints,
        str([(n, n in bpy.data.objects) for n in helper_names]),
    )
    bpy.context.scene.frame_set(1)

    # ---- a joint that arrives as a CONNECTED bone (head glued to the parent's
    # tail) cannot be placed by any constraint: build() frees the bones its
    # transform records target, remove() re-glues a demoted record's.
    carm = RigUtils.create_armature("cskel")
    cb = RigUtils.add_bone_chain(carm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="c")
    cctrl = empty("cctrl", (0, 1, 0))
    bpy.context.view_layer.update()
    cgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [
            {"id": i} for i in ("/cctrl", "/cskel", "/cskel/c_00", "/cskel/c_00/c_01")
        ],
        "records": [
            {
                "id": "c_bone",
                "shape": "transform",
                "op": "blend",
                "target": {
                    "id": "/cskel/c_00/c_01",
                    "channels": ["translate", "rotate"],
                },
                "sources": [{"id": "/cctrl", "role": "space", "weight": 1.0}],
                "params": {},
            }
        ],
    }
    check(
        "fixture: the chain arrives connected",
        carm.data.bones[cb[1]].use_connect is True,
    )
    cbuild = RigGraphBuilder()
    cres = cbuild.build(cgraph, [cctrl, carm])
    cctrl.location = (2.0, 1.0, 0.0)
    chead = cbuild.sample_world("/cskel/c_00/c_01", 1)
    check(
        "build() frees a connected bone so its head follows the space",
        "c_bone" in cres["built"]
        and carm.data.bones[cb[1]].use_connect is False
        and chead is not None
        and all(abs(a - b) < 1e-4 for a, b in zip(chead, (2.0, 1.0, 0.0))),
        f"use_connect={carm.data.bones[cb[1]].use_connect} head={chead} report={cres['report']}"[
            :300
        ],
    )
    cbuild.remove("c_bone")
    check("remove() re-glues the bone", carm.data.bones[cb[1]].use_connect is True)

    # ---- a HIDDEN driven (the rig internals of every production pull, with
    # ANIMATED hide keys) is not evaluated by Blender at all, so its matrices
    # freeze: build() and the verify run inside evaluable(), which reveals the
    # touched objects and mutes their hide keys for the duration.
    hspace, hdrv = empty("hspace", (0, 0, 0)), empty("hdrv", (1, 0, 0))
    for f, loc in ((1, (0, 0, 0)), (10, (5, 0, 0))):
        hspace.location = loc
        hspace.keyframe_insert("location", frame=f)
    hdrv.hide_viewport = True
    hdrv.keyframe_insert("hide_viewport", frame=1)
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    hgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in ("/hspace", "/hdrv")],
        "records": [
            {
                "id": "h_blend",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/hdrv", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/hspace", "role": "space", "weight": 1.0}],
                "params": {"maintain_offset": True},
            }
        ],
    }
    hb = RigGraphBuilder()
    hr = hb.build(hgraph, [hspace, hdrv])
    with hb.evaluable():
        hpos = hb.sample_world("/hdrv", 10)
    check(
        "a hidden, hide-keyed driven is evaluated inside evaluable() and follows its space",
        "h_blend" in hr["built"]
        and hpos is not None
        and all(abs(a - b) < 1e-4 for a, b in zip(hpos, (6.0, 0.0, 0.0))),
        f"pos={hpos} built={hr['built']}",
    )
    check(
        "evaluable() restores the hide state on exit",
        hdrv.hide_viewport is True or bpy.context.scene.frame_current == 10,
    )
    bpy.context.scene.frame_set(1)
    try:
        with hb.scope():
            hb.sample_world("/hdrv", 10)
            raise KeyError("measured")
    except KeyError:
        pass
    check(
        "scope() puts the frame and the hide state back when the block raises",
        bpy.context.scene.frame_current == 1 and hdrv.hide_viewport is True,
        f"frame={bpy.context.scene.frame_current} hidden={hdrv.hide_viewport}",
    )

    # ---- the verify sampler must see BONES, or a bone record passes vacuously ---
    _b = RigGraphBuilder()
    _b._index(imported2)
    ctrl.constraints.clear()  # an earlier build's space, which a move by hand is added to
    ctrl.location = (0.0, 0.0, 5.0)
    bpy.context.view_layer.update()
    check(
        "sample_world: an object samples its world position",
        _b.sample_world("/ctrl", 1) is not None
        and all(
            abs(a - b) < 1e-6
            for a, b in zip(_b.sample_world("/ctrl", 1), (0.0, 0.0, 5.0))
        ),
        str(_b.sample_world("/ctrl", 1)),
    )
    _pb = arm2.pose.bones[bones[1]]
    _want = tuple((arm2.matrix_world @ _pb.matrix).translation)
    check(
        "sample_world: a joint id samples the pose bone's world head",
        _b.sample_world("/skel/b_00/b_01", 1) is not None
        and all(
            abs(a - b) < 1e-6
            for a, b in zip(_b.sample_world("/skel/b_00/b_01", 1), _want)
        ),
        f"{_b.sample_world('/skel/b_00/b_01', 1)} vs {_want}",
    )
    check(
        "sample_world: an unknown id is None, never a fake point",
        _b.sample_world("/nowhere", 1) is None,
    )
    # A node that only turns is measured by its axes: the columns of the same
    # world matrix sample_world reads. (The build checks above left ctrl
    # constrained: muted here, so it turns.)
    _muted = [c for c in ctrl.constraints if not c.mute]
    for c in _muted:
        c.mute = True
    ctrl.rotation_euler = (1.5707963, 0.0, 0.0)
    bpy.context.view_layer.update()
    _want_axes = [tuple(ctrl.matrix_world.col[i][:3]) for i in range(3)]
    _got_axes = _b.sample_axes("/ctrl", 1)
    check(
        "sample_axes: an object samples its world axes",
        _got_axes is not None
        and all(abs(a - b) < 1e-6 for g, w in zip(_got_axes, _want_axes) for a, b in zip(g, w))
        and abs(_got_axes[1][2] - 1.0) < 1e-6,
        f"{_got_axes} vs {_want_axes}",
    )
    _want_axes = [tuple((arm2.matrix_world @ _pb.matrix).col[i][:3]) for i in range(3)]
    _got_axes = _b.sample_axes("/skel/b_00/b_01", 1)
    check(
        "sample_axes: a joint id samples the pose bone's world axes",
        _got_axes is not None
        and all(abs(a - b) < 1e-6 for g, w in zip(_got_axes, _want_axes) for a, b in zip(g, w)),
        f"{_got_axes} vs {_want_axes}",
    )
    check(
        "sample_axes: an unknown id is None",
        _b.sample_axes("/nowhere", 1) is None,
    )
    ctrl.rotation_euler = (0.0, 0.0, 0.0)
    for c in _muted:
        c.mute = False

    # ---- the carrier bakes the constrained motion too: mute -> verify -> commit/unmute
    # (2026-09-17 acceptance run: 217/217 built blends diverged because the new
    # CHILD_OF composed on top of the payload's baked keys -- a double transform).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    kctrl, kdriven = empty("kctrl", (0, 0, 3)), empty("kdriven")
    for f, loc in ((1, (0, 0, 0)), (10, (5, 0, 0))):
        kdriven.location = loc
        kdriven.keyframe_insert("location", frame=f)
    karm = RigUtils.create_armature("kskel")
    kbones = RigUtils.add_bone_chain(karm, [(0, 0, 0), (0, 1, 0)], prefix="k")
    kpb = karm.pose.bones[kbones[0]]
    kpb.location = (0, 0, 0)
    kpb.keyframe_insert("location", frame=1)
    kpb.location = (2, 0, 0)
    kpb.keyframe_insert("location", frame=10)
    kgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in ("/kctrl", "/kdriven", "/kskel", "/kskel/k_00")],
        "records": [
            {
                "id": "k_obj",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/kdriven", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/kctrl", "role": "space", "weight": 1.0}],
                "params": {},
            },
            {
                "id": "k_bone",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/kskel/k_00", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/kctrl", "role": "space", "weight": 1.0}],
                "params": {},
            },
        ],
    }
    from blendertk.anim_utils._anim_utils import (
        AnimUtils,
    )  # slot-aware: 5.x has no Action.fcurves

    kb = RigGraphBuilder()
    kr = kb.build(kgraph, [kctrl, kdriven, karm])
    obj_fcs = [
        fc for fc in AnimUtils.get_fcurves(kdriven) if fc.data_path == "location"
    ]

    def _bone_fcs():
        return [
            fc
            for fc in AnimUtils.get_fcurves(karm)
            if fc.data_path == f'pose.bones["{kbones[0]}"].location'
        ]

    check(
        "build MUTES the target's baked keys instead of deleting them (object)",
        {"k_obj", "k_bone"} <= set(kr["built"])
        and obj_fcs
        and all(fc.mute for fc in obj_fcs),
        f"built={sorted(kr['built'])} muted={[fc.mute for fc in obj_fcs]}",
    )
    check(
        "build MUTES the target's baked keys (pose bone)",
        _bone_fcs() and all(fc.mute for fc in _bone_fcs()),
        str([fc.mute for fc in _bone_fcs()]),
    )
    kb.remove("k_bone")
    check(
        "a demotion UNMUTES the keys (no motion is lost)",
        _bone_fcs() and not any(fc.mute for fc in _bone_fcs()),
        str([fc.mute for fc in _bone_fcs()]),
    )
    kb.commit("k_obj")
    remaining = [
        fc for fc in AnimUtils.get_fcurves(kdriven) if fc.data_path == "location"
    ]
    check(
        "a commit DELETES the keys the constraint now owns",
        remaining == [] and kdriven.constraints,
        str(len(remaining)),
    )

    # ---- a curve skin's curve keeps its node's frame -------------------------
    # An FBX from Maya lands under the unit scale (cm -> m, 0.01 on the root),
    # bone lengths in the armature's centimeters. Spline IK fits the chain by
    # the curve's length in the CURVE's own space: a curve rebuilt in world
    # meters read 100 times shorter than its chain, and a hose's chain landed
    # 63 to 67 cm off its curve at rest (2026-12-14).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ucoll = bpy.context.scene.collection
    uroot = bpy.data.objects.new("urig", None)
    ucoll.objects.link(uroot)
    uroot.scale = (0.01, 0.01, 0.01)

    def under_root(obj):
        if obj.name not in ucoll.objects:
            ucoll.objects.link(obj)
        obj.parent = uroot
        return obj

    udrv = under_root(bpy.data.objects.new("u_drv", None))  # the one influence
    # the node the curve landed as: a curve of its own, its data named as Maya's shape is
    ucarrier = under_root(bpy.data.objects.new("u_curve", bpy.data.curves.new("u_wireShape7", "CURVE")))
    uarm = under_root(RigUtils.create_armature("uskel", collection=ucoll))
    bpy.context.view_layer.update()
    ujoints = [(0.0, 10.0 * i, 0.0) for i in range(4)]  # cm, on the curve
    unames = RigUtils.add_bone_chain(
        uarm, [(x * 0.01, y * 0.01, z * 0.01) for x, y, z in ujoints + [(0.0, 40.0, 0.0)]], prefix="u"
    )
    uids = ["/urig/uskel/" + "/".join(unames[: i + 1]) for i in range(4)]
    identity = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
    ugraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/urig"}, {"id": "/urig/u_drv"}, {"id": "/urig/uskel"}]
        + [
            {"id": i, "kind": "joint"}
            for i in uids
        ]
        + [
            {
                "id": "/urig/u_curve",
                "kind": "curve",
                "shape": {
                    "type": "nurbsCurve",
                    "degree": 3,
                    "form": "open",
                    "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                    "cvs": [list(p) for p in ujoints],
                },
            }
        ],
        "records": [
            {
                "id": "r_uskin",
                "shape": "points",
                "op": "skin",
                "target": {"id": "/urig/u_curve", "points": "all"},
                "sources": [{"id": "/urig/u_drv", "role": "influence"}],
                "params": {
                    "geometry": "curve",
                    "weights": [[1.0]] * 4,
                    "bind": [identity],
                    "rest_points": [list(p) for p in ujoints],
                    "geom_matrix": identity,
                },
            },
            {
                "id": "r_uspline",
                "shape": "transform",
                "op": "spline_ik",
                "target": {"chain": uids, "channels": ["rotate"]},
                "sources": [{"id": "/urig/u_curve", "role": "curve"}],
                "params": {"twist": {"distribution": "linear", "start": 0.0, "end": 0.0}},
            },
        ],
    }
    ubuilder = RigGraphBuilder()
    ures = ubuilder.build(ugraph, [uroot, udrv, ucarrier, uarm])
    bpy.context.view_layer.update()
    uheads = [uarm.matrix_world @ uarm.pose.bones[n].head for n in unames[:4]]
    umiss = RigVerify.worst((h - Vector(p) * 0.01).length for h, p in zip(uheads, ujoints))
    check(
        "a spline IK chain under the unit scale stays on its curve skin's curve at rest",
        {"r_uskin", "r_uspline"} <= set(ures["built"]) and umiss < 1e-5,
        f"built={ures['built']} worst={umiss * 100:.4f} cm",
    )
    # 2026-12-19: the node a curve skin's curve took the place of is spent once its record
    # stays: it stood hidden beside the curve as "<name>.carrier", and went back to Maya as
    # a second curve.
    for urecord in ures["built"]:
        ubuilder.commit(urecord)
    ubuilder.settle(ures)
    uleft = sorted(o.name for o in bpy.data.objects if o.name.startswith("u_curve") and not o.get("rig_graph"))
    check("the node a built curve took the place of is gone once its record stays", uleft == ["u_curve"], uleft)
    # ...and the curve keeps the name that node's data had: Maya's shape came back as
    # "<node>Shape" where its own was "curveShape2" (2026-12-19).
    unamed = [bpy.data.objects["u_curve"].data.name, "u_wireShape7.001" in bpy.data.curves]
    check("a built curve keeps the name of the data it took the place of", unamed == ["u_wireShape7", False], unamed)
    # ---- a curve's skin deforms by its own method ----------------------------
    # A Tube Rig binds its IK curve by dual quaternion: added up linearly its
    # curve cut each bend, 0.53 cm off Maya's on a fully keyed hose, and the
    # whole rig fell back to its bake (2026-12-15).
    def skinned_curve(method, at=(0.0, 0.0, 0.0)):
        """A straight curve between a still influence and one turned 90
        degrees about the same point, *at* in cm: the worst gap to the exact
        answer, what was built, what a removal left and the result -- halfway
        is 45 degrees at the same radius by dual quaternion, the chord's
        middle by the linear sum."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        coll = bpy.context.scene.collection
        made = [bpy.data.objects.new(n, None) for n in ("mroot", "m_still", "m_turn", "m_curve")]
        for obj in made:
            coll.objects.link(obj)
        for obj in made[1:]:
            obj.parent = made[0]
        made[0].scale = (0.01, 0.01, 0.01)
        made[1].location = made[2].location = at
        made[2].rotation_euler.z = math.radians(90.0)
        bpy.context.view_layer.update()
        cvs = [(at[0] + 10.0, at[1], at[2] + 10.0 * i) for i in range(4)]
        bind = identity[:12] + [-at[0], -at[1], -at[2], 1.0]
        params = {
            "geometry": "curve",
            "weights": [[0.5, 0.5]] * 4,
            "bind": [bind, bind],
            "rest_points": [list(p) for p in cvs],
            "geom_matrix": identity,
        }
        if method:
            params["method"] = method
        if method == "weightBlended":
            params["blends"] = [0.25] * 4
        graph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/mroot"}, {"id": "/mroot/m_still"}, {"id": "/mroot/m_turn"}]
            + [
                {
                    "id": "/mroot/m_curve",
                    "kind": "curve",
                    "shape": {
                        "type": "nurbsCurve",
                        "degree": 3,
                        "form": "open",
                        "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                        "cvs": [list(p) for p in cvs],
                    },
                }
            ],
            "records": [
                {
                    "id": "r_mskin",
                    "shape": "points",
                    "op": "skin",
                    "target": {"id": "/mroot/m_curve", "points": "all"},
                    "sources": [
                        {"id": "/mroot/m_still", "role": "influence"},
                        {"id": "/mroot/m_turn", "role": "influence"},
                    ],
                    "params": params,
                }
            ],
        }
        builder = RigGraphBuilder()
        res = builder.build(graph, made)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        curve = bpy.data.objects["m_curve"].evaluated_get(depsgraph)
        points = [
            curve.matrix_world @ v.co for v in curve.to_mesh().vertices
        ] if "r_mskin" in res["built"] else []
        half = math.radians(45.0)
        volume = {"dualQuaternion": 1.0, "weightBlended": 0.25}.get(method, 0.0)
        reach = 10.0 * (volume + (1.0 - volume) * math.cos(half))
        gap = RigVerify.worst(
            [
                math.hypot(
                    p.x * 100 - at[0] - reach * math.cos(half), p.y * 100 - at[1] - reach * math.sin(half)
                )
                for p in points
            ]
            or [999.0]
        )
        hidden = [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get("rig_graph")]
        plumbing = [  # what would travel home as the rig's: a record naming it, a bone unmarked
            n["id"] for n in RigGraphExtractor().extract()["nodes"] if "influence" in n["id"]
        ] + [b.name for o in hidden for b in o.data.bones if not b.get("rig_graph")]
        builder.remove("r_mskin")
        return gap, plumbing, [o.name for o in bpy.data.objects if o.get("rig_graph")], res

    # "weightBlended" a part of each by point, refused till 2026-12-30: the curve stood still.
    for method in ("dualQuaternion", "classicLinear", "weightBlended", None):
        mgap, mplumbing, mleft, mres = skinned_curve(method)
        # A docked hose came home from Blender with its curve's hidden armature
        # beside it, as joints. Added: 2026-12-15
        check(f"a curve skin's helpers are no part of the rig read back ({method})", mplumbing == [], str(mplumbing))
        check(
            f"a curve's skin deforms it by the method its record states ({method})",
            mgap < 1e-3,
            f"gap={mgap} cm built={mres['built']} demoted={mres.get('demoted')}",
        )
        check(f"a demoted curve skin takes its helpers with it ({method})", mleft == [], str(mleft))
        # Blender blends each influence's whole deform in single precision and
        # drops a scale within 1e-4 of 1, so what a point stands from the
        # deform's origin is its error's lever: a hose 4 m from the world's had
        # its curve 0.006 cm off, more than its solver's own miss.
        far = skinned_curve(method, at=(417.0, 121.0, -203.0))
        check(
            f"a curve's skin holds as well far from the world's origin ({method})",
            far[0] < 5e-4,
            f"gap={far[0]} cm built={far[3]['built']}",
        )

    # The rebuilt curve IS the source's, not a polyline through points on it: a
    # joint whose up vector runs nearly down the chain turns ten times what
    # its aim is off, so a tight bend's chords, 0.3 degrees off, turned a hose's
    # first joint 3 (a production module, 2026-12-15).
    def basis(knots, degree, u, i):
        """The B-spline basis by its definition (``0 / 0`` reads 0)."""
        if degree == 0:
            return 1.0 if knots[i] <= u < knots[i + 1] else 0.0
        out = 0.0
        for lo, hi, j, rising in ((i, i + degree, i, True), (i + 1, i + degree + 1, i + 1, False)):
            if knots[hi] > knots[lo]:
                ramp = (u - knots[lo]) if rising else (knots[hi] - u)
                out += ramp / (knots[hi] - knots[lo]) * basis(knots, degree - 1, u, j)
        return out

    def rebuilt_gap(degree):
        """A bent curve of 7 CVs, each on its own influence and posed off its
        rest: how far, in cm, the rebuilt curve's points and the middles
        between them stand off the source NURBS, 0.2 m long."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        coll = bpy.context.scene.collection
        root = bpy.data.objects.new("broot", None)
        coll.objects.link(root)
        root.scale = (0.01, 0.01, 0.01)
        rest = [(3.0 * math.sin(1.1 * i), 3.0 * i, 2.0 * math.cos(0.9 * i)) for i in range(7)]
        posed = [(x + 1.5 * (i % 3), y, z - 1.0 * (i % 2)) for i, (x, y, z) in enumerate(rest)]
        made = [root]
        for i, at in enumerate(posed):
            obj = bpy.data.objects.new(f"b_inf{i}", None)
            coll.objects.link(obj)
            obj.parent, obj.location = root, at
            made.append(obj)
        carrier = bpy.data.objects.new("b_curve", None)
        coll.objects.link(carrier)
        carrier.parent = root
        bpy.context.view_layer.update()
        spans = 7 - degree
        knots = [0.0] * degree + [float(k) for k in range(1, spans)] + [float(spans)] * degree
        graph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/broot"}]
            + [{"id": f"/broot/b_inf{i}"} for i in range(7)]
            + [
                {
                    "id": "/broot/b_curve",
                    "kind": "curve",
                    "shape": {
                        "type": "nurbsCurve",
                        "degree": degree,
                        "form": "open",
                        "knots": knots,
                        "cvs": [list(p) for p in rest],
                    },
                }
            ],
            "records": [
                {
                    "id": "r_bskin",
                    "shape": "points",
                    "op": "skin",
                    "target": {"id": "/broot/b_curve", "points": "all"},
                    "sources": [{"id": f"/broot/b_inf{i}", "role": "influence"} for i in range(7)],
                    "params": {
                        "geometry": "curve",
                        "weights": [[float(i == k) for k in range(7)] for i in range(7)],
                        # each influence rests on its CV: the inverse of its move there
                        "bind": [identity[:12] + [-x, -y, -z, 1.0] for x, y, z in rest],
                        "rest_points": [list(p) for p in rest],
                        "geom_matrix": identity,
                    },
                }
            ],
        }
        res = RigGraphBuilder().build(graph, [*made, carrier])
        if "r_bskin" not in res["built"]:
            return 999.0, res["report"]
        bpy.context.view_layer.update()
        full = [knots[0], *knots, knots[-1]]  # Maya stores n + d - 1
        exact = []
        for k in range(20000):
            u = spans * k / 20000.0
            weights = [basis(full, degree, u, i) for i in range(7)]
            exact.append(Vector([sum(w * p[a] for w, p in zip(weights, posed)) for a in range(3)]))
        tree = KDTree(len(exact))
        for k, p in enumerate(exact):
            tree.insert(p, k)
        tree.balance()
        curve = bpy.data.objects["b_curve"].evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [curve.matrix_world @ v.co * 100.0 for v in curve.to_mesh().vertices]
        points += [(a + b) / 2.0 for a, b in zip(points, points[1:])]

        def off(p):
            k = min(max(tree.find(p)[1], 1), len(exact) - 2)
            feet = (intersect_point_line(p, *pair) for pair in (exact[k - 1 : k + 1], exact[k : k + 2]))
            return min((p - foot).length for foot, _t in feet)

        return RigVerify.worst(map(off, points)), len(points)

    from mathutils.geometry import intersect_point_line
    from mathutils.kdtree import KDTree

    bgaps = {degree: rebuilt_gap(degree) for degree in (1, 2, 3)}
    check(
        "a rebuilt curve is the source's own, between its points too",
        all(gap < 1e-3 for gap, _count in bgaps.values()),
        str(bgaps),
    )

    # ---- a group that landed as the armature of the joints under it ----------
    # The importer makes a group holding joints the armature itself. Its plugs
    # are the object's own: looked for on a bone instead, every record reading a
    # Tube Rig group's scale failed, and the rig under it (2026-12-15).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    garm = bpy.data.objects.new("gworld", None)
    bpy.context.scene.collection.objects.link(garm)
    garm.scale = (0.01, 0.01, 0.01)
    gmade = {"gworld": garm}
    for gname, data in (
        ("g_rig", bpy.data.armatures.new("g_rig")),
        ("g_ctrl", None),
        ("g_rider", None),
    ):
        gmade[gname] = bpy.data.objects.new(gname, data)
        bpy.context.scene.collection.objects.link(gmade[gname])
        gmade[gname].parent = garm
    bpy.context.view_layer.objects.active = gmade["g_rig"]
    bpy.ops.object.mode_set(mode="EDIT")
    gbone = gmade["g_rig"].data.edit_bones.new("g_joint")
    gbone.head, gbone.tail = (0, 0, 0), (0, 10, 0)
    bpy.ops.object.mode_set(mode="OBJECT")

    def gplug(rid, target, plug):
        return {
            "id": rid,
            "shape": "channel",
            "op": "linear",
            "target": target,
            "sources": [{"plug": plug, "role": "a"}],
            "params": {"scale": 1.0, "offset": 0.0},
        }

    gres = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": n} for n in ("/gworld", "/gworld/g_rig", "/gworld/g_rig/g_joint", "/gworld/g_ctrl", "/gworld/g_rider")],
            "records": [
                gplug("r_gread", "/gworld/g_rider.translate.x", "/gworld/g_rig.scale.x"),
                gplug("r_gdrive", "/gworld/g_rig.translate.z", "/gworld/g_ctrl.translate.x"),
                gplug("r_gshow", "/gworld/g_rig.visibility", "/gworld/g_ctrl.translate.y"),
                gplug("r_gbone", "/gworld/g_rider.translate.y", "/gworld/g_rig/g_joint.scale.x"),
            ],
        },
        list(gmade.values()),
    )
    gmade["g_rig"].scale.x = 3.0
    gmade["g_rig"].pose.bones["g_joint"].scale.x = 2.0
    gmade["g_ctrl"].location = (7.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    ggot = (
        round(gmade["g_rider"].location.x, 4),
        round(gmade["g_rig"].location.z, 4),
        gmade["g_rig"].hide_viewport,
        round(gmade["g_rider"].location.y, 4),
    )
    check(
        "a group that landed as an armature is read, driven and shown as itself, its joint as the bone",
        sorted(gres["built"]) == ["r_gbone", "r_gdrive", "r_gread", "r_gshow"] and ggot == (3.0, 7.0, False, 2.0),
        f"built={gres['built']} got={ggot} report={[e for e in gres['report'] if e.get('kind') == 'failed']}",
    )

    # ---- a spline chain's twist: Maya's up reference and roll ---------------
    # Maya turns each solved joint i of n onto the up vector slerped from the
    # start reference to the end one at i / (n - 1), projected off the chain,
    # then rolls it by roll + start + (end - start) * t (measured on a tube rig
    # to 0.00 deg). Blender's Spline IK keeps its own minimal twist: a hose's
    # proxy chain turned up to 24 deg off it (2026-12-14).
    tjoints = [(0.0, 10.0 * i, 0.0) for i in range(4)]

    def twist_scene():
        """A unit-scaled rig: a 4-joint chain on a curve skinned to two
        drivers, a start and an end up object, and a control with a roll."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        tcoll = bpy.context.scene.collection
        root = bpy.data.objects.new("trig", None)
        tcoll.objects.link(root)
        root.scale = (0.01, 0.01, 0.01)
        made = {"trig": root}
        for name, location in (
            ("t_drv_a", (0.0, 0.0, 0.0)),
            ("t_drv_b", (0.0, 0.0, 0.0)),
            ("t_curve", (0.0, 0.0, 0.0)),
            ("t_up_s", (0.0, -5.0, 10.0)),
            ("t_up_e", (0.0, 35.0, 10.0)),
            ("t_ctrl", (0.0, 0.0, 0.0)),
        ):
            obj = bpy.data.objects.new(name, None)
            tcoll.objects.link(obj)
            obj.parent, obj.location = root, location
            made[name] = obj
        made["t_ctrl"]["roll"] = 0.0
        arm = RigUtils.create_armature("tskel", collection=tcoll)
        arm.parent = root
        made["tskel"] = arm
        bpy.context.view_layer.update()
        names = RigUtils.add_bone_chain(
            arm,
            [(x * 0.01, y * 0.01, z * 0.01) for x, y, z in tjoints + [(0.0, 40.0, 0.0)]],
            prefix="t",
        )
        return made, names

    def twist_graph(names, up_ref, twist):
        ids = ["/trig/tskel/" + "/".join(names[: i + 1]) for i in range(4)]
        return {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/trig"}]
            + [
                {"id": "/trig/" + n}
                for n in ("t_drv_a", "t_drv_b", "t_up_s", "t_up_e", "t_ctrl", "tskel")
            ]
            + [{"id": i, "kind": "joint"} for i in ids]
            + [
                {
                    "id": "/trig/t_curve",
                    "kind": "curve",
                    "shape": {
                        "type": "nurbsCurve",
                        "degree": 3,
                        "form": "open",
                        "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                        "cvs": [list(p) for p in tjoints],
                    },
                }
            ],
            "records": [
                {
                    "id": "r_tskin",
                    "name": "t_curve_skinCluster",
                    "shape": "points",
                    "op": "skin",
                    "target": {"id": "/trig/t_curve", "points": "all"},
                    "sources": [
                        {"id": "/trig/t_drv_a", "role": "influence"},
                        {"id": "/trig/t_drv_b", "role": "influence"},
                    ],
                    "params": {
                        "geometry": "curve",
                        "weights": [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0]],
                        "bind": [identity, identity],
                        "rest_points": [list(p) for p in tjoints],
                        "geom_matrix": identity,
                    },
                },
                {
                    "id": "r_tspline",
                    "shape": "transform",
                    "op": "spline_ik",
                    "target": {"chain": ids, "channels": ["rotate"]},
                    "sources": [
                        {"id": "/trig/t_curve", "role": "curve"},
                        {"id": "/trig/t_up_s", "role": "up_start"},
                        {"id": "/trig/t_up_e", "role": "up_end"},
                    ],
                    "params": {
                        "twist": twist,
                        "aim_axis": [0.0, 1.0, 0.0],
                        "up_axis": [0.0, 0.0, 1.0],
                        "up_ref": up_ref,
                    },
                },
            ],
        }

    def twist_misses(arm, names, u_start, u_end, roll_at):
        """Worst angle, in degrees, between each solved bone's up axis (Z) and
        Maya's: the slerped up vector projected off the bone, rolled about it."""
        bpy.context.view_layer.update()
        worst = 0.0
        for i, name in enumerate(names[:3]):
            t = i / 2.0
            m = (arm.matrix_world @ arm.pose.bones[name].matrix).to_3x3().normalized()
            run = m.col[1].normalized()
            up = u_start.slerp(u_end, t) if u_start.angle(u_end) > 1e-9 else u_start.copy()
            want = (up - run * up.dot(run)).normalized()
            want.rotate(Quaternion(run, math.radians(roll_at(t))))
            worst = RigVerify.worst((worst, math.degrees(m.col[2].normalized().angle(want))))
        return worst

    tmade, tnames = twist_scene()
    tres = RigGraphBuilder().build(
        twist_graph(
            tnames,
            {
                "kind": "object_axis",
                "role": "up_start",
                "axis": [0.0, 0.0, 1.0],
                "end": {"role": "up_end", "axis": [0.0, 0.0, 1.0]},
            },
            {
                "distribution": "linear",
                "roll": {"plug": "/trig/t_ctrl.roll"},
                "start": 0.0,
                "end": 30.0,
            },
        ),
        list(tmade.values()),
    )
    tarm = tmade["tskel"]
    trest = twist_misses(tarm, tnames, Vector((0, 0, 1)), Vector((0, 0, 1)), lambda t: 30.0 * t)
    # A pose: the curve bends, the end reference turns 60 deg about the chain,
    # and the control's roll turns every joint 10 deg more.
    tmade["t_drv_b"].location = (12.0, 0.0, 0.0)
    tmade["t_up_e"].rotation_euler = (0.0, math.radians(60.0), 0.0)
    tmade["t_ctrl"]["roll"] = 10.0
    tmade["t_ctrl"].update_tag()  # a script's property write is not tagged; the UI's is
    bpy.context.view_layer.update()
    tu_end = (tmade["t_up_e"].matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized()
    tposed = twist_misses(tarm, tnames, Vector((0, 0, 1)), tu_end, lambda t: 10.0 + 30.0 * t)
    theads = [tarm.matrix_world @ tarm.pose.bones[n].head for n in tnames[:4]]
    check(
        "a spline chain turns each joint onto Maya's slerped up vector, then rolls it",
        "r_tspline" in tres["built"] and trest < 0.05 and tposed < 0.05,
        f"built={tres['built']} "
        f"report={[e for e in tres['report'] if e.get('record') == 'r_tspline']} "
        f"rest={trest:.4f} posed={tposed:.4f} deg",
    )
    check(
        "the turned chain still lies on its bent curve",
        abs(theads[3].x - 0.12) < 0.02 and theads[0].length < 1e-4,
        str([tuple(round(c, 4) for c in h) for h in theads]),
    )
    # The way back reads that mechanism (a solved twin chain each joint copies,
    # an up aim, a roll) by its structure alone: one spline_ik on the joints, its
    # twist and up as the record that built it said (RIG_GRAPH_SCHEMA 15.21).

    tback = RigGraphExtractor().extract()
    tsplines = [r for r in tback["records"] if r["op"] == "spline_ik"]
    tread = tsplines[0] if len(tsplines) == 1 else {"target": {"chain": []}, "params": {}, "sources": []}
    tparams = dict(tread["params"])
    troll = (tparams.get("twist") or {}).get("roll")
    check(
        "a turned spline chain reads back as one spline_ik, its twist and up as built",
        len(tsplines) == 1
        and [c.rsplit("/", 1)[-1] for c in tread["target"]["chain"]] == tnames[:4]
        and isinstance(troll, dict)
        and troll.get("plug", "").endswith("t_ctrl.roll")
        and {k: v for k, v in tparams["twist"].items() if k != "roll"} == {"distribution": "linear", "start": 0.0, "end": 30.0}
        and tparams.get("aim_axis") == [0.0, 1.0, 0.0]
        and tparams.get("up_axis") == [0.0, 0.0, 1.0]
        and tparams.get("up_ref")
        == {"kind": "object_axis", "role": "up_start", "axis": [0.0, 0.0, 1.0], "end": {"role": "up_end", "axis": [0.0, 0.0, 1.0]}}
        and {s["role"]: s["id"].rsplit("/", 1)[-1] for s in tread["sources"]} == {"curve": "t_curve", "up_start": "t_up_s", "up_end": "t_up_e"}
        and not [
            r for r in tback["records"]
            if any(
                re.search(r"[._](spline|up|up_start|up_end|up_end_point)$", node)
                for node in [*r["target"].get("chain", []), r["target"].get("id", ""), *(s.get("id", "") for s in r["sources"])]
            )
        ],
        json.dumps([[r["op"], r["target"], r["sources"], r["params"]] for r in tback["records"]], default=str)[:2500],
    )
    # Its curve's CV hooks read back as the curve's skin: one record, its influences as
    # built, and the curve as Maya's NURBS, its knots as the graph gave them.
    tskins = [r for r in tback["records"] if r["op"] == "skin" and r["target"].get("id", "").endswith("/t_curve")]
    tcurve = RigGraphExtractor.curve_skin(bpy.data.objects["t_curve"]) or {}
    check(
        "a skinned spline curve reads back as its skin, named as it was, a NURBS of the knots it was built from",
        len(tskins) == 1
        and [s["id"].rsplit("/", 1)[-1] for s in tskins[0]["sources"]] == ["t_drv_a", "t_drv_b"]
        and tskins[0]["params"] == {"geometry": "curve"}
        and tskins[0].get("name") == "t_curve_skinCluster"
        and tcurve.get("name") == "t_curve_skinCluster"
        and tcurve.get("degree") == 3
        and tcurve.get("knots") == [0.0, 0.0, 0.0, 1.0, 1.0, 1.0]
        and len(tcurve.get("points") or ()) == 4,
        json.dumps([tskins, {k: tcurve.get(k) for k in ("degree", "knots", "method")}], default=str)[:1500],
    )
    # Bug, fixed 2026-12-30: it was read as bound where its first influence stands now, so one stated at a frame
    # that has moved went home bound there, and as often.
    tdriver = bpy.data.objects["t_drv_a"]
    tstood = tdriver.location.copy()
    tdriver.location.x += 0.37
    tdriver.rotation_euler.z += 0.5
    bpy.context.view_layer.update()
    tmoved = RigGraphExtractor.curve_skin(bpy.data.objects["t_curve"]) or {}
    tdriver.location, tdriver.rotation_euler.z = tstood, tdriver.rotation_euler.z - 0.5
    bpy.context.view_layer.update()
    toff = {
        "points": max((abs(a - b) for one, two in zip(tcurve["points"], tmoved["points"]) for a, b in zip(one, two)), default=9.0),
        "bind": max((abs(a - b) for one, two in zip(tcurve["bind"], tmoved["bind"]) for r, s in zip(one, two) for a, b in zip(r, s)), default=9.0),
    }
    check("wherever what moves it stands, it is read as it was bound", max(toff.values()) < 1e-5, toff)
    # Written for Maya, it is a NURBS curve its skin bends as Blender bends it, posed as
    # it stands: the end its driver moved too.
    import tempfile

    import pythontk as ptk
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    tstating = MaStating([o for o in bpy.context.scene.objects if not o.name.startswith("t_curve.")])
    tpath = tstating.write(os.path.join(tempfile.mkdtemp(prefix="btk_rig_build_"), "spline.ma"))
    tfile = ptk.MaText.load(tpath)
    tvalues = ptk.MaEval(tfile)
    tshape = [
        tfile.nodes[u]
        for u in tfile.find("t_curve")[0].children
        if tfile.nodes[u].type == "nurbsCurve" and not tfile.nodes[u].values.get("intermediateObject")
    ]
    tskin_nodes = [n for n in tfile.nodes.values() if n.type == "skinCluster" and any(e[1] == "create" for ends in n.outs.values() for e in ends)]
    from pythontk.file_utils.ma_file.ma_shapes import MaCurveShape

    tdrawn = MaCurveShape.of(tvalues, tshape[0], "worldSpace") if len(tshape) == 1 else None
    tmesh = bpy.data.objects["t_curve"].evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    tend = tstating.upright @ (tuple(bpy.data.objects["t_curve"].matrix_world @ tmesh.vertices[-1].co) + (1.0,))
    tgot = tdrawn.at(tdrawn.domain[1]) if tdrawn else None
    check(
        "it is written as a NURBS curve its skin bends: its end where Blender's is",
        len(tskin_nodes) == 1 and tgot is not None and RigVerify.worst(abs(a - b) for a, b in zip(tgot, tend[:3])) < 0.05,
        f"skins={[n.name for n in tskin_nodes]} got={tgot} want={[round(v, 4) for v in tend[:3]]}",
    )
    # The same chain as Blender's FBX importer lands a Maya one: each joint's
    # X runs down the chain, and the importer re-pointed its bone by swapping
    # axes (bone Y down the chain). The builder measures each joint's landing
    # against the source's axes and builds through it (schema 15.14); it
    # raised "aim axis does not run down its bone" on a production module.
    from mathutils import Matrix
    from pythontk import RigLanding

    tmade, tnames = twist_scene()
    rgraph = twist_graph(
        tnames,
        {
            "kind": "object_axis",
            "role": "up_start",
            "axis": [0.0, 0.0, 1.0],
            "end": {"role": "up_end", "axis": [0.0, 0.0, 1.0]},
        },
        {"distribution": "linear", "roll": {"plug": "/trig/t_ctrl.roll"}, "start": 0.0, "end": 30.0},
    )
    rspline = next(r for r in rgraph["records"] if r["id"] == "r_tspline")
    rspline["params"].update(aim_axis=[1.0, 0.0, 0.0], up_axis=[0.0, 1.0, 0.0])
    rjoint = [[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]  # x down the chain, y the bone's z
    rlanding = RigLanding(
        {i: {"1": rjoint} for i in rspline["target"]["chain"]}, source_up_axis="z"
    )
    rarm = tmade["tskel"]  # its bones run Y down the chain, as the importer re-points them
    rbuilder = RigGraphBuilder()
    rres = rbuilder.build(rgraph, list(tmade.values()), landing=rlanding)
    rframes = [rbuilder._source_frame((rarm, rname)) for rname in tnames[:3]]  # as a record that reads the joints would have them
    bpy.context.view_layer.update()
    rworst = 0.0
    for i, rstands in enumerate(rframes):  # the JOINT's axes: x down the chain, y up
        t = i / 2.0
        m = rstands.matrix_world.to_3x3().normalized()
        run = m.col[0].normalized()
        want = (Vector((0, 0, 1)) - run * Vector((0, 0, 1)).dot(run)).normalized()
        want.rotate(Quaternion(run, math.radians(30.0 * t)))
        rworst = RigVerify.worst((rworst, math.degrees(m.col[1].normalized().angle(want))))
    check(
        "a spline chain whose bones an importer re-pointed is turned back and builds as Maya's",
        "r_tspline" in rres["built"]
        and rworst < 0.05
        and any("turned back" in e for e in rres.get("edits") or []),
        f"built={rres['built']} edits={rres.get('edits')} "
        f"report={[e for e in rres['report'] if e.get('record') == 'r_tspline']} worst={rworst:.4f} deg",
    )
    # Re-pointed down the chain, each bone stands as arrival points a joint whose X
    # runs down it (``_NodeLanding.JOINT_TURN``), so it returns as the joint it was:
    # it kept its Z, 180 degrees about the chain from that, and every joint of a
    # tube's spline chain returned to Maya so (2026-12-18).
    rframe = 0.0
    for rname, rstands in zip(tnames, rframes):
        bone = (rarm.matrix_world @ rarm.pose.bones[rname].matrix).to_3x3().normalized()
        joint = rstands.matrix_world.to_3x3().normalized()
        for k, (axis, sign) in enumerate(((1, 1.0), (0, 1.0), (2, -1.0))):
            rframe = RigVerify.worst((rframe, math.degrees(bone.col[k].angle(joint.col[axis] * sign))))
    check(
        "and each bone it points down the chain stands as arrival points its joint",
        rframe < 0.01,
        f"worst={rframe:.4f} deg",
    )
    # 2026-12-19: held as a product of where bone and joint stood in the pose, the swap
    # carried the posed chain's error: the 24 tweak groups of a tube, each set at no
    # offset in Maya, returned with up to 4e-5 cm and 1e-4 degrees of one. Said off the
    # two rests, in the bone's own frame, it is the swap itself.
    rheld = [RigGraphExtractor._held_frame(rstands) for rstands in rframes]
    check(
        "and the joint's axes ride each as the swap they are, in the bone's own frame",
        all(h.translation.length == 0.0 and all(abs(v) in (0.0, 1.0) for row in h.to_3x3() for v in row) for h in rheld),
        f"held={[[['%.9g' % v for v in row] for row in h] for h in rheld]}",
    )
    # A chain no record turns (a plain IK, a spline with no twist or up) is solved as it
    # landed where its bones run joint to joint already: turned back onto their joints'
    # axes and pointed again, each bone got a helper object, in a scene (one made in
    # Blender, sent to Maya and back) that never had one. Fixed: 2026-12-19
    smade, snames = twist_scene()
    sgraph = twist_graph(snames, None, None)
    sspline = next(r for r in sgraph["records"] if r["id"] == "r_tspline")
    sspline["params"] = {"aim_axis": [1.0, 0.0, 0.0], "up_axis": [0.0, 1.0, 0.0]}  # no twist, no up: it turns none
    sspline["sources"] = [s for s in sspline["sources"] if s["role"] == "curve"]
    slanding = RigLanding({i: {"1": rjoint} for i in sspline["target"]["chain"]}, source_up_axis="z")
    sarm = smade["tskel"]
    srest = {n: sarm.data.bones[n].matrix_local.copy() for n in snames}
    sobjects = {o.name for o in bpy.data.objects}
    sres = RigGraphBuilder().build(sgraph, list(smade.values()), landing=slanding)
    smoved = RigVerify.worst((sarm.data.bones[n].matrix_local - srest[n]).to_3x3().col[k].length for n in srest for k in range(3))
    snew = sorted(o.name for o in bpy.data.objects if o.name not in sobjects and o.name.endswith(".frame"))
    check(
        "a chain no record turns, its bones running joint to joint already, is solved as it stands",
        "r_tspline" in sres["built"] and smoved < 1e-6 and not snew and not any("turned back" in e for e in sres.get("edits") or []),
        f"built={sres['built']} rest moved by {smoved:.2e}, helpers {snew}, edits={sres.get('edits')} "
        f"report={[e for e in sres['report'] if e.get('record') == 'r_tspline' and e.get('kind') != 'native']}",
    )
    # What the check had built another way stays that way when it is built anew beside an aim it reads:
    # the spline came back its first way, was not asked again, and its rig was baked. Fixed: 2026-12-29
    wmade, wnames = twist_scene()
    wmade["t_ctrl"].location = (5.0, -5.0, 10.0)
    bpy.context.view_layer.update()
    wturn = {"kind": "object_axis", "role": "up_start", "axis": [0.0, 0.0, 1.0], "end": {"role": "up_end", "axis": [0.0, 0.0, 1.0]}}
    wgraph = twist_graph(wnames, wturn, {"distribution": "linear", "start": 0.0, "end": 30.0})
    wgraph["records"].append({
        "id": "r_taim", "shape": "transform", "op": "aim", "target": {"id": "/trig/t_up_s", "channels": ["rotate"]},
        "sources": [{"id": "/trig/t_ctrl", "role": "target", "weight": 1.0}],
        "params": {"aim_axis": [1.0, 0.0, 0.0], "up_axis": [0.0, 0.0, 1.0], "up_ref": {"kind": "axis", "vector": [0.0, 0.0, 1.0]}},
    })  # fmt: skip
    wbuilder = RigGraphBuilder()
    wres = wbuilder.build(wgraph, list(wmade.values()))

    def wway():
        """What each bone is held by."""
        return sorted(con.type for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones for con in bone.constraints)

    wways, wsaid = [wway()], []
    for wasked in ("r_tspline", "r_taim"):
        wsaid.append(wbuilder.again([wasked]))
        wways.append(wway())
    check(
        "a record built another way keeps that way when it is built anew beside another",
        sorted(wres["built"]) == ["r_taim", "r_tskin", "r_tspline"]
        and wsaid == [{"r_tspline": None}, {"r_tspline": None, "r_taim": None}]
        and wways[0] != wways[1] == wways[2],
        f"built={wres['built']} report={wres['report']} said={wsaid} ways={wways}",
    )
    # The last joint is placed by the one before it, not solved: what its own
    # stretch keys say it plays, down the chain. Turned to run down it, the
    # bone kept them on the axis they were on, so a stretched hose's last
    # joint grew along two axes (a production module, 2026-12-15).
    def stretched(driven):
        """The re-pointed chain with a stretch keyed on every joint (1 at
        frame 1, 1.5 at 10), the last one's driven to 1.25 or left to its keys:
        ``(the last joint's axis lengths at frame 10, before - built - taken
        back and settled)``, each down the chain, up, across."""
        made, names = twist_scene()
        arm, tip = made["tskel"], names[3]
        for name in names[:4]:
            bone = arm.pose.bones[name]
            for frame, size in ((1, 1.0), (10, 1.5)):
                bone.scale = (1.0, size, 1.0)  # the bone's Y: the joint's X
                bone.keyframe_insert("scale", frame=frame)
            arm.data.bones[name].inherit_scale = "NONE"
        graph = twist_graph(
            names,
            {"kind": "axis", "vector": [0.0, 1.0, 0.0]},
            {"distribution": "linear", "roll": 0.0, "start": 0.0, "end": 0.0},
        )
        spline = next(r for r in graph["records"] if r["id"] == "r_tspline")
        spline["params"].update(aim_axis=[1.0, 0.0, 0.0], up_axis=[0.0, 1.0, 0.0])
        chain = spline["target"]["chain"]
        if driven:
            made["t_ctrl"]["stretch"] = 1.25
            graph["records"].append(
                {
                    "id": "r_tstretch",
                    "shape": "channel",
                    "op": "linear",
                    "target": f"{chain[3]}.scale.x",
                    "sources": [{"plug": "/trig/t_ctrl.stretch", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                }
            )

        def sizes():
            bpy.context.scene.frame_set(1)
            bpy.context.scene.frame_set(10)
            m = (arm.matrix_world @ arm.pose.bones[tip].matrix).to_3x3()
            return tuple(round(m.col[k].length * 100.0, 4) for k in (1, 2, 0))

        before = sizes()
        bpy.context.scene.frame_set(1)
        builder = RigGraphBuilder()
        result = builder.build(
            graph,
            list(made.values()),
            landing=RigLanding({i: {"1": rjoint} for i in chain}, source_up_axis="z"),
        )
        missing = [r["id"] for r in graph["records"] if r["id"] not in result["built"]]
        built = sizes()
        for record_id in list(result["built"]):
            builder.remove(record_id)
        result["built"] = []
        builder.settle(result)
        return before, built, sizes(), missing

    skeyed, sdriven = stretched(False), stretched(True)
    check(
        "a spline chain's last joint stretches down the chain alone, by its keys or its driver",
        skeyed == ((1.5, 1.0, 1.0), (1.5, 1.0, 1.0), (1.5, 1.0, 1.0), [])
        and sdriven == ((1.5, 1.0, 1.0), (1.25, 1.0, 1.0), (1.5, 1.0, 1.0), []),
        f"keyed={skeyed} driven={sdriven}",
    )
    # Two configurations of one assembly hold the same names; a skinned mesh
    # lands under its armature, a parent its source never had, so neither copy's
    # own parent matched the id's and the first took both records (a production
    # module sent from Maya, 2026-12-15).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    twins = []
    for side in ("bay_a", "bay_b"):
        above = None
        for name in (side, "hoses", f"{side}_rig", "hose"):
            obj = bpy.data.objects.new(name, None)
            bpy.context.scene.collection.objects.link(obj)
            obj.parent = above
            above = obj
        twins.append(above)
    finder = RigGraphBuilder()
    finder._index(list(bpy.data.objects))
    found = [finder._object(f"/{side}/hoses/hose") for side in ("bay_a", "bay_b")]
    check(
        "of two objects sharing a name, the one under the id's own group is it",
        found == twins,
        str(found),
    )
    # The chain plays its baked turns while it is re-pointed: evaluated on the
    # bones' new axes, they posed every bone another way as its helper was
    # measured, so a chain whose joints stood turned at the frame it was sent
    # at "aims down no bone" (a production module sent from Maya, 2026-12-15).
    kmade, knames = twist_scene()
    karm = kmade["tskel"]
    for kname in knames[:4]:
        kbone = karm.pose.bones[kname]
        kbone.rotation_mode = "QUATERNION"
        kbone.rotation_quaternion = Quaternion((1.0, 0.0, 1.0), math.radians(20.0))
        kbone.keyframe_insert("rotation_quaternion", frame=1)
        kbone.keyframe_insert("scale", frame=1)  # moved with the axes: the keys are read again
    bpy.context.scene.frame_set(1)
    kgraph = twist_graph(
        knames,
        {"kind": "axis", "vector": [0.0, 1.0, 0.0]},
        {"distribution": "linear", "roll": 0.0, "start": 0.0, "end": 0.0},
    )
    kspline = next(r for r in kgraph["records"] if r["id"] == "r_tspline")
    kspline["params"].update(aim_axis=[1.0, 0.0, 0.0], up_axis=[0.0, 1.0, 0.0])
    kjoints = {}  # each joint's axes as the source held them: x down its bone, y the bone's z
    for kid, kname in zip(kspline["target"]["chain"], knames):
        kaxes = (karm.matrix_world @ karm.pose.bones[kname].matrix).to_3x3().normalized()
        kjoints[kid] = {"1": [list(kaxes.col[k]) for k in (1, 2, 0)]}
    kres = RigGraphBuilder().build(
        kgraph, list(kmade.values()), landing=RigLanding(kjoints, source_up_axis="z")
    )
    check(
        "a spline chain sent while its joints stood turned builds",
        "r_tspline" in kres["built"],
        str([e for e in kres["report"] if e.get("record") == "r_tspline"]),
    )
    tmade, tnames = twist_scene()
    tb = RigGraphBuilder()
    tres = tb.build(
        twist_graph(
            tnames,
            {"kind": "axis", "vector": [0.0, 1.0, 0.0], "end": {"vector": [1.0, 0.0, 0.0]}},
            {"distribution": "linear", "roll": 0.0, "start": 0.0, "end": 0.0},
        ),
        list(tmade.values()),
    )
    tarm = tmade["tskel"]
    # A source world vector lands through the import's up turn (Y-up -> Z-up).
    taxis = twist_misses(tarm, tnames, Vector((0, 0, 1)), Vector((1, 0, 0)), lambda t: 0.0)
    check(
        "a spline chain's up reference may be a world vector, slerped to the end one",
        "r_tspline" in tres["built"] and taxis < 0.05,
        f"built={tres['built']} worst={taxis:.4f} deg",
    )
    ttwins = [pb for pb in tarm.pose.bones if pb.name.endswith(".spline")]
    check(
        "the twin bones a spline chain is solved on are not on screen",
        ttwins and all(pb.hide if hasattr(pb, "hide") else pb.bone.hide for pb in ttwins),
        str([pb.name for pb in ttwins]),
    )
    # Bug/Fixed 2026-12-16: a production hose stood in a thicket of crosses 1 cm wide.
    tcross = [o for o in bpy.data.objects if o.type == "EMPTY" and o.get("rig_graph")]
    check(
        "the helpers a build makes are too small to see",
        len(tcross) > 2 and all(o.empty_display_size <= 1e-4 + 1e-9 for o in tcross),
        str([(o.name, round(o.empty_display_size, 4)) for o in tcross][:6]),
    )
    tb.remove("r_tspline")
    tleft = [b.name for b in tarm.data.bones if b.name.endswith(".spline")] + [
        o.name for o in bpy.data.objects if o.name.endswith((".up", ".up_start", ".up_end"))
    ]
    check(
        "a demoted spline chain leaves no twin bones or helpers behind",
        not tleft and not any(pb.constraints for pb in tarm.pose.bones),
        str(tleft),
    )

    # ---- the committed manifest is the drift guard (schema 9.2) ---------------
    # ---- points/skin: a binding is CHECKED, never built ----------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scoll = bpy.context.scene.collection
    sarm = RigUtils.create_armature("sskel")
    snames = RigUtils.add_bone_chain(
        sarm, [(0, 0, 0), (0, 2, 0), (0, 4, 0), (0, 6, 0)], prefix="s"
    )

    def mesh_obj(name):
        me = bpy.data.meshes.new(name)
        me.from_pydata([(0, 0, 0), (0, 2, 1), (0, 4, 0)], [], [(0, 1, 2)])
        o = bpy.data.objects.new(name, me)
        scoll.objects.link(o)
        return o

    skinned, bare = mesh_obj("skin_mesh"), mesh_obj("bare_mesh")
    skinned.vertex_groups.new(name=snames[0])
    skinned.modifiers.new("Armature", "ARMATURE").object = sarm
    scurve = bpy.data.objects.new(
        "skin_curve", bpy.data.curves.new("skin_curve", "CURVE")
    )
    scoll.objects.link(scurve)

    def skin_rec(rid, target, source, geometry="mesh"):
        return {
            "id": rid,
            "shape": "points",
            "op": "skin",
            "target": {"id": target, "points": "all"},
            "sources": [{"id": source, "role": "influence"}],
            "params": {"geometry": geometry},
        }

    # Three separate components (one bone each), so the component rule does not
    # fold one outcome into the others.
    sgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [
            {"id": i}
            for i in (
                "/sskel",
                "/sskel/s_00",
                "/sskel/s_01",
                "/sskel/s_02",
                "/skin_mesh",
                "/bare_mesh",
                "/skin_curve",
            )
        ],
        "records": [
            skin_rec("r_ok", "/skin_mesh", "/sskel/s_00"),
            skin_rec("r_bare", "/bare_mesh", "/sskel/s_01"),
            skin_rec("r_curve", "/skin_curve", "/sskel/s_02", "curve"),
        ],
    }
    # The mesh stands turned off its source's axes, as a skinned mesh does whose
    # node turned since it was bound: its points follow the binding alone, so
    # nothing is refused for it (2026-12-15).
    sres = RigGraphBuilder().build(
        sgraph,
        [sarm, skinned, bare, scurve],
        landing=RigLanding(
            {"/skin_mesh": {"1": [[0.8, 0.6, 0.0], [-0.6, 0.8, 0.0], [0.0, 0.0, 1.0]]}}, source_up_axis="z"
        ),
    )
    skinds = {e["record"]: (e["kind"], e.get("reason")) for e in sres["report"]}
    check(
        "points/skin: a mesh binding that arrived is native, a missing one fails, a curve skin without its CVs fails",
        skinds.get("r_ok") == ("native", "built")
        and skinds.get("r_bare") == ("failed", "builder_raised")
        and skinds.get("r_curve") == ("failed", "builder_raised")
        and sres["built"] == ["r_ok"],
        str(skinds),
    )


    # ---- a skinned curve stands where its node did, as hidden as it -------------
    # Bug 2026-12-17: a tube rig's IK curves lie in a hidden group, and the curve built
    # for each arrived shown, at the scene's root.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scoll = bpy.context.scene.collection
    harm = RigUtils.create_armature("hskel")
    hnames = RigUtils.add_bone_chain(harm, [(0, 0, 0), (0, 2, 0)], prefix="h")
    holder, hose, tag = (bpy.data.objects.new(n, None) for n in ("holder", "hose", "tag"))
    for o in (holder, hose, tag):
        scoll.objects.link(o)
    holder.location = (1.0, 2.0, 3.0)
    hose.parent, tag.parent = holder, hose
    hose.hide_viewport = hose.hide_render = True
    hose.hide_set(True)
    bpy.context.view_layer.update()
    tag_stood = tag.matrix_world.copy()
    hgraph = {
        "version": 1,
        "source": {"app": "blender", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [
            {"id": "/hskel"},
            {"id": f"/hskel/{hnames[0]}"},
            {"id": "/holder"},
            {
                "id": "/holder/hose",
                "shape": {
                    "degree": 3,
                    "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
                    "cvs": [[0.0, float(i), 0.0] for i in range(4)],
                },
            },
        ],
        "records": [
            {
                "id": "r_hose",
                "shape": "points",
                "op": "skin",
                "target": {"id": "/holder/hose", "points": "all"},
                "sources": [{"id": f"/hskel/{hnames[0]}", "role": "influence"}],
                "params": {
                    "geometry": "curve",
                    "weights": [[1.0]] * 4,
                    "bind": [[1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]],
                },
            }
        ],
    }
    hres = RigGraphBuilder().build(hgraph, [harm, holder, hose, tag])
    built_hose = bpy.data.objects.get("hose")
    check(
        "a skinned curve keeps its node's parent, children and hidden state",
        hres["built"] == ["r_hose"]
        and built_hose.type == "CURVE"
        and built_hose.parent == holder
        and tag.parent == built_hose
        and (tag.matrix_world.translation - tag_stood.translation).length < 1e-5
        and (built_hose.hide_viewport, built_hose.hide_render, built_hose.hide_get()) == (True, True, True),
        str((hres["report"], built_hose.type, built_hose.parent, tag.parent, built_hose.hide_viewport, built_hose.hide_get())),
    )

    # ---- Maya's aim, in Blender's object model --------------------------------
    # Bug 2026-12-14: a telescope's ends aim at each other (Maya reads only
    # where each stands), but Blender evaluates an object whole, so the pair
    # was a dependency cycle read a step late: every pose after the first was
    # off. And an aim straight along the world up fell back to Blender's +Y,
    # where Maya keeps the shortest turn from the rest frame (2 cm off at the
    # telescope's rest); a point constraint's offset turned with its turning
    # sources (Maya holds it in the driven's parent space).
    scene = bpy.context.scene
    scene.frame_set(1)
    def pempty(name):  # the scene was reset above: link into the current one
        o = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(o)
        return o

    pist_objs = {n: pempty(n) for n in ("p_a", "p_b", "p_seg", "p_mid", "d_own", "d_tgt", "k_a", "k_b", "q_a", "q_b", "c_a", "c_b")}
    pist_objs["p_b"].location = (0, 0, 2)
    pist_objs["p_seg"].location = (0.3, 0, 0.5)
    pist_objs["p_mid"].location = (0.5, 0, 1)
    pist_objs["d_tgt"].location = (0, 0, 1)
    pist_objs["k_b"].location = pist_objs["c_b"].location = (0, 0, 2)
    for parent in ("k_a", "k_b", "c_a", "c_b"):  # children ride what turns: the object, or the empty that turns for it
        pempty(f"{parent}_child").parent = pist_objs[parent]
    for name in ("q_a", "q_b"):  # each held where a constraint stands it: nothing else can say where that is
        pempty(f"{name}_child").parent = pist_objs[name]
        pist_objs[name].constraints.new("COPY_LOCATION").target = pist_objs[f"p_{name[-1]}"]
    for frame, a_at, b_at in (
        (1, (0, 0, 0), (0, 0, 2)),
        (2, (1, 0, 0), (0, 1, 2)),
        (3, (0, -1, 0.5), (2, 0, 1)),
        (4, (0.5, 0.5, 0), (-1, 1, 1)),
    ):
        for name, at in (("p_a", a_at), ("p_b", b_at), ("k_a", a_at), ("k_b", b_at)):
            pist_objs[name].location = at
            pist_objs[name].keyframe_insert("location", frame=frame)
    scene.frame_set(1)

    def aim_rec(rid, owner, target, aim_axis, up_axis=(1.0, 0.0, 0.0)):
        return {
            "id": rid,
            "shape": "transform",
            "op": "aim",
            "target": {"id": owner, "channels": ["rotate"]},
            "sources": [{"id": target, "role": "target", "weight": 1.0}],
            "params": {
                "aim_axis": list(aim_axis),
                "up_axis": list(up_axis),
                "up_ref": {"kind": "axis", "vector": [0.0, 0.0, 1.0]},
            },
        }

    def blend_rec(rid, owner, channels, spaces):
        return {
            "id": rid,
            "shape": "transform",
            "op": "blend",
            "target": {"id": owner, "channels": channels},
            "sources": [{"id": s, "role": "space", "weight": w} for s, w in spaces],
            "params": {"maintain_offset": True},
        }

    pist = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/" + n} for n in pist_objs] + [{"id": f"/{n}_child"} for n in ("k_a", "k_b", "q_a", "q_b", "c_a", "c_b")],
        "records": [
            aim_rec("pa", "/p_a", "/p_b", (0.0, 1.0, 0.0)),
            aim_rec("pb", "/p_b", "/p_a", (0.0, -1.0, 0.0)),
            blend_rec("pseg", "/p_seg", ["translate", "rotate"], [("/p_a", 1.0)]),
            blend_rec("pmid", "/p_mid", ["translate"], [("/p_a", 0.5), ("/p_b", 0.5)]),
            aim_rec("dg", "/d_own", "/d_tgt", (0.0, 1.0, 0.0)),
            aim_rec("ka", "/k_a", "/k_b", (0.0, 1.0, 0.0)),
            aim_rec("kb", "/k_b", "/k_a", (0.0, -1.0, 0.0)),
            aim_rec("qa", "/q_a", "/q_b", (0.0, 1.0, 0.0)),
            aim_rec("qb", "/q_b", "/q_a", (0.0, -1.0, 0.0)),
            aim_rec("ca", "/c_a", "/c_b", (0.0, 1.0, 0.0)),
            aim_rec("cb", "/c_b", "/c_a", (0.0, -1.0, 0.0)),
            blend_rec("cpa", "/c_a", ["translate"], [("/p_a", 1.0)]),
            blend_rec("cpb", "/c_b", ["translate"], [("/p_b", 1.0)]),
        ],
    }
    pist_builder = RigGraphBuilder()
    pres = pist_builder.build(pist, list(bpy.data.objects))
    pist_builder.settle(pres)
    # A pair each: one a constraint stands is read off an empty at its origin, which that
    # stands. One its own channels move is free, and an empty beneath it turns for it and holds
    # its children. (Bug, fixed 2026-12-24: it was read off an empty that played its keys, and
    # moved by hand it left the rest behind.)
    from blendertk.node_utils._node_utils import NodeUtils

    heads = {o["of"].name: o for o in bpy.data.objects if o.get("rig_graph") == "head"}
    turners = NodeUtils.turners()
    check(
        "an object-level cycle: one end of each pair is parted, a constrained one's place on an empty, a free one's turn",
        (sorted(heads), sorted(o.name for o in turners)) == (["c_a"], ["k_a", "p_a"])
        and {"pa", "pb", "pseg", "pmid", "dg", "ka", "kb", "ca", "cb", "cpa", "cpb"} == set(pres["built"]),
        f"heads={sorted(heads)} turners={turners} built={pres['built']}",
    )
    k_turn, k_kid = turners[pist_objs["k_a"]], bpy.data.objects["k_a_child"]
    check(
        "what turns for a node holds its children, right beneath it where the scene's tree shows it, and is no other's to pick",
        (k_kid.parent, k_turn.parent, list(pist_objs["k_a"].children)) == (k_turn, pist_objs["k_a"], [k_turn])
        and not pist_objs["k_a"].constraints and set(k_turn.users_collection) == set(pist_objs["k_a"].users_collection) and all((*k_turn.lock_location, *k_turn.lock_rotation, *k_turn.lock_scale)) and not k_turn.hide_select,
        f"{k_kid.parent} {k_turn.parent} {list(pist_objs['k_a'].children)} {list(pist_objs['k_a'].constraints)}",
    )
    check(
        "and a person is told which are parted so",
        [edit for edit in pres["edits"] if edit.startswith("k_a, p_a: in a loop of aims")] and not [edit for edit in pres["edits"] if "only once it is keyed" in edit],
        pres["edits"],
    )
    pfail = {e["record"] for e in pres["report"] if e.get("kind") == "failed"}
    check(
        "a cycle nothing breaks (both ends carry children and a constraint places them) fails to the bake",
        {"qa", "qb"} == pfail and not {"qa", "qb"} & set(pres["built"]),
        f"failed={sorted(pfail)}",
    )

    def axis(obj, index):
        return turners.get(obj, obj).matrix_world.to_3x3().normalized().col[index]

    seg_offset = turners[pist_objs["p_a"]].matrix_world.inverted() @ pist_objs["p_seg"].matrix_world
    worst = {"aim": 0.0, "ride": 0.0, "mid": 0.0, "pin": 0.0}
    for frame in (1, 2, 3, 4, 1, 3, 2, 4):  # back and forth: a step-late read shows
        scene.frame_set(frame)
        a_at = pist_objs["p_a"].matrix_world.translation
        b_at = pist_objs["p_b"].matrix_world.translation
        toward = (b_at - a_at).normalized()
        for end in ("p_a", "p_b", "k_a", "k_b", "c_a", "c_b", "c_a_child", "c_b_child"):  # the -Y of a b aims back
            worst["aim"] = RigVerify.worst((worst["aim"], (axis(bpy.data.objects[end], 1) - toward).length))
        for end, at in (("c_a", a_at), ("c_b", b_at)):
            worst["pin"] = RigVerify.worst((worst["pin"], (pist_objs[end].matrix_world.translation - at).length))
        rides = turners[pist_objs["p_a"]].matrix_world @ seg_offset
        worst["ride"] = RigVerify.worst((
            worst["ride"],
            (rides.translation - pist_objs["p_seg"].matrix_world.translation).length,
        ))
        mean = (a_at + b_at) / 2 + Vector((0.5, 0.0, 0.0))
        worst["mid"] = RigVerify.worst((
            worst["mid"], (pist_objs["p_mid"].matrix_world.translation - mean).length
        ))
    check(
        "both ends aim at each other at every frame, what rides one end follows it, "
        "and a point constraint's offset holds still as its sources turn",
        RigVerify.worst(worst.values()) < 1e-5,
        str({k: round(v, 7) for k, v in worst.items()}),
    )
    read_back = RigGraphExtractor().section([1, 2])
    rgraph = read_back["graph"]
    aims = {
        r["target"]["id"]: r["sources"][0]["id"]
        for r in rgraph["records"]
        if r["op"] == "aim" and r["target"]["id"] in ("/p_a", "/p_b")
    }
    rides = sorted(s["id"] for r in rgraph["records"] if r["op"] == "blend" and r["target"]["id"] == "/p_seg" for s in r["sources"])
    pinned = {
        r["target"]["id"]: (r["target"]["channels"], [s["id"] for s in r["sources"]])
        for r in rgraph["records"]
        if r["op"] == "blend" and r["target"]["id"] in ("/p_a", "/p_b", "/c_a", "/c_b")
    }
    check(
        "the empty at a node's origin reads back as the node: what reads it reads the node, and what places it places the node",
        not [n["id"] for n in rgraph["nodes"] if "head" in n["id"]]
        and aims == {"/p_a": "/p_b", "/p_b": "/p_a"}
        and rides == ["/p_a"]
        and pinned == {"/c_a": (["translate"], ["/p_a"]), "/c_b": (["translate"], ["/p_b"])},
        f"ids={[n['id'] for n in rgraph['nodes'] if 'head' in n['id']]} aims={aims} rides={rides} pinned={pinned}",
    )
    # A file of 0.33 may hold a twin: an empty that copies an object whole, then turns for it.
    old = pempty("p_old")
    old.location = (3.0, 0.0, 0.0)
    old_twin = pempty("p_old.twin")
    old_twin["rig_graph"] = "twin"
    old_twin.constraints.new("COPY_TRANSFORMS").target = old
    turned = old_twin.constraints.new("TRACK_TO")
    turned.target, turned.track_axis, turned.up_axis = pist_objs["p_b"], "TRACK_Y", "UP_X"
    scene.frame_set(2)
    bpy.context.view_layer.update()
    held = [list(c[:3]) for c in old_twin.matrix_world.col[:3]]
    old_back = RigGraphExtractor().section([1, 2])
    sampled = old_back["verify_axes"].get("/p_old", {}).get("2", [])
    old_aims = [(r["target"]["id"], r["sources"][0]["id"]) for r in old_back["graph"]["records"] if r["target"]["id"] == "/p_old"]
    scene.frame_set(1)
    check(
        "a twin of 0.33 reads back as the object it stands for, sampled turned as the twin turns it",
        old_aims == [("/p_old", "/p_b")]
        and not [n["id"] for n in old_back["graph"]["nodes"] if "twin" in n["id"]]
        and len(sampled) == 3
        and RigVerify.worst(abs(a - b) for u, v in zip(held, sampled) for a, b in zip(u, v)) < 1e-6,
        f"aims={old_aims} held={held} sampled={sampled}",
    )
    for made in (old_twin, old):
        bpy.data.objects.remove(made)
    scene.frame_set(1)
    d_own, d_tgt = pist_objs["d_own"], pist_objs["d_tgt"]
    bpy.context.view_layer.update()
    along = (axis(d_own, 0), axis(d_own, 1))
    d_tgt.location = (1, 0, 1)
    bpy.context.view_layer.update()
    tilted = (axis(d_own, 0), axis(d_own, 1))
    root = math.sqrt(0.5)
    check(
        "an aim along the world up keeps the shortest turn from the rest frame "
        "(up axis X stays X); off it, the up axis turns toward the world up",
        (along[0] - Vector((1, 0, 0))).length < 1e-6
        and (along[1] - Vector((0, 0, 1))).length < 1e-6
        and (tilted[0] - Vector((-root, 0, root))).length < 1e-5
        and (tilted[1] - Vector((root, 0, root))).length < 1e-5,
        f"along={[tuple(round(c, 4) for c in v) for v in along]} "
        f"tilted={[tuple(round(c, 4) for c in v) for v in tilted]}",
    )

    # ---- two controls that face each other, with no keys, moved by hand ------
    # Bug, fixed 2026-12-24: the one read off an empty was dead: what faces it stayed.
    def faced(name, *drawn):
        """Two objects that aim at each other, a child on each, *drawn* what each draws."""
        made = []
        for end, kind, at in zip("ab", drawn, ((0, 0, 0), (0.2, 0.1, 2))):
            data = {"EMPTY": lambda n: None, "CURVE": lambda n: bpy.data.curves.new(n, "CURVE"), "MESH": bpy.data.meshes.new}[kind](f"{name}_{end}")
            made.append(bpy.data.objects.new(f"{name}_{end}", data))
            scene.collection.objects.link(made[-1])
            made[-1].location = at
            kid = pempty(f"{name}_{end}_kid")
            kid.parent, kid.location = made[-1], (0.3, 0.5, 0.0)
        return made

    hand_pairs = {name: faced(name, *drawn) for name, drawn in {"h": ("EMPTY", "EMPTY"), "i": ("MESH", "EMPTY"), "j": ("MESH", "CURVE"), "l": ("CURVE", "EMPTY"), "m": ("MESH", "MESH")}.items()}
    hand_told = pempty("h_told")  # one that counts how h_a turns by a constraint of Blender's own, told as a scene's is
    hand_con = hand_told.constraints.new("TRANSFORM")
    hand_con.target, hand_con.map_from, hand_con.map_to = hand_pairs["h"][0], "ROTATION", "LOCATION"
    hand_con.from_max_x_rot = hand_con.from_max_y_rot = hand_con.to_max_x = hand_con.to_max_y = 1.0
    hand_own = [record for record in RigGraphExtractor().extract([hand_told, hand_pairs["h"][0]])["records"] if record["op"] == "stack"]
    hand_told.constraints.remove(hand_con)
    hand_graph = {
        **pist,
        "nodes": [{"id": "/h_told"}, *({"id": f"/{n}_{end}{kid}"} for n in hand_pairs for end in "ab" for kid in ("", "_kid"))],
        "records": hand_own + [aim_rec(f"{n}{end}", f"/{n}_{end}", f"/{n}_{other}", (0.0, way, 0.0)) for n in hand_pairs for end, other, way in (("a", "b", 1.0), ("b", "a", -1.0))],
    }
    hand_builder = RigGraphBuilder()
    hand_res = hand_builder.build(hand_graph, list(bpy.data.objects))
    hand_builder.settle(hand_res)
    turners = NodeUtils.turners()
    check(
        "the node a loop is parted at draws nothing where one does not, else its wire alone; two meshes turn themselves",
        {n: [end.name for end in ends if end in turners] for n, ends in hand_pairs.items()} == {"h": ["h_a"], "i": ["i_b"], "j": ["j_b"], "l": ["l_b"], "m": []}
        and len(hand_res["built"]) == 11,
        f"{sorted(o.name for o in turners)} {hand_res['built']}",
    )

    def facing_off(name):
        """How far each end of the pair *name*, and its child, is from facing the other."""
        bpy.context.view_layer.update()
        ends = hand_pairs[name]
        toward = (ends[1].matrix_world.translation - ends[0].matrix_world.translation).normalized()
        kids = [bpy.data.objects[f"{end.name}_kid"] for end in ends]
        held = [turners.get(end, end).matrix_world @ Vector((0.3, 0.5, 0.0)) - kid.matrix_world.translation for end, kid in zip(ends, kids)]
        return RigVerify.worst([(axis(node, 1) - toward).length for node in (*ends, *kids)] + [v.length for v in held])

    dead = {}
    for name, ends in hand_pairs.items():
        for end in ends:
            for at in range(3):
                was = end.location.copy()
                end.location[at] += 0.7
                if not facing_off(name) < 1e-5:
                    dead.setdefault(end.name, []).append("xyz"[at])
                end.location = was
    check("each end moved by hand turns both, and all beneath them, but one of two meshes", dead == {"m_a": ["x", "y", "z"]}, dead)
    stood = hand_told.matrix_world.translation.copy()
    hand_pairs["h"][1].location.x += 0.7
    bpy.context.view_layer.update()
    counted = (hand_told.matrix_world.translation - stood).length
    hand_pairs["h"][1].location.x -= 0.7
    bpy.context.view_layer.update()
    check(
        "and what a constraint of Blender's own reads of one is what turns for it",
        hand_told.constraints[0].target == turners[hand_pairs["h"][0]] and counted > 0.01 and (hand_told.matrix_world.translation - stood).length < 1e-6,
        f"{hand_told.constraints[0].target} {counted}",
    )
    told = [edit for edit in hand_res["edits"] if "in a loop of aims" in edit]
    check(
        "which is said, as is which curve no longer turns",
        len(told) == 2 and "the curve j_b draws does not turn" in told[0] and told[1].startswith("m_a: ") and "only once it is keyed" in told[1],
        told,
    )
    # Bug, fixed 2026-12-27: with no key of its own, not even then: what reads its keys for it had none.
    hand_m, hand_was = hand_pairs["m"][0], hand_pairs["m"][0].location.copy()
    hand_m.location.x += 0.7
    hand_m.keyframe_insert("location", frame=scene.frame_current)
    scene.frame_set(scene.frame_current)
    hand_off = facing_off("m")
    hand_m.location = hand_was
    hand_m.keyframe_insert("location", frame=scene.frame_current)
    scene.frame_set(scene.frame_current)
    check("and holds: its first key moves both", hand_off < 1e-5 and facing_off("m") < 1e-5, f"{hand_off} {facing_off('m')}")
    hand_again = RigGraphBuilder().build(hand_graph, list(bpy.data.objects))
    check(
        "built again on what an earlier build parted, it is built on the same empties and plays; only two meshes' loop is told",
        {e["record"] for e in hand_again["report"] if e.get("kind") == "failed"} == {"ma", "mb"}
        and NodeUtils.turners() == turners and RigVerify.worst(facing_off(name) for name in hand_pairs) < 1e-5,
        f"{hand_again['built']} {[e.get('detail') for e in hand_again['report'] if e.get('kind') == 'failed'][:2]}",
    )
    h_a, h_kid = hand_pairs["h"][0], bpy.data.objects["h_a_kid"]
    h_kid.location = (0.1, 0.2, 0.3)
    hand_builder.remove("ha")
    kept = h_kid.parent.name
    hand_builder.remove(hand_own[0]["id"])  # which reads what turns for h_a, so holds it too
    bpy.context.view_layer.update()
    check(
        "the last record that holds one, taken back, gives the node its children back, as they hung, and leaves no empty",
        kept == "h_a.turn" and h_kid.parent == h_a and h_a not in NodeUtils.turners() and not bpy.data.objects.get("h_a.turn")
        and (h_kid.matrix_world.translation - h_a.matrix_world @ Vector((0.1, 0.2, 0.3))).length < 1e-6,
        f"{h_kid.parent} {[o.name for o in bpy.data.objects if o.get('rig_graph') == 'turner']}",
    )

    # ---- what turns for a node, whatever else holds or reads the two -----------
    from mathutils import Euler

    def built_on(*records):
        """*records* built on the scene as it is: the builder and what it gives."""
        builder = RigGraphBuilder()
        given = builder.build({**pist, "nodes": [{"id": f"/{o.name}"} for o in bpy.data.objects if not o.get("rig_graph")], "records": list(records)}, list(bpy.data.objects))
        builder.settle(given)
        bpy.context.view_layer.update()
        return builder, given

    def told_failed(given):
        return [(e["record"], str(e.get("detail"))[:160]) for e in given["report"] if e.get("kind") == "failed"]

    def pair_of(name):
        return aim_rec(f"{name}a", f"/{name}_a", f"/{name}_b", (0.0, 1.0, 0.0)), aim_rec(f"{name}b", f"/{name}_b", f"/{name}_a", (0.0, -1.0, 0.0))

    def in_part(record, part=0.5, **params):
        return {**record, "params": {**record["params"], "blend": part, "blend_interp": "euler", **params}}

    def turns_as(obj):
        return NodeUtils.turners().get(obj, obj).matrix_world.to_3x3().normalized()

    def aimed(obj, at, part=1.0):
        """How *obj*, unturned itself, stands with an aim of its Y at *at*, its X up; its Z where it takes a *part* of it."""
        way = (at.matrix_world.translation - obj.matrix_world.translation).normalized()
        up = (Vector((0.0, 0.0, 1.0)) - way * way.z).normalized()
        if part == 1.0:
            return Matrix((up, way, up.cross(way))).transposed()
        return Euler([part * angle for angle in Matrix((way.cross(up), way, up)).transposed().to_euler("XYZ")], "XYZ").to_matrix()

    back = Matrix.Diagonal((1.0, -1.0, -1.0))  # one that aims its -Y

    def by_hand(obj, *looks):
        """How far off each of *looks*, ``(it, how it should stand)``, is at worst as a hand moves *obj*."""
        gaps, was = [], obj.location.copy()
        for at in range(3):
            obj.location[at] += 0.7
            bpy.context.view_layer.update()
            gaps += [max(abs(a - b) for u, v in zip(turns_as(it), stands()) for a, b in zip(u, v)) for it, stands in looks]
            obj.location = was
        bpy.context.view_layer.update()
        return RigVerify.worst(gaps)

    # Bug, fixed 2026-12-24: a rig built on what an earlier one parted read the parted object,
    # which stands still, not the empty that turns for it.
    n_a, n_b = faced("n", "EMPTY", "EMPTY")
    first, _given = built_on(*pair_of("n"))
    n_turn = NodeUtils.turners()[n_a]
    n_rider = pempty("n_rider")
    second, given = built_on(blend_rec("n_rides", "/n_rider", ["rotate"], [("/n_a", 1.0)]))
    n_off = (turns_as(n_a).inverted() @ turns_as(n_rider)).copy()
    follows = by_hand(n_a, (n_rider, lambda: turns_as(n_a) @ n_off))
    turned = by_hand(n_b, (n_rider, lambda: turns_as(n_a) @ n_off))
    second.remove("n_rides")
    check(
        "a second rig reads what turns for a node an earlier one parted, and taken back leaves it that",
        given["built"] == ["n_rides"] and RigVerify.worst((follows, turned)) < 1e-6
        and NodeUtils.turners().get(n_a) == n_turn and [con.type for con in n_turn.constraints] == ["TRACK_TO"] and bpy.data.objects["n_a_kid"].parent == n_turn,
        f"{told_failed(given)} {follows} {turned} {NodeUtils.turners().get(n_a)}",
    )

    # Bug, fixed 2026-12-24: a constraint that sizes a node went to the empty that turns for it,
    # and the node, its drawing too, kept its size.
    (o_a, o_b), o_size = faced("o", "CURVE", "MESH"), pempty("o_size")
    o_size.scale = (1.0, 2.0, 3.0)
    sizes = {**blend_rec("o_sizes", "/o_a", ["scale"], [("/o_size", 1.0)]), "params": {"maintain_offset": False}}
    _builder, given = built_on(*pair_of("o"), sizes)
    o_turn, stood = NodeUtils.turners().get(o_a), [tuple(round(v, 5) for v in o.matrix_world.to_scale()) for o in (o_a, bpy.data.objects["o_a_kid"])]
    check(
        "a node in a loop is sized itself, and what hangs on it with it",
        len(given["built"]) == 3 and o_turn is not None and [con.type for con in o_turn.constraints] == ["TRACK_TO"] and stood == [(1.0, 2.0, 3.0)] * 2,
        f"{told_failed(given)} {stood} {[con.type for con in getattr(o_turn, 'constraints', ())]}",
    )
    p_a, p_b = faced("s", "EMPTY", "MESH")
    sizes = {**blend_rec("s_sizes", "/s_a", ["scale"], [("/s_b", 1.0)]), "params": {"maintain_offset": False}}
    _builder, given = built_on(*pair_of("s"), sizes)
    check(
        "but by what stands in the loop with it, which the empty takes: the node stays free",
        len(given["built"]) == 3 and p_a in NodeUtils.turners() and by_hand(p_a, (p_b, lambda: aimed(p_b, p_a) @ back)) < 1e-5 and not [edit for edit in given["edits"] if "s_a" in edit and "keyed" in edit],
        f"{told_failed(given)} {given['edits']}",
    )

    # Bug, fixed 2026-12-24: an aim taken in part angle by angle, on a stand at its node's own
    # origin, had that read off an empty no hand moves before its loop was looked at.
    (r_a, r_b), (t_a, _t_b), t_to = faced("r", "EMPTY", "MESH"), faced("t", "CURVE", "EMPTY"), pempty("t_to")
    t_to.location = (0.4, 1.0, 1.0)
    _builder, given = built_on(in_part(pair_of("r")[0], up_axis=[0.0, 0.0, 1.0]), pair_of("r")[1], in_part(aim_rec("t_part", "/t_a", "/t_to", (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), 0.25))
    gaps = by_hand(r_a, (r_a, lambda: aimed(r_a, r_b, 0.5)), (r_b, lambda: aimed(r_b, r_a) @ back)), by_hand(t_a, (t_a, lambda: aimed(t_a, t_to, 0.25)))
    check(
        "a node aimed in part is free too, in a loop or in none: moved by hand it turns, and what faces it",
        len(given["built"]) == 3 and {r_a, t_a} <= set(NodeUtils.turners()) and RigVerify.worst(gaps) < 1e-5
        and not [o.name for o in bpy.data.objects if o.get("rig_graph") == "head" and o.name[0] in "rt"] and len(given["edits"]) == 1 and given["edits"][0].startswith("r_a, t_a: aimed from where it stands itself") and given["edits"][0].endswith("the curve t_a draws does not turn"),
        f"{told_failed(given)} {gaps} {given['edits']}",
    )

    back_read = [(record["op"], record["target"].get("id"), record["params"].get("blend_interp"), [source.get("id") for source in record["sources"]]) for record in RigGraphExtractor().extract([r_a, r_b, t_a, t_to])["records"]]
    check(
        "and reads back as aimed so, the stand it is aimed by as nothing",
        sorted(back_read) == [("aim", "/r_a", "euler", ["/r_b"]), ("aim", "/r_b", None, ["/r_a"]), ("aim", "/t_a", "euler", ["/t_to"])],
        back_read,
    )

    # An aim by a shape (2026-12-26). A flat face of many corners is one place and one way however it is
    # cut, so it is aimed by as any other. What Blender would play otherwise than Maya is refused by what
    # the file holds: a bone whose own keys the empty it is aimed from follows, turned by angles its
    # drivers give, which Blender works out with those keys.
    w_quad, w_five = (bpy.data.meshes.new(name) for name in ("w_quad", "w_five"))
    w_quad.from_pydata([(-4, -4, 0), (4, -4, 0), (4, 4, 0), (-4, 4, 0)], [], [(0, 1, 2, 3)])
    w_five.from_pydata([(-4, -4, 0), (4, -4, 0), (4, 4, 0), (0, 5, 0), (-4, 4, 0)], [], [(0, 1, 2, 3, 4)])
    w_arm = bpy.data.objects.new("w_arm", bpy.data.armatures.new("w_arm"))
    for obj in (w_arm, bpy.data.objects.new("w_quad", w_quad), bpy.data.objects.new("w_five", w_five)):
        scene.collection.objects.link(obj)
    w_on, w_off = pempty("w_on"), pempty("w_off")
    w_on.location, w_off.location = (1.0, 0.5, 2.0), (1.0, 0.5, 2.0)
    bpy.context.view_layer.objects.active = w_arm
    bpy.ops.object.mode_set(mode="EDIT")
    for at, name in enumerate(("w_whole", "w_part")):
        bone = w_arm.data.edit_bones.new(name)
        bone.head, bone.tail = (at, 0.0, 1.0), (at, 1.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    for bone in w_arm.pose.bones:
        bone.rotation_mode = "XYZ"
        for frame, value in ((1, 0.0), (10, 1.0)):
            bone.location.x = value
            bone.keyframe_insert("location", frame=frame)

    def by_shape(rid, owner, shape, **params):
        record = aim_rec(rid, owner, shape, (0.0, 1.0, 0.0))
        return {**record, "sources": [{"id": shape, "role": "surface", "weight": 1.0}], "params": {**record["params"], "up_ref": {"kind": "axis", "vector": [1.0, 0.0, 0.0]}, **params}}

    given = RigGraphBuilder().build(
        {
            **pist,
            "nodes": [*({"id": f"/{name}"} for name in ("w_quad", "w_five", "w_on", "w_off")), *({"id": f"/{name}", "kind": "joint"} for name in ("w_whole", "w_part"))],
            "records": [by_shape("w1", "/w_on", "/w_quad"), by_shape("w2", "/w_off", "/w_five"), by_shape("w3", "/w_whole", "/w_quad"), by_shape("w4", "/w_part", "/w_quad", skip={"rotate": ["x"]})],
        },
        list(bpy.data.objects),
    )
    bpy.context.view_layer.update()
    said = dict(told_failed(given))
    check(
        "an aim by how a mesh faces stands as that does, a flat face of five corners too, off a loop Blender has",
        given["built"] == ["w1", "w2", "w3"] and all((turns_as(node).col[1] - Vector((0.0, 0.0, 1.0))).length < 1e-6 for node in (w_on, w_off)) and "worked out with its turn" in said["w4"],
        f"{given['built']} {said} {turns_as(w_on)} {turns_as(w_off)}",
    )

    # A node a curve lays (2026-12-27): at the nearest place of the curve as the world has it, from where
    # its own channels stand it. No constraint of Blender's own finds that, and what does reads the keys
    # of an object, not a hand: one with none gets an action to share, so its first key moves it.
    y_way = bpy.data.objects.new("y_way", bpy.data.curves.new("y_way", "CURVE"))
    y_way.data.dimensions = "3D"
    y_line = y_way.data.splines.new("POLY")
    y_line.points.add(2)
    for point, place in zip(y_line.points, ((-3.0, 0.0, 0.0), (1.0, 2.0, 0.5), (4.0, -1.0, 1.0))):
        point.co = (*place, 1.0)
    scene.collection.objects.link(y_way)
    y_way.scale, y_way.rotation_euler, y_way.location = (1.5, 0.6, 1.0), (0.2, 0.4, -0.3), (0.5, 0.0, 1.0)
    y_on, y_off, y_driven, _y_dial = (pempty(name) for name in ("y_on", "y_off", "y_driven", "y_dial"))
    for obj in (y_on, y_off, y_driven):
        obj.location = (1.0, 0.5, 2.0)

    def nearest(place):
        ends = [y_way.matrix_world @ Vector(point.co[:3]) for point in y_line.points]
        found = [one + (other - one) * min(max((place - one).dot(other - one) / (other - one).length_squared, 0.0), 1.0) for one, other in zip(ends, ends[1:])]
        return min(found, key=lambda at: (at - place).length)

    def on_way(rid, owner, weight=1.0):
        return {"id": rid, "shape": "transform", "op": "surface", "target": {"id": owner, "channels": ["translate"]}, "sources": [{"id": "/y_way", "role": "curve", "weight": weight}], "params": {}}

    y_builder = RigGraphBuilder()
    given = y_builder.build(
        {
            **pist,
            "nodes": [{"id": f"/{name}"} for name in ("y_way", "y_on", "y_off", "y_driven", "y_dial")],
            "records": [
                on_way("y1", "/y_on"),
                on_way("y2", "/y_off", 0.0),
                on_way("y3", "/y_driven"),
                {"id": "y4", "shape": "channel", "op": "linear", "target": "/y_driven.translate.x", "sources": [{"plug": "/y_dial.translate.y", "role": "a"}], "params": {"scale": 2.0, "offset": 0.0}},
            ],
        },
        list(bpy.data.objects),
    )
    y_builder.settle(given)
    bpy.context.view_layer.update()
    y_stood = y_on.matrix_world.translation.copy(), y_off.matrix_world.translation.copy()
    check(
        "a node a curve lays stands at its nearest place in the world, one let go of where its channels say, and one a driver moves is refused",
        "y1" in given["built"] and "y2" in given["built"] and (y_stood[0] - nearest(Vector((1.0, 0.5, 2.0)))).length < 1e-5 and (y_stood[1] - y_off.location).length < 1e-6 and "more than constraints that copy" in dict(told_failed(given)).get("y3", ""),
        f"{given['built']} {told_failed(given)} {y_stood} {nearest(Vector((1.0, 0.5, 2.0)))}",
    )
    y_on.location = (-2.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    y_hand = y_on.matrix_world.translation.copy()
    y_on.keyframe_insert("location", frame=scene.frame_current)
    scene.frame_set(scene.frame_current)
    check(
        "moved by hand it goes along the curve once it is keyed, as a person is told",
        (y_hand - y_stood[0]).length < 1e-6 and (y_on.matrix_world.translation - nearest(Vector((-2.0, 1.0, 0.0)))).length < 1e-5 and [edit for edit in given["edits"] if edit.startswith("y_off, y_on: ") and "only once it is keyed" in edit],
        f"{y_hand} {y_on.matrix_world.translation} {nearest(Vector((-2.0, 1.0, 0.0)))} {given['edits']}",
    )
    read = [(record["op"], record["target"].get("id"), [(source["role"], source["id"], source["weight"]) for source in record["sources"]]) for record in RigGraphExtractor().extract([y_way, y_on, y_off])["records"]]
    check("and reads back as laid on the curve", sorted(read) == [("surface", "/y_off", [("curve", "/y_way", 0.0)]), ("surface", "/y_on", [("curve", "/y_way", 1.0)])], read)

    # Bug, fixed 2026-12-24: only the first way something of the scene's own reads a node was
    # looked at: a child, by its parent, passed with a driver that reads how that turns.
    for name, reads, parted in (("u", "ROT_X", "u_b"), ("v", "LOC_X", "v_a")):
        ends = faced(name, "EMPTY", "EMPTY")
        kid = bpy.data.objects[f"{name}_a_kid"]
        variable = kid.driver_add("scale", 0).driver.variables.new()
        variable.type, variable.targets[0].id, variable.targets[0].transform_type = "TRANSFORMS", ends[0], reads
        kid.animation_data.drivers[0].driver.expression = variable.name
        _builder, given = built_on(*pair_of(name))
        ends[0].location.x += 0.7
        bpy.context.view_layer.update()
        read = kid.scale.x, ends[0].matrix_world.to_euler().x if reads == "ROT_X" else ends[0].matrix_world.translation.x
        check(
            f"what a driver of the scene's own reads of a node, {reads}, it reads on, whatever else hangs its object there",
            len(given["built"]) == 2 and [o.name for o in NodeUtils.turners() if o in ends] == [parted] and abs(read[0] - read[1]) < 1e-5 and abs(read[1]) > 0.1,
            f"{told_failed(given)} {[o.name for o in NodeUtils.turners() if o in ends]} {read}",
        )

    # Bug, fixed 2026-12-24: the drivers of a constraint that takes a turn in part are looked for
    # on its node, where the empty that turns for it holds them: told of the wrong one by the
    # build, none found by the extraction, which failed.
    (w_a, w_b), w_dial = faced("w", "EMPTY", "MESH"), pempty("w_dial")
    w_dial["much"] = 0.5
    w_a.keyframe_insert("rotation_euler", frame=1)
    orient = in_part({**blend_rec("wa", "/w_a", ["rotate"], [("/w_b", 1.0)]), "params": {"maintain_offset": False, "compose": "independent"}}, {"plug": "/w_dial.much"})
    w_builder, given = built_on(orient, pair_of("w")[1])
    misplaced = [edit.owner.name for edits in w_builder._created.values() for edit in edits if edit.kind == "driver" and edit.made.id_data != edit.owner]
    try:
        w_back = [record for record in RigGraphExtractor().extract([w_a, w_b, w_dial])["records"] if "/w_a" in (record["target"].get("id"), *record["target"].get("ids", ()))]
    except AttributeError as error:
        w_back = [{"op": f"raised {error}", "params": {}}]
    check(
        "a turn taken in part by what turns for a node reads back as the node's",
        len(given["built"]) == 2 and w_a in NodeUtils.turners() and not misplaced and [(record["op"], record["params"].get("blend_interp"), record["params"].get("blend")) for record in w_back] == [("blend", "euler", {"plug": "/w_dial.much"})],
        f"{told_failed(given)} {misplaced} {[(record['op'], record['params']) for record in w_back]}",
    )

    # Bug, fixed 2026-12-24: a driver that reads the rotate of an object a constraint turns read the
    # object's own channel, which holds what the import left there for good, where Maya's gives the
    # turn the constraint leaves, by the set of angles that constraint spells it with.
    import random

    turn_orders, dice = ptk.MaMatrix.ORDERS, random.Random(5)
    held_ids, held_records, held_objs = {}, [], {}

    def held_empty(name, order="xyz", under=None, turned=(0.0, 0.0, 0.0)):
        obj = held_objs[name] = pempty(name)
        obj.rotation_mode, obj.parent = order.upper(), under
        obj.rotation_euler = [math.radians(angle) for angle in turned]
        if under is None:  # a root from Maya stands up in its delta
            obj.delta_rotation_euler = (math.radians(90.0), 0.0, 0.0)
        held_ids[name] = f"{held_ids[under.name] if under else ''}/{name}"
        return obj

    held_over, held_to, held_dial = held_empty("ho", turned=(20.0, -35.0, 50.0)), held_empty("ht"), held_empty("hd")
    held_over.scale = (1.0, 2.0, 1.5)

    def reads_angles(name):
        """Records that have the dial hold each rotate of the node *name*."""
        return [{"id": f"{name}_{axis}", "shape": "channel", "op": "linear", "target": f"/hd.{name}_{axis}", "sources": [{"plug": f"{held_ids[name]}.rotate.{axis}", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}} for axis in "xyz"]

    offset = (25.0, 170.0, -100.0)
    for order in turn_orders:
        source = held_empty(f"hs_{order}", order, turned=(200.0, 20.0, 270.0))
        for name, under in ((f"ha_{order}", None), (f"hu_{order}", held_over), (f"hm_{order}", None)):
            held_empty(name, order, under).scale.x = -1.0 if name[1] == "m" else 1.0
            held_records += [aim_rec(name, held_ids[name], "/ht", (0.0, 1.0, 0.0)), *reads_angles(name)]
        for name, off in ((f"hn_{order}", None), (f"hf_{order}", offset)):
            held_empty(name, order)
            told = blend_rec(name, held_ids[name], ["rotate"], [(f"/{source.name}", 1.0)])
            told["params"] = {"maintain_offset": bool(off), "compose": "independent"}
            told["sources"][0].update({"offset": {"translate": [0.0] * 3, "rotate": list(off)}} if off else {})
            held_records += [told, *reads_angles(name)]
    held_graph = {
        **pist, "source": {**pist["source"], "up_axis": "y"},
        "nodes": [{"id": node_id, "rest": {"rotate": [0.0] * 3, "rotate_order": held_objs[name].rotation_mode.lower()}} for name, node_id in held_ids.items()],
        "records": held_records,
    }  # fmt: skip
    held_builder = RigGraphBuilder()
    held_given = held_builder.build(held_graph, list(held_objs.values()))
    held_builder.settle(held_given)

    def maya_angles(name):
        """The rotate of the node *name*, as the constraint that turns it spells it in Maya."""
        obj, order = held_objs[name], turn_orders.index(name[3:])
        hangs = held_over.matrix_world.to_3x3() if obj.parent else obj.delta_rotation_euler.to_matrix()
        stood = (hangs.inverted() @ obj.matrix_world.to_3x3() @ Matrix.Diagonal(obj.scale)).normalized().transposed().to_4x4()
        turn = [number for row in stood for number in row]
        if name[1] in "aum":
            return ptk.MaMatrix.picked(turn, order)
        to, held = held_objs[f"hs_{name[3:]}"].rotation_euler, [math.radians(angle) for angle in offset]
        held = held if order == 0 else Euler(held, "XYZ").to_matrix().to_euler(obj.rotation_mode)  # a graph tells it in xyz
        if name[1] == "n":
            return ptk.MaMatrix.nearest(ptk.MaMatrix.euler(turn, order), to, order, power=1)
        bare = ptk.MaMatrix.mul(ptk.MaMatrix.inverse(ptk.MaMatrix.rotation(held, order)), turn)
        spelled = ptk.MaMatrix.nearest(ptk.MaMatrix.euler(bare, order), to, order, power=1)
        return ptk.MaMatrix.nearest(ptk.MaMatrix.euler(turn, order), [a + b for a, b in zip(spelled, held)], order, power=1)

    held_gaps = {kind: [] for kind in "aumnf"}
    for _at in range(40):
        held_to.location = [dice.uniform(-3.0, 3.0) for _axis in range(3)]
        for order in turn_orders:
            held_objs[f"hs_{order}"].rotation_euler = [dice.uniform(-6.0, 6.0) for _axis in range(3)]
        bpy.context.view_layer.update()
        for name in (name for name in held_objs if name[1] in "aumnf" and name[2] == "_"):
            held_gaps[name[1]].append(max(abs(held_dial.get(f"{name}_{axis}", math.inf) - math.degrees(angle)) for axis, angle in zip("xyz", maya_angles(name))))
    for kind, says in (
        ("a", "an aim's at the top"), ("u", "an aim's under a turned and sized parent"), ("m", "an aim's, mirrored itself"),
        ("n", "an orient constraint's, past half a turn"), ("f", "an orient constraint's with an offset"),
    ):  # fmt: skip
        check(
            f"the angles a driver reads of a node something turns are Maya's, in every order: {says}",
            len(held_given["built"]) == len(held_records) and RigVerify.worst(held_gaps[kind]) < 1e-2,
            f"{told_failed(held_given)} {RigVerify.worst(held_gaps[kind])} {sum(gap > 1e-2 for gap in held_gaps[kind])} of {len(held_gaps[kind])}",
        )
    held_read = {record["target"]: record["sources"] for record in RigGraphExtractor().extract(list(held_objs.values()))["records"] if isinstance(record["target"], str)}
    held_wrong = {name: held_read.get(f"/hd.{name}") for name in (record["id"] for record in held_records if record["shape"] == "channel")}
    held_wrong = {name: read for name, read in held_wrong.items() if [source.get("plug") for source in read or ()] != [f"{held_ids[name[:-2]]}.rotate.{name[-1]}"]}
    check("and each reads back as that node's own", not held_wrong, f"{len(held_wrong)} not, as {next(iter(held_wrong.items()), None)}")
    held_made = {obj.name for obj in bpy.data.objects if obj.get("rig_graph")}
    held_builder.remove("ha_xyz_x")
    bpy.context.view_layer.update()
    kept_on = abs(held_dial["ha_xyz_y"] - math.degrees(maya_angles("ha_xyz")[1]))
    held_before = {obj.name for obj in bpy.data.objects if obj.get("rig_graph")}
    held_builder.remove("ha_xyz_y")
    held_builder.remove("ha_xyz_z")
    held_left = {obj.name for obj in bpy.data.objects if obj.get("rig_graph")}
    check(
        "what holds them serves all who read them, and goes with the last",
        kept_on < 1e-2 and held_before == held_made and sorted(name.split(".")[0] for name in held_before - held_left) == ["ha_xyz"] * 2,
        f"{kept_on} {held_made - held_before} {held_before - held_left}",
    )

    # One in a loop is parted all the same: the empty that turns for it tells its angles.
    (x_a, x_b), x_dial = faced("x", "EMPTY", "MESH"), pempty("x_dial")
    _builder, given = built_on(*pair_of("x"), {"id": "x_reads", "shape": "channel", "op": "linear", "target": "/x_dial.read", "sources": [{"plug": "/x_a.rotate.z", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}})
    x_gaps = []
    for at in range(3):
        x_a.location[at] += 0.7
        bpy.context.view_layer.update()
        turn = [number for row in turns_as(x_a).transposed().to_4x4() for number in row]
        x_gaps.append(abs(x_dial.get("read", math.inf) - math.degrees(ptk.MaMatrix.picked(turn)[2])))
    check(
        "a node of a loop whose angle something reads is free too, and what reads it follows",
        len(given["built"]) == 3 and NodeUtils.turners().get(x_a) is not None and RigVerify.worst(x_gaps) < 1e-2 and by_hand(x_a, (x_b, lambda: aimed(x_b, x_a) @ back)) < 1e-5,
        f"{told_failed(given)} {NodeUtils.turners().get(x_a)} {x_gaps} {given['edits']}",
    )

    # ---- a Y-up centimeter source, landed as the carrier lands it ------------
    # Every top-level object holds the import's frame G (the up turn and the
    # unit scale) in its own channels, and its keys are the bake's.
    from mathutils import Matrix

    G = Matrix.Rotation(math.radians(90.0), 4, "X") @ Matrix.Scale(0.01, 4)
    scene = bpy.context.scene
    coll = scene.collection

    def source_matrix(t=(0, 0, 0), r=(0, 0, 0)):
        return Matrix.Translation(t) @ Euler([math.radians(v) for v in r], "XYZ").to_matrix().to_4x4()

    def landed(name, t=(0, 0, 0), r=(0, 0, 0)):
        o = bpy.data.objects.new(name, None)
        coll.objects.link(o)
        o.matrix_basis = G @ source_matrix(t, r)
        return o

    def bake(o, frame, t, r=(0, 0, 0)):
        o.matrix_basis = G @ source_matrix(t, r)
        for path in ("location", "rotation_euler", "scale"):
            o.keyframe_insert(path, frame=frame)

    # A driven key's tangents as Maya states them: the angle reads the input as
    # seconds at the scene's rate. Measured in Maya 2025 at 24 fps: 0 to 90
    # over 0 to 5 with 45-degree tangents reads 20.88 at 1 (flat: 9.36).
    xs, angles, follows = (0.0, 1.0, 5.0), (0.0, 18.0, 90.0), (0.0, 1.0, 0.35)
    eased_angles = (0.0, 20.88, 90.0)
    ctl, door, lift = landed("ctl"), landed("door", (0, 0, 8)), landed("lift", (3, 0, 0))
    eased = landed("door_eased", (4, 0, 8))
    # a top-level object's translate read off its turned axes: Blender's local
    # space of an object with no parent takes its own rotation out
    slider, riser = landed("slider"), landed("riser", (6, 0, 0))
    reader = landed("door_reader")
    reader["angle"] = 0.0
    space_a, space_b = landed("spaceA", (-6, 2, 0)), landed("spaceB", (-6, 8, 4))
    follower = landed("follower", (-8, 4, 1))
    # two turned spaces a node's rotation averages: Maya's "average" is the
    # normalized weighted sum of their quaternions (measured), not a slerp
    rot_a, rot_b, turner = landed("rotA", (-6, 2, 0)), landed("rotB", (-6, 8, 4), (0, 60, 0)), landed("turner")
    for frame, spin in zip((1, 2, 3), (0.0, 45.0, 90.0)):
        bake(rot_a, frame, (-6, 2, 0), (0, 0, spin))
    for frame, x, angle, eased_angle, follow in zip((1, 2, 3), xs, angles, eased_angles, follows):
        bake(ctl, frame, (x, 0, 0))
        ctl["follow"] = follow
        ctl.keyframe_insert('["follow"]', frame=frame)
        bake(door, frame, (0, 0, 8), (0, angle, 0))
        bake(eased, frame, (4, 0, 8), (0, eased_angle, 0))
        bake(lift, frame, (3, x, 0))
        bake(slider, frame, (0, 0, x))
        bake(riser, frame, (6, x, 0))

    length = math.sqrt(26.0)
    ik_rig = RigUtils.create_armature("ik_rig", collection=coll)
    ik_rig.matrix_basis = G
    bpy.context.view_layer.objects.active = ik_rig
    with RigUtils._active_mode(ik_rig, "EDIT"):
        above = None
        for name, head in (("ik0", (0, 10, 0)), ("ik1", (5, 10, -1)), ("ik2", (10, 10, 0))):
            bone = ik_rig.data.edit_bones.new(name)
            # the carrier lands a joint's own axes: each bone along +Y, not
            # toward the next joint, one length for the chain
            bone.head, bone.tail = head, (head[0], head[1] + length, head[2])
            bone.parent, above = above, bone
    goal, pole = landed("arm_goal", (10, 10, 0)), landed("arm_pole", (5, 10, -8))
    for frame, where in zip((1, 2, 3), ((10, 10, 0), (7, 13, 3), (8, 8, -2))):
        bake(goal, frame, where)

    yup_ids = ("/door", "/door_eased", "/lift", "/spaceA", "/spaceB", "/follower", "/rotA", "/rotB",
               "/turner", "/ik0", "/ik0/ik1", "/ik0/ik1/ik2", "/arm_goal", "/arm_pole", "/slider", "/riser")
    yup = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in yup_ids]
        + [
            {"id": "/ctl", "attrs": {"follow": {"type": "float", "default": 0.0}}},
            {"id": "/door_reader", "attrs": {"angle": {"type": "float", "default": 0.0}}},
            # a constraint arrives as the constraints its record builds, never as
            # an object: its driven weight is a plug of a node Blender lacks
            {"id": "/follower/follower_pc", "attrs": {"spaceAW0": {"type": "float", "default": 1.0}}},
        ],
        "records": [
            {
                "id": "y_door",
                "shape": "channel",
                "op": "curve",
                "target": "/door.rotate.y",
                "sources": [{"plug": "/ctl.translate.x", "role": "a"}],
                "params": {"points": [[0.0, 0.0, 0.0, 0.0], [5.0, 90.0, 0.0, 0.0]], "interp": "linear"},
            },
            {
                "id": "y_eased",
                "shape": "channel",
                "op": "curve",
                "target": "/door_eased.rotate.y",
                "sources": [{"plug": "/ctl.translate.x", "role": "a"}],
                "params": {"points": [[0.0, 0.0, 0.0, 45.0], [5.0, 90.0, 45.0, 0.0]], "interp": "bezier"},
            },
            {
                "id": "y_turn",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/turner", "channels": ["rotate"]},
                "sources": [
                    {"id": "/rotA", "role": "space", "weight": 0.35},
                    {"id": "/rotB", "role": "space", "weight": 0.65},
                ],
                "params": {"compose": "independent", "maintain_offset": False, "interp": "average"},
            },
            {
                "id": "y_read",
                "shape": "channel",
                "op": "linear",
                "target": "/door_reader.angle",
                "sources": [{"plug": "/door.rotate.y", "role": "a"}],
                "params": {"scale": 1.0, "offset": 0.0},
            },
            {
                "id": "y_lift",
                "shape": "channel",
                "op": "linear",
                "target": "/lift.translate.y",
                "sources": [{"plug": "/ctl.translate.x", "role": "a"}],
                "params": {"scale": 1.0, "offset": 0.0},
            },
            {
                "id": "y_rise",
                "shape": "channel",
                "op": "linear",
                "target": "/riser.translate.y",
                "sources": [{"plug": "/slider.translate.z", "role": "a"}],
                "params": {"scale": 1.0, "offset": 0.0},
            },
            {
                "id": "y_follow",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/follower", "channels": ["translate"]},
                "sources": [
                    {"id": "/spaceA", "role": "space", "weight": {"plug": "/follower/follower_pc.spaceAW0"}},
                    {"id": "/spaceB", "role": "space", "weight": {"plug": "/ctl.follow"}},
                ],
                "params": {"compose": "independent", "maintain_offset": False},
            },
            {
                "id": "y_reverse",
                "shape": "channel",
                "op": "linear",
                "target": "/follower/follower_pc.spaceAW0",
                "sources": [{"plug": "/ctl.follow", "role": "a"}],
                "params": {"scale": -1.0, "offset": 1.0},
            },
            {
                "id": "y_ik",
                "shape": "transform",
                "op": "ik",
                "target": {"chain": ["/ik0", "/ik0/ik1", "/ik0/ik1/ik2"], "channels": ["rotate"]},
                "sources": [{"id": "/arm_goal", "role": "goal"}, {"id": "/arm_pole", "role": "pole"}],
                "params": {"solver": "rotate_plane", "twist": 0.0},
            },
        ],
    }
    scene.frame_set(1)
    door_was, eased_was = {}, {}
    for frame in (1, 2, 3):
        scene.frame_set(frame)
        door_was[frame] = door.matrix_world.copy()
        eased_was[frame] = eased.matrix_world.copy()
    scene.frame_set(1)
    yres = RigGraphBuilder().build(
        yup,
        [ctl, door, eased, lift, reader, space_a, space_b, follower, rot_a, rot_b, turner, ik_rig, goal, pole,
         slider, riser],
    )
    yfailed = {e["record"]: e["detail"] for e in yres["report"] if e.get("kind") == "failed"}
    check(
        "a Y-up source's top-level rotation, a constraint's driven weight and an IK arm all build",
        not yfailed
        and set(yres["built"])
        >= {"y_door", "y_eased", "y_turn", "y_read", "y_lift", "y_follow", "y_reverse", "y_ik"},
        f"failed={yfailed}",
    )
    def apart(m, n):
        return RigVerify.worst(abs(a - b) for ra, rb in zip(m, n) for a, b in zip(ra, rb))

    worst = {"door": 0.0, "eased": 0.0, "turn": 0.0, "read": 0.0, "follow": 0.0, "rise": 0.0}
    for frame, angle, follow, x in zip((1, 2, 3), angles, follows, xs):
        scene.frame_set(frame)
        worst["rise"] = RigVerify.worst((worst["rise"], (riser.matrix_world.translation - G @ Vector((6, x, 0))).length))
        worst["door"] = max(worst["door"], apart(door.matrix_world, door_was[frame]))
        worst["eased"] = max(worst["eased"], apart(eased.matrix_world, eased_was[frame]))
        qa, qb = rot_a.matrix_world.to_quaternion(), rot_b.matrix_world.to_quaternion()
        mean = Quaternion([0.35 * a + 0.65 * b for a, b in zip(qa, qb)]).normalized()
        worst["turn"] = RigVerify.worst(
            (worst["turn"], math.degrees(turner.matrix_world.to_quaternion().rotation_difference(mean).angle))
        )
        worst["read"] = RigVerify.worst((worst["read"], abs(reader["angle"] - angle)))
        mixed = [(1 - follow) * a + follow * b for a, b in zip((-6, 2, 0), (-6, 8, 4))]
        worst["follow"] = RigVerify.worst((
            worst["follow"], (follower.matrix_world.translation - (G @ Vector(mixed))).length
        ))
    check(
        "a top-level object's rotation is the source's own: the import's turn moved into its "
        "delta rotation, a driven key turns it as Maya did and a driver reads it in degrees",
        worst["door"] < 1e-6
        and worst["read"] < 1e-4
        and (Vector(door.delta_rotation_euler) - Vector((math.radians(90.0), 0, 0))).length < 1e-6
        and any("door" in e and "delta rotation" in e for e in yres["edits"]),
        f"worst={worst} delta={tuple(door.delta_rotation_euler)} edits={yres['edits']}",
    )
    said = {
        (obj.name, fc.data_path): fc.driver.expression
        for obj in bpy.data.objects
        for fc in getattr(obj.animation_data, "drivers", ())
    }
    spoken = {path: text for (_owner, path), text in said.items() if path in ('["angle"]', "influence")}
    door_said = [text for (owner, path), text in said.items() if owner == "door" and path == "rotation_euler"]
    check(
        "a driver says what it computes as a rigger writes it: its units folded in, a driven key's in its keys",
        spoken == {'["angle"]': "degrees(a)"} and door_said == ["a"],
        f"said={said}",
    )
    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.core_utils._core_utils import CoreUtils

    muted = {(fc.data_path, fc.array_index) for fc in AnimUtils.get_fcurves(lift) if fc.mute}
    check(
        "a top-level object's driven translate mutes the keys where the source axis landed",
        muted == {("location", 2)},
        f"muted={sorted(muted)}",
    )
    # A top-level object whose turn a driver writes swings to a hair of a right angle. Its keys,
    # rewritten as the import's turn moves into its delta rotation, carry the motion on the one
    # channel that turns (a demoted record leaves it standing where it stood), and none on the
    # two that stand: single precision near a lock spread them into motion of their own.
    swing = (0.0, 60.0, 89.5, 89.95, 89.995, 70.0)
    hinge_ctl, hinge = landed("hinge_ctl"), landed("hinge", (2, 0, 8))
    for frame, angle in enumerate(swing, 1):
        bake(hinge_ctl, frame, (angle / 18.0, 0, 0))
        bake(hinge, frame, (2, 0, 8), (0, angle, 0))
    hinge_was = {}
    for frame in range(1, len(swing) + 1):
        scene.frame_set(frame)
        hinge_was[frame] = hinge.matrix_world.copy()
    scene.frame_set(1)
    hres = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/hinge"}, {"id": "/hinge_ctl"}],
            "records": [
                {
                    "id": "h_door",
                    "shape": "channel",
                    "op": "curve",
                    "target": "/hinge.rotate.y",
                    "sources": [{"plug": "/hinge_ctl.translate.x", "role": "a"}],
                    "params": {"points": [[0.0, 0.0, 0.0, 0.0], [5.0, 90.0, 0.0, 0.0]], "interp": "linear"},
                }
            ],
        },
        [hinge_ctl, hinge],
    )
    keyed = sorted(fc.array_index for fc in AnimUtils.get_fcurves(hinge) if fc.data_path == "rotation_euler")
    drivers = [fc for fc in hinge.animation_data.drivers]
    under = [fc for fc in AnimUtils.get_fcurves(hinge) if fc.data_path == "rotation_euler"]
    stood, demoted = 0.0, 0.0
    for gone in (False, True):  # demoted: the driver gone, the keys under it played
        # Gone as a demotion has it, not muted: Blender 5.1 leaves a channel with a muted driver over
        # keys at the frame before it, about once in 600 passes.
        for fc in drivers if gone else ():
            hinge.driver_remove(fc.data_path, fc.array_index)
        for fc in under:
            fc.mute = not gone
        for frame in hinge_was:
            scene.frame_set(frame)
            off = apart(hinge.matrix_world, hinge_was[frame])
            stood, demoted = (stood, max(demoted, off)) if gone else (max(stood, off), demoted)
    scene.frame_set(1)
    check(
        "a top-level turn near a lock keys the one channel that turns, and stands where it stood "
        "driven or not",
        "h_door" in hres["built"] and keyed == [1] and stood < 1e-5 and demoted < 1e-5,
        f"built={hres['built']} keyed={keyed} stood={stood} demoted={demoted}",
    )
    # Bug: a top-level control's translate was read in Blender's LOCAL_SPACE,
    # which for an object with no parent takes the object's own rotation (the
    # import's turn) out: a Wheel Rig's car moving along Z read as still, and
    # its wheels did not turn. Fixed: 2026-12-14
    check(
        "a top-level object's translate reads as the source's channel, whatever it turns by",
        "y_rise" in yres["built"] and worst["rise"] < 1e-6,
        f"worst={worst['rise']} built={'y_rise' in yres['built']}",
    )
    check(
        "a weight driven through a constraint's own plug drives that constraint's influence",
        worst["follow"] < 1e-6,
        f"worst={worst['follow']}",
    )
    stands = [o.name for o in bpy.data.objects if o.name.endswith(".plugs")]
    swayed = [fc for fc in follower.animation_data.drivers if fc.data_path.endswith(".influence")]
    check(
        "a constraint's driven weights live in its influence drivers, no object holding them "
        "(the reverse's math in the one that reads it)",
        not stands and [(fc.driver.expression, [v.name for v in fc.driver.variables]) for fc in swayed] == [("w1", ["w1"])],
        f"stands={stands} drivers={[(fc.data_path, fc.driver.expression, [v.name for v in fc.driver.variables]) for fc in swayed]}",
    )
    read = RigGraphExtractor().extract([ctl, space_a, space_b, follower])
    blend = next((r for r in read["records"] if r["op"] == "blend" and r["target"]["id"] == "/follower"), {})
    weights = [s.get("weight") for s in blend.get("sources", ())]
    own = weights[0]["plug"] if weights and isinstance(weights[0], dict) else ""
    fed = [(r["op"], [s.get("plug") for s in r["sources"]], r["params"]) for r in read["records"] if r["target"] == own]
    check(
        "driven weights read back as the weights they were: one wired from the control, "
        "the other one less it on the constraint's own weight",
        weights[1:] == [{"plug": "/ctl.follow"}]
        and own.rpartition("/")[0] == "/follower"
        and fed == [("linear", ["/ctl.follow"], {"scale": -1.0, "offset": 1.0})]
        and not [r for r in read["records"] if r["op"] == "opaque"],
        f"weights={weights} fed={fed} opaque={[r['provenance'] for r in read['records'] if r['op'] == 'opaque']}",
    )
    check(
        "a driven key bends as Maya's tangents say (their angle reads the input as seconds)",
        worst["eased"] < 1e-7,
        f"worst={worst['eased']}",
    )
    check(
        "two turned spaces average as Maya's rotations do: the weighted sum of their quaternions",
        worst["turn"] < 1e-4,
        f"worst={worst['turn']} degrees",
    )

    def ik_point(bone, end="head"):
        return ik_rig.matrix_world @ getattr(ik_rig.pose.bones[bone], end)

    normals, reach, plane, side = [], 0.0, 0.0, 1.0
    for frame in (1, 2, 3, 2, 1):
        scene.frame_set(frame)
        root, elbow, tip = ik_point("ik0"), ik_point("ik1"), ik_point("ik2")
        at, toward = goal.matrix_world.translation, pole.matrix_world.translation
        reach = RigVerify.worst((reach, (tip - at).length))
        normal = (elbow - root).cross(at - root).normalized()
        plane = RigVerify.worst((plane, abs(normal.dot(toward - root))))
        axis = (at - root).normalized()
        side = min(side, ((elbow - root) - axis * axis.dot(elbow - root)).dot(
            (toward - root) - axis * axis.dot(toward - root)))
        normals.append(tuple(
            (ik_rig.matrix_world @ ik_rig.pose.bones[b].matrix).to_3x3().normalized().inverted() @ normal
            for b in ("ik0", "ik1")
        ))
    bend = RigVerify.worst((a - b).length for pair in zip(normals, normals[1:]) for a, b in zip(*pair))
    check(
        "a rotate-plane IK arm puts its end JOINT on the goal, in the plane through the pole, "
        "bending each joint about that plane's normal as Maya's solver does",
        reach < 1e-5 and plane < 1e-5 and side > 0 and bend < 1e-4,
        f"reach={reach:.2e} plane={plane:.2e} side={side:.2e} bend={bend:.2e}",
    )
    scene.frame_set(1)

    # ---- an IK arm whose goal and pole are bones of its own armature ---------
    # A rig's transforms land as bones (schema 15.24): Maya's ikHandle and its
    # pole control are then bones the constraint names by subtarget.
    bik = RigUtils.create_armature("bik_rig", collection=coll)
    bik.matrix_basis = G
    bpy.context.view_layer.objects.active = bik
    with RigUtils._active_mode(bik, "EDIT"):
        above = None
        for name, head in (("bk0", (0, 10, 0)), ("bk1", (5, 10, -1)), ("bk2", (10, 10, 0))):
            bone = bik.data.edit_bones.new(name)
            bone.head, bone.tail = head, (head[0], head[1] + length, head[2])
            bone.parent, above = above, bone
        for name, head in (("bk_goal", (10, 10, 0)), ("bk_pole", (5, 10, -8))):
            bone = bik.data.edit_bones.new(name)
            bone.head, bone.tail = head, (head[0], head[1] + length, head[2])
    held = bik.pose.bones["bk_goal"]
    for frame, where in zip((1, 2, 3), ((10, 10, 0), (7, 13, 3), (8, 8, -2))):
        held.matrix = Matrix.Translation(where) @ bik.data.bones["bk_goal"].matrix_local.to_3x3().to_4x4()
        bpy.context.view_layer.update()
        held.keyframe_insert("location", frame=frame)
    scene.frame_set(1)
    bones_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in ("/bk0", "/bk0/bk1", "/bk0/bk1/bk2", "/bk_goal", "/bk_pole")],
        "records": [
            {
                "id": "b_ik",
                "shape": "transform",
                "op": "ik",
                "target": {"chain": ["/bk0", "/bk0/bk1", "/bk0/bk1/bk2"], "channels": ["rotate"]},
                "sources": [{"id": "/bk_goal", "role": "goal"}, {"id": "/bk_pole", "role": "pole"}],
                "params": {"solver": "rotate_plane", "twist": 0.0},
            },
        ],
    }
    from blendertk.node_utils._node_utils import NodeUtils

    def joint_frames(arm, names):
        """Each bone's joint as its words say it stands (``NodeUtils.joint_turn``)."""
        return {n: arm.data.bones[n].matrix_local @ Matrix(NodeUtils.joint_turn(arm.data.bones[n])).transposed() for n in names}

    def joints_off(was, now):
        """The widest angle a joint stands off where it stood, in degrees."""
        return RigVerify.worst(math.degrees((was[n].to_3x3().inverted() @ now[n].to_3x3()).to_quaternion().angle) for n in was)

    def joint_order(arm, name):
        """The order *name*'s joint turns in, Maya's spelling: its bone's Euler order,
        each axis the joint's it lies along (as the ``.ma`` writer states it)."""
        pose = arm.pose.bones[name]
        turn = NodeUtils.joint_turn(pose.bone)
        return "".join("xyz"[max(range(3), key=lambda row: abs(turn[row]["XYZ".index(axis)]))] for axis in pose.rotation_mode)

    for name in ("bk0", "bk1", "bk2"):  # as a joint that turns in Maya's own order lands
        bik.pose.bones[name].rotation_mode = "YXZ"
    borders = [joint_order(bik, name) for name in ("bk0", "bk1", "bk2")]
    bjoints = joint_frames(bik, ("bk0", "bk1", "bk2"))
    bres = RigGraphBuilder().build(bones_graph, [bik])
    bfailed = {e["record"]: e["detail"] for e in bres["report"] if e.get("kind") == "failed"}
    made = [c for c in bik.pose.bones["bk1"].constraints if c.type == "IK"]
    # The solve wants each bone aimed at the next: re-aimed, a bone says which of its
    # joint's axes it now runs along, so the joint returns standing as it stood (within
    # the angle its bone was re-aimed off a quarter turn: here the elbow's, 11.3 degrees).
    boff = joints_off(bjoints, joint_frames(bik, ("bk0", "bk1", "bk2")))
    check(
        "an IK chain's bones, re-aimed for the solve, say the axes their joints keep",
        not bfailed and boff < 12.0,
        f"failed={bfailed} joints off by {boff:.1f} degrees; say={[NodeUtils.joint_axes(bik.data.bones[n]) for n in ('bk0', 'bk1', 'bk2')]}",
    )

    # A bone's Euler order follows its axes: re-aimed, each letter is the bone axis its
    # joint's axis now lies along, so the joint still turns in the order it did.
    check(
        "and each still turns in its joint's order",
        borders == ["xyz"] * 3 and [joint_order(bik, name) for name in ("bk0", "bk1", "bk2")] == borders,
        f"before {borders}, after {[joint_order(bik, name) for name in ('bk0', 'bk1', 'bk2')]}; modes {[bik.pose.bones[n].rotation_mode for n in ('bk0', 'bk1', 'bk2')]}",
    )

    def bone_point(bone, end="head"):
        return bik.matrix_world @ getattr(bik.pose.bones[bone], end)

    reach, plane = 0.0, 0.0
    for frame in (1, 2, 3, 2, 1):
        scene.frame_set(frame)
        root, elbow, tip = bone_point("bk0"), bone_point("bk1"), bone_point("bk2")
        at, toward = bone_point("bk_goal"), bone_point("bk_pole")
        reach = RigVerify.worst((reach, (tip - at).length))
        plane = RigVerify.worst((plane, abs((elbow - root).cross(at - root).normalized().dot(toward - root))))
    check(
        "an IK arm whose goal and pole are bones of its armature names each by subtarget, "
        "and reaches the goal in the plane through the pole",
        not bfailed
        and "b_ik" in bres["built"]
        and len(made) == 1
        and (made[0].target, made[0].subtarget, made[0].pole_target, made[0].pole_subtarget)
        == (bik, "bk_goal", bik, "bk_pole")
        and reach < 1e-5
        and plane < 1e-5,
        f"failed={bfailed} built={bres['built']} made={[(c.target and c.target.name, c.subtarget) for c in made]} "
        f"reach={reach:.2e} plane={plane:.2e}",
    )
    scene.frame_set(1)

    # ---- an IK taken in part (an IK/FK switch) ------------------------------------
    # Maya's ikBlend slerps each joint's own turn toward the solve's. Built here as a hidden
    # twin chain the IK solves, each bone copying its twin's turn in its own axes, the share
    # its influence, its own keys live under it; read back as the one IK with its share.
    # Added: 2026-12-21.
    sw = RigUtils.create_armature("sw_rig", collection=coll)
    sw.matrix_basis = G
    bpy.context.view_layer.objects.active = sw
    with RigUtils._active_mode(sw, "EDIT"):
        above = None
        for name, head in (("sw0", (0, 20, 0)), ("sw1", (5, 20, -1)), ("sw2", (10, 20, 0))):
            bone = sw.data.edit_bones.new(name)
            bone.head, bone.tail = head, (head[0], head[1] + length, head[2])
            bone.parent, above = above, bone
        for name, head in (("sw_goal", (8, 23, 2)), ("sw_pole", (5, 20, -8))):
            bone = sw.data.edit_bones.new(name)
            bone.head, bone.tail = head, (head[0], head[1] + length, head[2])
    for name in ("sw0", "sw1"):
        sw.pose.bones[name].rotation_mode = "XYZ"
        sw.pose.bones[name].rotation_euler = (0.2, 0.1, 0.3) if name == "sw0" else (0.0, -0.4, 0.2)
        sw.pose.bones[name].keyframe_insert("rotation_euler", frame=1)
    scene.frame_set(1)
    switch_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in ("/sw0", "/sw0/sw1", "/sw0/sw1/sw2", "/sw_goal", "/sw_pole")],
        "records": [
            {
                "id": "sw_ik",
                "shape": "transform",
                "op": "ik",
                "target": {"chain": ["/sw0", "/sw0/sw1", "/sw0/sw1/sw2"], "channels": ["rotate"]},
                "sources": [{"id": "/sw_goal", "role": "goal"}, {"id": "/sw_pole", "role": "pole"}],
                "params": {"solver": "rotate_plane", "twist": 0.0, "blend": 0.5},
            },
        ],
    }
    swres = RigGraphBuilder().build(switch_graph, [sw])
    swfailed = {e["record"]: e["detail"] for e in swres["report"] if e.get("kind") == "failed"}
    twins = [name for name in ("sw0.ik", "sw1.ik") if name in sw.data.bones and not sw.data.bones[name].use_deform]
    copies = {
        name: [(c.subtarget, round(c.influence, 6)) for c in sw.pose.bones[name].constraints if c.type == "COPY_ROTATION"]
        for name in ("sw0", "sw1")
    }
    check(
        "an IK taken in part solves a hidden twin chain, each bone copying its twin's turn by the share",
        not swfailed and twins == ["sw0.ik", "sw1.ik"] and copies == {"sw0": [("sw0.ik", 0.5)], "sw1": [("sw1.ik", 0.5)]},
        (swfailed, twins, copies),
    )
    scene.frame_set(1)
    bpy.context.view_layer.update()
    mixed = []
    for name in ("sw0", "sw1"):
        bone, twin = sw.pose.bones[name], sw.pose.bones[f"{name}.ik"]
        own = bone.matrix_basis.to_quaternion()
        # Each turn in the bone's own axes, as the copy takes its twin's (LOCAL_OWNER_ORIENT):
        # the twin rests re-aimed for its solve.
        off = bone.bone.matrix_local.to_quaternion().inverted() @ twin.bone.matrix_local.to_quaternion()
        solved = off @ sw.convert_space(pose_bone=twin, matrix=twin.matrix, from_space="POSE", to_space="LOCAL").to_quaternion() @ off.inverted()
        turned = sw.convert_space(pose_bone=bone, matrix=bone.matrix, from_space="POSE", to_space="LOCAL").to_quaternion()
        mixed.append(math.degrees(turned.rotation_difference(own.slerp(solved, 0.5)).angle))
    check("each bone turns half way from its own keys toward the solve, as Maya's ikBlend", RigVerify.worst(mixed) < 1e-3, mixed)
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor as _SwitchReader

    read = [r for r in _SwitchReader().extract()["records"] if "/sw0" in str(r.get("target")) or "sw_" in str(r.get("sources"))]
    said = [(r["op"], r["params"].get("blend")) for r in read]
    check("and reads back as the one IK it was, its share said, its helpers none", said == [("ik", 0.5)], read)

    # ---- an IK chain whose end no joint stands at (a tip) --------------------
    # Blender's own IK reaches with a bone's tail; Maya's with an end joint, or with an
    # effector stood off the last joint. A record that says the end as the last joint's
    # ``tip`` (its own axes, the source's unit) is built on that last bone, its tail there.
    tik = RigUtils.create_armature("tik_rig", collection=coll)
    bpy.context.view_layer.objects.active = tik
    with RigUtils._active_mode(tik, "EDIT"):
        above = None
        for name, head in (("tk0", (0.0, 0.0, 1.0)), ("tk1", (0.05, 0.0, 1.01))):
            bone = tik.data.edit_bones.new(name)
            bone.head, bone.tail = head, (head[0], head[1] + 0.03, head[2])  # as a joint lands: its own way
            bone.parent, above = above, bone
    tip_at = Vector((0.10, 0.0, 1.0))
    tk_tip = [100.0 * v for v in tik.data.bones["tk1"].matrix_local.inverted() @ tip_at]  # in the joint's axes, in cm
    tk_goal = bpy.data.objects.new("tk_goal", None)
    coll.objects.link(tk_goal)
    for frame, where in zip((1, 2, 3), (tuple(tip_at), (0.07, 0.03, 1.03), (0.08, -0.02, 0.98))):
        tk_goal.location = where
        tk_goal.keyframe_insert("location", frame=frame)
    scene.frame_set(1)
    tip_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i} for i in ("/tk0", "/tk0/tk1", "/tk_goal")],
        "records": [
            {
                "id": "t_ik",
                "shape": "transform",
                "op": "ik",
                "target": {"chain": ["/tk0", "/tk0/tk1"], "channels": ["rotate"]},
                "sources": [{"id": "/tk_goal", "role": "goal"}],
                "params": {"solver": "rotate_plane", "twist": 0.0, "tip": tk_tip},
            },
        ],
    }
    tres = RigGraphBuilder().build(tip_graph, [tik, tk_goal])
    tfailed = {e["record"]: e["detail"] for e in tres["report"] if e.get("kind") in ("failed", "refused", "malformed")}
    tmade = [c for c in tik.pose.bones["tk1"].constraints if c.type == "IK"]
    rest_off = (tik.data.bones["tk1"].tail_local - tip_at).length
    treach = 0.0
    for frame in (1, 2, 3, 2, 1):
        scene.frame_set(frame)
        treach = RigVerify.worst((treach, (tik.matrix_world @ tik.pose.bones["tk1"].tail - tk_goal.matrix_world.translation).length))
    scene.frame_set(1)
    check(
        "an IK chain whose end no joint stands at is built on its last bone, whose tail is that end",
        not tfailed
        and "t_ik" in tres["built"]
        and len(tmade) == 1
        and (tmade[0].target, tmade[0].chain_count) == (tk_goal, 2)
        and rest_off < 1e-6
        and treach < 1e-5,
        f"failed={tfailed} built={tres['built']} made={[(c.target and c.target.name, c.chain_count) for c in tmade]} "
        f"rest tail off by {rest_off:.2e}, reach {treach:.2e}",
    )
    tread = [r for r in RigGraphExtractor().extract([tik, tk_goal])["records"] if r["op"] == "ik"]
    check(
        "and it is read back as that chain and its tip",
        len(tread) == 1
        and [i.rsplit("/", 1)[-1] for i in tread[0]["target"]["chain"]] == ["tk0", "tk1"]
        and abs(Vector(tread[0]["params"].get("tip") or (0, 0, 0)).length - (tip_at - Vector((0.05, 0.0, 1.01))).length) < 1e-6,
        f"read={[(r['target']['chain'], r['params']) for r in tread]}",
    )

    # ---- a pole that is only a direction ------------------------------------------
    # Maya's own handle holds its chain's plane by a vector, in the axes of what it hangs
    # under. Built with no pole at all, the chain bent as Blender's solver does (centimeters
    # off) and went back a single chain's handle. Added: 2026-12-21.
    for led in ("world", "group"):
        pv_arm = RigUtils.create_armature(f"pv_{led}")
        pv_bones = RigUtils.add_bone_chain(pv_arm, [(0, 0, 0), (0, 0, 1), (0, 0.1, 2), (0, 0, 3)], prefix=f"pv_{led}")
        pv_goal, pv_group = bpy.data.objects.new(f"pv_goal_{led}", None), bpy.data.objects.new(f"pv_group_{led}", None)
        for obj in (pv_goal, pv_group):
            coll.objects.link(obj)
        pv_group.rotation_euler, pv_goal.location = (0, 0, math.radians(90)), (0, 0, 3)
        bpy.context.view_layer.update()
        base, *solved = [f"/{pv_arm.name}/{name}" for name in pv_bones]
        ref = {"kind": "axis", "vector": [0.0, 2.0, 0.0]} if led == "world" else {"kind": "object_axis", "role": "pole", "axis": [2.0, 0.0, 0.0]}
        pv_graph = {
            "version": 1,
            "source": {"app": "blender", "linear_unit": "m", "up_axis": "z", "fps": 24.0, "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": i} for i in (base, *solved, f"/{pv_goal.name}", f"/{pv_group.name}")],
            "records": [
                {
                    "id": "pv",
                    "shape": "transform",
                    "op": "ik",
                    "target": {"chain": solved, "channels": ["rotate"]},
                    "sources": [{"id": f"/{pv_goal.name}", "role": "goal"}, *([{"id": f"/{pv_group.name}", "role": "pole"}] if led == "group" else [])],
                    "params": {"solver": "rotate_plane", "twist": 0.0, "pole_ref": ref, "tip": [0.0, pv_arm.data.bones[pv_bones[-1]].length, 0.0]},
                }
            ],
        }
        before = set(bpy.data.objects)
        pvres = RigGraphBuilder().build(pv_graph, [pv_arm, pv_goal, pv_group])
        bends, root = [], pv_arm.pose.bones[pv_bones[0]]
        for move, turn, spin in (((0, 0, 2.6), 0, 0), ((0.8, 0.3, 2.2), 0, 0), ((0.8, 0.3, 2.2), 40, 0), ((0.0, 0.6, 2.4), 0, 50)):
            pv_goal.location, root.rotation_mode = move, "XYZ"
            root.rotation_euler, pv_group.rotation_euler = (math.radians(turn), 0, 0), (0, 0, math.radians(90 + spin))
            bpy.context.view_layer.update()
            head, knee = (pv_arm.matrix_world @ pv_arm.pose.bones[name].head for name in pv_bones[1:3])
            line = (pv_goal.matrix_world.translation - head).normalized()
            toward = Vector((-math.sin(math.radians(spin)), math.cos(math.radians(spin)), 0)) if led == "group" else Vector((0, 1, 0))
            off, held = (way - line * line.dot(way) for way in (knee - head, toward))
            bends.append((round(math.degrees(off.angle(held)), 3), off.length > 0.05))
        check(
            f"a pole that is only a direction ({led}) holds the plane its chain bends in, wherever the goal, the chain's root and what the direction is of go",
            pvres["built"] == ["pv"] and all(angle < 0.05 and bent for angle, bent in bends),
            f"bends={bends} report={pvres['report']}",
        )
        root.rotation_euler, pv_group.rotation_euler = (0, 0, 0), (0, 0, math.radians(90))
        bpy.context.view_layer.update()
        pv_read = RigGraphExtractor().extract([pv_arm, pv_goal, pv_group])["records"]
        check(
            f"and is read back as that direction ({led}), its helpers as nothing",
            len(pv_read) == 1
            and pv_read[0]["params"].get("pole_ref") == ref
            and pv_read[0]["params"]["solver"] == "rotate_plane"
            and [s["role"] for s in pv_read[0]["sources"]] == ["goal", "pole"][: 1 if led == "world" else 2]
            and all(RigGraphBuilder.is_helper(obj) for obj in set(bpy.data.objects) - before),
            f"read={pv_read}",
        )

    # ---- a pole that is a direction which moves ------------------------------------
    # Each number of it is the pole helper's own location, keyed or driven there as the graph
    # says it, and there alone: the keys its handle arrived with go once the record holds, and
    # are back where it is taken back. What reads the place of a joint the solve only turns
    # reads it as it is set: read as the bone stands, it would wait on that solve.
    mv_arm = RigUtils.create_armature("mv_rig")
    mv_base, *mv_solved = RigUtils.add_bone_chain(mv_arm, [(0, 0, 0), (0, 0, 1), (0, 0.1, 2), (0, 0, 3)], prefix="mv")
    mv_goal, mv_dial = empty("mv_goal", (0, 0, 2.6)), empty("mv_dial")
    mv_dial["side"], mv_goal["poleVector"] = 1.5, (0.0, 1.5, 0.0)
    mv_swing = ptk.KeyCurve([ptk.CurveKey(1.0, 0.0), ptk.CurveKey(11.0, -3.0)])
    AnimUtils.set_key_curves({CoreUtils.bag_of(mv_goal).fcurves.new('["poleVector"]', index=0): mv_swing})
    mv_chain = [f"/mv_rig/{name}" for name in mv_solved]
    mv_ref = {"kind": "axis", "vector": [{"keys": mv_swing.to_dict()}, {"plug": "/mv_dial.side"}, {"plug": f"{mv_chain[0]}.translate.x"}]}
    mv_record = {
        "id": "mv",
        "shape": "transform",
        "op": "ik",
        "target": {"chain": mv_chain, "channels": ["rotate"]},
        "sources": [{"id": "/mv_goal", "role": "goal"}],
        "params": {"solver": "rotate_plane", "twist": 0.0, "pole_ref": mv_ref, "tip": [0.0, mv_arm.data.bones[mv_solved[-1]].length, 0.0]},
    }
    mv_graph = {**pv_graph, "nodes": [{"id": i} for i in (f"/mv_rig/{mv_base}", *mv_chain, "/mv_goal", "/mv_dial")], "records": [mv_record]}

    def mv_given():
        return [fc.mute for fc in AnimUtils.get_fcurves(mv_goal) if "poleVector" in fc.data_path]

    mv_builder = RigGraphBuilder()
    mv_res, mv_states = mv_builder.build(mv_graph, [mv_arm, mv_goal, mv_dial]), [mv_given()]
    (mv_pole,) = [con.pole_target for bone in mv_arm.pose.bones for con in bone.constraints if con.type == "IK"] or [None]
    mv_off = []
    for frame in (1, 6, 11):
        bpy.context.scene.frame_set(frame)
        head, knee = (mv_arm.matrix_world @ mv_arm.pose.bones[name].head for name in mv_solved[:2])
        line = (mv_goal.matrix_world.translation - head).normalized()
        off, held = (way - line * line.dot(way) for way in (knee - head, Vector((mv_swing.evaluate(frame), 1.5, 0.0))))
        mv_off.append(round(math.degrees(off.angle(held)), 3))
    check(
        "a direction that moves holds the plane its chain bends in at each frame",
        mv_res["built"] == ["mv"] and RigVerify.worst(mv_off) < 0.05,
        f"off by {mv_off} degrees, report={mv_res['report']}",
    )
    mv_curves = [(fc.data_path, fc.array_index, [tuple(key.co) for key in fc.keyframe_points]) for fc in AnimUtils.get_fcurves(mv_pole)]
    mv_reads = {fc.array_index: [(var.type, var.targets[0].data_path) for var in fc.driver.variables] for fc in mv_pole.animation_data.drivers}
    check(
        "its pole's own location is what is keyed and driven, a pole a person can pick",
        mv_curves == [("location", 0, [(1.0, 0.0), (11.0, -3.0)])]
        and not any(mv_pole.lock_location)
        and mv_reads == {1: [("SINGLE_PROP", '["side"]')], 2: [("SINGLE_PROP", f'pose.bones["{mv_solved[0]}"].location[0]')]},
        f"curves={mv_curves} drivers={mv_reads}",
    )
    bpy.context.scene.frame_set(1)
    (mv_read,) = RigGraphExtractor().extract([mv_arm, mv_goal, mv_dial])["records"]
    mv_across, mv_up, _along = (mv_read["params"].get("pole_ref") or {}).get("vector") or (None, None, None)
    check(
        "and is read back so, number by number",
        mv_up == {"plug": "/mv_dial.side"} and [round(mv_swing.evaluate(at) - ptk.KeyCurve.from_dict(mv_across["keys"]).evaluate(at), 6) for at in (1, 4, 8, 11)] == [0.0] * 4,
        f"read={mv_read}",
    )
    mv_pole.constraints.new("LIMIT_LOCATION")
    (mv_read,) = RigGraphExtractor().extract([mv_arm, mv_goal, mv_dial])["records"]
    check("a pole a person constrains is one of its own, no direction", "pole_ref" not in mv_read["params"], f"read={mv_read}")
    mv_pole.constraints.clear()
    mv_builder.remove("mv")
    mv_states.append(mv_given())
    mv_twice = {**mv_ref, "vector": [mv_ref["vector"][0], {"keys": mv_swing.to_dict()}, 1.0]}
    mv_res = mv_builder.build({**mv_graph, "records": [{**mv_record, "params": {**mv_record["params"], "pole_ref": mv_twice}}]}, [mv_arm, mv_goal, mv_dial])
    mv_builder.remove("mv")
    mv_left = [obj.name for obj in bpy.data.objects if obj.name.startswith(f"{mv_solved[0]}.pole")]
    check("two numbers of one that are keyed are taken back too, each by itself", mv_res["built"] == ["mv"] and mv_left == [] and mv_given() == [False], (mv_res["report"], mv_left, mv_given()))
    mv_builder.build(mv_graph, [mv_arm, mv_goal, mv_dial])
    mv_builder.commit("mv")
    mv_states.append(mv_given())
    check("the keys the handle arrived with are muted, back where it is taken back, and gone once it holds", mv_states == [[True], [False], []], mv_states)

    # ---- a chain made in Blender comes back as it was made ------------------------
    # Blender's IK starts from each bone's own channels and Maya's from each joint's
    # preferred angle, so the two are one fact: a joint under a handle states the pose its
    # solver left (``rotate``) and the one a person gave it (``preferred_angle``), and the
    # bone takes the second. Landed with the first, a chain made in Blender came back
    # bent from another start (its knee 2 to 3 cm off at each frame). The keys a joint
    # arrives with are the build's way back only: taken away once the IK holds, they
    # leave the bone turning as one no key ever touched (a quaternion, for a joint in
    # Maya's own order), where it had kept the Euler order the keys landed in. And bones
    # that already run joint to joint are left as they stand: turned again, each got a
    # helper object that the scene never had. Fixed: 2026-12-19

    pik = RigUtils.create_armature("pik_rig", collection=coll)
    bpy.context.view_layer.objects.active = pik
    with RigUtils._active_mode(pik, "EDIT"):
        above = None
        for name, head, tail in (("pk0", (0.0, 0.0, 2.0), (0.0, 0.2, 1.0)), ("pk1", (0.0, 0.2, 1.0), (0.0, 0.0, 0.0))):
            bone = pik.data.edit_bones.new(name)
            bone.head, bone.tail, bone.roll = head, tail, 0.0
            bone.parent, above = above, bone
            bone.use_connect = above is not None and bone.parent is not None
    pk_goal = bpy.data.objects.new("pk_goal", None)
    coll.objects.link(pk_goal)
    for frame, where in zip((1, 2, 3), ((0.0, 0.0, 0.0), (0.4, 0.5, 0.3), (-0.2, 0.3, 0.1))):
        pk_goal.location = where
        pk_goal.keyframe_insert("location", frame=frame)
    scene.frame_set(1)
    pk_tip = [100.0 * v for v in pik.data.bones["pk1"].matrix_local.inverted() @ Vector((0.0, 0.0, 0.0))]

    def pk_basis(_bone, degrees):
        """The channels a bone holds where its joint is turned *degrees*: its own axes
        here, where no arrival pointed it (a bone built on stands as its joint does)."""
        return Euler([math.radians(v) for v in degrees], "XYZ").to_quaternion()

    pk_said = {"pk0": ((-0.84, 16.2, -6.2), (0.0, 5.0, 0.0)), "pk1": ((0.0, -14.4, 0.0), (0.0, -3.0, 0.0))}
    for name, (solved, _preferred) in pk_said.items():  # as it lands: what the solver left, keyed
        pik.pose.bones[name].rotation_mode = "YXZ"  # a keyed joint's bone: its joint's xyz
        pik.pose.bones[name].rotation_euler = pk_basis(name, solved).to_euler("YXZ")
        pik.pose.bones[name].keyframe_insert("rotation_euler", frame=1)
    pk_rest = {name: pik.data.bones[name].matrix_local.copy() for name in pk_said}
    pk_before = {o.name for o in bpy.data.objects}
    pk_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [
            {"id": "/pk0", "kind": "joint", "rest": {"rotate": list(pk_said["pk0"][0]), "rotate_order": "xyz", "preferred_angle": list(pk_said["pk0"][1])}},
            {"id": "/pk0/pk1", "kind": "joint", "rest": {"rotate": list(pk_said["pk1"][0]), "rotate_order": "xyz", "preferred_angle": list(pk_said["pk1"][1])}},
            {"id": "/pk_goal"},
        ],
        "records": [
            {
                "id": "p_ik",
                "shape": "transform",
                "op": "ik",
                "target": {"chain": ["/pk0", "/pk0/pk1"], "channels": ["rotate"]},
                "sources": [{"id": "/pk_goal", "role": "goal"}],
                "params": {"solver": "single_chain", "twist": 0.0, "tip": pk_tip},
            },
        ],
    }
    pk_builder = RigGraphBuilder()
    pres = pk_builder.build(pk_graph, [pik, pk_goal])
    pfailed = {e["record"]: e["detail"] for e in pres["report"] if e.get("kind") in ("failed", "refused", "malformed")}
    pk_builder.commit("p_ik")  # the IK holds: the keys it arrived with are gone
    pk_modes = {name: pik.pose.bones[name].rotation_mode for name in pk_said}
    pk_off = RigVerify.worst(
        pik.pose.bones[name].rotation_quaternion.rotation_difference(pk_basis(name, preferred)).angle
        for name, (_solved, preferred) in pk_said.items()
    )
    check(
        "a bone an IK turns takes the pose its joint prefers, not the one the solver left",
        not pfailed and "p_ik" in pres["built"] and pk_off < 1e-5,
        f"failed={pfailed} built={pres['built']} off by {pk_off:.2e} rad",
    )
    check(
        "and, its keys taken away, it turns as a bone no key ever touched",
        set(pk_modes.values()) == {"QUATERNION"} and not [fc for fc in AnimUtils.get_fcurves(pik) if "rotation" in fc.data_path],
        f"modes={pk_modes}",
    )
    pk_action = getattr(pik.animation_data, "action", None)
    check(
        "and the action that held those keys alone is gone with them",
        pk_action is None,
        f"action={pk_action and pk_action.name}",
    )
    pk_new = sorted({o.name for o in bpy.data.objects} - pk_before)
    pk_moved = RigVerify.worst((pik.data.bones[name].matrix_local - rest).to_3x3().col[0].length for name, rest in pk_rest.items())
    check(
        "and bones that already run joint to joint stand as they stood, with no helper made of them",
        not pk_new and pk_moved == 0.0 and not any(pik.pose.bones[n].lock_ik_x or pik.pose.bones[n].lock_ik_y or pik.pose.bones[n].lock_ik_z for n in pk_said),
        f"new objects {pk_new}, rest moved by {pk_moved:.2e}",
    )

    # ---- a root made in Blender is driven on the channel it was driven on ----------
    # A root from Maya stands up in its delta rotation, its channels its node's own. One
    # made in Blender is stated in Maya turned back by its rotate axis, so it lands with
    # no delta and each of its node's axes on one of its own: Maya's Z is its Y, the
    # other way round. Its driver was built as a Maya root's is: the up axis moved into
    # a delta, the mode and the driven channel changed (a gear driven about Y came back
    # driven about Z, in XZY). Fixed: 2026-12-19
    bm_gear, bm_dial = bpy.data.objects.new("bm_gear", None), bpy.data.objects.new("bm_dial", None)
    for made in (bm_gear, bm_dial):
        coll.objects.link(made)
    bm_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "angular_unit": "deg", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [
            {"id": "/bm_gear", "rest": {"rotate": [0.0, 0.0, 0.0], "rotate_order": "xzy", "rotate_axis": [-90.0, 0.0, 0.0]}},
            {"id": "/bm_dial", "rest": {"rotate": [0.0, 0.0, 0.0], "rotate_order": "xzy", "rotate_axis": [-90.0, 0.0, 0.0]}},
        ],
        "records": [
            {
                "id": "bm_turn",
                "shape": "channel",
                "op": "linear",
                "target": "/bm_gear.rotate.z",
                "sources": [{"plug": "/bm_dial.translate.x", "role": "a"}],
                "params": {"scale": 1.5, "offset": 0.0},
            },
        ],
    }
    bm_res = RigGraphBuilder().build(bm_graph, [bm_gear, bm_dial])
    bm_dial.location.x = 0.2  # 20 cm: 30 degrees about Maya's Z, which is its Y the other way round
    bpy.context.view_layer.update()
    bm_driven = [(fc.data_path, fc.array_index) for fc in bm_gear.animation_data.drivers] if bm_gear.animation_data else []
    check(
        "a root made in Blender is driven on the channel its node's lies along, standing as it stood",
        "bm_turn" in bm_res["built"]
        and bm_driven == [("rotation_euler", 1)]
        and bm_gear.rotation_mode == "XYZ"
        and RigVerify.worst(abs(v) for v in bm_gear.delta_rotation_euler) < 1e-9
        and abs(bm_gear.rotation_euler[1] + math.radians(30.0)) < 1e-5,
        f"built={bm_res['built']} driven={bm_driven} mode={bm_gear.rotation_mode} "
        f"delta={tuple(bm_gear.delta_rotation_euler)} turn={tuple(bm_gear.rotation_euler)} "
        f"report={[e for e in bm_res['report'] if e.get('kind') != 'native']}",
    )

    # ---- a space that holds the frame itself is read as it is ----------------------
    # Maya holds a node on its target through an offset; a Blender constraint reads its
    # target. Where no offset stands between the two (none said, or one that measures
    # nothing) the constraint is on the space itself, as one made in Blender is: a helper
    # between them was an object more in a scene that came from Blender and went back.
    dr = {}
    for name, at, turn in (
        ("dr_lead", (1.0, 2.0, 0.5), (0.2, 0.3, 0.4)),
        ("dr_loc", (1.0, 2.0, 0.5), (0.0, 0.0, 0.0)),
        ("dr_rot", (3.0, 0.0, 0.0), (0.2, 0.3, 0.4)),
        ("dr_off", (2.0, 2.0, 0.5), (0.0, 0.0, 0.0)),
        ("dr_top", (2.0, 3.0, 0.5), (0.3, 0.0, 0.1)),
        ("dr_grp", (0.5, 0.0, 0.0), (0.0, 0.0, 0.7)),
        ("dr_low", (2.0, 4.0, 0.5), (0.0, 0.2, 0.0)),
        ("dr_same", (4.0, 1.0, 0.0), (0.1, 0.0, 0.0)),
        ("dr_under", (4.0, 2.0, 0.0), (0.0, 0.1, 0.0)),
        ("dr_big", (0.0, 1.0, 0.0), (0.0, 0.0, 0.0)),
        ("dr_high", (0.0, 3.0, 0.0), (0.0, 0.0, 0.3)),
        ("dr_deep", (1.0, 3.0, 0.0), (0.0, 0.3, 0.0)),
    ):
        dr[name] = bpy.data.objects.new(name, None)
        coll.objects.link(dr[name])
        dr[name].location, dr[name].rotation_euler = at, turn
    dr["dr_low"].parent = dr["dr_under"].parent = dr["dr_deep"].parent = dr["dr_grp"]
    for frame, size in ((1, 1.0), (3, 2.0)):
        dr["dr_big"].scale = (size,) * 3
        dr["dr_big"].keyframe_insert("scale", frame=frame)
    for frame, where in zip((1, 2, 3), ((1.0, 2.0, 0.5), (1.5, 1.0, 1.0), (0.0, 2.5, 0.2))):
        dr["dr_lead"].location = where
        dr["dr_lead"].rotation_euler = (0.2 * frame, 0.3, 0.4 * frame)
        dr["dr_lead"].keyframe_insert("location", frame=frame)
        dr["dr_lead"].keyframe_insert("rotation_euler", frame=frame)
    scene.frame_set(1)
    rode = {name: dr["dr_lead"].matrix_world.inverted() @ dr[name].matrix_world for name in ("dr_top", "dr_low")}
    swells = {name: dr["dr_big"].matrix_world.inverted() @ dr[name].matrix_world for name in ("dr_high", "dr_deep")}

    under = ("dr_low", "dr_under", "dr_deep")

    def held(target, channels, space="dr_lead", **params):
        return {
            "id": f"d_{target[3:]}",
            "shape": "transform",
            "op": "blend",
            "target": {"id": f"/dr_grp/{target}" if target in under else f"/{target}", "channels": channels},
            "sources": [{"id": f"/{space}", "role": "space", "weight": 1.0}],
            "params": params,
        }

    direct_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": f"/dr_grp/{name}" if name in under else f"/{name}"} for name in dr],
        "records": [
            held("dr_loc", ["translate"], compose="independent", maintain_offset=False),
            held("dr_rot", ["rotate"], compose="independent", maintain_offset=True),
            held("dr_off", ["translate"], compose="independent", maintain_offset=True),
            held("dr_top", ["translate", "rotate"], compose="matrix", maintain_offset=True),
            held("dr_low", ["translate", "rotate"], compose="matrix", maintain_offset=True),
            held("dr_same", ["translate", "rotate"], compose="matrix", maintain_offset=False),
            held("dr_under", ["translate", "rotate"], compose="matrix", maintain_offset=False),
            held("dr_high", ["translate", "rotate"], space="dr_big", compose="matrix", maintain_offset=True),
            held("dr_deep", ["translate", "rotate"], space="dr_big", compose="matrix", maintain_offset=True),
        ],
    }
    dres = RigGraphBuilder().build(direct_graph, list(dr.values()))
    dfailed = {e["record"]: e["detail"] for e in dres["report"] if e.get("kind") in ("failed", "refused", "malformed")}
    reads = {
        name: [(c.type, c.target.name if c.target else None, getattr(c, "use_offset", None), getattr(c, "mix_mode", None)) for c in dr[name].constraints]
        for name in dr
    }
    spaces = sorted(o.name for o in bpy.data.objects if o.get("rig_graph") == "space" and o.name.startswith("dr_"))
    check(
        "a constraint whose space holds the frame itself reads the space as one made here does, with no helper",
        not dfailed
        and reads["dr_loc"] == [("COPY_LOCATION", "dr_lead", False, None)]
        and reads["dr_rot"] == [("COPY_ROTATION", "dr_lead", False, "REPLACE")]
        and [made[:2] for made in reads["dr_off"]] == [("COPY_LOCATION", "dr_off.space")],
        f"failed={dfailed} reads={reads} helpers={spaces}",
    )
    # A parent constraint of a node at the top is Blender's Child Of: the space's whole
    # frame through an inverse that holds it where it stood, its own channels (a hand)
    # still moving it. Under a parent a Child Of rides that parent's motion twice, so
    # there the helper holds the offset.
    slip = 0.0
    for frame in (1, 2, 3, 2):
        scene.frame_set(frame)
        for name, offset in rode.items():
            slip = max(slip, RigVerify.worst((dr[name].matrix_world.col[i] - (dr["dr_lead"].matrix_world @ offset).col[i]).length for i in range(4)))
    scene.frame_set(1)
    check(
        "a parent constraint is a Child Of at the top and a helper's copies under a parent, each riding its space",
        [made[:2] for made in reads["dr_top"]] == [("CHILD_OF", "dr_lead")]
        and {made[1] for made in reads["dr_low"]} == {"dr_low.space"}
        and spaces == ["dr_deep.space", "dr_high.space", "dr_low.space", "dr_off.space", "dr_under.space"]
        and slip < 1e-5,
        f"reads={reads} helpers={spaces} slip={slip:.2e}",
    )
    # Bug/Fixed 2026-12-22: a Child Of hands its target's size on, and Maya's parent
    # constraint sizes nothing: a node at the top grew with a space keyed to grow. Its
    # offset is still carried through that size, as Maya's is.
    scene.frame_set(3)
    grown = {
        name: (
            (dr[name].matrix_world.translation - (dr["dr_big"].matrix_world @ offset).translation).length,
            RigVerify.worst(abs(size - 1.0) for size in dr[name].matrix_world.to_scale()),
        )
        for name, offset in swells.items()
    }
    scene.frame_set(1)
    check(
        "a space keyed to grow carries what it holds and gives it no size, at the top and under a parent",
        all(RigVerify.worst(off) < 1e-5 for off in grown.values()) and [made[0] for made in reads["dr_high"]] == ["COPY_LOCATION", "COPY_ROTATION"],
        f"off={grown} reads={reads['dr_high']}",
    )
    dread = {r["target"]["id"].rsplit("/", 1)[-1]: r for r in RigGraphExtractor().extract(list(dr.values()))["records"] if r["op"] == "blend"}
    check(
        "and each is read back on that space, an offset said only where one stands",
        {i: (r["sources"][0]["id"], r["target"]["channels"], bool(r["params"].get("maintain_offset"))) for i, r in dread.items()}
        == {
            "dr_loc": ("/dr_lead", ["translate"], False),
            "dr_rot": ("/dr_lead", ["rotate"], False),
            "dr_off": ("/dr_lead", ["translate"], True),
            "dr_top": ("/dr_lead", ["translate", "rotate"], True),
            "dr_low": ("/dr_lead", ["translate", "rotate"], True),
            # 2026-12-19: one that stands as its space does holds none, whatever form says
            # it: read as held, the writer measured it again, in a pose its own solvers
            # made (a hose's 23 tweak groups each returned a solver's residual off).
            "dr_same": ("/dr_lead", ["translate", "rotate"], False),
            "dr_under": ("/dr_lead", ["translate", "rotate"], False),
            "dr_high": ("/dr_big", ["translate", "rotate"], True),
            "dr_deep": ("/dr_big", ["translate", "rotate"], True),
        },
        f"read={[(i, r['sources'], r['target'], r['params']) for i, r in dread.items()]}",
    )
    # 2026-12-19: the offset itself is read off what the scene stores and stated with its
    # source, so a writer writes it as held: measured again from where the two stand it
    # took a pose's error with it, and a floor under that error took a real 0.003 cm.
    stated = {i: r["sources"][0].get("offset") for i, r in dread.items()}
    wants = {name: (list(rode[name].to_translation()), list(rode[name].to_euler("XYZ"))) for name in ("dr_top", "dr_low")}
    wants["dr_off"] = ((1.0, 0.0, 0.0), (0.0, 0.0, 0.0))  # a place alone, along the axes it hangs in
    check(
        "an offset a space holds is stated as the scene stores it, none left out",
        all(
            stated[name] is not None
            and RigVerify.worst(abs(a - b) for a, b in zip(stated[name].get("translate", (0.0, 0.0, 0.0)), wants[name][0])) < 1e-5
            and RigVerify.worst(abs(a - b) for a, b in zip(stated[name].get("rotate", (0.0, 0.0, 0.0)), wants[name][1])) < 1e-5
            for name in wants
        )
        and all(stated[name] is None for name in ("dr_loc", "dr_rot", "dr_same", "dr_under")),
        f"stated={stated} wants={wants}",
    )
    # 2026-12-19: the turn is read off the frame's own numbers in double precision. Read
    # through the app's single-precision quaternion a quarter turn was stated 1e-7 rad
    # off, and a constraint Maya held at no offset returned 5e-6 degrees off it.
    from mathutils import Matrix as _Frame

    quarters = {
        name: RigGraphExtractor._stated(_Frame(rows).to_4x4()).get("rotate", ())
        for name, rows in {
            "z": ((0.0, 1.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
            "xy": ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
            "sized": ((0.0, 0.0, 0.01), (0.01, 0.0, 0.0), (0.0, 0.01, 0.0)),
        }.items()
    }
    off = RigVerify.worst([abs(v / (math.pi / 2) - round(v / (math.pi / 2))) for turn in quarters.values() for v in turn] or [1.0])
    check(
        "a swap of axes a space holds is stated as the quarter turns it is, whatever its size",
        all(len(turn) == 3 and any(turn) for turn in quarters.values()) and off < 1e-12,
        f"stated={quarters} off={off:.2e}",
    )

    # ---- an aim with no up turns the short way from the node's own zero ------------
    # Maya's aim with no up reference is the least turn from the node at no rotation. At
    # the top that is whatever its Delta Rotation leaves it at: the up-axis turn on a node
    # that came from Maya, nothing on one made here (it returned through Maya with none).
    dt_goal = bpy.data.objects.new("dt_goal", None)
    coll.objects.link(dt_goal)
    for frame, where in zip((1, 2, 3), ((2.0, 1.0, 0.5), (1.0, 2.0, 1.5), (-1.0, 1.5, 2.0))):
        dt_goal.location = where
        dt_goal.keyframe_insert("location", frame=frame)
    eyes = {}
    for name, delta in (("dt_made", (0.0, 0.0, 0.0)), ("dt_from", (math.radians(90.0), 0.0, 0.0))):
        eyes[name] = bpy.data.objects.new(name, None)
        coll.objects.link(eyes[name])
        eyes[name].delta_rotation_euler = delta
    scene.frame_set(1)
    aim_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": f"/{name}"} for name in ("dt_goal", *eyes)],
        "records": [
            {
                "id": f"a_{name}",
                "shape": "transform",
                "op": "aim",
                "target": {"id": f"/{name}", "channels": ["rotate"]},
                "sources": [{"id": "/dt_goal", "role": "target", "weight": 1.0}],
                "params": {"aim_axis": [0.0, 1.0, 0.0]},
            }
            for name in eyes
        ],
    }
    ares = RigGraphBuilder().build(aim_graph, [dt_goal, *eyes.values()])
    afailed = {e["record"]: e["detail"] for e in ares["report"] if e.get("kind") in ("failed", "refused", "malformed")}
    off = {name: 0.0 for name in eyes}
    for frame in (1, 2, 3):
        scene.frame_set(frame)
        for name, eye in eyes.items():
            zero = eye.delta_rotation_euler.to_matrix()
            way = (dt_goal.matrix_world.translation - eye.matrix_world.translation).normalized()
            least = (zero @ Vector((0.0, 1.0, 0.0))).rotation_difference(way).to_matrix() @ zero
            off[name] = RigVerify.worst((off[name], *((eye.matrix_world.to_3x3().normalized().col[i] - least.col[i]).length for i in range(3))))
    scene.frame_set(1)
    check(
        "an aim with no up is the least turn from where its Delta Rotation leaves the node",
        not afailed and sorted(ares["built"]) == ["a_dt_from", "a_dt_made"] and RigVerify.worst(off.values()) < 1e-4,
        f"failed={afailed} built={ares['built']} off={ {n: round(v, 5) for n, v in off.items()} } "
        f"made={ {n: [(c.type, getattr(c, 'track_axis', ''), getattr(c, 'owner_space', ''), [round(getattr(c, 'min_' + a, 9.0), 3) for a in 'xyz']) for c in e.constraints] for n, e in eyes.items()} }",
    )

    # ---- a re-pointed bone turned back: keys, riders, and a refusal ---------
    # Blender's FBX importer swaps a joint's axes to point its bone down the
    # chain; the builder turns each bone a record touches back onto its
    # joint's axes before it builds (schema 15.14): the rest turns, each key's
    # channels are relabeled, and an object riding the bone stays put.
    def turned_scene():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        kcoll = bpy.context.scene.collection
        karm = RigUtils.create_armature("kskel", collection=kcoll)
        knames = RigUtils.add_bone_chain(karm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="k")
        for bone in karm.data.bones:  # as the landing says them: ``joint_axes`` below
            NodeUtils.say_joint_turn(bone, NodeUtils.axes_turn("X", "Z"))
        made = {"kskel": karm}
        for name in ("kdriven", "kdriven2", "gauge", "rider"):
            obj = bpy.data.objects.new(name, None)
            kcoll.objects.link(obj)
            made[name] = obj
        made["rider"].parent, made["rider"].parent_type = karm, "BONE"
        made["rider"].parent_bone = knames[1]
        made["rider"].location = (0.3, 0.1, 0.0)
        made["rider"].keyframe_insert("location", frame=1)
        made["rider"].location = (0.5, 0.2, 0.1)
        made["rider"].keyframe_insert("location", frame=10)
        pose = karm.pose.bones[knames[0]]
        pose.rotation_mode = "QUATERNION"
        for frame, euler, loc in ((1, (0.0, 0.0, 0.0), (0, 0, 0)), (10, (0.35, 0.7, -0.2), (0.1, 0.0, 0.2))):
            pose.rotation_quaternion = Euler(euler).to_quaternion()
            pose.location = loc
            pose.keyframe_insert("rotation_quaternion", frame=frame)
            pose.keyframe_insert("location", frame=frame)
        bpy.context.scene.frame_set(1)
        return made, knames

    def turned_graph(knames, also="sized"):
        """Two nodes riding the joints; each joint *also* "sized" by a node, axis by axis, or
        its own turn "read"."""
        ids = ["/kskel/" + "/".join(knames[: i + 1]) for i in range(2)]
        extra = {
            "sized": [
                {
                    "id": f"r_s{n}",
                    "shape": "transform",
                    "op": "blend",
                    "target": {"id": ids[n], "channels": ["scale"]},
                    "sources": [{"id": "/gauge", "role": "space", "weight": 1.0}],
                    "params": {"compose": "matrix", "maintain_offset": False},
                }
                for n in range(2)
            ],
            "read": [
                {
                    "id": f"r_p{n}",
                    "shape": "channel",
                    "op": "linear",
                    "target": f"{target}.scale.x",
                    "sources": [{"plug": f"{ids[n]}.rotate.x", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 1.0},
                }
                for n, target in enumerate(("/kdriven", "/kdriven2"))
            ],
        }
        return ids, {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/kskel"}, {"id": "/kdriven"}, {"id": "/kdriven2"}, {"id": "/gauge"}]
            + [{"id": i, "kind": "joint"} for i in ids],
            "records": [
                {
                    "id": f"r_k{n}",
                    "shape": "transform",
                    "op": "blend",
                    "target": {"id": target, "channels": ["translate", "rotate"]},
                    "sources": [{"id": ids[n], "role": "space", "weight": 1.0}],
                    "params": {"compose": "matrix", "maintain_offset": True},
                }
                for n, target in enumerate(("/kdriven", "/kdriven2"))
            ]
            + extra.get(also, []),
        }

    def joint_axes(arm, name):
        """The joint as Maya holds it: x down the chain (the bone's y)."""
        m = (arm.matrix_world @ arm.pose.bones[name].matrix).to_3x3().normalized()
        return [list(m.col[1]), list(m.col[2]), list(m.col[0])]

    from mathutils import Matrix

    def _near_matrix(a, b):
        return RigVerify.worst((a.col[i] - b.col[i]).length for i in range(4)) < 1e-5

    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kgraph = turned_graph(knames)
    klanding = RigLanding(
        {i: {"1": joint_axes(karm, n)} for i, n in zip(kids, knames)}, source_up_axis="z"
    )
    kwant = {}
    for frame in (1, 5, 10):
        bpy.context.scene.frame_set(frame)
        kwant[frame] = (
            {n: joint_axes(karm, n) for n in knames},
            kmade["rider"].matrix_world.copy(),
        )
    bpy.context.scene.frame_set(1)
    kjoints = joint_frames(karm, knames)
    kres = RigGraphBuilder().build(kgraph, list(kmade.values()), landing=klanding)
    check(
        "a bone turned back says it stands on its joint's own axes, so the joint returns as it was",
        [NodeUtils.joint_axes(karm.data.bones[n]) for n in knames[:2]] == [("Y", "X")] * 2
        and joints_off(kjoints, joint_frames(karm, knames)) < 1e-3,
        f"say={[NodeUtils.joint_axes(karm.data.bones[n]) for n in knames]} "
        f"off={joints_off(kjoints, joint_frames(karm, knames)):.3f}",
    )
    kgap = kride = 0.0
    for frame, (joints, rider) in kwant.items():
        bpy.context.scene.frame_set(frame)
        for n in knames:
            m = (karm.matrix_world @ karm.pose.bones[n].matrix).to_3x3().normalized()
            kgap = max(kgap, RigVerify.worst((m.col[i] - Vector(joints[n][i])).length for i in range(3)))
        kride = max(kride, RigVerify.worst(abs(a - b) for ra, rb in zip(kmade["rider"].matrix_world, rider) for a, b in zip(ra, rb)))
    bpy.context.scene.frame_set(1)
    check(
        "a bone the import re-pointed is turned back onto its joint's axes at every key, "
        "and what rides it stays put",
        sorted(kres["built"]) == ["r_k0", "r_k1", "r_s0", "r_s1"] and kgap < 1e-5 and kride < 1e-5,
        f"built={kres['built']} axes gap={kgap:.2e} rider gap={kride:.2e} edits={kres.get('edits')}",
    )

    # ---- a bone the import pointed down its chain stays so (2026-12-15) ------
    # Turned back onto its joint's axes, a hose's bones pointed across it. One a
    # record only reads, or a matrix places, needs no turning: what reads it
    # reads the joint's frame from a helper.
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kgraph = turned_graph(knames, also="")
    krest = {n: karm.data.bones[n].matrix_local.copy() for n in knames}
    kres = RigGraphBuilder().build(
        kgraph,
        list(kmade.values()),
        landing=RigLanding({i: {"1": joint_axes(karm, n)} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    kstart = kmade["kdriven2"].matrix_world.copy()
    kride = 0.0
    for frame in (1, 5, 10):  # the driven stands on the joint at the start, and rides it whole
        bpy.context.scene.frame_set(frame)
        want = (karm.matrix_world @ karm.pose.bones[knames[1]].matrix) @ krest[knames[1]].inverted() @ kstart
        kride = max(kride, RigVerify.worst((want.col[i] - kmade["kdriven2"].matrix_world.col[i]).length for i in range(4)))
    bpy.context.scene.frame_set(1)
    check(
        "a bone its records only read keeps pointing at its child, and what rides it follows the joint",
        sorted(kres["built"]) == ["r_k0", "r_k1"]
        and not kres["edits"]
        and all(_near_matrix(karm.data.bones[n].matrix_local, krest[n]) for n in knames)
        and kride < 1e-5,
        f"built={kres['built']} edits={kres['edits']} gap={kride:.2e}",
    )
    check(
        "what rides a joint whole reads the bone itself, by no helper",
        bpy.data.objects.get(f"{knames[1]}.frame") is None and [c.subtarget for c in kmade["kdriven2"].constraints] == [knames[1]],
        f"constraints={[(c.type, c.target and c.target.name, getattr(c, 'subtarget', '')) for c in kmade['kdriven2'].constraints]}",
    )

    # A channel of it that is read is read on the axis of the bone it lies along, and as an
    # angle of its joint's own order where the bone holds a quaternion: turned back for it, a
    # rig whose bones drive came home with each of them a quarter turn off (2026-12-24).
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kgraph = turned_graph(knames, also="read")
    krest = {n: karm.data.bones[n].matrix_local.copy() for n in knames}
    karm.pose.bones[knames[1]].rotation_mode = "YZX"  # its joint's xyz
    karm.pose.bones[knames[1]].rotation_euler = (0.3, -0.4, 0.9)
    bpy.context.view_layer.update()
    kres = RigGraphBuilder().build(
        kgraph,
        list(kmade.values()),
        landing=RigLanding({i: {"1": joint_axes(karm, n)} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    kturn, koff, kread = Matrix(((0, 0, 1), (1, 0, 0), (0, 1, 0))), [], []  # the joint's axes in its bone's
    for frame in (1, 5, 10):
        bpy.context.scene.frame_set(frame)
        for n, reader in zip(knames, ("kdriven", "kdriven2")):
            turn = kturn.transposed() @ karm.pose.bones[n].matrix_basis.to_3x3() @ kturn
            kread.append(kmade[reader].scale.x - 1.0)
            koff.append(abs(kread[-1] - math.degrees(turn.to_euler("XYZ").x)))
    bpy.context.scene.frame_set(1)
    check(
        "a joint's own angle is read off a bone that points another way, which stays so",
        sorted(kres["built"]) == ["r_k0", "r_k1", "r_p0", "r_p1"]
        and not kres["edits"]
        and all(_near_matrix(karm.data.bones[n].matrix_local, krest[n]) for n in knames)
        and max(map(abs, kread)) > 10.0
        and RigVerify.worst(koff) < 1e-3,
        f"built={kres['built']} edits={kres['edits']} read={[round(v, 2) for v in kread]} off={[round(v, 3) for v in koff]}",
    )

    # One a constraint places is placed whole, whatever way its bone points: it
    # was turned back, so a chain of constrained joints lay across itself.
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, _plain = turned_graph(knames, also="")
    karm.animation_data_clear()
    for pose in karm.pose.bones:
        pose.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    kfirst = {n: joint_axes(karm, n) for n in knames}
    for name, at in (("kdriven", (0.0, 0.0, 0.0)), ("kdriven2", (0.0, 1.0, 0.0))):
        kmade[name].location = at
        kmade[name].rotation_euler = Matrix(list(zip(*kfirst[knames[0]]))).to_euler()
    kmade["rider"].parent = None
    kmade["rider"].animation_data_clear()
    kmade["rider"].location = (0.4, 1.0, 0.0)
    bpy.context.view_layer.update()
    krest = {n: karm.data.bones[n].matrix_local.copy() for n in knames}

    def kheld(n, maintain, *sources):
        return {
            "id": f"r_c{n}",
            "shape": "transform",
            "op": "blend",
            "target": {"id": kids[n], "channels": ["translate", "rotate"]},
            "sources": [{"id": f"/{s}", "role": "space", "weight": 1.0} for s in sources],
            "params": {"compose": "matrix", "maintain_offset": maintain},
        }

    kres = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/kskel"}, {"id": "/kdriven"}, {"id": "/kdriven2"}, {"id": "/rider"}]
            + [{"id": i, "kind": "joint"} for i in kids],
            "records": [kheld(0, False, "kdriven"), kheld(1, True, "kdriven2", "rider")],
        },
        list(kmade.values()),
        landing=RigLanding({i: {"1": kfirst[n]} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    kturn = Matrix.Rotation(0.6, 4, "X")
    for name in ("kdriven", "kdriven2", "rider"):
        kmade[name].matrix_world = kturn @ kmade[name].matrix_world
    bpy.context.view_layer.update()
    bpy.context.view_layer.update()
    kgap = 0.0
    for n, at in zip(knames, ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0))):
        got = karm.matrix_world @ karm.pose.bones[n].matrix
        kgap = RigVerify.worst((kgap, (got.translation - kturn @ Vector(at)).length))
        for axis, rest in zip(joint_axes(karm, n), kfirst[n]):
            kgap = RigVerify.worst((kgap, (Vector(axis) - kturn.to_3x3() @ Vector(rest)).length))
    check(
        "a joint a constraint places keeps its bone pointing down the chain, and stands as the joint does",
        sorted(kres["built"]) == ["r_c0", "r_c1"]
        and not any("turned back" in edit for edit in kres["edits"])
        and all(_near_matrix(karm.data.bones[n].matrix_local, krest[n]) for n in knames)
        and kgap < 1e-5,
        f"built={kres['built']} edits={kres['edits']} gap={kgap:.2e}",
    )

    # Each channel of a joint is one of its bone's, signed, however the bone
    # points: driven there, an FK chain was turned across itself to be driven.
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, _plain = turned_graph(knames, also="")
    karm.animation_data_clear()
    for pose in karm.pose.bones:
        pose.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    kfirst = {n: joint_axes(karm, n) for n in knames}
    krest = {n: karm.data.bones[n].matrix_local.copy() for n in knames}
    korders = ("xyz", "zxy")  # the second joint turns in an order of its own
    kres = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/kskel"}, {"id": "/kdriven"}, {"id": "/kdriven2"}]
            + [
                {"id": i, "kind": "joint", "rest": {"rotate_order": order}}
                for i, order in zip(kids, korders)
            ],
            "records": [
                {
                    "id": f"r_t{n}{axis}",
                    "shape": "channel",
                    "op": "linear",
                    "target": f"{kids[n]}.rotate.{axis}",
                    "sources": [{"plug": f"/{source}.translate.{axis}", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                }
                for n, source in enumerate(("kdriven", "kdriven2"))
                for axis in "xyz"
            ]
            + [
                {
                    "id": "r_ts",
                    "shape": "channel",
                    "op": "linear",
                    "target": f"{kids[1]}.scale.x",
                    "sources": [{"plug": "/kdriven2.translate.x", "role": "a"}],
                    "params": {"scale": 0.01, "offset": 1.0},
                }
            ],
        },
        list(kmade.values()),
        landing=RigLanding({i: {"1": kfirst[n]} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    kangles = ((20.0, -35.0, 50.0), (40.0, 25.0, -30.0))
    for name, angles in zip(("kdriven", "kdriven2"), kangles):
        kmade[name].location = angles
    bpy.context.view_layer.update()
    bpy.context.view_layer.update()
    kturn = Matrix(((0, 0, 1), (1, 0, 0), (0, 1, 0))).to_4x4()  # the joint's axes in its bone's
    kworld, kabove, kgap = karm.matrix_world.copy(), Matrix.Identity(4), 0.0
    for n, (name, angles, order) in enumerate(zip(knames, kangles, korders)):
        kstood = krest[name] @ kturn  # as the joint stands at rest
        kworld = kworld @ kabove.inverted() @ kstood
        kworld = kworld @ Euler([math.radians(a) for a in angles], order.upper()).to_matrix().to_4x4()
        kwant = kworld @ Matrix.Diagonal((1.4, 1.0, 1.0, 1.0)) if n else kworld
        got = karm.matrix_world @ karm.pose.bones[name].matrix @ kturn
        kgap = max(kgap, RigVerify.worst((got.col[i] - kwant.col[i]).length for i in range(4)))
        kabove = kstood
    check(
        "a joint whose channels are driven keeps its bone pointing down the chain, and turns as the joint does",
        len(kres["built"]) == 7
        and not any("turned back" in edit for edit in kres["edits"])
        and all(_near_matrix(karm.data.bones[n].matrix_local, krest[n]) for n in knames)
        and kgap < 1e-5,
        f"built={kres['built']} edits={kres['edits']} gap={kgap:.2e}",
    )

    def hose():
        """Two joints each placed by a matrix (a world times its parent's
        inverse), stretched along their own X, which runs down the chain; a
        control rides the second. ``(objects, names, graph, landing)``."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        coll = bpy.context.scene.collection
        arm = RigUtils.create_armature("hskel", collection=coll)
        names = RigUtils.add_bone_chain(arm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="h")
        made = {"hskel": arm}
        for name, at in (("h_one", (0.0, 0.0, 0.0)), ("h_two", (0.0, 1.0, 0.0)), ("h_amount", (0, 0, 0)), ("h_ride", (0, 1, 0))):
            made[name] = bpy.data.objects.new(name, None)
            coll.objects.link(made[name])
            made[name].location = at
        for name in ("h_one", "h_two"):  # as the joints stand: X down the chain
            made[name].rotation_euler = Matrix(list(zip(*joint_axes(arm, names[0])))).to_euler()
        bpy.context.view_layer.update()
        ids = ["/hskel/" + "/".join(names[: i + 1]) for i in range(2)]
        # each joint's own matrix taken out, so it stands at its lead's: what a rig writes there
        stands = [Matrix.Translation((0.0, float(n), 0.0)) @ Matrix(list(zip(*joint_axes(arm, names[0])))).to_4x4() for n in range(2)]
        owns = [stands[0], stands[0].inverted() @ stands[1]]

        def placed(n, source):
            sources = [{"id": f"/{source}", "role": "a"}]
            expr = "k0 * a"
            if n:
                sources.append({"id": ids[0], "role": "b"})
                expr = "k0 * a * inverse(b)"
            return {
                "id": f"r_h{n}",
                "shape": "transform",
                "op": "matrix",
                "target": {"id": ids[n], "channels": ["offset_parent"]},
                "sources": sources,
                "params": {"expr": expr, "constants": [[v for row in owns[n].inverted().transposed() for v in row]]},
                **({"name": "h_two_MMX"} if n else {}),
            }

        graph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": f"/{n}"} for n in made] + [{"id": i, "kind": "joint"} for i in ids],
            "records": [
                placed(0, "h_one"),
                placed(1, "h_two"),
                {
                    "id": "r_hs",
                    "shape": "channel",
                    "op": "linear",
                    "target": f"{ids[1]}.scale.x",
                    "sources": [{"plug": "/h_amount.translate.x", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 1.0},
                },
                {
                    "id": "r_hr",
                    "shape": "transform",
                    "op": "blend",
                    "target": {"id": "/h_ride", "channels": ["translate", "rotate"]},
                    "sources": [{"id": ids[1], "role": "space", "weight": 1.0}],
                    "params": {"compose": "matrix", "maintain_offset": False},
                },
            ],
        }
        landing = RigLanding({i: {"1": joint_axes(arm, n)} for i, n in zip(ids, names)}, source_up_axis="z")
        return made, names, graph, landing

    hmade, hnames, hgraph, hlanding = hose()
    harm = hmade["hskel"]
    hres = RigGraphBuilder().build(hgraph, list(hmade.values()), landing=hlanding)
    hmade["h_amount"].location.x = 1.0
    hmade["h_two"].location = (0.2, 1.4, 0.3)
    hmade["h_two"].rotation_euler.rotate_axis("Z", 0.6)
    bpy.context.view_layer.update()
    bpy.context.view_layer.update()
    hwant = hmade["h_two"].matrix_world
    hgot = harm.matrix_world @ harm.pose.bones[hnames[1]].matrix
    hoff = RigVerify.worst((
        (hgot.translation - hwant.translation).length,
        (hgot.col[1].xyz - hwant.col[0].xyz * 2.0).length,  # the bone's Y: the joint's X, stretched
        (hgot.col[2].xyz - hwant.col[1].xyz).length,
        (hmade["h_ride"].matrix_world.to_3x3().normalized().col[0] - hwant.col[0].xyz).length,
    ))
    check(
        "a joint a matrix places keeps its bone pointing down the chain, stretched along it, and is read as the joint",
        sorted(hres["built"]) == ["r_h0", "r_h1", "r_hr", "r_hs"]
        and not any("turned back" in edit for edit in hres["edits"])
        and hoff < 1e-5,
        f"built={hres['built']} edits={hres['edits']} off={hoff:.2e} "
        f"failed={[e for e in hres['report'] if e.get('kind') == 'failed']}",
    )

    hcons = [c for c in harm.pose.bones[hnames[1]].constraints if c.type == "CHILD_OF"]
    check(
        "a joint a matrix places in its parent's stead is one Child Of on its bone, named as its network, no helper",
        [(c.name, c.owner_space, c.target_space, c.target and c.target.name) for c in hcons]
        == [("h_two_MMX", "LOCAL", "WORLD", "h_two")]
        and not [o.name for o in bpy.data.objects if o.name in {hnames[1] + s for s in (".offset", ".orient", ".local", ".bone")}],
        f"{[(c.name, c.owner_space, c.target and c.target.name) for c in harm.pose.bones[hnames[1]].constraints]} "
        f"helpers={[o.name for o in bpy.data.objects if o.name.startswith(hnames[1] + '.')]}",
    )

    # Bug/Fixed 2026-12-22: a node a matrix places lands by its own channels, and its
    # keys play beneath the matrix as Maya's do, a bone's and an object's alike. They
    # were silenced (the landing keyed all it stood at), and the matrix measured from
    # where the node stood, so its own motion was lost and its channels came home changed.
    def keyed(owner, path, rows):
        for frame, value in rows:
            setattr(owner, path, value)
            owner.keyframe_insert(path, frame=frame)

    def flown(lead):
        keyed(lead, "location", [(1, tuple(lead.location)), (10, (0.2, 1.4, 0.3))])
        keyed(lead, "rotation_euler", [(1, tuple(lead.rotation_euler)), (10, (0.3, -0.2, 0.9))])

    bmade, bnames, bgraph, blanding = hose()
    barm, bbone = bmade["hskel"], None
    bgraph["records"] = [r for r in bgraph["records"] if r["id"] == "r_h1"]
    flown(bmade["h_two"])
    bbone = barm.pose.bones[bnames[1]]
    bbone.rotation_mode = "QUATERNION"
    keyed(bbone, "location", [(1, (0.0, 0.0, 0.0)), (10, (0.3, 0.0, 0.2))])
    keyed(bbone, "rotation_quaternion", [(1, (1.0, 0.0, 0.0, 0.0)), (10, (0.9, 0.3, 0.1, 0.0))])
    keyed(bbone, "scale", [(1, (1.0, 1.0, 1.0)), (10, (1.5, 1.2, 0.8))])
    scene = bpy.context.scene
    scene.frame_set(1)
    bstart = (barm.matrix_world @ bbone.matrix).copy()
    blead = bmade["h_two"].matrix_world.copy()
    bres = RigGraphBuilder().build(bgraph, list(bmade.values()), landing=blanding)
    scene.frame_set(10)
    bwant = bmade["h_two"].matrix_world @ blead.inverted() @ bstart @ bbone.matrix_basis
    bgot = barm.matrix_world @ bbone.matrix
    bgap = RigVerify.worst((bgot.col[i] - bwant.col[i]).length for i in range(4))

    omade = {n: bpy.data.objects.new(n, None) for n in ("oholder", "olead", "oboxed")}
    for o in omade.values():
        scene.collection.objects.link(o)
    omade["oboxed"].parent = omade["oholder"]
    omade["oholder"].location, omade["olead"].location = (0.0, 5.0, 0.0), (3.0, 0.0, 0.0)
    omade["oboxed"].location = (1.0, 2.0, 0.0)
    scene.frame_set(1)
    flown(omade["olead"])
    keyed(omade["oboxed"], "location", [(1, (1.0, 2.0, 0.0)), (10, (2.0, 1.0, 0.5))])
    keyed(omade["oboxed"], "rotation_euler", [(1, (0.0, 0.0, 0.0)), (10, (0.0, 0.4, 0.0))])
    scene.frame_set(1)
    ograph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/oholder"}, {"id": "/olead"}, {"id": "/oholder/oboxed"}],
        "records": [
            {
                "id": "r_o",
                "shape": "transform",
                "op": "matrix",
                "name": "oboxed_MMX",
                "target": {"id": "/oholder/oboxed", "channels": ["offset_parent"]},
                "sources": [{"id": "/olead", "role": "a"}, {"id": "/oholder", "role": "b"}],
                "params": {"expr": "k0 * a * inverse(b)", "constants": [[1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 2.0, 0, 0, 1.0]]},
            }
        ],
    }
    ores = RigGraphBuilder().build(ograph, list(omade.values()))
    scene.frame_set(10)
    owant = omade["olead"].matrix_world @ Matrix.Translation((2.0, 0.0, 0.0)) @ omade["oboxed"].matrix_basis
    ogap = RigVerify.worst((omade["oboxed"].matrix_world.col[i] - owant.col[i]).length for i in range(4))
    ocons = [c.type for c in omade["oboxed"].constraints]
    plays = abs(bbone.location.x - 0.3) < 1e-6 and abs(omade["oboxed"].location.x - 2.0) < 1e-6
    check(
        "a node a matrix places plays its own keys beneath it, bone and object alike",
        plays and bres["built"] == ["r_h1"] and bgap < 1e-5 and ores["built"] == ["r_o"] and ocons == ["CHILD_OF"] and ogap < 1e-5,
        f"bone built={bres['built']} gap={bgap:.2e} object built={ores['built']} cons={ocons} gap={ogap:.2e} "
        f"failed={[e for e in bres['report'] + ores['report'] if e.get('kind') != 'built']}",
    )

    # A bone turned back for a record that does not stay points again: its bake
    # is all that plays, and nothing reads the joint's axes.
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kgraph = turned_graph(knames)
    kbuild = RigGraphBuilder()
    kwant = {}
    for frame in (1, 5, 10):
        bpy.context.scene.frame_set(frame)
        kwant[frame] = {n: (karm.matrix_world @ karm.pose.bones[n].matrix).copy() for n in knames}
    bpy.context.scene.frame_set(1)
    kglued = {n: karm.data.bones[n].use_connect for n in knames}
    kres = kbuild.build(
        kgraph,
        list(kmade.values()),
        landing=RigLanding({i: {"1": joint_axes(karm, n)} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    kturned = list(kres["edits"])
    for record_id in ("r_k0", "r_s0"):
        kbuild.remove(record_id)
        kres["built"].remove(record_id)
    kone = kbuild.settle(kres)
    kleft = list(kres["edits"])
    for record_id in ("r_k1", "r_s1"):
        kbuild.remove(record_id)
        kres["built"].remove(record_id)
    kbuild.settle(kres)
    check(
        "a bone pointed again says the axes it said before it was turned back",
        [NodeUtils.joint_axes(karm.data.bones[n]) for n in knames] == [("X", "Z")] * len(knames),
        str([NodeUtils.joint_axes(karm.data.bones[n]) for n in knames]),
    )
    kgap = 0.0
    for frame, want in kwant.items():
        bpy.context.scene.frame_set(frame)
        for n in knames:
            m = karm.matrix_world @ karm.pose.bones[n].matrix
            kgap = max(kgap, RigVerify.worst((m.col[i] - want[n].col[i]).length for i in range(4)))
    check(
        "a bone turned back for records that did not stay points at its child again, keys and all",
        kone == 1
        and kturned[0].startswith("2 bone(s)")
        and kleft[0].startswith("1 bone(s)")
        and not kres["edits"]
        and kgap < 1e-5
        and {n: karm.data.bones[n].use_connect for n in knames} == kglued,
        f"turned={kturned} left={kleft} now={kres['edits']} gap={kgap:.2e} glued={kglued}",
    )
    kmade, knames = turned_scene()
    kids, kgraph = turned_graph(knames, also="read")
    a = math.radians(30.0)
    off = [[math.cos(a), math.sin(a), 0.0], [-math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]]
    kres = RigGraphBuilder().build(
        kgraph,
        list(kmade.values()),
        landing=RigLanding({kids[1]: {"1": off}}, source_up_axis="z"),
    )
    kfailed = {e["record"]: e["detail"]["error"] for e in kres["report"] if e.get("kind") == "failed"}
    check(
        "a node that landed turned off its source's axes refuses the records touching it",
        kres["built"] == ["r_k0", "r_p0"] and "landed turned off" in kfailed.get("r_k1", ""),
        f"built={kres['built']} failed={kfailed}",
    )
    # A number of its own is told on no axes: a rig that set what a docked hose's mesh draws
    # refused the mesh, and the whole rig baked with it (2026-12-22).
    kmade, knames = turned_scene()
    kids, kgraph = turned_graph(knames)
    kbones = kmade["kskel"].pose.bones
    kbones[knames[0]]["dial"], kbones[knames[1]]["glow"] = 2.0, 0.0
    glow = {"id": "r_glow", "shape": "channel", "op": "linear", "target": f"{kids[1]}.glow"}
    glow.update(sources=[{"plug": f"{kids[0]}.dial", "role": "a"}], params={"scale": 1.5, "offset": 0.0})
    kres = RigGraphBuilder().build({**kgraph, "records": [glow]}, list(kmade.values()), landing=RigLanding({kids[1]: {"1": off}}, source_up_axis="z"))
    bpy.context.view_layer.update()
    check(
        "a number of a node's own is driven however the node landed",
        kres["built"] == ["r_glow"] and abs(kbones[knames[1]]["glow"] - 3.0) < 1e-6,
        f"built={kres['built']} glow={kbones[knames[1]]['glow']} report={kres['report']}",
    )

    # ---- show and hide ---------------------------------------------------------
    # Bug 2026-12-15: the source states whether a node is SHOWN and Blender's
    # flags whether an object is HIDDEN, so a driven node stood on screen exactly
    # when its source hid it, and a render, whose flag had no driver, always
    # showed it. Maya reads a number as shown from 0.5 on, either side of zero.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    vmade = {}
    for name in ("vdrv", "vexpr", "vcurve", "vplug", "vread"):
        vmade[name] = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(vmade[name])
    vmade["vdrv"]["amount"] = 0.0
    for frame, hidden in ((1, False), (9, True)):  # the bake the file brought
        for flag in ("hide_viewport", "hide_render"):
            setattr(vmade["vexpr"], flag, hidden)
            vmade["vexpr"].keyframe_insert(flag, frame=frame)

    def channel_rec(rid, op, target, plug, params):
        return {
            "id": rid,
            "shape": "channel",
            "op": op,
            "target": target,
            "sources": [{"plug": plug, "role": "a"}],
            "params": params,
        }

    vgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": f"/{n}"} for n in vmade],
        "records": [
            channel_rec("r_v0", "expr", "/vexpr.visibility", "/vdrv.amount", {"expr": "a < 5"}),
            channel_rec(
                "r_v1",
                "curve",
                "/vcurve.visibility",
                "/vdrv.amount",
                {"points": [[0.0, 1.0, 0.0, 0.0], [5.0, 0.0, 0.0, 0.0], [10.0, 1.0, 0.0, 0.0]], "interp": "bezier"},
            ),
            channel_rec("r_v2", "linear", "/vplug.visibility", "/vdrv.amount", {"scale": 1.0, "offset": -5.0}),
            channel_rec("r_v3", "linear", "/vread.scale.x", "/vexpr.visibility", {"scale": 2.0, "offset": 1.0}),
        ],
    }
    vbuild = RigGraphBuilder()
    vres = vbuild.build(vgraph, list(vmade.values()))
    vwrong = []
    vscale = []
    # {amount: shown} of each, as Maya shows them (measured)
    for amount, shown in (
        (0.0, (True, True, True)),
        (2.4, (True, True, True)),
        (2.6, (True, False, True)),
        (4.9, (True, False, False)),
        (5.0, (False, False, False)),
        (5.4, (False, False, False)),
        (7.4, (False, False, True)),
        (7.6, (False, True, True)),
    ):
        vmade["vdrv"]["amount"] = amount
        vmade["vdrv"].update_tag()
        bpy.context.view_layer.update()
        for name, want in zip(("vexpr", "vcurve", "vplug"), shown):
            got = (not vmade[name].hide_viewport, not vmade[name].hide_render)
            if got != (want, want):
                vwrong.append((name, amount, got, want))
        vscale.append((round(vmade["vread"].scale.x * 100.0, 4), 3.0 if shown[0] else 1.0))  # top level: cm in m
    check(
        "a driven visibility shows the object where its source does, on screen and in a render",
        sorted(vres["built"]) == ["r_v0", "r_v1", "r_v2", "r_v3"] and not vwrong,
        f"built={vres['built']} wrong={vwrong} report={[e for e in vres['report'] if e.get('kind') == 'failed']}",
    )
    check(
        "a visibility another record reads is read as shown",
        all(got == want for got, want in vscale),
        str(vscale),
    )
    vback = {
        r["target"]: r
        for r in RigGraphExtractor().extract()["records"]
        if r["shape"] == "channel" and r["target"].endswith(".visibility")
    }
    check(
        "a built visibility is read back as the source stated it, both flags one record",
        sorted(vback) == ["/vcurve.visibility", "/vexpr.visibility", "/vplug.visibility"]
        and (vback["/vexpr.visibility"]["op"], vback["/vexpr.visibility"]["params"]) == ("expr", {"expr": "a < 5.0"})
        and vback["/vplug.visibility"]["op"] == "linear"
        and vback["/vplug.visibility"]["params"] == {"scale": 1.0, "offset": -5.0}
        and [[round(v, 4) for v in p[:2]] for p in vback["/vcurve.visibility"]["params"]["points"]]
        == [[0.0, 1.0], [5.0, 0.0], [10.0, 1.0]]
        and all(len(r["provenance"]) == 2 for r in vback.values()),
        str(vback),
    )
    vkeys = [fc for fc in AnimUtils.get_fcurves([vmade["vexpr"]]) if fc.data_path.startswith("hide_")]
    vmuted = [fc.mute for fc in vkeys]
    vbuild.remove("r_v0")
    check(
        "a demoted visibility gives both flags back to the keys the file brought",
        vmuted == [True, True]
        and [fc.mute for fc in vkeys] == [False, False]
        and not len(vmade["vexpr"].animation_data.drivers),
        f"muted={vmuted} now={[fc.mute for fc in vkeys]}",
    )

    # ---- what holds a node hides it ---------------------------------------------
    # Bug 2026-12-19: Maya hides a node with all it holds, and Blender hides no child
    # with its parent. A switch that hid a group left every control under it on screen,
    # each keyed "shown" by the landing's sample of the switch, and those keys went
    # back to Maya as keys nobody set (25 on a hose).
    def held_scene():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        made = {}
        for name, parent in (
            ("hsw", None),
            ("htop", None),
            ("hmid", "htop"),
            ("hctl", "hmid"),
            ("hleaf", "hctl"),
            ("hcrv", "htop"),
            ("hown", "htop"),
            ("hkid", "hown"),
            ("hfree", None),
        ):
            made[name] = bpy.data.objects.new(name, None)
            bpy.context.scene.collection.objects.link(made[name])
            if parent:
                made[name].parent = made[parent]
        made["hsw"]["tweaks"], made["hsw"]["controls"], made["hsw"]["amount"] = 1.0, 1.0, 0.0
        sampled, set_by_hand = ((1, False), (24, False)), ((1, False), (12, True))
        for names, steps in ((("htop", "hmid", "hctl", "hleaf", "hcrv"), sampled), (("hown", "hkid"), set_by_hand)):
            for name in names:
                for frame, hidden in steps:
                    for flag in ("hide_viewport", "hide_render"):
                        setattr(made[name], flag, hidden)
                        made[name].keyframe_insert(flag, frame=frame)
        bpy.context.scene.frame_set(1)
        graph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": i} for i in ("/hsw", "/htop", "/htop/hmid", "/htop/hmid/hctl", "/htop/hcrv")],
            "records": [
                channel_rec("r_h0", "linear", "/htop.visibility", "/hsw.tweaks", {"scale": 1.0, "offset": 0.0}),
                channel_rec("r_h1", "linear", "/htop/hmid/hctl.visibility", "/hsw.controls", {"scale": 1.0, "offset": 0.0}),
                channel_rec(
                    "r_h2",
                    "curve",
                    "/htop/hcrv.visibility",
                    "/hsw.amount",
                    {"points": [[0.0, 1.0, 0.0, 0.0], [5.0, 0.0, 0.0, 0.0], [10.0, 1.0, 0.0, 0.0]], "interp": "linear"},
                ),
            ],
        }
        return made, graph

    def hide_keys(obj):
        return [fc for fc in AnimUtils.get_fcurves([obj]) if fc.data_path.startswith("hide_")]

    hmade, hgraph = held_scene()
    hbuild = RigGraphBuilder()
    hres = hbuild.build(hgraph, list(hmade.values()))
    for rid in hres["built"]:
        hbuild.commit(rid)
    hbuild.settle(hres)
    hwrong = []
    hnames = ("htop", "hmid", "hctl", "hleaf", "hcrv", "hown", "hkid", "hfree")
    # {(tweaks, controls, amount): hidden}, as Maya hides them
    for (tweaks, controls, amount), hidden in (
        ((1.0, 1.0, 0.0), ()),
        ((0.0, 1.0, 0.0), ("htop", "hmid", "hctl", "hleaf", "hcrv", "hown", "hkid")),
        ((1.0, 0.0, 0.0), ("hctl", "hleaf")),
        ((1.0, 1.0, 5.0), ("hcrv",)),
        ((0.0, 0.0, 5.0), ("htop", "hmid", "hctl", "hleaf", "hcrv", "hown", "hkid")),
    ):
        hmade["hsw"]["tweaks"], hmade["hsw"]["controls"], hmade["hsw"]["amount"] = tweaks, controls, amount
        hmade["hsw"].update_tag()
        bpy.context.view_layer.update()
        for name in hnames:
            got = (hmade[name].hide_viewport, hmade[name].hide_render)
            if got != (name in hidden,) * 2:
                hwrong.append(((tweaks, controls, amount), name, got))
    check(
        "what a switch hides hides all it holds, on screen and in a render",
        sorted(hres["built"]) == ["r_h0", "r_h1", "r_h2"] and not hwrong,
        f"built={hres['built']} wrong={hwrong} report={[e for e in hres['report'] if e.get('kind') == 'failed']}",
    )
    hkeyed = {name: (len(hide_keys(hmade[name])), [state for _frame, state in NodeSwitches.keys(hmade[name])]) for name in hnames}
    check(
        "the keys a node came with under one a switch hides stand on its own property, and play there",
        hkeyed
        == {**dict.fromkeys(("htop", "hctl", "hcrv", "hfree"), (0, [])), **dict.fromkeys(("hmid", "hleaf"), (0, [1.0, 1.0])), **dict.fromkeys(("hown", "hkid"), (0, [1.0, 0.0]))},
        str(hkeyed),
    )
    hsaid = RigGraphExtractor().extract()
    hback = {r["target"]: r for r in hsaid["records"] if r["shape"] == "channel" and r["target"].endswith(".visibility")}
    check(
        "and is read back as the switches alone: what a node above hides is no record",
        sorted(hback) == ["/htop.visibility", "/htop/hcrv.visibility", "/htop/hmid/hctl.visibility"]
        and [(hback[t]["op"], [s.get("plug") for s in hback[t]["sources"]]) for t in sorted(hback)]
        == [("linear", ["/hsw.tweaks"]), ("curve", ["/hsw.amount"]), ("linear", ["/hsw.controls"])]
        and hback["/htop/hmid/hctl.visibility"]["params"] == {"scale": 1.0, "offset": 0.0}
        and [[round(v, 4) for v in p[:2]] for p in hback["/htop/hcrv.visibility"]["params"]["points"]] == [[0.0, 1.0], [5.0, 0.0], [10.0, 1.0]]
        and not [r for r in hsaid["records"] if r["op"] == "opaque"],
        str([(t, r["op"], r["sources"], r["params"]) for t, r in hback.items()] + [r for r in hsaid["records"] if r["op"] == "opaque"]),
    )
    hmade, hgraph = held_scene()
    for flag in ("hide_viewport", "hide_render"):  # what its switch was sampled at
        setattr(hmade["htop"], flag, True)
        hmade["htop"].keyframe_insert(flag, frame=12)
    hbuild = RigGraphBuilder()
    hres = hbuild.build(hgraph, list(hmade.values()))
    hbuild.remove("r_h0")
    hgiven = {}
    for frame in (1, 12):
        bpy.context.scene.frame_set(frame)
        hgiven[frame] = [name for name in hnames if hmade[name].hide_viewport and hmade[name].hide_render]
    check(
        "a demoted switch gives its node's keys back, which what hangs under it still hides with",
        hgiven == {1: [], 12: ["htop", "hmid", "hctl", "hleaf", "hcrv", "hown", "hkid"]} and [fc.mute for fc in hide_keys(hmade["htop"])] == [False, False],
        f"{hgiven}",
    )

    # A joint hides the joints and the nodes under it, and a rig's own node its joints.
    # A bone shows where a rig is posed by its pose bone's switch (Blender 5: the
    # armature's own is the Edit Mode one), which is the one a driver can hang another on.
    def posed_hidden(armature, name):
        posed = armature.pose.bones[name]
        return posed.hide if hasattr(posed, "hide") else posed.bone.hide

    bpy.ops.wm.read_factory_settings(use_empty=True)
    hrig = RigUtils.create_armature("hrig")
    bpy.context.view_layer.objects.active = hrig
    with RigUtils._active_mode(hrig, "EDIT"):
        hb0 = hrig.data.edit_bones.new("hb0")
        hb0.head, hb0.tail = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
        hb1 = hrig.data.edit_bones.new("hb1")
        hb1.head, hb1.tail, hb1.parent = (0.0, 1.0, 0.0), (0.0, 2.0, 0.0), hb0
    hpin, hsw = bpy.data.objects.new("hpin", None), bpy.data.objects.new("hsw", None)
    for obj in (hpin, hsw):
        bpy.context.collection.objects.link(obj)
    hpin.parent, hpin.parent_type, hpin.parent_bone = hrig, "BONE", "hb1"
    hsw["joints"], hsw["rig"] = 1.0, 1.0
    hjoint = RigGraphBuilder(
        made={"|hrig": ("hrig", ""), "|hrig|hb0": ("hrig", "hb0"), "|hrig|hb0|hb1": ("hrig", "hb1"), "|hrig|hb0|hb1|hpin": ("hpin", ""), "|hsw": ("hsw", "")}
    )
    hjres = hjoint.build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": i} for i in ("/hrig", "/hrig/hb0", "/hrig/hb0/hb1", "/hsw")],
            "records": [
                channel_rec("r_j0", "linear", "/hrig/hb0.visibility", "/hsw.joints", {"scale": 1.0, "offset": 0.0}),
                channel_rec("r_j1", "linear", "/hrig.visibility", "/hsw.rig", {"scale": 1.0, "offset": 0.0}),
            ],
        },
        [hrig, hpin, hsw],
    )
    for rid in hjres["built"]:
        hjoint.commit(rid)
    hjoint.settle(hjres)
    hjwrong = []
    for (joints, rig_shown), want in (((1.0, 1.0), (False, False, False, False)), ((0.0, 1.0), (False, True, True, True)), ((1.0, 0.0), (True, True, True, True))):
        hsw["joints"], hsw["rig"] = joints, rig_shown
        for _once_more in range(2):  # the first change after drivers are made: Blender now and then (1 in 1,080) works one out on the number before
            hsw.update_tag()
            bpy.context.view_layer.update()
        got = (hrig.hide_viewport, posed_hidden(hrig, "hb0"), posed_hidden(hrig, "hb1"), hpin.hide_viewport and hpin.hide_render)
        if got != want:
            hjwrong.append(((joints, rig_shown), got))
    hjback = sorted(
        (r["target"], [s.get("plug") for s in r["sources"]])
        for r in RigGraphExtractor().extract()["records"]
        if r["shape"] == "channel" and str(r["target"]).endswith(".visibility")
    )
    check(
        "a joint a switch hides hides the joints and the nodes under it, and a rig's own node its joints",
        sorted(hjres["built"]) == ["r_j0", "r_j1"]
        and not hjwrong
        and hjback == [("/hrig.visibility", ["/hsw.rig"]), ("/hrig/hb0.visibility", ["/hsw.joints"])],
        f"built={hjres['built']} wrong={hjwrong} back={hjback} report={[e for e in hjres['report'] if e.get('kind') == 'failed']}",
    )

    # Bug/Fixed 2026-12-16: a hose's end control, held by its connector, could not be
    # moved by hand in Blender; in Maya the hand moves it and the hose follows.
    def grabbed(parented):
        """A control one space holds, under a turned group or at the top: built,
        then moved and turned by hand, then carried by its space."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        made = {}
        for name in ("connector", "group", "control", "rider"):
            made[name] = bpy.data.objects.new(name, None)
            bpy.context.scene.collection.objects.link(made[name])
        made["group"].location, made["group"].rotation_euler, made["group"].scale = (3, 1, 2), (0.3, -0.8, 1.1), (0.01,) * 3
        made["connector"].location, made["connector"].rotation_euler = (1, 2, 3), (0.5, 0.2, -0.4)
        made["control"].location, made["control"].rotation_euler = (40, -20, 10), (0.1, 0.9, 0.3)
        if parented:
            made["control"].parent = made["group"]
            made["control"].matrix_parent_inverse = Matrix.Translation((5, 0, 0)) @ Matrix.Rotation(0.4, 4, "Z")
        made["rider"].parent = made["control"]
        made["rider"].location = (0, 0, 1)
        bpy.context.view_layer.update()
        ids = {"connector": "/connector", "control": "/group/control" if parented else "/control"}
        builder = RigGraphBuilder()
        old = {n: o.matrix_world.copy() for n, o in made.items()}
        basis = made["control"].matrix_basis.copy()
        result = builder.build(
            {
                "version": 1,
                "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
                "policy": {"fallback": "bake"},
                "nodes": [{"id": i} for i in ids.values()],
                "records": [
                    {
                        "id": "r_grab",
                        "shape": "transform",
                        "op": "blend",
                        "target": {"id": ids["control"], "channels": ["translate", "rotate"]},
                        "sources": [{"id": ids["connector"], "role": "space", "weight": 1.0}],
                        "params": {"compose": "matrix", "maintain_offset": True},
                    }
                ],
            },
            list(made.values()),
        )
        bpy.context.view_layer.update()
        stood = all(_near_matrix(made[n].matrix_world, old[n]) for n in old)
        records = RigGraphExtractor().extract(list(made.values()))["records"]
        control, rider = made["control"], made["rider"]
        own = control.matrix_basis.copy()
        control.location.x += 2.0 if not parented else 200.0
        control.rotation_mode = "XYZ"
        control.rotation_euler.rotate_axis("Z", 0.5)
        bpy.context.view_layer.update()
        went = (control.matrix_world.translation - old["control"].translation).length
        followed = (rider.matrix_world.translation - old["rider"].translation).length
        control.matrix_basis = own
        made["connector"].location.z += 1.5
        bpy.context.view_layer.update()
        carried = (control.matrix_world.translation - old["control"].translation - Vector((0, 0, 1.5))).length
        made["connector"].location.z -= 1.5
        builder.remove("r_grab")
        bpy.context.view_layer.update()
        back = _near_matrix(control.matrix_basis, basis) and _near_matrix(control.matrix_world, old["control"])
        return result["built"], stood, round(went, 4), followed > 1.0, round(carried, 5), back, records

    for parented in (True, False):
        *got, records = grabbed(parented)
        check(
            f"a control its space holds is still moved by hand, {'under a group' if parented else 'at the top'}",
            got == [["r_grab"], True, 2.0, True, 0.0, True],
            got,
        )
        check(
            "and is read back as the one constraint it was",
            [(r["op"], sorted(r["target"]["channels"]), [s["id"] for s in r["sources"]]) for r in records]
            == [("blend", ["rotate", "translate"], ["/connector"])],
            records,
        )

    # ---- a chain held off its curve ------------------------------------------------
    # Maya's Root on curve, off, is Blender's Chain Offset: the first joint keeps its own
    # place and the chain runs from there as the curve does.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    oarm = RigUtils.create_armature("oskel", collection=coll)
    onames = RigUtils.add_bone_chain(oarm, [(0.0, float(y), 0.0) for y in range(5)], prefix="o")
    oline = bpy.data.curves.new("o_curve", "CURVE")
    oline.dimensions = "3D"
    ospline = oline.splines.new("NURBS")
    ospline.points.add(3)
    ospline.use_endpoint_u = True
    for point, co in zip(ospline.points, [(0, 0, 0), (0, 1.5, 0), (0, 3, 0), (0, 4, 0)]):
        point.co = (*co, 1.0)
    ocurve = bpy.data.objects.new("o_curve", oline)
    coll.objects.link(ocurve)
    ocurve.location.x = 0.5  # the curve stands off the chain
    bpy.context.view_layer.update()
    oids = ["/oskel/" + "/".join(onames[: i + 1]) for i in range(4)]
    ograph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/oskel"}, *({"id": i, "kind": "joint"} for i in oids), {"id": "/o_curve", "kind": "curve"}],
        "records": [
            {
                "id": "r_ospline",
                "shape": "transform",
                "op": "spline_ik",
                "target": {"chain": oids, "channels": ["rotate"]},
                "sources": [{"id": "/o_curve", "role": "curve"}],
                "params": {"twist": {"distribution": "linear", "start": 0.0, "end": 0.0}, "root_on_curve": False},
            }
        ],
    }
    ores = RigGraphBuilder().build(ograph, [oarm, ocurve])
    bpy.context.view_layer.update()
    ooff = [c.use_chain_offset for bone in oarm.pose.bones for c in bone.constraints if c.type == "SPLINE_IK"]
    ohead = oarm.matrix_world @ oarm.pose.bones[onames[0]].head
    check(
        "a chain its record holds off its curve keeps its first joint's place (Chain Offset)",
        ores["built"] == ["r_ospline"] and ooff == [True] and ohead.length < 1e-5,
        f"built={ores['built']} {ooff} head={tuple(ohead)} {[r.get('detail') for r in ores['report'] if r['kind'] == 'failed']}",
    )
    # A chain that starts on its curve is stood there by its solver, and turned by it from
    # no pose of its own (Maya's solver reads none): the place its first joint was keyed at
    # and the turn each joint arrived holding are what the solver left, and say nothing.
    # A Spline IK made in Blender came back with its first bone keyed where the curve had
    # stood it, and twisted by the turn the file stated.
    parm = RigUtils.create_armature("pskel")
    pnames = RigUtils.add_bone_chain(parm, [(0.0, float(y), 0.0) for y in range(5)], prefix="p")
    pline = bpy.data.curves.new("p_curve", "CURVE")
    pline.dimensions = "3D"
    pspline = pline.splines.new("NURBS")
    pspline.points.add(3)
    pspline.use_endpoint_u = True
    for point, co in zip(pspline.points, [(0, 0, 0), (0, 1.5, 0), (0, 3, 0), (0, 4, 0)]):
        point.co = (*co, 1.0)
    pcurve = bpy.data.objects.new("p_curve", pline)
    coll.objects.link(pcurve)
    pfirst, pnext = parm.pose.bones[pnames[0]], parm.pose.bones[pnames[1]]
    for frame, at in ((1, (0.0, 0.0, 0.0)), (10, (0.0, 0.2, 0.1))):
        pfirst.location = at
        pfirst.keyframe_insert("location", frame=frame)
    pnext.rotation_mode = "XYZ"
    pnext.rotation_euler = (0.3, 0.0, 0.0)
    bpy.context.view_layer.update()
    pids = ["/pskel/" + "/".join(pnames[: i + 1]) for i in range(4)]
    prest = {"preferred_angle": [0.0, 0.0, 0.0], "rotate_order": "xyz"}
    pgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/pskel"}, *({"id": i, "kind": "joint", "rest": dict(prest)} for i in pids), {"id": "/p_curve", "kind": "curve"}],
        "records": [
            {
                "id": "r_pspline",
                "shape": "transform",
                "op": "spline_ik",
                "target": {"chain": pids, "channels": ["rotate"]},
                "sources": [{"id": "/p_curve", "role": "curve"}],
                "params": {"twist": {"distribution": "linear", "start": 0.0, "end": 0.0}},
            }
        ],
    }
    pbuilder = RigGraphBuilder()
    pres = pbuilder.build(pgraph, [parm, pcurve])
    bpy.context.view_layer.update()
    check(
        "a chain its solver turns stands in the pose its joints prefer, not the one the solver left",
        pres["built"] == ["r_pspline"] and RigVerify.worst(abs(v) for v in pnext.rotation_euler) < 1e-6,
        f"built={pres['built']} turn={tuple(pnext.rotation_euler)} {[r.get('detail') for r in pres['report'] if r['kind'] == 'failed']}",
    )
    pbuilder.commit("r_pspline")
    pkeys = [fc.data_path for fc in AnimUtils.get_fcurves(parm) if "location" in fc.data_path]
    check(
        "a chain that starts on its curve gives up the keys its first joint's place came with",
        not pkeys and RigVerify.worst(abs(v) for v in pfirst.location) < 1e-9,
        f"{pkeys} at={tuple(pfirst.location)}",
    )
    # ---- a chain that starts at its parent's end, on a curve that leaves it ----------
    # Its first bone lands joined there, for nothing in the file moves it off. Its solver stands
    # it on the curve: Blender's own does so with a joined bone, a constraint of the build's does
    # not. A chain turned along its curve, or taken in part, stayed at its parent's end.
    # Added: 2026-12-24
    def on_leaving(**params):
        """How far the first bone of a chain under another stands from the start of its curve once
        a hand has moved that, whether it is joined still, and whether the rest are."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        larm = RigUtils.create_armature("lskel", collection=bpy.context.scene.collection)
        lnames = RigUtils.add_bone_chain(larm, [(0.0, float(y), 0.0) for y in range(-1, 5)], prefix="l")
        lline = bpy.data.curves.new("l_curve", "CURVE")
        lline.dimensions = "3D"
        lspline = lline.splines.new("NURBS")
        lspline.points.add(3)
        lspline.use_endpoint_u = True
        for point, co in zip(lspline.points, [(0, 0, 0), (0, 1.5, 0), (0, 3, 0), (0, 4, 0)]):
            point.co = (*co, 1.0)
        lcurve = bpy.data.objects.new("l_curve", lline)
        bpy.context.scene.collection.objects.link(lcurve)
        bpy.context.view_layer.update()
        lids = ["/lskel/" + "/".join(lnames[: i + 1]) for i in range(len(lnames))]
        lgraph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/lskel"}, *({"id": i, "kind": "joint"} for i in lids), {"id": "/l_curve", "kind": "curve"}],
            "records": [
                {
                    "id": "r_leave",
                    "shape": "transform",
                    "op": "spline_ik",
                    "target": {"chain": lids[1:], "channels": ["rotate"]},
                    "sources": [{"id": "/l_curve", "role": "curve"}],
                    "params": {"twist": {"distribution": "linear", "start": 0.0, "end": 0.0}, **params},
                }
            ],
        }
        lres = RigGraphBuilder().build(lgraph, [larm, lcurve])
        lcurve.location = (0.3, -0.2, 0.1)
        for _twice in range(2):
            bpy.context.view_layer.update()
        lhead = larm.matrix_world @ larm.pose.bones[lnames[1]].matrix.translation
        joined = [larm.data.bones[name].use_connect for name in lnames[1:]]
        return lres["built"], round((lhead - lcurve.location).length, 4), joined[0], all(joined[1:])

    left = {
        "plain": on_leaving(),
        "turned": on_leaving(twist={"distribution": "linear", "start": 40.0, "end": 60.0}),
        "in part": on_leaving(blend=0.5),
    }
    check("a chain's first bone stands where its curve starts, wherever a hand moves that", {name: (built, off) for name, (built, off, *_j) in left.items()} == dict.fromkeys(left, (["r_leave"], 0.0)), left)
    check("and is parted from its parent only where a constraint stands it, the rest of the chain never", [joined for *_b, joined in left.values()] == [True] * 3 and [first for *_b, first, _rest in left.values()] == [True, False, False], left)
    off_curve = on_leaving(twist={"distribution": "linear", "start": 40.0, "end": 60.0}, root_on_curve=False)
    check("one held off its curve stays joined where it is", off_curve[0] == ["r_leave"] and off_curve[2:] == (True, True) and off_curve[1] > 0.3, off_curve)
    # ---- another app's own IK, that no pole holds -----------------------------------
    # Bug, fixed 2026-12-24: only one with a pole was built, and the rig of any other baked.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    narm = RigUtils.create_armature("nskel", collection=bpy.context.scene.collection)
    nnames = RigUtils.add_bone_chain(narm, [(0.0, 0.0, 0.0), (0.0, 1.0, 0.1), (0.0, 2.0, 0.0), (0.0, 3.0, 0.1)], prefix="n")
    ngoal = bpy.data.objects.new("ngoal", None)
    ngoal.location = (0.0, 2.0, 1.0)
    bpy.context.scene.collection.objects.link(ngoal)
    nids = ["/nskel/" + "/".join(nnames[: i + 1]) for i in range(len(nnames))]
    ngraph = {
        "version": 1,
        "source": {"app": "blender", "linear_unit": "m", "census": {}},
        "nodes": [{"id": "/nskel"}, *({"id": i, "kind": "joint"} for i in nids), {"id": "/ngoal"}],
        "records": [
            {
                "id": "r_free",
                "shape": "transform",
                "op": "ik",
                "target": {"chain": nids[:2], "channels": ["rotate"]},
                "sources": [{"id": "/ngoal", "role": "goal"}],
                "params": {"bend": {"sizes": []}, "constraints": [{"type": "IK", "settings": {"chain_count": 2}, "target": "goal"}]},
            }
        ],
    }
    nres = RigGraphBuilder().build(ngraph, [narm, ngoal])
    nheld = [(c.type, c.target, c.pole_target, c.chain_count) for c in narm.pose.bones[nnames[1]].constraints]
    check("an IK of another app's with no pole is built as the constraint it was", (nres["built"], nheld) == (["r_free"], [("IK", ngoal, None, 2)]), (nres["report"], nheld))
    # ---- a chain that fits its curve -----------------------------------------------
    # ``stretch`` is Blender's Y scale mode Fit Curve; ``shares`` its Even Divisions where
    # they are even, ``side`` its X/Z mode. A fitted chain came back Bone Original.
    # Added: 2026-12-20
    def fitted(stretch, lengths=(1.0, 1.0, 1.0, 1.0)):
        """Build a spline chain of bones of *lengths* whose record says *stretch*: the
        result, the constraint made (``None`` where none) and the chain's bones."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        farm = RigUtils.create_armature("fskel", collection=bpy.context.scene.collection)
        ys = [sum(lengths[:i]) for i in range(len(lengths) + 1)]
        fnames = RigUtils.add_bone_chain(farm, [(0.0, y, 0.0) for y in ys], prefix="f")
        fline = bpy.data.curves.new("f_curve", "CURVE")
        fline.dimensions = "3D"
        fspline = fline.splines.new("NURBS")
        fspline.points.add(3)
        fspline.use_endpoint_u = True
        for point, co in zip(fspline.points, [(0, 0, 0), (0, 1.5, 0), (0, 3, 0), (0, 4, 0)]):
            point.co = (*co, 1.0)
        fcurve = bpy.data.objects.new("f_curve", fline)
        bpy.context.scene.collection.objects.link(fcurve)
        for name in fnames[1:]:
            farm.data.bones[name].inherit_scale = "NONE"  # as a joint that sets its parent's size aside lands
        bpy.context.view_layer.update()
        fids = ["/fskel/" + "/".join(fnames[: i + 1]) for i in range(len(fnames))]
        fgraph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/fskel"}, *({"id": i, "kind": "joint"} for i in fids), {"id": "/f_curve", "kind": "curve"}],
            "records": [
                {
                    "id": "r_fit",
                    "shape": "transform",
                    "op": "spline_ik",
                    "target": {"chain": fids, "channels": ["rotate", "scale"]},
                    "sources": [{"id": "/f_curve", "role": "curve"}],
                    "params": {"twist": {"distribution": "linear", "start": 0.0, "end": 0.0}, "tip": [1.0, 0.0, 0.0], **({"stretch": stretch} if stretch else {})},
                }
            ],
        }
        fres = RigGraphBuilder().build(fgraph, [farm, fcurve])
        made = [c for bone in farm.pose.bones for c in bone.constraints if c.type == "SPLINE_IK"]
        return fres, (made[0] if made else None), [farm.data.bones[name] for name in fnames]

    FIT = {"enabled": True, "mode": "arc_length"}
    said = {}
    for label, stretch, lengths in (
        ("plain", None, (1.0, 1.0, 1.0, 1.0)),
        ("fit", FIT, (1.0, 1.0, 1.0, 1.0)),
        ("inverse", {**FIT, "side": -1.0}, (1.0, 1.0, 1.0, 1.0)),
        ("volume", {**FIT, "side": -1.5}, (1.0, 1.0, 1.0, 1.0)),
        ("even", {**FIT, "shares": [0.0, 0.25, 0.5, 0.75, 1.0]}, (0.5, 1.5, 1.0, 1.0)),
        ("own", {**FIT, "shares": [0.0, 0.125, 0.5, 0.75, 1.0]}, (0.5, 1.5, 1.0, 1.0)),
        ("uneven", {**FIT, "shares": [0.0, 0.1, 0.5, 0.8, 1.0]}, (1.0, 1.0, 1.0, 1.0)),
    ):
        fres, fcon, fbones = fitted(stretch, lengths)
        said[label] = (
            fres["built"],
            fcon and (fcon.y_scale_mode, fcon.xz_scale_mode, bool(fcon.use_even_divisions), round(fcon.bulge, 6), fcon.chain_count),
            [bone.inherit_scale for bone in fbones[1:]],
        )
    apart, whole = ["NONE"] * 3, ["FULL"] * 3
    check(
        "a chain that fits its curve is Blender's Fit Curve, its sides and its even shares the modes that say them",
        said["plain"] == (["r_fit"], ("BONE_ORIGINAL", "NONE", False, 1.0, 4), apart)
        and said["fit"] == (["r_fit"], ("FIT_CURVE", "NONE", False, 1.0, 4), whole)
        and said["inverse"] == (["r_fit"], ("FIT_CURVE", "INVERSE_PRESERVE", False, 1.0, 4), whole)
        and said["volume"] == (["r_fit"], ("FIT_CURVE", "VOLUME_PRESERVE", False, 3.0, 4), whole)
        and said["even"] == (["r_fit"], ("FIT_CURVE", "NONE", True, 1.0, 4), whole)
        and said["own"] == (["r_fit"], ("FIT_CURVE", "NONE", False, 1.0, 4), whole),
        str(said),
    )
    check(
        "shares no mode of the Spline IK stands a chain at are not built as some other",
        said["uneven"][:2] == ([], None),
        str(said["uneven"]),
    )
    # ---- two joints of one name ---------------------------------------------------
    # Maya keeps one name for two joints under two parents; Blender numbers the second
    # bone. The scene's maker says what it made of each node, and a record's id is met
    # with that alone: by its leaf name it met the first bone of the two.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    goal = empty("goal", (0, 0, 5))
    arm3 = RigUtils.create_armature("rig")
    bpy.context.view_layer.objects.active = arm3
    bpy.ops.object.mode_set(mode="EDIT")
    for name, above, x in (("arm_L", None, 1), ("arm_R", None, -1), ("hand", "arm_L", 2), ("hand.001", "arm_R", -2)):
        bone = arm3.data.edit_bones.new(name)
        bone.head, bone.tail = (x, 0, 0), (x, 0, 1)
        bone.parent = arm3.data.edit_bones[above] if above else None
    bpy.ops.object.mode_set(mode="OBJECT")
    ids = ("/goal", "/rig", "/rig/arm_L", "/rig/arm_R", "/rig/arm_L/hand", "/rig/arm_R/hand")
    graph3 = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i, "path": i.replace("/", "|")} for i in ids],
        "records": [
            {
                "id": "right_hand",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/rig/arm_R/hand", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/goal", "role": "space", "weight": 1.0}],
                "params": {},
            }
        ],
    }
    made3 = {
        "|goal": ("goal", ""),
        "|rig": ("rig", ""),
        "|rig|arm_L": ("rig", "arm_L"),
        "|rig|arm_R": ("rig", "arm_R"),
        "|rig|arm_L|hand": ("rig", "hand"),
        "|rig|arm_R|hand": ("rig", "hand.001"),
    }
    r3 = RigGraphBuilder(made=made3).build(graph3, [goal, arm3])
    held = {name: [c.type for c in arm3.pose.bones[name].constraints] for name in ("hand", "hand.001")}
    check(
        "a record's id is met with what the scene's maker made of that node, never a name",
        r3["built"] == ["right_hand"] and not held["hand"] and held["hand.001"],
        f"built={r3['built']} held={held} report={[e for e in r3['report'] if e.get('kind') == 'failed']}"[:300],
    )
    # A node the maker made nothing of is no bone of the scene: the bone of its leaf
    # name is the one the maker made of another node, and is never taken for it.
    for name in ("hand", "hand.001"):
        for con in list(arm3.pose.bones[name].constraints):
            arm3.pose.bones[name].constraints.remove(con)
    part = {path: made for path, made in made3.items() if path != "|rig|arm_R|hand"}
    r4 = RigGraphBuilder(made=part).build(graph3, [goal, arm3])
    held = {name: [c.type for c in arm3.pose.bones[name].constraints] for name in ("hand", "hand.001")}
    check(
        "what the maker made of one node is never taken for another of its name",
        r4["built"] == [] and not held["hand"] and not held["hand.001"],
        f"built={r4['built']} held={held}"[:300],
    )
    # ---- a joint point-constrained ------------------------------------------------
    # Maya's pointConstraint puts a joint where its control stands, plus an offset
    # held in the joint's parent space: the control's turn never swings it. A bone
    # gets the same stand as an object; a rider would carry the offset through the
    # control's turn, which reads back as a parent constraint.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    from mathutils import Vector

    knob = empty("knob", (3, 0, 0))
    arm4 = RigUtils.create_armature("limb")
    bpy.context.view_layer.objects.active = arm4
    bpy.ops.object.mode_set(mode="EDIT")
    for name, above, head in (("root", None, (0, 0, 0)), ("tip", "root", (0, 0, 2))):
        bone = arm4.data.edit_bones.new(name)
        bone.head, bone.tail = head, (head[0], head[1], head[2] + 1)
        bone.parent = arm4.data.edit_bones[above] if above else None
    bpy.ops.object.mode_set(mode="OBJECT")
    ids4 = ("/knob", "/limb", "/limb/root", "/limb/root/tip")
    graph4 = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i, "path": i.replace("/", "|")} for i in ids4],
        "records": [
            {
                "id": "tip_point",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/limb/root/tip", "channels": ["translate"]},
                "sources": [{"id": "/knob", "role": "space", "weight": 1.0}],
                "params": {"compose": "independent", "maintain_offset": True},
            }
        ],
    }
    made4 = {"|knob": ("knob", ""), "|limb": ("limb", ""), "|limb|root": ("limb", "root"), "|limb|root|tip": ("limb", "tip")}
    r5 = RigGraphBuilder(made=made4).build(graph4, [knob, arm4])

    def tip_head():
        bpy.context.view_layer.update()
        return (arm4.matrix_world @ arm4.pose.bones["tip"].matrix).translation.copy()

    rest = tip_head()
    knob.location = (3, 1, 0)
    moved = tip_head() - rest
    knob.location = (3, 0, 0)
    knob.rotation_euler = (0.0, 0.0, 1.2)
    turned = tip_head() - rest
    knob.rotation_euler = (0.0, 0.0, 0.0)
    arm4.pose.bones["root"].rotation_mode = "XYZ"
    arm4.pose.bones["root"].rotation_euler = (0.0, 3.14159265, 0.0)  # about its own length: world Z
    swung = tip_head()
    arm4.pose.bones["root"].rotation_euler = (0.0, 0.0, 0.0)
    check(
        "a point-constrained joint follows its control's place, not its turn, its offset held in its parent's space",
        r5["built"] == ["tip_point"]
        and (moved - Vector((0, 1, 0))).length < 1e-4
        and turned.length < 1e-4
        and (swung - Vector((6, 0, 2))).length < 1e-4,
        f"built={r5['built']} moved={tuple(moved)} turned={tuple(turned)} swung={tuple(swung)}"[:300],
    )
    read4 = [r for r in RigGraphExtractor().extract()["records"] if r["op"] == "blend"]
    check(
        "a point-constrained joint reads back as a point constraint",
        len(read4) == 1
        and read4[0]["target"]["channels"] == ["translate"]
        and read4[0]["params"]["compose"] == "independent"
        and [s["id"] for s in read4[0]["sources"]] == ["/knob"],
        f"{[(r['target'], r['params'], r['sources']) for r in read4]}"[:300],
    )
    # ---- what a constraint's source calls it ----------------------------------------
    # A name a person gave a constraint crosses as itself, on every Blender
    # constraint the record makes (Blender numbers the second on one owner); one
    # the source left at its own default crosses as nothing said, so Blender's
    # own names stand, and read back as nothing said.
    for con in list(arm4.pose.bones["tip"].constraints):
        arm4.pose.bones["tip"].constraints.remove(con)
    held_a, held_b = empty("held_a", (0, 0, 4)), empty("held_b", (0, 3, 4))
    graph5 = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i, "path": i.replace("/", "|")} for i in ("/knob", "/held_a", "/held_b")],
        "records": [
            {
                "id": "named",
                "name": "hold",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/held_a", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/knob", "role": "space", "weight": 1.0}],
                "params": {"compose": "matrix", "maintain_offset": True},
            },
            {
                "id": "unnamed",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/held_b", "channels": ["translate", "rotate"]},
                "sources": [{"id": "/knob", "role": "space", "weight": 1.0}],
                "params": {"compose": "matrix", "maintain_offset": True},
            },
        ],
    }
    made5 = {"|knob": ("knob", ""), "|held_a": ("held_a", ""), "|held_b": ("held_b", "")}
    r6 = RigGraphBuilder(made=made5).build(graph5, [knob, held_a, held_b])
    names = {o.name: [c.name for c in o.constraints] for o in (held_a, held_b)}
    check(
        "a constraint takes the name its source gave it; one left at its default takes Blender's",
        sorted(r6["built"]) == ["named", "unnamed"]
        and names == {"held_a": ["hold"], "held_b": ["Child Of"]},
        f"built={r6['built']} names={names}"[:300],
    )
    said = {
        r["target"]["id"]: r.get("name")
        for r in RigGraphExtractor().extract()["records"]
        if r["op"] == "blend" and r["target"]["id"] in ("/held_a", "/held_b")
    }
    check(
        "and reads back as the name given, or as nothing said",
        said == {"/held_a": "hold", "/held_b": None},
        f"{said}",
    )
    # ---- a driven key goes on past its keys as its ends say ------------------
    dial, onward = empty("dial"), empty("onward")
    lean = math.degrees(math.atan(0.5 / 24.0))  # half a meter a meter, its x counted as seconds
    graph6 = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "fps": 24, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": i, "path": i.replace("/", "|")} for i in ("/dial", "/onward")],
        "records": [
            {
                "id": "goes_on",
                "shape": "channel",
                "op": "curve",
                "target": "/onward.translate.x",
                "sources": [{"plug": "/dial.translate.x", "role": "a"}],
                "params": {"points": [[0, 0, lean, lean], [1, 0.5, lean, lean]], "interp": "bezier", "post": "linear"},
            },
        ],
    }
    made6 = {"|dial": ("dial", ""), "|onward": ("onward", "")}
    r7 = RigGraphBuilder(made=made6).build(graph6, [dial, onward])
    went = {}
    for x in (-1.0, 0.5, 2.0):
        dial.location.x = x
        bpy.context.view_layer.update()
        went[x] = round(onward.matrix_world.translation.x, 4)
    check(
        "a driven key goes on past its last key along its tangent there, and holds before its first",
        r7["built"] == ["goes_on"] and went == {-1.0: 0.0, 0.5: 0.25, 2.0: 1.0},
        f"built={r7['built']} went={went}",
    )
    (said6,) = [r["params"] for r in RigGraphExtractor().extract()["records"] if r["target"] == "/onward.translate.x"]
    check(
        "and reads back as it was said: it goes on after, and holds before",
        said6.get("post") == "linear" and "pre" not in said6 and abs(said6["points"][-1][3] - lean) < 1e-6,
        f"{said6}",
    )
    # ---- an axis a constraint skips: the driven's own, as Maya leaves it ----------------
    # Maya skips an axis of its parent's frame: here the holder's Y, which a quarter turn
    # about X lays along the world's Z. The rod follows the hand on the other two.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    skipped = {}
    for name, parent in (("holder", None), ("hand", None), ("rod", "holder")):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = skipped.get(parent)
        skipped[name] = obj
    skipped["holder"].rotation_euler.x = math.radians(90.0)
    skipped["hand"].location = (1.0, 2.0, 3.0)
    skipped["rod"].location = (0.5, 0.5, 0.5)
    bpy.context.view_layer.update()
    rs = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
            "nodes": [{"id": "/holder"}, {"id": "/hand"}, {"id": "/holder/rod"}],
            "records": [
                {
                    "id": "r_skip",
                    "shape": "transform",
                    "op": "blend",
                    "target": {"id": "/holder/rod", "channels": ["translate"]},
                    "sources": [{"id": "/hand", "role": "space", "weight": 1.0}],
                    "params": {"compose": "independent", "maintain_offset": True, "skip": {"translate": ["y"]}},
                }
            ],
        },
        list(skipped.values()),
    )
    was = skipped["rod"].matrix_world.translation.copy()
    skipped["hand"].location = (4.0, 6.0, 8.0)
    bpy.context.view_layer.update()
    moved = skipped["rod"].matrix_world.translation - was
    check(
        "an axis a constraint skips is the driven's own: it follows on the others",
        rs["built"] == ["r_skip"] and (moved - Vector((3.0, 4.0, 0.0))).length < 1e-4,
        f"built={rs['built']} moved={tuple(round(v, 4) for v in moved)} report={rs['report'][-2:]}",
    )
    (said7,) = [r for r in RigGraphExtractor().extract()["records"] if r["op"] == "blend"] or [{}]
    check(
        "and reads back as the axis it skips",
        (said7.get("params") or {}).get("skip") == {"translate": ["y"]},
        f"{said7.get('params')}",
    )
    # A joint's too, each of its axes, on the bone it stands as.
    jointed = {}
    for family, letter in [(family, letter) for family in ("translate", "rotate") for letter in "xyz"]:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig = RigUtils.create_armature("rig")
        bpy.context.view_layer.objects.active = rig
        with RigUtils._active_mode(rig, "EDIT"):
            for name, over in (("above", None), ("tip", "above")):
                bone = rig.data.edit_bones.new(name)
                bone.head, bone.tail, bone.parent = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), rig.data.edit_bones.get(over or "")
        for bone in rig.pose.bones:
            bone.rotation_mode = "XYZ"
        hand = bpy.data.objects.new("hand", None)
        bpy.context.scene.collection.objects.link(hand)
        placed = {"|hand": ("hand", ""), "|above": ("rig", "above"), "|above|tip": ("rig", "tip")}
        rj = RigGraphBuilder(made=placed).build(
            {
                "version": 1,
                "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
                "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
                "nodes": [{"id": path.replace("|", "/")} for path in placed],
                "records": [
                    {
                        "id": "r_joint",
                        "shape": "transform",
                        "op": "blend",
                        "target": {"id": "/above/tip", "channels": [family]},
                        "sources": [{"id": "/hand", "role": "space", "weight": 1.0}],
                        "params": {"compose": "independent", "maintain_offset": True, "skip": {family: [letter]}},
                    }
                ],
            },
            [rig, hand],
        )
        back = [r["params"].get("skip") for r in RigGraphExtractor().extract()["records"] if r["op"] == "blend"]
        if (rj["built"], back) != (["r_joint"], [{family: [letter]}]):
            jointed[f"{family}.{letter}"] = (rj["built"], back, rj["report"][-1:])
    check("a joint's constraint skips each axis its bone has, and reads back so", not jointed, f"{jointed}")
    # ---- a length is in meters here, whatever its scene counts in -----------------------
    spans = {}
    for unit, centimeters in MathUtils.LENGTH_UNIT_FACTORS.items():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        dial, far = (bpy.data.objects.new(name, None) for name in ("dial", "far"))
        for obj in (dial, far):
            bpy.context.scene.collection.objects.link(obj)
        dial["amount"] = 2.0
        RigGraphBuilder().build(
            {
                "version": 1,
                "source": {"app": "maya", "linear_unit": unit, "up_axis": "y", "census": {}},
                "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
                "nodes": [{"id": "/dial"}, {"id": "/far"}],
                "records": [
                    {
                        "id": "goes",
                        "shape": "channel",
                        "op": "linear",
                        "target": "/far.translate.z",
                        "sources": [{"plug": "/dial.amount", "role": "a"}],
                        "params": {"scale": 1.0, "offset": 0.0},
                    }
                ],
            },
            [dial, far],
        )
        bpy.context.view_layer.update()
        spans[unit] = -far.location.y * 100.0 / (2.0 * centimeters)  # up is Z here: Maya's Z is the way back along Y
    check(
        "a length is told in meters whatever unit of the one table its scene counts in",
        all(abs(share - 1.0) < 1e-5 for share in spans.values()),
        f"{spans}",
    )
    # ---- a solver reads a bone and drives its parent: the bone's own channel, no loop ----
    # Maya reads a plug as it is set; Blender reads a pose bone's own channel before its
    # parent moves, where its finished pose waits on the parent the solver drives.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig = RigUtils.create_armature("rig")
    bpy.context.view_layer.objects.active = rig
    with RigUtils._active_mode(rig, "EDIT"):
        grp = rig.data.edit_bones.new("grp")
        grp.head, grp.tail = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
        ctl = rig.data.edit_bones.new("ctrl")
        ctl.head, ctl.tail, ctl.parent = (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), grp
    for bone in rig.pose.bones:
        bone.rotation_mode = "XYZ"
    rig.pose.bones["ctrl"]["amount"] = 0.5
    rp = RigGraphBuilder(made={"|rig": ("rig", ""), "|rig|grp": ("rig", "grp"), "|rig|grp|ctrl": ("rig", "ctrl")}).build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
            "nodes": [{"id": "/rig"}, {"id": "/rig/grp"}, {"id": "/rig/grp/ctrl"}, {"id": "/solver", "kind": "program"}, {"id": "/other", "kind": "program"}],
            "records": [
                {
                    "id": "solve",
                    "shape": "channel",
                    "op": "program",
                    "target": "/solver.O",
                    "sources": [
                        {"plug": "/rig/grp/ctrl.amount", "role": "I0"},
                        {"plug": "/rig/grp/ctrl.rotate.z", "role": "I1"},
                    ],
                    "params": {"program": "O[0] = I[0] * I[1]"},
                },
                {
                    "id": "turn",
                    "shape": "channel",
                    "op": "linear",
                    "target": "/rig/grp.rotate.z",
                    "sources": [{"plug": "/solver.O[0]", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                },
                {
                    "id": "unread",
                    "shape": "channel",
                    "op": "program",
                    "target": "/other.O",
                    "sources": [
                        {"plug": "/rig/grp/ctrl.amount", "role": "I0"},
                        {"plug": "/never_landed.amount", "role": "I1"},
                    ],
                    "params": {"program": "O[0] = I[0] + I[1]"},
                },
            ],
        },
        [rig],
    )
    turns = []
    for degrees in (30.0, 40.0):
        rig.pose.bones["ctrl"].rotation_euler.z = math.radians(degrees)
        bpy.context.view_layer.update()
        turns.append(round(math.degrees(rig.pose.bones["grp"].rotation_euler.z), 4))
    check(
        "a solver reading a bone's own property and channel drives its parent right on the first pass",
        {"solve", "turn"} <= set(rp["built"]) and turns == [15.0, 20.0],
        f"built={rp['built']} turns={turns}",
    )
    check(
        "a record that fails after making its host takes it back, and the build still ends",
        "unread" not in rp["built"] and bpy.data.objects.get("other") is None,
        f"built={rp['built']} objects={sorted(bpy.data.objects.keys())}",
    )
    # ---- a solver reads a place in the world: Maya's own, the import's frame undone ----
    # A place measured in no node's frame is in the source's world (Y up, centimeters),
    # what Blender's world is by the import's frame (G).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lamp = bpy.data.objects.new("lamp", None)
    probe = bpy.data.objects.new("probe", None)
    for obj in (lamp, probe):
        bpy.context.collection.objects.link(obj)
    lamp.location = (1.0, -3.0, 2.0)  # Maya's (100, 200, 300) cm, Y up
    probe["height"], probe["depth"] = 0.0, 0.0
    rw = RigGraphBuilder(made={"|lamp": ("lamp", ""), "|probe": ("probe", "")}).build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "census": {}},
            "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
            "nodes": [{"id": "/lamp"}, {"id": "/probe"}, {"id": "/seen", "kind": "program"}],
            "records": [
                {
                    "id": "seen",
                    "shape": "channel",
                    "op": "program",
                    "target": "/seen.O",
                    "sources": [
                        {"measure": "place", "id": "/lamp", "part": "ty", "role": "I0"},
                        {"measure": "place", "id": "/lamp", "part": "tz", "role": "I1"},
                    ],
                    "params": {"program": "O[0] = I[0]\nO[1] = I[1]"},
                },
                {
                    "id": "height",
                    "shape": "channel",
                    "op": "linear",
                    "target": "/probe.height",
                    "sources": [{"plug": "/seen.O[0]", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                },
                {
                    "id": "depth",
                    "shape": "channel",
                    "op": "linear",
                    "target": "/probe.depth",
                    "sources": [{"plug": "/seen.O[1]", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                },
            ],
        },
        [lamp, probe],
    )
    bpy.context.view_layer.update()
    stood = (round(probe["height"], 3), round(probe["depth"], 3))
    lamp.location.z = 2.5  # Maya's Y, 250 cm
    bpy.context.view_layer.update()
    moved = round(probe["height"], 3)
    check(
        "a solver reads a place in the world as Maya's world states it, live",
        {"seen", "height", "depth"} <= set(rw["built"]) and stood == (200.0, 300.0) and moved == 250.0,
        f"built={rw['built']} stood={stood} moved={moved} report={rw['report'][-2:]}",
    )
    said = RigGraphExtractor().extract()
    (program,) = [r for r in said["records"] if r["op"] == "program"] or [{}]
    kinds = {n["id"]: n.get("kind") for n in said["nodes"]}
    places = sorted((s.get("measure"), s.get("id"), s.get("part"), s.get("space"), s["role"]) for s in program.get("sources", ()))
    check(
        "read back, a program's tree and the empties it rides are one program record",
        kinds.get(str(program.get("target", "")).rsplit(".", 1)[0]) == "program"
        and places == [("place", "/lamp", "ty", None, "I0"), ("place", "/lamp", "tz", None, "I1")]
        and ptk.RigProgram.run(program["params"]["program"], {0: 2.0, 1: 3.0}) == {0: 2.0, 1: 3.0},
        f"program={program} kinds={kinds}",
    )
    # 2026-12-19: the frame the tree reads Blender's world in is the measure's own, stated
    # with it. Left out, the writer read Maya's world as it stands for Blender's (its y
    # for Blender's z): a shadow rig's solver returned 278 cm off, and was baked.
    frames = {tuple(s.get("frame") or ()) for s in program.get("sources", ())}
    check(
        "and each place states the frame it is read in: the import's, undone",
        frames == {(100.0, 0.0, 0.0, 0.0, 0.0, 0.0, -100.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0)},
        f"frames={frames}",
    )
    probe["across"] = 0.0
    turned_back = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]  # Blender's axes again, in Maya's unit
    rf = RigGraphBuilder(made={"|lamp": ("lamp", ""), "|probe": ("probe", "")}).build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "census": {}},
            "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
            "nodes": [{"id": "/lamp"}, {"id": "/probe"}, {"id": "/framed", "kind": "program"}],
            "records": [
                {"id": "framed", "shape": "channel", "op": "program", "target": "/framed.O", "sources": [{"measure": "place", "id": "/lamp", "frame": turned_back, "part": "ty", "role": "I0"}], "params": {"program": "O[0] = I[0]"}},
                {"id": "across", "shape": "channel", "op": "linear", "target": "/probe.across", "sources": [{"plug": "/framed.O[0]", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}},
            ],
        },
        [lamp, probe],
    )  # fmt: skip
    bpy.context.view_layer.update()
    check(
        "a place its source reads in a frame of its own is read through both",
        {"framed", "across"} <= set(rf["built"]) and round(probe["across"], 3) == -300.0,
        f"built={rf['built']} across={probe['across']} report={rf['report'][-2:]}",
    )
    said = RigGraphExtractor().extract()
    (program,) = [r for r in said["records"] if r["op"] == "program" and "seen" in str(r["target"])] or [{}]
    reads = sorted((r["target"], r["sources"][0].get("plug")) for r in said["records"] if r["op"] == "linear" and "across" not in r["target"])
    check(
        "and what reads its outputs reads them, never an empty",
        reads == [("/probe.depth", f"{program.get('target', '')[:-2]}.O[1]"), ("/probe.height", f"{program.get('target', '')[:-2]}.O[0]")]
        and not any(".O" in n["id"] for n in said["nodes"]),
        f"reads={reads} nodes={sorted(kinds)}",
    )
    # ---- a bone's visibility: the switch that shows a rig's controls ----
    # A control that arrives as a bone shows by its own hide flag (a bone renders
    # nothing), which the switch drives and reads back from.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    shows = RigUtils.create_armature("shows")
    bpy.context.view_layer.objects.active = shows
    with RigUtils._active_mode(shows, "EDIT"):
        made = shows.data.edit_bones.new("knob")
        made.head, made.tail = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    switch = bpy.data.objects.new("switch", None)
    bpy.context.collection.objects.link(switch)
    switch["controlsVis"] = 1.0
    rv = RigGraphBuilder(made={"|shows": ("shows", ""), "|shows|knob": ("shows", "knob"), "|switch": ("switch", "")}).build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "census": {}},
            "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
            "nodes": [{"id": "/shows"}, {"id": "/shows/knob"}, {"id": "/switch"}],
            "records": [
                {
                    "id": "shown",
                    "shape": "channel",
                    "op": "linear",
                    "target": "/shows/knob.visibility",
                    "sources": [{"plug": "/switch.controlsVis", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                }
            ],
        },
        [shows, switch],
    )
    hidden = []
    for value in (1.0, 0.0):
        switch["controlsVis"] = value
        switch.update_tag()
        bpy.context.view_layer.update()
        hidden.append(posed_hidden(shows, "knob"))
    check(
        "a switch shows and hides a bone by its own flag",
        rv["built"] == ["shown"] and hidden == [False, True],
        f"built={rv['built']} hidden={hidden} report={rv['report'][-1:]}",
    )
    (said_v,) = [r for r in RigGraphExtractor().extract()["records"] if r["target"].endswith(".visibility")] or [{}]
    check(
        "and is read back as the bone's node's visibility",
        (said_v.get("op"), said_v.get("target"), said_v.get("params")) == ("linear", "/shows/knob.visibility", {"scale": 1.0, "offset": 0.0}),
        str(said_v),
    )

    # ---- a control's own translate is read as it is set ------------------------------
    # A frozen control keeps its place in its pivot, which lands as its Delta Location,
    # its Location the translate (RIG_GRAPH_SCHEMA 15.25). A driver read the control's
    # place in its parent's space, the delta in it: a dial a frozen slider drove stood 108
    # degrees round at rest, built and passed. A node nothing else places is read on the
    # channel itself, as Maya reads a plug; one a constraint places is read where it is
    # placed, less the delta. Fixed: 2026-12-19
    fz = {}
    for name, parent in (
        ("fz_slide", None), ("fz_dial", None), ("fz_panel", None), ("fz_knob", "fz_panel"), ("fz_lid", None),
        ("fz_lead", None), ("fz_follow", None), ("fz_gauge", None),
    ):  # fmt: skip
        fz[name] = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(fz[name])
        fz[name].parent = fz.get(parent)
        if parent is None:  # a root from Maya: its unit in its scale, stood up in its delta
            fz[name].scale = (0.01, 0.01, 0.01)
            fz[name].delta_rotation_euler = (math.radians(90.0), 0.0, 0.0)
    fz["fz_slide"].delta_location = (0.06, 0.03, 0.12)  # a pivot at 6 12 -3 cm
    fz["fz_knob"].delta_location = (3.0, 2.0, 1.0)  # under a parent: the source's own unit
    fz["fz_follow"].delta_location = (0.2, 0.0, 0.0)
    fz["fz_lead"].location = (0.5, 0.0, 0.0)
    fz_ids = {name: ("/fz_panel/fz_knob" if name == "fz_knob" else f"/{name}") for name in fz}

    def fz_turn(record, target, plug, scale):
        return {"id": record, "shape": "channel", "op": "linear", "target": target, "sources": [{"plug": plug, "role": "a"}], "params": {"scale": scale, "offset": 0.0}}

    fz_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "angular_unit": "deg", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": node_id, "rest": {"rotate": [0.0, 0.0, 0.0], "rotate_order": "xyz"}} for node_id in fz_ids.values()],
        "records": [
            fz_turn("fz_spin", "/fz_dial.rotate.y", "/fz_slide.translate.y", 9.0),
            fz_turn("fz_open", "/fz_lid.rotate.x", "/fz_panel/fz_knob.translate.x", 15.0),
            {
                "id": "fz_hold",
                "shape": "transform",
                "op": "blend",
                "target": {"id": "/fz_follow", "channels": ["translate"]},
                "sources": [{"id": "/fz_lead", "role": "space", "weight": 1.0}],
                "params": {"compose": "matrix", "maintain_offset": False},
            },
            fz_turn("fz_far", "/fz_gauge.rotate.z", "/fz_follow.translate.x", 1.0),
        ],
    }
    fz_res = RigGraphBuilder().build(fz_graph, list(fz.values()))

    def fz_degrees(name, index):
        bpy.context.view_layer.update()
        return math.degrees(fz[name].evaluated_get(bpy.context.evaluated_depsgraph_get()).rotation_euler[index])

    fz_rest = (fz_degrees("fz_dial", 1), fz_degrees("fz_lid", 0))
    fz["fz_slide"].location.z = 0.04  # Maya's translateY, 4 cm
    fz["fz_knob"].location.x = 4.0
    fz_moved = (fz_degrees("fz_dial", 1), fz_degrees("fz_lid", 0))
    fz_reads = {
        name: [(v.type, v.targets[0].data_path) for fc in fz[name].animation_data.drivers for v in fc.driver.variables]
        for name in ("fz_dial", "fz_lid")
        if fz[name].animation_data
    }
    check(
        "a driver reads a frozen control's translate, not the pivot it stands at",
        {"fz_spin", "fz_open"} <= set(fz_res["built"])
        and RigVerify.worst(map(abs, fz_rest)) < 1e-4
        and abs(fz_moved[0] - 36.0) < 1e-3
        and abs(fz_moved[1] - 60.0) < 1e-3,
        f"built={fz_res['built']} at rest {fz_rest}, moved {fz_moved} (0 0, then 36 60) "
        f"report={[e for e in fz_res['report'] if e.get('kind') != 'native']}",
    )
    check(
        "on the channel itself, as a driver made in Blender reads one",
        fz_reads == {"fz_dial": [("SINGLE_PROP", "location[2]")], "fz_lid": [("SINGLE_PROP", "location[0]")]},
        str(fz_reads),
    )
    fz_gauge = fz_degrees("fz_gauge", 2)
    check(
        "and one a constraint places is read where it is placed, less its pivot",
        {"fz_hold", "fz_far"} <= set(fz_res["built"]) and abs(fz_gauge - 30.0) < 1e-3,
        f"built={fz_res['built']} gauge {fz_gauge} (30: the lead at 50 cm, the pivot 20)",
    )

    # ---- a chain's end is said off its rest, whatever its last bone is posed at -------
    # A tip is a length of the source's frame, which the armature's size turns into its
    # own: the pose a bone stands in when the record is built is no part of its rest.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scoll = bpy.context.scene.collection
    sik = RigUtils.create_armature("sik_rig", collection=scoll)
    bpy.context.view_layer.objects.active = sik
    with RigUtils._active_mode(sik, "EDIT"):
        above = None
        for name, head in (("sk0", (0.0, 0.0, 1.0)), ("sk1", (0.05, 0.0, 1.01))):
            bone = sik.data.edit_bones.new(name)
            bone.head, bone.tail = head, (head[0], head[1] + 0.03, head[2])
            bone.parent, above = above, bone
    sk_at = Vector((0.10, 0.0, 1.0))
    sk_tip = [100.0 * v for v in sik.data.bones["sk1"].matrix_local.inverted() @ sk_at]  # its axes, in cm
    sk_goal = bpy.data.objects.new("sk_goal", None)
    scoll.objects.link(sk_goal)
    sk_goal.location = sk_at
    sik.pose.bones["sk1"].scale = (2.0, 2.0, 2.0)  # the pose it stands in when built
    bpy.context.view_layer.update()
    sres = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": i} for i in ("/sk0", "/sk0/sk1", "/sk_goal")],
            "records": [
                {
                    "id": "s_ik",
                    "shape": "transform",
                    "op": "ik",
                    "target": {"chain": ["/sk0", "/sk0/sk1"], "channels": ["rotate"]},
                    "sources": [{"id": "/sk_goal", "role": "goal"}],
                    "params": {"solver": "rotate_plane", "twist": 0.0, "tip": sk_tip},
                },
            ],
        },
        [sik, sk_goal],
    )
    slast = next((bone.name for bone in sik.pose.bones if any(con.type == "IK" for con in bone.constraints)), "sk1")  # that one, or its twin
    soff = (sik.data.bones[slast].tail_local - sk_at).length
    check(
        "a chain's tip is placed off its rest, whatever size its last bone is posed at",
        "s_ik" in sres["built"] and soff < 1e-6,
        f"built={sres['built']} rest tail off by {soff:.2e} failed={[e.get('detail') for e in sres['report'] if e.get('kind') == 'failed']}",
    )

    # ---- a bone's switch: its own keys go once the switch holds -------------------------
    # The landing keys a bone's hide flag as its source's switch set it: the record drives
    # the flag now, so those keys are silenced for the check and taken away once it
    # passes, as an object's are.
    from blendertk.anim_utils._anim_utils import AnimUtils

    bpy.ops.wm.read_factory_settings(use_empty=True)
    vk = RigUtils.create_armature("vk_rig")
    bpy.context.view_layer.objects.active = vk
    with RigUtils._active_mode(vk, "EDIT"):
        made = vk.data.edit_bones.new("vk_knob")
        made.head, made.tail = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    vk_switch = bpy.data.objects.new("vk_switch", None)
    bpy.context.collection.objects.link(vk_switch)
    vk_switch["controlsVis"] = 1.0
    vk_holder, (vk_path,) = NodeSwitches.flags(vk, "vk_knob")
    vk_posed = vk.pose.bones["vk_knob"]
    for frame, value in ((1, False), (5, True)):
        (vk_posed if hasattr(vk_posed, "hide") else vk_posed.bone).hide = value
        vk_holder.keyframe_insert(vk_path, frame=frame)

    def vk_keys():
        return [fc for fc in AnimUtils.get_fcurves(vk_holder) if fc.data_path == vk_path]

    vk_builder = RigGraphBuilder(made={"|vk_rig": ("vk_rig", ""), "|vk_rig|vk_knob": ("vk_rig", "vk_knob"), "|vk_switch": ("vk_switch", "")})
    vres = vk_builder.build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "census": {}},
            "policy": {"fallback": "bake", "verify": {"tolerance": 0.1, "frames": [1]}},
            "nodes": [{"id": "/vk_rig"}, {"id": "/vk_rig/vk_knob"}, {"id": "/vk_switch"}],
            "records": [
                {
                    "id": "vk_shown",
                    "shape": "channel",
                    "op": "linear",
                    "target": "/vk_rig/vk_knob.visibility",
                    "sources": [{"plug": "/vk_switch.controlsVis", "role": "a"}],
                    "params": {"scale": 1.0, "offset": 0.0},
                }
            ],
        },
        [vk, vk_switch],
    )
    vk_muted = [fc.mute for fc in vk_keys()]
    vk_builder.commit("vk_shown")
    check(
        "a bone's own hide keys are silenced while its switch is checked, and go once it holds",
        vres["built"] == ["vk_shown"] and vk_muted == [True] and not vk_keys(),
        f"built={vres['built']} muted={vk_muted} left={[fc.data_path for fc in vk_keys()]}",
    )

    # ---- a record taken back leaves no data it made ---------------------------------------
    # A tree, the mesh it runs on, a rebuilt curve's data and a skin's hidden armature go
    # with the record that made them, whether its check missed or its build raised.
    from blendertk.rig_utils._rig_graph_programs import _ProgramTree

    def data_counts():
        return {kind: len(getattr(bpy.data, kind)) for kind in ("objects", "node_groups", "meshes", "curves", "armatures")}

    bpy.ops.wm.read_factory_settings(use_empty=True)
    dcoll = bpy.context.scene.collection
    dmade = {}
    for name in ("dn_ctrl", "dn_inf"):
        dmade[name] = bpy.data.objects.new(name, None)
        dcoll.objects.link(dmade[name])
    dmade["dn_ctrl"]["amount"] = 0.5
    dmade["dn_curve"] = bpy.data.objects.new("dn_curve", bpy.data.curves.new("dn_curveShape", "CURVE"))
    dcoll.objects.link(dmade["dn_curve"])
    dpoints = [(0.0, 0.1 * i, 0.0) for i in range(4)]
    didentity = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
    dshape = {"type": "nurbsCurve", "degree": 3, "form": "open", "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0], "cvs": [list(p) for p in dpoints]}
    dgraph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/dn_ctrl"}, {"id": "/dn_inf"}, {"id": "/dn_curve", "kind": "curve", "shape": dshape}, {"id": "/dn_solver", "kind": "program"}],
        "records": [
            {
                "id": "dn_solve",
                "shape": "channel",
                "op": "program",
                "target": "/dn_solver.O",
                "sources": [{"plug": "/dn_ctrl.amount", "role": "I0"}],
                "params": {"program": "O[0] = I[0] * 2.0"},
            },
            {
                "id": "dn_skin",
                "shape": "points",
                "op": "skin",
                "target": {"id": "/dn_curve", "points": "all"},
                "sources": [{"id": "/dn_inf", "role": "influence"}],
                "params": {
                    "geometry": "curve",
                    "weights": [[1.0]] * 4,
                    "bind": [didentity],
                    "rest_points": [list(p) for p in dpoints],
                    "geom_matrix": didentity,
                },
            },
        ],
    }
    dbefore = data_counts()
    dbuilder = RigGraphBuilder()
    dres = dbuilder.build(dgraph, list(dmade.values()))
    dmid = data_counts()
    for record_id in dres["built"]:
        dbuilder.remove(record_id)
    dafter = data_counts()
    check(
        "a record taken back after its check leaves none of the data it made",
        set(dres["built"]) == {"dn_solve", "dn_skin"} and dmid != dbefore and dafter == dbefore,
        f"built={dres['built']} before={dbefore} built={dmid} after={dafter}",
    )

    def raised(self, outputs):
        raise ptk.RigRefusal("raised while its tree was built")

    dfresh = data_counts()
    held_points, _ProgramTree._points = _ProgramTree._points, raised
    try:
        dfail = RigGraphBuilder().build(dict(dgraph, records=dgraph["records"][:1]), list(dmade.values()))
    finally:
        _ProgramTree._points = held_points
    check(
        "a record whose build raises takes back the trees it had made",
        "dn_solve" not in dfail["built"] and data_counts() == dfresh,
        f"built={dfail['built']} before={dfresh} after={data_counts()} "
        f"failed={[e.get('detail') for e in dfail['report'] if e.get('kind') == 'failed']}",
    )

    # Two programs that say one word and read a table each: a file holds the word's group and
    # the table's once, and they go with the last of the two.
    dword = "v: Vec = Vec(I[0], 1.0, 0.0) * between(Vec(I[0], 1.0, 0.0), Vec(0.0, 0.0, 1.0))\nO[0] = v.x + lookup(0, I[0])"
    dtwins = [
        dict(
            dgraph["records"][0],
            id=name,
            target=f"/{name}.O",
            params={"program": dword, "tables": [{"axes": [[0.0, 1.0]], "values": [0.0, high]}]},
        )
        for name, high in (("dn_one", 2.0), ("dn_two", 4.0))
    ]
    dtwin = RigGraphBuilder()
    dnamed = [*dgraph["nodes"], *({"id": f"/{twin['id']}", "kind": "program"} for twin in dtwins)]
    dres = dtwin.build(dict(dgraph, nodes=dnamed, records=dtwins), list(dmade.values()))
    dmid = [tree.name.split(".")[0] for tree in bpy.data.node_groups]
    bpy.context.view_layer.update()
    dgave = {}
    for name in ("dn_one", "dn_two"):
        carrier = next(obj for obj in bpy.data.objects if obj.name.startswith(f"{name}.O0"))
        dgave[name] = round(carrier.matrix_world.translation.x, 5)
    dtwin.remove("dn_one")
    dleft = [tree.name.split(".")[0] for tree in bpy.data.node_groups]
    dtwin.remove("dn_two")
    check(
        "two programs share the group of a word and of a table's reading, each with its own table",
        dres["built"] == ["dn_one", "dn_two"]
        and (dmid.count("between"), dmid.count("Table")) == (1, 1)
        and (dleft.count("between"), dleft.count("Table")) == (1, 1)
        and abs(dgave["dn_two"] - dgave["dn_one"] - 1.0) < 1e-4
        and data_counts() == dfresh,
        f"built={dres['built']} groups={dmid} left={dleft} gave={dgave} after={data_counts()}",
    )

    # ---- a helper several records read goes with the last of them -------------------------
    # A pointed joint's frame is made by the first record that reads it and read by the
    # next too: taken back with the first, it left the second's constraint on nothing, and
    # a record built after the first raised left the next one reading a removed object.
    def shared_blend(rid, owner, space, channels=("translate", "rotate"), **params):
        return {
            "id": rid,
            "shape": "transform",
            "op": "blend",
            "target": {"id": owner, "channels": list(channels)},
            "sources": [{"id": space, "role": "space", "weight": 1.0}],
            "params": dict({"compose": "matrix", "maintain_offset": True}, **params),
        }

    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kshared = turned_graph(knames, also="")
    kshared["records"] = [shared_blend("sh_a", "/kdriven", kids[1]), shared_blend("sh_b", "/kdriven2", kids[1])]
    # Under a parent a space's offset is held by a helper, which rides the joint's frame.
    def under_group(made):
        group = bpy.data.objects.new("group", None)
        bpy.context.scene.collection.objects.link(group)
        made["kdriven"].parent = made["kdriven2"].parent = group
        bpy.context.view_layer.update()

    under_group(kmade)
    sh_builder = RigGraphBuilder()
    sh_res = sh_builder.build(
        kshared,
        list(kmade.values()),
        landing=RigLanding({i: {"1": joint_axes(karm, n)} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    sh_frame = f"{knames[1]}.frame"
    sh_helper = bpy.data.objects.get(sh_frame)
    sh_made = sh_helper is not None
    # 2026-12-19: the helper held the joint's axes as a product of where the two stood, so
    # the swap came back with that product's error in it and Maya's constraint, set at no
    # offset, returned with 1e-4 degrees of one. Said in the bone's own frame it is exact.
    sh_holds = RigGraphExtractor._held_frame(sh_helper) if sh_made else None
    check(
        "the joint's axes are held as the swap they are, in the bone's own frame",
        sh_made and sh_holds.translation.length == 0.0 and all(abs(v) in (0.0, 1.0) for row in sh_holds.to_3x3() for v in row),
        f"held={[[repr(v) for v in row] for row in sh_holds] if sh_made else None}",
    )
    sh_first = sh_res["built"][0] if sh_res["built"] else ""
    sh_builder.remove(sh_first)
    sh_other = kmade["kdriven2" if sh_first == "sh_a" else "kdriven"]
    sh_targets = sorted({c.target.parent.name if c.target and c.target.parent else None for c in sh_other.constraints})
    sh_kept = bpy.data.objects.get(sh_frame) is not None
    for record_id in sh_res["built"][1:]:
        sh_builder.remove(record_id)
    check(
        "a joint's frame two records read stays while either of them does, and goes with the last",
        sorted(sh_res["built"]) == ["sh_a", "sh_b"]
        and sh_made
        and sh_kept
        and sh_targets == [sh_frame]
        and bpy.data.objects.get(sh_frame) is None,
        f"built={sh_res['built']} made={sh_made} kept={sh_kept} reads={sh_targets} after={bpy.data.objects.get(sh_frame)}",
    )

    # So are the groups two matrix trees are made with (Bug, fixed 2026-12-23): taken back with
    # the first, they left the second's tree with a node of no group, its node at the world.
    for one in ("mx_lead", "mx_far", "mx_one", "mx_two"):
        kmade[one] = bpy.data.objects.new(one, None)
        bpy.context.scene.collection.objects.link(kmade[one])
    kmade["mx_far"].location = (4.0, 0.0, 2.0)
    mx_graph = {**kshared, "nodes": [{"id": f"/{one}"} for one in ("mx_lead", "mx_far", "mx_one", "mx_two")], "records": [
        {
            "id": f"r_{one}", "shape": "transform", "op": "matrix", "target": {"id": f"/{one}", "channels": ["offset_parent"]},
            "sources": [{"id": "/mx_lead", "role": "a"}, {"id": "/mx_far", "role": "b"}], "params": {"expr": "blend(a, b, 0.5)"},
        }
        for one in ("mx_one", "mx_two")
    ]}  # fmt: skip
    mx_before = set(bpy.data.node_groups.keys())
    mx_builder = RigGraphBuilder()
    mx_res = mx_builder.build(mx_graph, [kmade[one] for one in ("mx_lead", "mx_far", "mx_one", "mx_two")], landing=RigLanding({}, source_up_axis="z"))
    mx_builder.remove("r_mx_one")
    bpy.context.view_layer.update()
    mx_stood = tuple(round(v, 3) for v in kmade["mx_two"].matrix_world.translation)
    mx_builder.remove("r_mx_two")
    check(
        "a group two matrix trees are made with stays while either of them does, and goes with the last",
        sorted(mx_res["built"]) == ["r_mx_one", "r_mx_two"] and mx_stood == (2.0, 0.0, 1.0) and set(bpy.data.node_groups.keys()) == mx_before,
        (mx_res, mx_stood, set(bpy.data.node_groups.keys()) - mx_before),
    )
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kshared = turned_graph(knames, also="")
    under_group(kmade)
    kshared["records"] = [
        shared_blend("dw_a", "/kdriven", kids[1], skip={"translate": ["x"]}),
        shared_blend("dw_b", "/kdriven2", kids[1]),
    ]

    class Raises(RigGraphBuilder):
        def _skip_axes(self, *args):  # what the first alone asks for, once it has read the joint's frame
            raise ptk.RigRefusal("no axis to skip")

    dw_res = Raises().build(
        kshared,
        list(kmade.values()),
        landing=RigLanding({i: {"1": joint_axes(karm, n)} for i, n in zip(kids, knames)}, source_up_axis="z"),
    )
    dw_failed = {e["record"]: e["detail"] for e in dw_res["report"] if e.get("kind") == "failed"}
    check(
        "a record built after one that raised reads the joint's frame anew",
        set(dw_failed) == {"dw_a"} and dw_res["built"] == ["dw_b"] and bpy.data.objects.get(f"{knames[1]}.frame") is not None,
        f"built={dw_res['built']} failed={dw_failed}",
    )

    # The empty at a node's origin (of two that turn themselves, meshes) is held by each record that
    # reads it: a second build on one builder holds it for its own, not for the last record of the first.
    def cycle_scene():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        made = {n: bpy.data.objects.new(n, bpy.data.meshes.new(n) if n in ("cy_a", "cy_b") else None) for n in ("cy_a", "cy_b", "cy_own", "cy_src")}
        for obj in made.values():
            bpy.context.scene.collection.objects.link(obj)
        made["cy_b"].location = (0.0, 0.0, 2.0)
        made["cy_src"].location = (1.0, 0.0, 0.0)
        return made

    cy_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": f"/{n}"} for n in ("cy_a", "cy_b", "cy_own", "cy_src")],
        "records": [
            aim_rec("cy_pa", "/cy_a", "/cy_b", (0.0, 1.0, 0.0)),
            aim_rec("cy_pb", "/cy_b", "/cy_a", (0.0, -1.0, 0.0)),
            aim_rec("cy_pc", "/cy_own", "/cy_a", (0.0, -1.0, 0.0)),
            {
                "id": "cy_zz",
                "shape": "channel",
                "op": "linear",
                "target": "/cy_own.scale.x",
                "sources": [{"plug": "/cy_src.translate.x", "role": "a"}],
                "params": {"scale": 1.0, "offset": 1.0},
            },
        ],
    }
    cy_builder = RigGraphBuilder()
    cy_first = cy_builder.build(cy_graph, list(cycle_scene().values()))
    cy_second = cy_builder.build(cy_graph, list(cycle_scene().values()))
    cy_head = next((o.name for o in bpy.data.objects if o.get("rig_graph") == "head"), "")
    cy_kept = [cy_builder.remove(record_id) and bpy.data.objects.get(cy_head) is not None for record_id in ("cy_zz", "cy_pb", "cy_pc")]
    check(
        "an empty at a node's origin stays while a record reads it, whatever was built before, and goes with the last",
        cy_first["built"][-1:] == ["cy_zz"] and set(cy_second["built"]) == {"cy_pa", "cy_pb", "cy_pc", "cy_zz"} and cy_head and cy_kept == [True, True, False],
        f"built={cy_first['built']} then {cy_second['built']} head={cy_head!r} kept={cy_kept}",
    )

    # -- a map's gain a rig drives: a driver on the material's own tree (schema 15.30) ----
    from blendertk.mat_utils.mat_manifest import MatManifest

    gm_mat = bpy.data.materials.new("gm_mat")
    MatUtils.get_node_tree(gm_mat, create=True)
    gm_tree = gm_mat.node_tree
    gm_shader = next(node for node in gm_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    gm_image = bpy.data.images.new("gm_shadow", 4, 4, alpha=True)
    gm_image.filepath = os.path.join(HERE, "temp_tests", "gm_shadow.png")
    gm_tex = gm_tree.nodes.new("ShaderNodeTexImage")
    gm_tex.image = gm_image
    gm_tree.links.new(gm_tex.outputs["Alpha"], gm_shader.inputs["Alpha"])
    gm_plane = bpy.data.objects.new("gm_plane", bpy.data.meshes.new("gm_plane"))
    gm_plane.data.materials.append(gm_mat)
    bpy.context.scene.collection.objects.link(gm_plane)
    gm_ctrl = bpy.data.objects.new("gm_ctrl", None)
    bpy.context.scene.collection.objects.link(gm_ctrl)
    gm_ctrl["fade"] = 0.5
    gm_node = {"id": "/gm_mat", "path": "gm_mat", "kind": "material"}
    gm_graph = {
        "version": 1,
        "source": {"app": "maya", "up_axis": "y", "linear_unit": "cm", "angular_unit": "deg", "fps": 24.0},
        "nodes": [{"id": "/gm_ctrl", "attrs": {"fade": {"type": "float", "default": 0.0}}}, gm_node],
        "records": [
            {
                "id": "gm_rec", "shape": "channel", "op": "expr", "target": "/gm_mat.opacity.gain",
                "sources": [{"plug": "/gm_ctrl.fade", "role": "a"}], "params": {"expr": "a * 0.5"},
            },
        ],
    }  # fmt: skip
    gm_built = RigGraphBuilder().build(gm_graph, [gm_plane, gm_ctrl])
    check("a record on a map's gain is built", gm_built["built"] == ["gm_rec"], gm_built["report"])
    gm_places = MatManifest.gain(gm_mat, "opacity") or []
    gm_driven = [fc.data_path for fc in gm_tree.animation_data.drivers] if gm_tree.animation_data else []
    check("as a driver on the gain's own place in the material's tree", bool(gm_places) and gm_driven == [gm_places[0][0]], f"{gm_driven} at {gm_places}")
    bpy.context.view_layer.update()
    gm_value = gm_tree.path_resolve(gm_places[0][0]) if gm_places else None
    check("which gives the record's number", gm_value is not None and abs(gm_value - 0.25) < 1e-6, gm_value)
    check("and no object stands in for the material", bpy.data.objects.get("gm_mat") is None, [o.name for o in bpy.data.objects if o.name.startswith("gm_")])
    gm_read = RigGraphExtractor().extract([gm_plane, gm_ctrl])
    gm_back = [record for record in gm_read["records"] if record["target"] == "/gm_mat.opacity.gain"]
    check(
        "it reads back as one record on the material's plug",
        len(gm_back) == 1 and [source.get("plug") for source in gm_back[0]["sources"]] == ["/gm_ctrl.fade"],
        gm_back or [record["target"] for record in gm_read["records"]],
    )
    gm_said = gm_back[0]["params"] if gm_back else {}
    gm_math = RigGraph.from_dict(gm_read).problems()
    check("that says the same math", (gm_said.get("scale"), gm_said.get("offset")) == (0.5, 0.0) or gm_said.get("expr") in ("a * 0.5", "0.5 * a"), gm_said)
    check("its node a material, which stands nowhere", gm_node in gm_read["nodes"] and not gm_math, [n for n in gm_read["nodes"] if n["id"] == "/gm_mat"] or gm_math)
    gm_again = RigGraphBuilder()
    gm_again.build(gm_graph, [gm_plane, gm_ctrl])
    gm_once = [fc.data_path for fc in gm_tree.animation_data.drivers]
    check("built again, the gain is found, not made twice", gm_once == gm_driven and MatManifest.gain(gm_mat, "opacity") == gm_places, gm_once)
    # A program whose output a map's gain alone reads: no object's driver reads it. What it
    # reads itself is a table, which its host's mesh holds and the record carries again.
    gm_tables = [{"axes": [[0.0, 0.2, 1.0]], "values": [0.0, 0.1, 0.5]}]
    for gm_fc in list(gm_tree.animation_data.drivers):
        gm_tree.animation_data.drivers.remove(gm_fc)
    gm_solved = {
        **gm_graph,
        "nodes": [*gm_graph["nodes"], {"id": "/gm_prog", "path": "gm_prog", "kind": "program"}],
        "records": [
            {
                "id": "gm_prog_rec", "shape": "channel", "op": "program", "target": "/gm_prog.O",
                "sources": [{"plug": "/gm_ctrl.fade", "role": "I0"}], "params": {"program": "O[0] = lookup(0, I[0])", "tables": gm_tables},
            },
            {
                "id": "gm_rec", "shape": "channel", "op": "linear", "target": "/gm_mat.opacity.gain",
                "sources": [{"plug": "/gm_prog.O[0]", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0},
            },
        ],
    }  # fmt: skip
    gm_program = RigGraphBuilder().build(gm_solved, [gm_plane, gm_ctrl])
    check("a gain a program's output drives is built with its program", sorted(gm_program["built"]) == ["gm_prog_rec", "gm_rec"], gm_program["report"])
    bpy.context.view_layer.update()
    gm_value = gm_tree.path_resolve(gm_places[0][0])
    check("and gives the program's number", abs(gm_value - 0.25) < 1e-6, gm_value)
    gm_read = RigGraphExtractor().extract([obj for obj in bpy.context.scene.objects if obj.name.startswith("gm_")])
    gm_programs = [record for record in gm_read["records"] if record["op"] == "program"]
    gm_outs = [ptk.RigProgram.outputs(record["params"]["program"]) for record in gm_programs]
    check("read back, the program keeps the output the gain alone reads, and its table", gm_outs == [[0]] and [record["params"].get("tables") for record in gm_programs] == [gm_tables], f"{gm_programs} {[(r['op'], r['target']) for r in gm_read['records']]}")
    gm_back = [record for record in gm_read["records"] if str(record.get("target", "")) == "/gm_mat.opacity.gain"]
    gm_reads = [source.get("plug") for record in gm_back for source in record["sources"]]
    check("and the gain's record reads it", gm_reads == ["/gm_prog.O[0]"] and not RigGraph.from_dict(gm_read).problems(), f"{gm_reads} {RigGraph.from_dict(gm_read).problems()}")

    # Gains built on materials of their own. Added: 2026-12-19
    def gm_material(name, output="Alpha", socket="Alpha"):
        mat = bpy.data.materials.new(name)
        MatUtils.get_node_tree(mat, create=True)
        tree = mat.node_tree
        shader = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = gm_image
        tree.links.new(tex.outputs[output], shader.inputs[socket])
        plane = bpy.data.objects.new(f"{mat.name}_plane", bpy.data.meshes.new(f"{mat.name}_plane"))
        plane.data.materials.append(mat)
        bpy.context.scene.collection.objects.link(plane)
        return mat, tree, plane

    def gm_state(tree):
        links = [(ln.from_node.name, ln.from_socket.identifier, ln.to_node.name, ln.to_socket.identifier) for ln in tree.links]
        return sorted(node.name for node in tree.nodes), sorted(links)

    def gm_on(material, channel, expr="a * 0.5"):
        return {
            **gm_graph,
            "nodes": [*gm_graph["nodes"][:1], {"id": f"/{material}", "path": material, "kind": "material"}],
            "records": [
                {
                    "id": "gx_rec", "shape": "channel", "op": "expr", "target": f"/{material}.{channel}.gain",
                    "sources": [{"plug": "/gm_ctrl.fade", "role": "a"}], "params": {"expr": expr},
                },
            ],
        }  # fmt: skip

    # A record that fails takes back the multiply it made and gives back the link it
    # cut: the tree is as it was. The multiply was left in it. (A division a
    # condition guards, longer than a driver takes, fails once the gain is made.)
    gf_mat, gf_tree, gf_plane = gm_material("gf_mat")
    gf_before = gm_state(gf_tree)
    gf_long = "select(a > 0, {}, 0.0)".format(" + ".join(f"sin({k}.123456789 / a)" for k in range(1, 15)))
    gf_built = RigGraphBuilder().build(gm_on("gf_mat", "opacity", gf_long), [gf_plane, gm_ctrl])
    gf_failed = [entry for entry in gf_built["report"] if entry.get("kind") == "failed"]
    check(
        "a record on a gain that fails leaves the material's tree as it found it",
        gf_built["built"] == [] and len(gf_failed) == 1 and gm_state(gf_tree) == gf_before,
        f"{gf_built['report']} {gm_state(gf_tree)}",
    )
    # A color's gain a Mix holds is three places: each is driven alike.
    gc_mat, gc_tree, gc_plane = gm_material("gc_mat", "Color", "Base Color")
    gc_shader = next(node for node in gc_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    gc_tex = next(node for node in gc_tree.nodes if node.bl_idname == "ShaderNodeTexImage")
    gc_mix = gc_tree.nodes.new("ShaderNodeMix")
    gc_mix.data_type, gc_mix.blend_type = "RGBA", "MULTIPLY"
    gc_in = {socket.identifier: socket for socket in gc_mix.inputs}
    gc_in["Factor_Float"].default_value = 1.0
    gc_in["B_Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    gc_tree.links.new(gc_tex.outputs["Color"], gc_in["A_Color"])
    gc_tree.links.new(next(s for s in gc_mix.outputs if s.identifier == "Result_Color"), gc_shader.inputs["Base Color"])
    gc_places = MatManifest.gain(gc_mat, "baseColor") or []
    gc_built = RigGraphBuilder().build(gm_on("gc_mat", "baseColor"), [gc_plane, gm_ctrl])
    bpy.context.view_layer.update()
    gc_driven = sorted((fc.data_path, fc.array_index) for fc in gc_tree.animation_data.drivers) if gc_tree.animation_data else []
    gc_values = [gc_tree.path_resolve(path)[index] for path, index in gc_places]
    check(
        "a color's gain held in three places is driven in each, alike",
        gc_built["built"] == ["gx_rec"] and len(gc_places) == 3 and gc_driven == sorted(gc_places) and all(abs(v - 0.25) < 1e-6 for v in gc_values),
        f"{gc_built['report']} {gc_places} {gc_driven} {gc_values}",
    )
    # The material of that name is taken already: the one worn, which Blender numbered, is driven.
    gn_taken = bpy.data.materials.new("gn_mat")
    gn_mat, gn_tree, gn_plane = gm_material("gn_mat")
    gn_built = RigGraphBuilder().build(gm_on("gn_mat", "opacity"), [gn_plane, gm_ctrl])
    gn_driven = [fc.data_path for fc in gn_tree.animation_data.drivers] if gn_tree.animation_data else []
    gn_untouched = gn_taken.node_tree is None or gn_taken.node_tree.animation_data is None
    check(
        "a material Blender numbered is the one its objects wear",
        gn_mat.name != "gn_mat" and gn_built["built"] == ["gx_rec"] and len(gn_driven) == 1 and gn_untouched,
        f"{gn_mat.name} {gn_built['report']} {gn_driven}",
    )
    # --- Every word of the grammar: one driver that needs no script, computing what the
    # word means (``ptk.RigExpr.value``) and read back as it was said. Bug: a ``remap``
    # was written with no clamp (25 where Maya's ``remapValue`` holds 20) and read back
    # as arithmetic. Fixed: 2026-12-19
    import ast as gw_ast

    gw_words = (
        "abs(a)", "min(a, b)", "max(a, b)", "clamp(a, -4.0, c)", "floor(a)", "ceil(a)", "sqrt(c)", "sin(a)", "cos(a)", "tan(a)",
        "atan2(a, b)", "lerp(a, b, c)", "remap(a, 1.0, 5.0, b, 20.0)", "remap(a, b, c, 0.0, 1.0)", "remap(a, 0.0, 1.0, b, c)",
        "lerp(a, b, clamp(c, 0.0, 1.0))", "select(a > b, a, 2.0)", "a + b * c", "a - b * c", "a * b", "a / b", "a % b", "c ** b",
        "floor(a / b)", "sin(a) % b + lerp(a, b, c) ** 2.0",
        "trunc(a / b)", "round(a / b)", "exp(a / 10.0)", "log(c)", "asin(sin(a))", "acos(cos(a))", "atan(a)", "smoothstep(0.0, 5.0, a)",
        "a > b and c > 2.0", "a > b or c > 2.0", "not a > b",
    )  # fmt: skip
    gw_called = {n.func.id for word in gw_words for n in gw_ast.walk(gw_ast.parse(word)) if isinstance(n, gw_ast.Call)}
    gw_ctrl = bpy.data.objects.new("gw_ctrl", None)
    bpy.context.scene.collection.objects.link(gw_ctrl)
    for gw_k in "abc":
        gw_ctrl[gw_k] = 0.0
    gw_outs = []
    for gw_i in range(len(gw_words)):
        gw_outs.append(bpy.data.objects.new(f"gw_out{gw_i}", None))
        bpy.context.scene.collection.objects.link(gw_outs[-1])
        gw_outs[-1]["held"] = 0.0
    gw_graph = {
        "version": 1,
        "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "fps": 24.0, "census": {}},
        "policy": {"fallback": "bake"},
        "nodes": [{"id": "/gw_ctrl"}] + [{"id": f"/gw_out{i}"} for i in range(len(gw_words))],
        "records": [
            {
                "id": f"gw_{i}", "shape": "channel", "op": "expr", "target": f"/gw_out{i}.held",
                "sources": [{"plug": f"/gw_ctrl.{k}", "role": k} for k in "abc" if k in ptk.RigExpr.names(word)],
                "params": {"expr": word},
            }
            for i, word in enumerate(gw_words)
        ],
    }  # fmt: skip
    gw_built = RigGraphBuilder().build(gw_graph, [gw_ctrl, *gw_outs])
    gw_said = {}
    for gw_i, gw_out in enumerate(gw_outs):
        for fc in gw_out.animation_data.drivers if gw_out.animation_data else ():
            gw_said[gw_i] = (fc.driver.expression, fc.driver.is_simple_expression)
    gw_off = []
    for gw_at in ({"a": -7.0, "b": 3.0, "c": 0.25}, {"a": 7.0, "b": -3.0, "c": 2.0}, {"a": 0.4, "b": 1.5, "c": 0.5}, {"a": 6.0, "b": 2.0, "c": 4.0}):
        for gw_k, gw_v in gw_at.items():
            gw_ctrl[gw_k] = gw_v
        gw_ctrl.update_tag()
        bpy.context.view_layer.update()
        for gw_i, word in enumerate(gw_words):
            meant = ptk.RigExpr.value(word, gw_at)
            if not abs(gw_outs[gw_i]["held"] - meant) <= 1e-5 * max(1.0, abs(meant)):
                gw_off.append((word, gw_at, gw_outs[gw_i]["held"], meant))
    check(
        "every word of the grammar is one driver that needs no script",  # but a key curve's, which is a driver's own keys
        gw_called == set(ptk.RigExpr.MEANS) - {"keyed"} and sorted(gw_built["built"]) == sorted(f"gw_{i}" for i in range(len(gw_words)))
        and len(gw_said) == len(gw_words) and all(simple for _text, simple in gw_said.values()),
        f"words={sorted(set(ptk.RigExpr.MEANS) ^ gw_called)} unbuilt={sorted(set(r['id'] for r in gw_graph['records']) - set(gw_built['built']))} "
        f"scripted={[text for text, simple in gw_said.values() if not simple]} report={[e for e in gw_built['report'] if e.get('kind') == 'failed'][:3]}",
    )  # fmt: skip
    check("and computes what the word means, a remainder's sign and a range's ends with it", not gw_off, str(gw_off[:6]))
    gw_back = {
        r["target"]: r["params"].get("expr") for r in RigGraphExtractor().extract()["records"]
        if r["shape"] == "channel" and r["target"].startswith("/gw_out")
    }  # fmt: skip
    gw_changed = [(word, gw_back.get(f"/gw_out{i}.held")) for i, word in enumerate(gw_words) if gw_back.get(f"/gw_out{i}.held") != ptk.RigExpr.reduce(word)]
    check("and is read back as it was said", not gw_changed, str(gw_changed))

    # ---- a place in the world is one World Space variable -------------------------------
    # Added: 2026-12-20. A driver reading where a parented object or a bone stands in the
    # world was opaque on the way out and had no builder on the way in ("no measure
    # 'place'"), so a rig made in Blender under a parent was baked. Read as the graph's
    # place measure, it is built again as the variable it was, and plays the same values.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    pw_grp, pw_kid = empty("pw_grp", (1, 2, 3)), empty("pw_kid", (0.5, 0.25, 0.0))
    pw_kid.parent = pw_grp
    pw_arm = RigUtils.create_armature("pw_skel", collection=coll)
    pw_arm.parent = pw_grp
    pw_bones = RigUtils.add_bone_chain(pw_arm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="pw")
    for frame, at, turn in ((1, (1, 2, 3), 0.0), (10, (2, -1, 4), 0.9), (20, (-1, 3, 2), -0.4)):
        pw_grp.location, pw_grp.rotation_euler = at, (0.2, 0.0, turn)
        pw_grp.keyframe_insert("location", frame=frame)
        pw_grp.keyframe_insert("rotation_euler", frame=frame)
    pw_out, pw_far = empty("pw_out"), empty("pw_far")

    def pw_drive(obj, index, expression, reads):
        fc = obj.driver_add("location", index)
        fc.driver.type, fc.driver.expression = "SCRIPTED", expression
        for name, (held, bone, channel) in reads.items():
            RigUtils.add_transform_var(fc, name, held, channel, "WORLD_SPACE")
            fc.driver.variables[name].targets[0].bone_target = bone
        return fc

    pw_drive(pw_out, 0, "a * 2.0 + 0.5", {"a": (pw_kid, "", "LOC_X")})
    pw_drive(pw_far, 2, "a - b", {"a": (pw_arm, pw_bones[1], "LOC_Z"), "b": (pw_kid, "", "LOC_Y")})
    pw_before = AnimUtils.get_motion_check([pw_out, pw_far], frames=(1, 7, 15), curves=False)
    bpy.context.scene.frame_set(1)
    pw_graph = RigGraphExtractor().extract()
    for obj in (pw_out, pw_far):
        obj.animation_data_clear()
    pw_out.location = pw_far.location = (0.0, 0.0, 0.0)
    pw_res = RigGraphBuilder().build(pw_graph, list(bpy.data.objects))
    pw_after = AnimUtils.compare_motion(None, pw_before)
    pw_places = sorted(r["id"] for r in pw_graph["records"] if any(s.get("measure") == "place" for s in r["sources"]))
    check(
        "a driver reading a node's place in the world is built again as one, and plays as it did",
        len(pw_places) == 2 and sorted(pw_res["built"]) == pw_places and pw_after.ok
        and all(len({m.tobytes() for m in track.matrices}) == 3 for track in pw_before.tracks),
        f"places={pw_places} built={pw_res['built']} {pw_after} "
        f"report={[e for e in pw_res['report'] if e.get('kind') == 'failed']}",
    )
    # A graph read from a file that stands Y up in centimeters: the import's frame, and the
    # frame its source read the world through, fold into the read as a constant.
    bpy.context.scene.frame_set(10)
    pw_upright = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    pw_maya = {
        "version": 1, "source": {"app": "maya", "linear_unit": "cm", "up_axis": "y", "census": {}}, "policy": {"fallback": "bake"},
        "nodes": [{"id": "/pw_grp"}, {"id": "/pw_grp/pw_kid"}, {"id": "/pw_out"}],
        "records": [
            {"id": "m_framed", "shape": "channel", "op": "linear", "target": "/pw_out.framed", "params": {"scale": 1.0, "offset": 0.0},
             "sources": [{"role": "a", "measure": "place", "id": "/pw_grp/pw_kid", "part": "ty", "frame": pw_upright}]},
            {"id": "m_bare", "shape": "channel", "op": "linear", "target": "/pw_out.bare", "params": {"scale": 1.0, "offset": 0.0},
             "sources": [{"role": "a", "measure": "place", "id": "/pw_grp/pw_kid", "part": "tz"}]},
            {"id": "m_turn", "shape": "channel", "op": "linear", "target": "/pw_out.turn", "params": {"scale": 1.0, "offset": 0.0},
             "sources": [{"role": "a", "measure": "place", "id": "/pw_grp/pw_kid", "part": "ry", "order": "xyz"}]},
        ],
    }  # fmt: skip
    pw_res = RigGraphBuilder().build(pw_maya, list(bpy.data.objects))
    bpy.context.scene.frame_set(10)
    pw_y = pw_kid.matrix_world.translation.y
    pw_got = {name: round(float(pw_out.get(name, 0.0)), 4) for name in ("framed", "bare", "turn")}
    pw_up = Matrix(((1, 0, 0), (0, 0, 1), (0, -1, 0)))  # Blender's world as a Y-up one
    pw_turn = math.degrees((pw_up @ pw_kid.matrix_world.to_3x3()).to_euler("XYZ").y)
    check(
        "a source's own world, and a frame it reads it through, fold into the read; its turn there is worked out",
        sorted(pw_res["built"]) == ["m_bare", "m_framed", "m_turn"]
        and pw_got == {"framed": round(100.0 * pw_y, 4), "bare": round(-100.0 * pw_y, 4), "turn": round(pw_turn, 4)}
        and abs(pw_y) > 0.1 and abs(pw_turn) > 1.0,
        f"built={pw_res['built']} got={pw_got} y={pw_y} turn={pw_turn} report={[e for e in pw_res['report'] if e.get('kind') == 'failed']}",
    )

    # ---- a twist about an IK's chain: the pole angle that holds it ---------------------
    # Added: 2026-12-20. A twist was refused ("not built yet") and the IK baked, so a chain
    # a pole angle stood off its pole's plane came back with no IK. The pole angle is
    # turned until the chain stands as far off its pole's plane as the record says, from
    # the pose its solver starts from (here its rest, as the IK read had it): built, it
    # plays as the IK it was read from.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    tw_goal, tw_pole = empty("tw_goal", (1.2, 0.6, 0.2)), empty("tw_pole", (1.0, -0.5, 3.0))
    tw_arm = RigUtils.create_armature("tw_skel", collection=coll)
    tw_bones = RigUtils.add_bone_chain(tw_arm, [(0, 0, 0), (1, 0, 0.3), (2, 0, 0)], prefix="tw")
    tw_ik = tw_arm.pose.bones[tw_bones[-1]].constraints.new("IK")
    tw_ik.target, tw_ik.pole_target, tw_ik.chain_count, tw_ik.pole_angle = tw_goal, tw_pole, 2, 0.6
    for frame, at in ((1, (1.2, 0.6, 0.2)), (10, (1.5, 0.2, 0.6)), (20, (0.9, 0.9, -0.3))):
        tw_goal.location = at
        tw_goal.keyframe_insert("location", frame=frame)

    tw_before = AnimUtils.get_motion_check([tw_arm], frames=(1, 7, 15), curves=False)
    bpy.context.scene.frame_set(1)
    tw_graph = RigGraphExtractor().extract()
    tw_said = [r["params"].get("twist") for r in tw_graph["records"] if r["op"] == "ik"]
    tw_arm.pose.bones[tw_bones[-1]].constraints.remove(tw_ik)
    tw_res = RigGraphBuilder().build(tw_graph, list(bpy.data.objects))
    tw_after = AnimUtils.compare_motion(None, tw_before)
    check(
        "an IK whose chain a twist stands off its pole's plane is built, and plays as it did",
        len(tw_said) == 1 and abs(tw_said[0]) > 5.0 and [r["id"] for r in tw_graph["records"] if r["op"] == "ik"] == tw_res["built"]
        and tw_after.ok and len({m.tobytes() for m in tw_before.tracks[-1].matrices}) == 3,
        f"twist={tw_said} built={tw_res['built']} {tw_after} "
        f"report={[e for e in tw_res['report'] if e.get('kind') == 'failed']}",
    )

    # 2026-12-22: one space's offset is the file's word too, as several spaces' are. Taken
    # from where the driven stood, a scene's rounded numbers came in with it, and each trip
    # added the last one's (a hose's second landing stood 0.007 cm off).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    os_lead, os_driven = (bpy.data.objects.new(name, None) for name in ("os_lead", "os_driven"))
    for os_made in (os_lead, os_driven):
        bpy.context.scene.collection.objects.link(os_made)
    os_lead.location, os_driven.location = (1.0, 2.0, 3.0), (1.5, 2.007, 3.0)
    bpy.context.view_layer.update()
    os_res = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/os_lead"}, {"id": "/os_driven"}],
            "records": [
                {
                    "id": "os_held",
                    "shape": "transform",
                    "op": "blend",
                    "target": {"id": "/os_driven", "channels": ["translate", "rotate"]},
                    "sources": [{"id": "/os_lead", "role": "space", "weight": 1.0, "offset": {"translate": [0.5, 0.0, 0.0]}}],
                    "params": {"compose": "matrix", "maintain_offset": True},
                }
            ],
        },
        [os_lead, os_driven],
    )
    bpy.context.view_layer.update()
    os_off = (os_driven.matrix_world.translation - Vector((1.5, 2.0, 3.0))).length
    check(
        "one space holds its driven at the offset the file states, wherever the driven stood",
        os_res["built"] == ["os_held"] and os_off < 1e-5,
        f"built={os_res['built']} off={os_off} report={os_res['report']}",
    )

    # Bug, fixed 2026-12-23: a bone turned back onto its joint's axes took its channels and its
    # keys along, and left its locks, what its IK may turn it by and its own limits on the old ones.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sw_arm = bpy.data.objects.new("sw_rig", bpy.data.armatures.new("sw_rig"))
    bpy.context.scene.collection.objects.link(sw_arm)
    bpy.context.view_layer.objects.active = sw_arm
    bpy.ops.object.mode_set(mode="EDIT")
    sw_edit = sw_arm.data.edit_bones.new("held")
    sw_edit.head, sw_edit.tail = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    sw_pose = sw_arm.pose.bones["held"]
    sw_pose.rotation_mode, sw_pose.rotation_euler, sw_pose.location = "YXZ", (0.5, -0.6, 0.7), (1.0, 2.0, 3.0)
    sw_pose.lock_rotation, sw_pose.lock_ik_x, sw_pose.ik_stiffness_z = (True, False, False), True, 0.25
    sw_pose.use_ik_limit_z, sw_pose.ik_min_z, sw_pose.ik_max_z = True, -0.1, 0.4
    RigUtils.limit(sw_pose, "rotation_euler", {0: (-0.2, 0.3), 2: (None, 0.1)}, sw_pose.rotation_mode)
    RigUtils.limit(sw_pose, "location", {0: (0.0, 0.5), 2: (-1.0, None)})

    def sw_said():
        names = [f"{name}_{axis}" for name in ("use_ik_limit", "ik_min", "ik_max", "lock_ik", "ik_stiffness") for axis in "xyz"]
        out = [round(float(getattr(sw_pose, name)), 5) + 0.0 for name in names] + list(sw_pose.lock_rotation) + [sw_pose.rotation_mode]
        for con in sw_pose.constraints:
            out += [round(float(getattr(con, f"{end}_{axis}")), 5) + 0.0 for end in ("min", "max") for axis in "xyz"] + [getattr(con, "euler_order", "")]
        return out

    def sw_stands():
        bpy.context.view_layer.update()
        return sw_arm.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones["held"].matrix.copy()

    sw_turn = [[0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]]
    sw_was, sw_at, sw_builder = sw_said(), sw_stands(), RigGraphBuilder()
    sw_builder._unglued = {}
    sw_builder._swap_back(sw_arm, {"held": sw_turn})
    sw_there, sw_on = sw_stands() @ Matrix(sw_turn).to_4x4(), sw_said()
    check(
        "a bone turned back onto its joint's axes is held on them as it was: its limits play the same",
        RigVerify.worst(abs(a - b) for one, two in zip(sw_at, sw_there) for a, b in zip(one, two)) < 1e-5
        and (sw_pose.lock_ik_y, sw_pose.use_ik_limit_z, round(sw_pose.ik_min_z, 5), round(sw_pose.ik_max_z, 5)) == (True, True, -0.4, 0.1)
        and list(sw_pose.lock_rotation) == [False, True, False] and sw_on != sw_was,
        f"{sw_at} {sw_there} {sw_on}",
    )
    sw_builder._swap_back(sw_arm, {"held": [list(row) for row in zip(*sw_turn)]})
    check("and turned again, it is held as it was", sw_said() == sw_was, f"{sw_was} {sw_said()}")

    # ---- a chain its goal's own turn holds: Maya's single chain solver ---------
    # Bug, fixed 2026-12-23: a joint alone under it (a foot's ball, its toe) was bent by
    # Blender's own IK, which heeds no turn of its goal: 29 degrees off, and unsaid. A person's
    # own turn and aim of a bone is read as those two constraints still.
    def rolled_scene(count):
        """A chain of *count* bones, a goal where it ends, and the graph of the IK that ties them."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm = RigUtils.create_armature("roll_arm")
        names = RigUtils.add_bone_chain(arm, [(0, 0, 0), (0, 0.5, 2), (0, 0, 4)][: count + 1], prefix="r")
        goal = bpy.data.objects.new("roll_goal", None)
        bpy.context.collection.objects.link(goal)
        goal.matrix_world = arm.pose.bones[names[-1]].matrix @ Matrix.Translation((0.0, arm.data.bones[names[-1]].length, 0.0))
        bpy.context.view_layer.update()
        chain = ["/" + "/".join(names[: at + 1]) for at in range(count)]
        record = {
            "id": "r_ik",
            "shape": "transform",
            "op": "ik",
            "target": {"chain": chain, "channels": ["rotate"]},
            "sources": [{"id": "/roll_goal", "role": "goal"}],
            "params": {"solver": "single_chain", "twist": 0.0, "pole_ref": {"kind": "goal"}, "tip": [0.0, arm.data.bones[names[-1]].length, 0.0]},
        }
        graph = {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "fps": 24.0, "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [*({"id": node, "kind": "joint", "rest": {"preferred_angle": [0.0, 0.0, 0.0]}} for node in chain), {"id": "/roll_goal"}],
            "records": [record],
        }
        return arm, names, goal, graph

    def rolled_axes(arm, name):
        bpy.context.view_layer.update()
        return arm.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[name].matrix.to_3x3().normalized()

    for rc_count, rc_solves in ((1, []), (2, ["IK"])):
        rc_arm, rc_names, rc_goal, rc_graph = rolled_scene(rc_count)
        rc_before = {o.name for o in bpy.data.objects}
        rc_stood = [rolled_axes(rc_arm, name) for name in rc_names]
        rc_builder = RigGraphBuilder()
        rc_result = rc_builder.build(rc_graph, [rc_arm, rc_goal])
        rc_kinds = [con.type for name in rc_names for con in rc_arm.pose.bones[name].constraints]
        rc_kept = max(was.to_quaternion().rotation_difference(rolled_axes(rc_arm, name).to_quaternion()).angle for name, was in zip(rc_names, rc_stood))
        rc_goal.matrix_world = Matrix.LocRotScale(rc_goal.location, Euler((0.5, -0.9, 0.7)), None) @ rc_goal.matrix_world.to_3x3().to_4x4()
        rc_reach, rc_by = rc_goal.location.copy(), Euler((0.5, -0.9, 0.7)).to_matrix()  # turned as its goal is, then the shortest way back to it
        rc_wants = (rc_by @ rc_reach).rotation_difference(rc_reach).to_matrix() @ rc_by @ rc_stood[-1]
        rc_off = rc_wants.to_quaternion().rotation_difference(rolled_axes(rc_arm, rc_names[-1]).to_quaternion()).angle
        rc_read = [r for r in RigGraphExtractor().extract()["records"]]
        check(
            f"{rc_count} joint(s) whose goal's turn holds them stand as they stood, and turn as it does",
            rc_result["built"] == ["r_ik"] and [kind for kind in rc_kinds if kind == "IK"] == rc_solves and rc_kept < 1e-3 and rc_off < 1e-3,
            f"{rc_result['report']} {rc_kinds} off by {rc_kept}, turned by {rc_off}",
        )
        check(
            "and are read back as the one IK they were",
            [(r["op"], r["target"]["chain"], r["params"]["solver"], r["params"].get("pole_ref"), [(s["role"], s["id"]) for s in r["sources"]]) for r in rc_read]
            == [("ik", ["/roll_arm" + node for node in rc_graph["records"][0]["target"]["chain"]], "single_chain", {"kind": "goal"}, [("goal", "/roll_goal")])],
            str(rc_read),
        )
        rc_builder.remove("r_ik")
        check("and are taken back whole", {o.name for o in bpy.data.objects} == rc_before and not any(rc_arm.pose.bones[name].constraints for name in rc_names), str({o.name for o in bpy.data.objects} - rc_before))

    # Bug, fixed 2026-12-23: Maya reads the numbers its goal shows in the axes of the joint as if
    # they were a turn's, so a size or a mirror between the two turns that joint: it was left unheld.
    # What stands at the top of a scene holds the unit in its size, which is none of the goal's own.
    def rolled_off(arm, name, goal, within, over=1.0):
        """How far the lone bone *name* stands off Maya's law for *goal*, read in what its joint hangs
        in, *within* (4x4, in the armature's space), its rest turned *over* (-1) where that mirrors it."""
        hangs, pose = arm.matrix_world @ within, arm.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[name]
        axes = (within.inverted() @ arm.data.bones[name].matrix_local).to_3x3() * over
        seen = axes.inverted() @ (hangs.inverted() @ goal.matrix_world).to_3x3()
        read = ptk.MaMatrix.from_quaternion(ptk.MaMatrix.quaternion([v for row in seen.transposed().to_4x4() for v in row]))
        turn = axes @ Matrix([read[at : at + 3] for at in (0, 4, 8)]).transposed()
        reach = hangs.inverted() @ goal.matrix_world.translation - within.inverted() @ pose.head
        wants = (turn.col[1] * over).rotation_difference(reach).to_matrix() @ turn * over
        stands = (within.inverted() @ pose.matrix).to_3x3().normalized()
        return max(abs(a - b) for one, two in zip(wants.col, stands.col) for a, b in zip(one, two))

    rc_arm, rc_names, rc_goal, rc_graph = rolled_scene(1)
    rc_graph["source"].update(linear_unit="cm", up_axis="y")
    rc_above = bpy.data.objects.new("roll_above", None)
    bpy.context.collection.objects.link(rc_above)
    rc_arm.parent, rc_above.rotation_euler, rc_above.scale = rc_above, (0.3, -0.6, 0.2), (0.006, 0.014, -0.011)
    rc_goal.scale = (0.01, 0.01, 0.01)
    bpy.context.view_layer.update()
    rc_before = {o.name for o in bpy.data.objects}
    rc_builder = RigGraphBuilder()
    rc_result, rc_off = rc_builder.build(rc_graph, [rc_arm, rc_goal]), []
    for rc_angles in ((0.5, -0.9, 0.7), (2.8, 0.4, -1.9), (-0.2, 3.0, 0.1), (0.1, 0.2, 2.9)):
        rc_goal.matrix_world = Matrix.LocRotScale(rc_goal.location, Euler(rc_angles), rc_goal.scale)
        bpy.context.view_layer.update()
        rc_off.append(rolled_off(rc_arm, rc_names[0], rc_goal, Matrix.Identity(4)))
    check("a joint its goal's turn holds reads a size and a mirror between them as Maya does", rc_result["built"] == ["r_ik"] and max(rc_off) < 1e-4, f"{rc_result['report']} {rc_off}")
    rc_read = [(r["op"], r["params"].get("pole_ref"), [s["id"] for s in r["sources"]]) for r in RigGraphExtractor().extract()["records"]]
    check("and is read as the IK it is", rc_read == [("ik", {"kind": "goal"}, ["/roll_goal"])], str(rc_read))
    rc_builder.remove("r_ik")
    check("and taken back whole, its helpers with it", {o.name for o in bpy.data.objects} == rc_before, str({o.name for o in bpy.data.objects} - rc_before))

    # Bug, fixed 2026-12-24: a foot in the mirrored half of one skeleton. No rest holds a mirror, so
    # its bones stand turned over, and what its goal shows was read as if that half were not mirrored.
    for rc_under in (True, False):
        rc_arm, rc_names, rc_goal, rc_graph = rolled_scene(1)
        with RigUtils._active_mode(rc_arm, "EDIT"):
            rc_bone = rc_arm.data.edit_bones.new("half")
            rc_bone.head, rc_bone.tail, rc_bone.roll = (0.3, -1.0, 0.2), (0.1, -0.4, 0.5), 0.4
            rc_arm.data.edit_bones[rc_names[0]].parent = rc_bone
        rc_arm.data.bones["half"]["bound_size"] = (-1.0, 1.0, 1.0)
        rc_within = rc_arm.data.bones["half"].matrix_local @ Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
        if rc_under:  # the goal in that half too
            rc_half = bpy.data.objects.new("roll_half", None)
            bpy.context.collection.objects.link(rc_half)
            rc_half.matrix_world = rc_within
            bpy.context.view_layer.update()
            rc_goal.parent, rc_goal.location = rc_half, rc_within.inverted() @ rc_goal.location
        rc_graph["records"][0]["target"]["chain"] = [f"/half/{rc_names[0]}"]
        rc_graph["records"][0]["params"]["tip"][1] *= -1.0  # in the joint's own axes, which that half turns over from its bone's (measured in Maya 2025)
        rc_graph["nodes"] = [{"id": "/half"}, {"id": f"/half/{rc_names[0]}", "kind": "joint", "rest": {"preferred_angle": [0.0, 0.0, 0.0]}}, {"id": "/roll_goal"}]
        bpy.context.view_layer.update()
        rc_result, rc_off = RigGraphBuilder().build(rc_graph, [rc_arm, rc_goal]), []
        for rc_angles in ((0.5, -0.9, 0.7), (2.8, 0.4, -1.9), (-0.2, 3.0, 0.1)):
            rc_goal.rotation_euler = rc_angles
            bpy.context.view_layer.update()
            rc_off.append(rolled_off(rc_arm, rc_names[0], rc_goal, rc_within, -1.0))
        check(f"a joint in the mirrored half of a skeleton turns as its goal {'there' if rc_under else 'outside it'} does", rc_result["built"] == ["r_ik"] and max(rc_off) < 1e-4, f"{rc_result['report']} {rc_off}")

    rc_arm, rc_names, rc_goal, _graph = rolled_scene(1)
    rc_turn = bpy.data.objects.new("roll_turn", None)
    bpy.context.collection.objects.link(rc_turn)
    for rc_kind, rc_target in (("COPY_ROTATION", rc_turn), ("DAMPED_TRACK", rc_goal)):
        rc_arm.pose.bones[rc_names[0]].constraints.new(rc_kind).target = rc_target
    rc_read = RigGraphExtractor().extract()["records"]
    check(
        "a turn and an aim a person gave a bone are read as the two they are, no IK",
        [(r["op"], len(r["provenance"]), {s["id"] for s in r["sources"] if "id" in s} >= {"/roll_turn", "/roll_goal"}) for r in rc_read] == [("stack", 2, True)],
        str([(r["op"], r["provenance"]) for r in rc_read]),
    )

    # Bugs, fixed 2026-12-23: a bone its chain's solver had pointed down the chain took what hangs
    # under it along, up to 169 degrees off; and how it stood was forgotten, so a turn its record
    # then made at every frame alike went unsaid.
    from types import SimpleNamespace

    ro_arm, ro_names, ro_goal, ro_graph = rolled_scene(2)
    with RigUtils._active_mode(ro_arm, "EDIT"):
        ro_arm.data.edit_bones[ro_names[1]].use_connect = False
        ro_arm.data.edit_bones[ro_names[0]].tail = (0.7, 0.3, 0.6)
    ro_rider = bpy.data.objects.new("ro_rider", None)
    bpy.context.collection.objects.link(ro_rider)
    ro_rider.parent, ro_rider.parent_type, ro_rider.parent_bone = ro_arm, "BONE", ro_names[0]
    ro_rider.location, ro_rider.rotation_euler = (0.2, 0.5, -0.4), (0.3, 0.8, -0.5)
    ro_arm.pose.bones[ro_names[0]].rotation_mode = "XYZ"
    ro_arm.pose.bones[ro_names[0]].rotation_euler = (0.4, -0.2, 0.9)

    def ro_axes():
        return [list(axis) for axis in rolled_axes(ro_arm, ro_names[0]).col]

    ro_kept, ro_builder = {"/r_00": (1, ro_axes())}, RigGraphBuilder()
    ro_builder.build({**ro_graph, "records": []}, [ro_arm, ro_goal])
    ro_was, ro_builder._landing = ro_rider.matrix_world.copy(), SimpleNamespace(before=ro_kept)
    ro_builder._spelled_again(["/r_00"], ro_names[:1], ro_builder._orient_chain(ro_arm, ro_names))
    ro_now, ro_stands = ro_axes(), ro_rider.matrix_world.copy()
    ro_off = [max(abs(a - b) for one, two in zip(*pair) for a, b in zip(one, two)) for pair in ((ro_was, ro_stands), (ro_kept["/r_00"][1], ro_now), (ro_was.to_3x3(), rolled_axes(ro_arm, ro_names[0])))]
    check("what hangs under a bone pointed down its chain stays, and how that bone stood is kept on its new axes", ro_off[0] < 1e-5 and ro_off[1] < 1e-5 < ro_off[2], ro_off)

    # Found 2026-12-24: Blender writes a driven number back with its whole vector, in step with
    # nothing, so a keyed one beside it can show a frame late (7 to 556 of 300,000 as measured).
    def rc_said(moves, driven_axes=(1,), on="rc_held"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rc_lead, rc_held = (bpy.data.objects.new(name, None) for name in ("rc_lead", on))
        for rc_obj in (rc_lead, rc_held):
            bpy.context.scene.collection.objects.link(rc_obj)
        for rc_frame, rc_x in moves:
            rc_held.location[0] = rc_x
            rc_held.keyframe_insert("location", index=0, frame=rc_frame)
        rc_graph = {
            "nodes": [{"id": "/rc_lead"}, {"id": f"/{on}"}],
            "records": [
                {"id": f"rc_{a}", "shape": "channel", "op": "linear", "target": f"/{on}.translate.{'xyz'[a]}",
                 "sources": [{"plug": "/rc_lead.translate.y", "role": "a"}], "params": {"scale": 2.0, "offset": 0.0}}
                for a in driven_axes
            ],
        }  # fmt: skip
        rc_builder = RigGraphBuilder()
        rc_result = rc_builder.build(rc_graph, [rc_lead, rc_held])
        rc_builder.settle(rc_result)
        return rc_result["built"], [edit for edit in rc_result.get("edits") or [] if "a frame late" in edit]

    rc_both, rc_still, rc_alone = rc_said(((1, 0.0), (9, 4.0))), rc_said(((1, 3.0), (9, 3.0))), rc_said(())
    check("a number that moves by keys beside a driven one is told of, by its object's name", len(rc_both[0]) == 1 and len(rc_both[1]) == 1 and "rc_held" in rc_both[1][0], rc_both)
    check("and none that keys hold still, or that has no keys beside it", rc_still[0] and rc_alone[0] and not rc_still[1] and not rc_alone[1], (rc_still, rc_alone))

    # Bug, fixed 2026-12-25: how much a constraint acts, read off a driven key, failed its whole record.
    ks_keys = KeyCurve([CurveKey(0, 1, interpolation="step"), CurveKey(1, 1, interpolation="step"), CurveKey(2, 0, interpolation="step")]).to_dict()
    ks_feeds = {"/ks_util.w": [{"plug": "/ks_dial.translate.x", "role": "a"}, {"keys": ks_keys, "role": "k"}]}
    for ks_as, ks_params, ks_weight in (("share", {"blend": {"plug": "/ks_util.w"}, "blend_interp": "euler"}, 1.0), ("weight", {}, {"plug": "/ks_util.w"})):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        ks_made = [bpy.data.objects.new(name, None) for name in ("ks_dial", "ks_lead", "ks_held", "ks_reads")]
        for ks_obj in ks_made:
            bpy.context.scene.collection.objects.link(ks_obj)
        ks_dial, ks_lead, ks_held, ks_reads = ks_made
        ks_lead.rotation_euler[2] = 0.5
        ks_graph = {
            "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
            "nodes": [{"id": f"/{name}"} for name in ("ks_dial", "ks_lead", "ks_held", "ks_reads", "ks_util")],
            "records": [
                *({"id": f"ks_{at}", "shape": "channel", "op": "expr", "target": plug, "sources": sources, "params": {"expr": "keyed(k, a)"}} for at, (plug, sources) in enumerate(ks_feeds.items())),
                {"id": "ks_turn", "shape": "transform", "op": "blend", "target": {"id": "/ks_held", "channels": ["rotate"]},
                 "sources": [{"id": "/ks_lead", "role": "space", "weight": ks_weight}], "params": {"compose": "independent", "maintain_offset": False, "rest": {"rotate": [0.0, 0.0, 0.0]}, **ks_params}},
                {"id": "ks_read", "shape": "channel", "op": "linear", "target": "/ks_reads.translate.x",
                 "sources": [{"plug": "/ks_held.rotate.z", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}},
            ],
        }  # fmt: skip
        ks_result, ks_turns = RigGraphBuilder().build(ks_graph, ks_made), []
        for ks_x in (0.0, 1.0, 2.0):
            ks_dial.location[0] = ks_x
            ks_dial.update_tag()
            bpy.context.view_layer.update()
            ks_turns.append(round(ks_held.matrix_world.to_euler()[2], 4))
        check(f"a constraint's {ks_as} a driven key gives is live", {"ks_turn", "ks_read"} <= set(ks_result["built"]) and ks_turns == [0.5, 0.5, 0.0], (ks_result["report"], ks_turns))

    # Bug, fixed 2026-12-25: a target a constraint turns in part was read as it stood at the build,
    # so an average took the wrong side once a hand turned the axis left free past half a turn.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    tp_made = [bpy.data.objects.new(name, None) for name in ("tp_lead", "tp_near", "tp_free", "tp_held")]
    for tp_obj in tp_made:
        bpy.context.scene.collection.objects.link(tp_obj)
    tp_near, tp_free, tp_held = tp_made[1:]
    tp_near.rotation_euler[2] = math.radians(20.0)
    bpy.context.view_layer.update()
    tp_rest = {"compose": "independent", "maintain_offset": False, "rest": {"rotate": [0.0, 0.0, 0.0]}}
    tp_graph = {
        "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
        "nodes": [{"id": f"/{obj.name}", "rest": {"rotate": [0.0] * 3, "rotate_order": "xyz"}} for obj in tp_made],
        "records": [
            {"id": "tp_part", "shape": "transform", "op": "blend", "target": {"id": "/tp_free", "channels": ["rotate"]},
             "sources": [{"id": "/tp_lead", "role": "space", "weight": 1.0}], "params": {**tp_rest, "skip": {"rotate": ["z"]}}},
            {"id": "tp_mean", "shape": "transform", "op": "blend", "target": {"id": "/tp_held", "channels": ["rotate"]},
             "sources": [{"id": f"/{name}", "role": "space", "weight": 0.5, "far": False} for name in ("tp_near", "tp_free")],
             "params": {**tp_rest, "interp": "average"}},
        ],
    }  # fmt: skip
    tp_result, tp_turns = RigGraphBuilder().build(tp_graph, tp_made), []
    for tp_angle in (0.0, 100.0, 240.0):
        tp_free.rotation_euler[2] = math.radians(tp_angle)
        tp_free.update_tag()
        bpy.context.view_layer.update()
        tp_turns.append(round(math.degrees(tp_held.matrix_world.to_euler()[2]), 2))
    check("a mean follows the axis a constraint leaves free past half a turn", set(tp_result["built"]) == {"tp_part", "tp_mean"} and tp_turns == [10.0, 60.0, 130.0], (tp_result["report"], tp_turns))

    # Bug, fixed 2026-12-31: of the two sets of angles that say one turn, a copy that leaves an axis alone took
    # the one nearer what lay beneath it, as the node stood where it was built, and not the one Maya's constraint picks.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ow_lead, ow_held = ow_made = [bpy.data.objects.new(name, None) for name in ("ow_lead", "ow_held")]
    for ow_obj in ow_made:
        bpy.context.scene.collection.objects.link(ow_obj)
    ow_stood = ow_lead.rotation_euler[:] = ow_held.rotation_euler[:] = (-2.0, 0.4, -1.6)
    bpy.context.view_layer.update()
    ow_graph = {**tp_graph, "nodes": [{"id": f"/{obj.name}", "rest": {"rotate": [0.0] * 3, "rotate_order": "xyz"}} for obj in ow_made], "records": [
        {"id": "ow_part", "shape": "transform", "op": "blend", "target": {"id": "/ow_held", "channels": ["rotate"]},
         "sources": [{"id": "/ow_lead", "role": "space", "weight": 1.0}], "params": {"compose": "independent", "maintain_offset": False, "skip": {"rotate": ["y"]}}}]}  # fmt: skip
    ow_builder, ow_off = RigGraphBuilder(), {}
    ow_result = ow_builder.build(ow_graph, ow_made)
    for ow_angle in (0.4, 1.2, -0.9):
        ow_held.rotation_euler[1] = ow_angle
        ow_held.update_tag()
        bpy.context.view_layer.update()
        ow_turn = Euler((ow_stood[0], ow_angle, ow_stood[2])).to_quaternion().rotation_difference(ow_held.matrix_world.to_quaternion()).angle
        if min(ow_turn, 2.0 * math.pi - ow_turn) > 1e-4:
            ow_off[ow_angle] = ow_turn
    check("an axis a copy leaves alone is turned as its key says, wherever the node stood when built", ow_result["built"] == ["ow_part"] and not ow_off, (ow_result["report"], ow_off))

    # Bug, fixed 2026-12-25: a channel a constraint sets, of an object that hangs on a bone, was read as the
    # armature sees it, so a control a person sized or turned got into every stretch that reads one.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    hb_arm = bpy.data.objects.new("hb_arm", bpy.data.armatures.new("hb_arm"))
    bpy.context.scene.collection.objects.link(hb_arm)
    with RigUtils._active_mode(hb_arm, "EDIT"):
        hb_bone = hb_arm.data.edit_bones.new("hb_ctl")
        hb_bone.head, hb_bone.tail = (1.0, 2.0, 0.0), (1.0, 2.0, 0.7)
    hb_goal, hb_held, *hb_reads = hb_made = [bpy.data.objects.new(name, None) for name in ("hb_goal", "hb_held", "hb_reads", "hb_sized")]
    for hb_obj in hb_made:
        bpy.context.scene.collection.objects.link(hb_obj)
    hb_held.parent, hb_held.parent_type, hb_held.parent_bone = hb_arm, "BONE", "hb_ctl"
    hb_held.matrix_parent_inverse = Matrix.Translation((0.1, -0.7, 0.2)) @ Matrix.Rotation(0.3, 4, "X")
    hb_goal.location = (3.0, 1.0, 2.0)
    hb_goal.scale = (2.0, 1.0, 1.5)
    bpy.context.view_layer.update()
    hb_held_id, hb_plain = "/hb_arm/hb_ctl/hb_held", {"compose": "independent", "maintain_offset": False}
    hb_graph = {
        "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
        "nodes": [{"id": "/hb_goal"}, {"id": "/hb_arm"}, {"id": "/hb_arm/hb_ctl", "kind": "joint"}, {"id": hb_held_id}, {"id": "/hb_reads"}, {"id": "/hb_sized"}],
        "records": [
            {"id": "hb_place", "shape": "transform", "op": "blend", "target": {"id": hb_held_id, "channels": ["translate"]},
             "sources": [{"id": "/hb_goal", "role": "space", "weight": 1.0}], "params": hb_plain},
            {"id": "hb_size", "shape": "transform", "op": "blend", "target": {"id": hb_held_id, "channels": ["scale"]},
             "sources": [{"id": "/hb_goal", "role": "space", "weight": 1.0}], "params": hb_plain},
            *({"id": f"hb_{to}_{axis}", "shape": "channel", "op": "linear", "target": f"/{to}.translate.{axis}",
               "sources": [{"plug": f"{hb_held_id}.{what}.{axis}", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}}
              for to, what in (("hb_reads", "translate"), ("hb_sized", "scale")) for axis in "xyz"),
        ],
    }  # fmt: skip
    hb_result, hb_off = RigGraphBuilder().build(hb_graph, [hb_arm, *hb_made]), {}
    for hb_how, hb_size, hb_turn in (("plain", (1.0, 1.0, 1.0), 0.0), ("turned", (1.0, 1.0, 1.0), 0.8), ("sized", (2.0, 2.0, 2.0), 0.8), ("unevenly", (2.0, 0.5, 1.25), 0.8), ("mirrored", (-1.0, 1.0, 1.0), 0.0)):
        hb_pose = hb_arm.pose.bones["hb_ctl"]
        hb_pose.scale, hb_pose.rotation_mode, hb_pose.rotation_euler, hb_pose.location = hb_size, "XYZ", (0.0, hb_turn, 0.0), (0.4, 0.0, 0.1)
        bpy.context.view_layer.update()
        hb_hangs = hb_arm.matrix_world @ hb_pose.matrix @ RigUtils.rest_under(hb_held)
        hb_stands = hb_hangs.inverted() @ hb_goal.matrix_world.translation
        hb_off[hb_how] = round((hb_reads[0].matrix_world.translation - hb_stands).length, 5)
        if hb_how in ("plain", "turned", "sized"):
            hb_own = (hb_hangs.inverted() @ hb_held.matrix_world).to_scale()
            hb_off[f"{hb_how} size"] = round((hb_reads[1].matrix_world.translation - hb_own).length, 5)
    check("a constrained object's channel is read in the bone it hangs on, however that is turned and sized", {r["id"] for r in hb_graph["records"]} <= set(hb_result["built"]) and not any(hb_off.values()), (hb_off, [e for e in hb_result["report"] if e.get("reason") != "built"]))
    hb_home = {str(r["target"]): r["sources"] for r in RigGraphExtractor().extract()["records"] if r["shape"] == "channel"}
    hb_plugs = {f"/{to}.translate.{axis}": f"{hb_held_id}.{what}.{axis}" for to, what in (("hb_reads", "translate"), ("hb_sized", "scale")) for axis in "xyz"}
    check("and told again as that channel", {to: [s.get("plug") for s in sources] for to, sources in hb_home.items()} == {to: [plug] for to, plug in hb_plugs.items()}, hb_home)

    # Bug, fixed 2026-12-25: an object at the top of a Y-up file holds that turn in its delta, and a size
    # constraint that skips an axis skipped another: a Copy Scale goes by the owner's own axes.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ss_ctl, ss_held = ss_made = [bpy.data.objects.new(name, None) for name in ("ss_ctl", "ss_held")]
    for ss_obj in ss_made:
        bpy.context.scene.collection.objects.link(ss_obj)
        ss_obj.delta_rotation_euler[0] = math.radians(90.0)
    bpy.context.view_layer.update()
    ss_seen = {}
    for ss_skip in "xyz":
        ss_ctl.scale = (1.0, 1.0, 1.0)
        bpy.context.view_layer.update()
        ss_builder = RigGraphBuilder()
        ss_result = ss_builder.build({
            "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"}, "nodes": [{"id": "/ss_ctl"}, {"id": "/ss_held"}],
            "records": [{"id": "ss_size", "shape": "transform", "op": "blend", "target": {"id": "/ss_held", "channels": ["scale"]}, "sources": [{"id": "/ss_ctl", "role": "space", "weight": 1.0}],
                         "params": {"compose": "independent", "maintain_offset": False, "skip": {"scale": [ss_skip]}}}],
        }, ss_made)  # fmt: skip
        ss_ctl.scale = (2.0, 3.0, 4.0)
        bpy.context.view_layer.update()
        ss_told = [r["params"].get("skip") for r in RigGraphExtractor().extract()["records"] if r["op"] == "blend"]
        ss_seen[ss_skip] = (ss_result["built"], [round(column.length, 3) for column in ss_held.matrix_world.to_3x3().transposed()], ss_told)
        ss_builder.remove("ss_size")
    ss_want = {skip: (["ss_size"], [1.0 if axis == skip else size for axis, size in zip("xyz", (2.0, 3.0, 4.0))], [{"scale": [skip]}]) for skip in "xyz"}
    check("a size constraint that skips an axis skips that one, of an object with a delta turn too", ss_seen == ss_want, ss_seen)

    # Bug, fixed 2026-12-25: a weight that stands still beside a driven one was read by no name, so what
    # reads an angle of that node failed, and its rig with it.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sw_made = [bpy.data.objects.new(name, None) for name in ("sw_a", "sw_b", "sw_held", "sw_dial", "sw_reads")]
    for sw_obj in sw_made:
        bpy.context.scene.collection.objects.link(sw_obj)
    sw_a, sw_b, sw_held, sw_dial, sw_reads = sw_made
    sw_a.rotation_euler[2], sw_dial["much"] = 0.5, 1.0
    bpy.context.view_layer.update()
    sw_result, sw_got = RigGraphBuilder().build({
        "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
        "nodes": [{"id": f"/{obj.name}", "rest": {"rotate": [0.0] * 3, "rotate_order": "xyz"}} for obj in sw_made],
        "records": [
            {"id": "sw_turn", "shape": "transform", "op": "blend", "target": {"id": "/sw_held", "channels": ["rotate"]},
             "sources": [{"id": "/sw_a", "role": "space", "weight": {"plug": "/sw_dial.much"}}, {"id": "/sw_b", "role": "space", "weight": 0.0}],
             "params": {"compose": "independent", "maintain_offset": False, "interp": "shortest", "rest": {"rotate": [0.0, 0.0, 0.0]}}},
            {"id": "sw_read", "shape": "channel", "op": "linear", "target": "/sw_reads.translate.x", "sources": [{"plug": "/sw_held.rotate.z", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}},
        ],
    }, sw_made), []  # fmt: skip
    for sw_much in (1.0, 0.0):
        sw_dial["much"] = sw_much
        for _once_more in range(2):
            sw_dial.update_tag()
            bpy.context.view_layer.update()
        sw_got.append(round(sw_reads.matrix_world.translation.x, 3))
    check("an angle of a node is read with one of its weights still", set(sw_result["built"]) == {"sw_turn", "sw_read"} and sw_got == [round(math.degrees(0.5), 3), 0.0], (sw_got, [e for e in sw_result["report"] if e.get("reason") != "built"]))

    # Bug, fixed 2026-12-25: a program's input held in another unit than the graph tells it in (a cone, in
    # radians here) was told in both, 57.3 times off at home.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    pu_data = bpy.data.lights.new("pu_lamp", "SPOT")
    pu_data.spot_size = math.radians(60.0)
    pu_lamp, pu_ctl = pu_made = [bpy.data.objects.new("pu_lamp", pu_data), bpy.data.objects.new("pu_ctl", None)]
    for pu_obj in pu_made:
        bpy.context.scene.collection.objects.link(pu_obj)
    pu_word = RigGraphBuilder.numbers_of(pu_lamp)[pu_data]["spot_size"][0]
    RigGraphBuilder().build({
        "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"}, "nodes": [{"id": "/pu_lamp"}, {"id": "/pu_ctl"}, {"id": "/pu", "kind": "program"}],
        "records": [
            {"id": "pu_math", "shape": "channel", "op": "program", "target": "/pu.O", "sources": [{"plug": f"/pu_lamp.stated.{pu_word}", "role": "I0"}], "params": {"program": "O[0] = I[0] * 0.01"}},
            {"id": "pu_out", "shape": "channel", "op": "linear", "target": "/pu_ctl.scale.x", "sources": [{"plug": "/pu.O[0]", "role": "a"}], "params": {"scale": 1.0, "offset": 0.0}},
        ],
    }, pu_made)  # fmt: skip
    pu_told = [r["params"]["program"] for r in RigGraphExtractor().extract()["records"] if r["op"] == "program"]
    check("a program's number comes home in the unit it left in", len(pu_told) == 1 and "= I[0] * 0.01\n" in pu_told[0], pu_told)

    # Bug, fixed 2026-12-26: the pole angle was measured in the world, and Blender solves in the armature:
    # a limb that landed tilted under an uneven group was turned about itself by degrees, and baked.
    for ue_how, ue_size in (("even", (1.0, 1.0, 1.0)), ("uneven", (1.6, 0.6, 1.0)), ("uneven and mirrored", (-1.6, 0.6, 1.0))):
        for ue_twist in (0.0, 30.0):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            ue_arm = bpy.data.objects.new("ue_arm", bpy.data.armatures.new("ue_arm"))
            ue_goal, ue_pole = (bpy.data.objects.new(name, None) for name in ("ue_goal", "ue_pole"))
            for ue_obj in (ue_arm, ue_goal, ue_pole):
                bpy.context.scene.collection.objects.link(ue_obj)
            bpy.context.view_layer.objects.active = ue_arm
            bpy.ops.object.mode_set(mode="EDIT")
            ue_up, ue_lo, ue_end = (ue_arm.data.edit_bones.new(name) for name in ("ue_up", "ue_lo", "ue_end"))
            ue_up.head, ue_up.tail, ue_lo.head, ue_lo.tail, ue_end.head, ue_end.tail = (0, 0, 0), (1, -0.25, 0), (1, -0.25, 0), (2, 0, 0), (2, 0, 0), (3, 0, 0)
            ue_lo.parent, ue_end.parent = ue_up, ue_lo
            bpy.ops.object.mode_set(mode="OBJECT")
            ue_arm.scale = ue_size
            ue_pose = ue_arm.pose.bones["ue_up"]
            ue_pose.rotation_mode = "XYZ"
            bpy.context.view_layer.update()
            # The whole limb tilted about its reach, in the armature: its elbow's side is where the pole stands.
            ue_line = Matrix.Rotation(math.radians(35.0), 4, "X") @ Matrix.Rotation(0.4, 4, "Z")
            ue_pose.matrix = ue_line @ ue_pose.matrix
            bpy.context.view_layer.update()
            ue_reach = ue_line @ Vector((2.0, 0.0, 0.0))
            ue_goal.location = ue_arm.matrix_world @ ue_reach
            ue_pole.location = ue_arm.matrix_world @ (ue_line @ Vector((1.0, -3.0, 0.0)))
            bpy.context.view_layer.update()
            ue_stood = {name: ue_arm.pose.bones[name].matrix.copy() for name in ("ue_up", "ue_lo")}
            ue_result = RigGraphBuilder().build({
                "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
                "nodes": [{"id": "/ue_arm"}, {"id": "/ue_arm/ue_up"}, {"id": "/ue_arm/ue_up/ue_lo"}, {"id": "/ue_arm/ue_up/ue_lo/ue_end"}, {"id": "/ue_goal"}, {"id": "/ue_pole"}],
                "records": [{"id": "ue_ik", "shape": "transform", "op": "ik", "target": {"chain": ["/ue_arm/ue_up", "/ue_arm/ue_up/ue_lo", "/ue_arm/ue_up/ue_lo/ue_end"]},
                             "sources": [{"id": "/ue_goal", "role": "goal"}, {"id": "/ue_pole", "role": "pole"}],
                             "params": {"solver": "rotate_plane", "twist": ue_twist}}],
            }, [ue_arm, ue_goal, ue_pole])  # fmt: skip
            bpy.context.view_layer.update()
            # Maya turns the bend by the twist about the reach, in what the chain hangs in.
            ue_turn = Matrix.Rotation(math.radians(ue_twist), 4, ue_reach) if ue_twist else Matrix.Identity(4)
            ue_off = max((ue_arm.pose.bones[name].matrix.col[i].xyz - (ue_turn @ stood).col[i].xyz).length for name, stood in ue_stood.items() for i in range(3))
            check(f"a limb tilted under an armature that is {ue_how} stands as it stood, {ue_twist:g} degrees twisted", ue_result["built"] == ["ue_ik"] and ue_off < 1e-3, (ue_result["built"], round(ue_off, 4)))

    # Added: 2026-12-31. A group of an uneven size within a skeleton starts an armature of its own, which no
    # solver of Blender's reaches from the one over it: said by name, and its joints play their keys.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    for two, at in (("over", 0.0), ("under", 2.0)):
        RigUtils.add_bone_chain(RigUtils.create_armature(f"two_{two}", collection=coll), [(at, 0, 0), (at + 1, 0, 0.2), (at + 2, 0, 0)], prefix=f"two_{two}")
    two_goal, two_way = empty("two_goal", (3.5, 0, 0.5)), bpy.data.objects.new("two_way", bpy.data.curves.new("two_way", "CURVE"))
    coll.objects.link(two_way)
    two_way.data.splines.new("NURBS").points.add(3)
    two_chain = [f"/{bone.name}" for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones]
    for op, role, thing in (("ik", "goal", "/two_goal"), ("spline_ik", "curve", "/two_way")):
        for ends in ({}, {"tip": [0.0, 1.0, 0.0]}):
            two_res = RigGraphBuilder().build({
                "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
                "nodes": [{"id": held} for held in (*two_chain, "/two_goal", "/two_way")],
                "records": [{"id": "two", "shape": "transform", "op": op, "target": {"chain": two_chain}, "sources": [{"id": thing, "role": role}], "params": {**ends}}],
            }, list(bpy.data.objects))  # fmt: skip
            two_said = [str(e["detail"]) for e in two_res["report"] if e.get("record") == "two"]
            check(f"a chain of the bones of two armatures is refused by name ({op}, {'past its last joint' if ends else 'at it'})", len(two_chain) == 4 and not two_res["built"] and "RigRefusal" in str(two_said) and "two armatures" in str(two_said), two_said)
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(
    f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== "
    f"({passed}/{len(lines)})"
)
