"""blendertk.rig_utils.rig_graph_build.RigGraphBuilder -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_build.py

Phase 3 of the rig-transfer stack: a RigGraph (the Maya extractor's output shape)
planned against Blender's capability and BUILT from blendertk's RigUtils
primitives. Fidelity is earned, not typed: with no conformance fixtures yet every
op grades ``approximate`` (schema 9.1), so verify attaches to every record.
"""

import json
import os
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
    from pythontk import RigCapability, RigGraph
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

    # ---- capability: generated from the registry, honest grades --------------
    cap = RigGraphBuilder.capability()
    parsed = RigCapability.from_dict(cap)
    check(
        "capability parses and names the target",
        cap["target"] == "blender" and parsed is not None,
    )
    ops = cap["ops"]
    for key in (
        "transform/blend",
        "transform/aim",
        "transform/spline_ik",
        "channel/linear",
        "channel/curve",
    ):
        check(f"capability offers {key}", key in ops, str(sorted(ops)))
    check(
        "every op grades approximate until a fixture vouches for it",
        all(o["fidelity"] == "approximate" for o in ops.values()),
        str({k: o["fidelity"] for k, o in ops.items()}),
    )
    check("opaque is never a buildable op", "opaque/opaque" not in ops)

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
        and [tuple(k.co) for k in cur.keyframe_points] == [(0.0, 0.0), (1.0, 5.0)],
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
    cc = [c for c in ctrl.constraints if c.type == "COPY_LOCATION"]
    check(
        "a joint SPACE parents the helper to armature + bone",
        "bone_s" in r2["built"]
        and cc
        and cc[0].target.parent is arm2
        and cc[0].target.parent_type == "BONE"
        and cc[0].target.parent_bone == bones[0],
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
    ucarrier = under_root(bpy.data.objects.new("u_curve", None))  # the carrier's empty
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
    ures = RigGraphBuilder().build(ugraph, [uroot, udrv, ucarrier, uarm])
    bpy.context.view_layer.update()
    uheads = [uarm.matrix_world @ uarm.pose.bones[n].head for n in unames[:4]]
    umiss = max((h - Vector(p) * 0.01).length for h, p in zip(uheads, ujoints))
    check(
        "a spline IK chain under the unit scale stays on its curve skin's curve at rest",
        {"r_uskin", "r_uspline"} <= set(ures["built"]) and umiss < 1e-5,
        f"built={ures['built']} worst={umiss * 100:.4f} cm",
    )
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
        reach = 10.0 if method == "dualQuaternion" else 10.0 * math.cos(half)
        gap = max(
            (
                math.hypot(
                    p.x * 100 - at[0] - reach * math.cos(half), p.y * 100 - at[1] - reach * math.sin(half)
                )
                for p in points
            ),
            default=999.0,
        )
        hidden = [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get("rig_graph")]
        plumbing = [  # what would travel home as the rig's: a record naming it, a bone unmarked
            n["id"] for n in RigGraphExtractor().extract()["nodes"] if "influence" in n["id"]
        ] + [b.name for o in hidden for b in o.data.bones if not b.get("rig_graph")]
        builder.remove("r_mskin")
        return gap, plumbing, [o.name for o in bpy.data.objects if o.get("rig_graph")], res

    for method in ("dualQuaternion", "classicLinear", None):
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

        return max(map(off, points)), len(points)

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
            worst = max(worst, math.degrees(m.col[2].normalized().angle(want)))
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
    # The same chain as Blender's FBX importer lands a Maya one: each joint's
    # X runs down the chain, and the importer re-pointed its bone by swapping
    # axes (bone Y down the chain). The builder measures each joint's landing
    # against the source's axes and builds through it (schema 15.14); it
    # raised "aim axis does not run down its bone" on a production module.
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
    rres = RigGraphBuilder().build(rgraph, list(tmade.values()), landing=rlanding)
    bpy.context.view_layer.update()
    rworst = 0.0
    for i, rname in enumerate(tnames[:3]):  # the JOINT's axes: x down the chain, y up
        t = i / 2.0
        m = bpy.data.objects[f"{rname}.frame"].matrix_world.to_3x3().normalized()
        run = m.col[0].normalized()
        want = (Vector((0, 0, 1)) - run * Vector((0, 0, 1)).dot(run)).normalized()
        want.rotate(Quaternion(run, math.radians(30.0 * t)))
        rworst = max(rworst, math.degrees(m.col[1].normalized().angle(want)))
    check(
        "a spline chain whose bones an importer re-pointed is turned back and builds as Maya's",
        "r_tspline" in rres["built"]
        and rworst < 0.05
        and any("turned back" in e for e in rres.get("edits") or []),
        f"built={rres['built']} edits={rres.get('edits')} "
        f"report={[e for e in rres['report'] if e.get('record') == 'r_tspline']} worst={rworst:.4f} deg",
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

    pist_objs = {n: pempty(n) for n in ("p_a", "p_b", "p_seg", "p_mid", "d_own", "d_tgt", "k_a", "k_b")}
    pist_objs["p_b"].location = (0, 0, 2)
    pist_objs["p_seg"].location = (0.3, 0, 0.5)
    pist_objs["p_mid"].location = (0.5, 0, 1)
    pist_objs["d_tgt"].location = (0, 0, 1)
    pist_objs["k_b"].location = (0, 0, 2)
    for parent in ("k_a", "k_b"):  # children ride the object itself: no twin may carry it
        pempty(f"{parent}_child").parent = pist_objs[parent]
    for frame, a_at, b_at in (
        (1, (0, 0, 0), (0, 0, 2)),
        (2, (1, 0, 0), (0, 1, 2)),
        (3, (0, -1, 0.5), (2, 0, 1)),
        (4, (0.5, 0.5, 0), (-1, 1, 1)),
    ):
        for name, at in (("p_a", a_at), ("p_b", b_at)):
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
        "nodes": [{"id": "/" + n} for n in pist_objs] + [{"id": "/k_a_child"}, {"id": "/k_b_child"}],
        "records": [
            aim_rec("pa", "/p_a", "/p_b", (0.0, 1.0, 0.0)),
            aim_rec("pb", "/p_b", "/p_a", (0.0, -1.0, 0.0)),
            blend_rec("pseg", "/p_seg", ["translate", "rotate"], [("/p_a", 1.0)]),
            blend_rec("pmid", "/p_mid", ["translate"], [("/p_a", 0.5), ("/p_b", 0.5)]),
            aim_rec("dg", "/d_own", "/d_tgt", (0.0, 1.0, 0.0)),
            aim_rec("ka", "/k_a", "/k_b", (0.0, 1.0, 0.0)),
            aim_rec("kb", "/k_b", "/k_a", (0.0, -1.0, 0.0)),
        ],
    }
    pres = RigGraphBuilder().build(pist, list(bpy.data.objects))
    twins = [n for n in ("p_a", "p_b") if bpy.data.objects.get(f"{n}.twin")]
    check(
        "an object-level cycle: one end of the pair turns on a twin, the other on itself",
        len(twins) == 1 and {"pa", "pb", "pseg", "pmid", "dg"} <= set(pres["built"])
        and any("twin" in e for e in pres["edits"]),
        f"twins={twins} built={pres['built']} edits={pres['edits']}",
    )
    pfail = {e["record"] for e in pres["report"] if e.get("kind") == "failed"}
    check(
        "a cycle no twin breaks (both ends carry children) fails to the bake",
        {"ka", "kb"} <= pfail and not {"ka", "kb"} & set(pres["built"]),
        f"failed={sorted(pfail)}",
    )

    def turner(name):
        return bpy.data.objects.get(f"{name}.twin") or bpy.data.objects[name]

    def axis(obj, index):
        return obj.matrix_world.to_3x3().normalized().col[index]

    seg_offset = turner("p_a").matrix_world.inverted() @ pist_objs["p_seg"].matrix_world
    worst = {"aim": 0.0, "ride": 0.0, "mid": 0.0}
    for frame in (1, 2, 3, 4, 1, 3, 2, 4):  # back and forth: a step-late read shows
        scene.frame_set(frame)
        a_at = pist_objs["p_a"].matrix_world.translation
        b_at = pist_objs["p_b"].matrix_world.translation
        toward = (b_at - a_at).normalized()
        worst["aim"] = max(
            worst["aim"],
            (axis(turner("p_a"), 1) - toward).length,
            (axis(turner("p_b"), 1) - toward).length,  # its -Y aims back at p_a
        )
        rides = turner("p_a").matrix_world @ seg_offset
        worst["ride"] = max(
            worst["ride"],
            (rides.translation - pist_objs["p_seg"].matrix_world.translation).length,
        )
        mean = (a_at + b_at) / 2 + Vector((0.5, 0.0, 0.0))
        worst["mid"] = max(
            worst["mid"], (pist_objs["p_mid"].matrix_world.translation - mean).length
        )
    check(
        "both ends aim at each other at every frame, what rides one end follows it, "
        "and a point constraint's offset holds still as its sources turn",
        max(worst.values()) < 1e-5,
        str({k: round(v, 7) for k, v in worst.items()}),
    )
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

    # ---- a Y-up centimeter source, landed as the carrier lands it ------------
    # Every top-level object holds the import's frame G (the up turn and the
    # unit scale) in its own channels, and its keys are the bake's.
    from mathutils import Euler, Matrix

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
        return max(abs(a - b) for ra, rb in zip(m, n) for a, b in zip(ra, rb))

    worst = {"door": 0.0, "eased": 0.0, "turn": 0.0, "read": 0.0, "follow": 0.0, "rise": 0.0}
    for frame, angle, follow, x in zip((1, 2, 3), angles, follows, xs):
        scene.frame_set(frame)
        worst["rise"] = max(worst["rise"], (riser.matrix_world.translation - G @ Vector((6, x, 0))).length)
        worst["door"] = max(worst["door"], apart(door.matrix_world, door_was[frame]))
        worst["eased"] = max(worst["eased"], apart(eased.matrix_world, eased_was[frame]))
        qa, qb = rot_a.matrix_world.to_quaternion(), rot_b.matrix_world.to_quaternion()
        mean = Quaternion([0.35 * a + 0.65 * b for a, b in zip(qa, qb)]).normalized()
        worst["turn"] = max(
            worst["turn"], math.degrees(turner.matrix_world.to_quaternion().rotation_difference(mean).angle)
        )
        worst["read"] = max(worst["read"], abs(reader["angle"] - angle))
        mixed = [(1 - follow) * a + follow * b for a, b in zip((-6, 2, 0), (-6, 8, 4))]
        worst["follow"] = max(
            worst["follow"], (follower.matrix_world.translation - (G @ Vector(mixed))).length
        )
    check(
        "a top-level object's rotation is the source's own: the import's turn moved into its "
        "delta rotation, a driven key turns it as Maya did and a driver reads it in degrees",
        worst["door"] < 1e-6
        and worst["read"] < 1e-4
        and (Vector(door.delta_rotation_euler) - Vector((math.radians(90.0), 0, 0))).length < 1e-6
        and any("door" in e and "delta rotation" in e for e in yres["edits"]),
        f"worst={worst} delta={tuple(door.delta_rotation_euler)} edits={yres['edits']}",
    )
    from blendertk.anim_utils._anim_utils import AnimUtils

    muted = {(fc.data_path, fc.array_index) for fc in AnimUtils.get_fcurves(lift) if fc.mute}
    check(
        "a top-level object's driven translate mutes the keys where the source axis landed",
        muted == {("location", 2)},
        f"muted={sorted(muted)}",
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
        reach = max(reach, (tip - at).length)
        normal = (elbow - root).cross(at - root).normalized()
        plane = max(plane, abs(normal.dot(toward - root)))
        axis = (at - root).normalized()
        side = min(side, ((elbow - root) - axis * axis.dot(elbow - root)).dot(
            (toward - root) - axis * axis.dot(toward - root)))
        normals.append(tuple(
            (ik_rig.matrix_world @ ik_rig.pose.bones[b].matrix).to_3x3().normalized().inverted() @ normal
            for b in ("ik0", "ik1")
        ))
    bend = max((a - b).length for pair in zip(normals, normals[1:]) for a, b in zip(*pair))
    check(
        "a rotate-plane IK arm puts its end JOINT on the goal, in the plane through the pole, "
        "bending each joint about that plane's normal as Maya's solver does",
        reach < 1e-5 and plane < 1e-5 and side > 0 and bend < 1e-4,
        f"reach={reach:.2e} plane={plane:.2e} side={side:.2e} bend={bend:.2e}",
    )
    scene.frame_set(1)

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
        made = {"kskel": karm}
        for name in ("kdriven", "kdriven2", "rider"):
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

    def turned_graph(knames, plugs=True):
        """Two nodes riding the joints; with *plugs*, one reading each joint's
        own turn too."""
        ids = ["/kskel/" + "/".join(knames[: i + 1]) for i in range(2)]
        reads = [
            {
                "id": f"r_p{n}",
                "shape": "channel",
                "op": "linear",
                "target": f"{target}.scale.x",
                "sources": [{"plug": f"{ids[n]}.rotate.x", "role": "a"}],
                "params": {"scale": 1.0, "offset": 1.0},
            }
            for n, target in enumerate(("/kdriven", "/kdriven2"))
        ]
        return ids, {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/kskel"}, {"id": "/kdriven"}, {"id": "/kdriven2"}]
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
            + (reads if plugs else []),
        }

    def joint_axes(arm, name):
        """The joint as Maya holds it: x down the chain (the bone's y)."""
        m = (arm.matrix_world @ arm.pose.bones[name].matrix).to_3x3().normalized()
        return [list(m.col[1]), list(m.col[2]), list(m.col[0])]

    from mathutils import Euler, Matrix

    def _near_matrix(a, b):
        return max((a.col[i] - b.col[i]).length for i in range(4)) < 1e-5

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
    kres = RigGraphBuilder().build(kgraph, list(kmade.values()), landing=klanding)
    kgap = kride = 0.0
    for frame, (joints, rider) in kwant.items():
        bpy.context.scene.frame_set(frame)
        for n in knames:
            m = (karm.matrix_world @ karm.pose.bones[n].matrix).to_3x3().normalized()
            kgap = max(kgap, max((m.col[i] - Vector(joints[n][i])).length for i in range(3)))
        kride = max(kride, max(abs(a - b) for ra, rb in zip(kmade["rider"].matrix_world, rider) for a, b in zip(ra, rb)))
    bpy.context.scene.frame_set(1)
    check(
        "a bone the import re-pointed is turned back onto its joint's axes at every key, "
        "and what rides it stays put",
        sorted(kres["built"]) == ["r_k0", "r_k1", "r_p0", "r_p1"] and kgap < 1e-5 and kride < 1e-5,
        f"built={kres['built']} axes gap={kgap:.2e} rider gap={kride:.2e} edits={kres.get('edits')}",
    )

    # ---- a bone the import pointed down its chain stays so (2026-12-15) ------
    # Turned back onto its joint's axes, a hose's bones pointed across it. One a
    # record only reads, or a matrix places, needs no turning: what reads it
    # reads the joint's frame from a helper.
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, kgraph = turned_graph(knames, plugs=False)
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
        kride = max(kride, max((want.col[i] - kmade["kdriven2"].matrix_world.col[i]).length for i in range(4)))
    bpy.context.scene.frame_set(1)
    check(
        "a bone its records only read keeps pointing at its child, and what rides it follows the joint",
        sorted(kres["built"]) == ["r_k0", "r_k1"]
        and not kres["edits"]
        and all(_near_matrix(karm.data.bones[n].matrix_local, krest[n]) for n in knames)
        and kride < 1e-5,
        f"built={kres['built']} edits={kres['edits']} gap={kride:.2e}",
    )

    # One a constraint places is placed whole, whatever way its bone points: it
    # was turned back, so a chain of constrained joints lay across itself.
    kmade, knames = turned_scene()
    karm = kmade["kskel"]
    kids, _plain = turned_graph(knames, plugs=False)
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
        kgap = max(kgap, (got.translation - kturn @ Vector(at)).length)
        for axis, rest in zip(joint_axes(karm, n), kfirst[n]):
            kgap = max(kgap, (Vector(axis) - kturn.to_3x3() @ Vector(rest)).length)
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
    kids, _plain = turned_graph(knames, plugs=False)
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
        kgap = max(kgap, max((got.col[i] - kwant.col[i]).length for i in range(4)))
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

        def placed(n, source):
            sources = [{"id": f"/{source}", "role": "a"}]
            expr = "a"
            if n:
                sources.append({"id": ids[0], "role": "b"})
                expr = "a * inverse(b)"
            return {
                "id": f"r_h{n}",
                "shape": "transform",
                "op": "matrix",
                "target": {"id": ids[n], "channels": ["offset_parent"]},
                "sources": sources,
                "params": {"expr": expr},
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
    hoff = max(
        (hgot.translation - hwant.translation).length,
        (hgot.col[1].xyz - hwant.col[0].xyz * 2.0).length,  # the bone's Y: the joint's X, stretched
        (hgot.col[2].xyz - hwant.col[1].xyz).length,
        (hmade["h_ride"].matrix_world.to_3x3().normalized().col[0] - hwant.col[0].xyz).length,
    )
    check(
        "a joint a matrix places keeps its bone pointing down the chain, stretched along it, and is read as the joint",
        sorted(hres["built"]) == ["r_h0", "r_h1", "r_hr", "r_hs"]
        and not any("turned back" in edit for edit in hres["edits"])
        and hoff < 1e-5,
        f"built={hres['built']} edits={hres['edits']} off={hoff:.2e} "
        f"failed={[e for e in hres['report'] if e.get('kind') == 'failed']}",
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
    for record_id in ("r_k0", "r_p0"):
        kbuild.remove(record_id)
        kres["built"].remove(record_id)
    kone = kbuild.settle(kres)
    kleft = list(kres["edits"])
    for record_id in ("r_k1", "r_p1"):
        kbuild.remove(record_id)
        kres["built"].remove(record_id)
    kbuild.settle(kres)
    kgap = 0.0
    for frame, want in kwant.items():
        bpy.context.scene.frame_set(frame)
        for n in knames:
            m = karm.matrix_world @ karm.pose.bones[n].matrix
            kgap = max(kgap, max((m.col[i] - want[n].col[i]).length for i in range(4)))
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
    kids, kgraph = turned_graph(knames)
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
        sorted(vback) == ["/vcurve.visibility", "/vplug.visibility"]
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

    committed = os.path.join(HERE, "rig_capability_blender.json")
    if not os.path.isfile(committed):
        with open(committed, "w") as fh:
            json.dump(cap, fh, indent=1, sort_keys=True)
    with open(committed) as fh:
        on_disk = json.load(fh)
    check(
        "committed capability manifest matches capability() "
        "(regenerate: delete the json and re-run)",
        on_disk == json.loads(json.dumps(cap)),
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
