"""blendertk.rig_utils.rig_graph_extract.RigGraphExtractor -- headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_rig_graph_extract.py

The Blender reader for the RigGraph schema, mirror of mayatk's: object constraints,
pose-bone constraints and drivers become records, everything else that drives the
scene becomes ``opaque``, and ``coverage()`` -- not the plan -- is the bar.
"""

import math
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
    import bpy
    from pythontk import RigGraph
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection

    def empty(name, loc=(0, 0, 0)):
        o = bpy.data.objects.new(name, None)
        o.location = loc
        coll.objects.link(o)
        return o

    rig = empty("rig")
    ctrl_a, ctrl_b = empty("ctrl_a", (1, 0, 0)), empty("ctrl_b", (0, 2, 0))
    driven, aimed, up_obj = empty("driven"), empty("aimed"), empty("up_obj", (0, 0, 1))
    for o in (ctrl_a, ctrl_b, driven, aimed, up_obj):
        o.parent = rig
    ctrl_a["stretch"] = 0.5
    c1 = RigUtils.child_of(driven, ctrl_a)
    c2 = RigUtils.child_of(driven, ctrl_b)
    c2.influence = 0.25
    RigUtils.track_to(aimed, ctrl_a, track_axis="TRACK_X", up_axis="UP_Y")
    fc = RigUtils.add_transform_driver(
        aimed, "scale", 1, ctrl_a, "LOC_X", expression="a * 2.0 + 0.0", var_name="a"
    )
    RigUtils.refresh_drivers([aimed])
    arm = RigUtils.create_armature("rig_skeleton")
    arm.parent = rig
    names = RigUtils.add_bone_chain(
        arm, [(0, 0, 0), (0, 2, 1), (0, 4, 0), (0, 6, 0)], prefix="j"
    )
    cd = bpy.data.curves.new("ik_curve", "CURVE")
    cd.dimensions = "3D"
    sp = cd.splines.new("NURBS")
    sp.points.add(2)
    for pt, co in zip(sp.points, [(0, 0, 0), (0, 2, 1), (0, 4, 0)]):
        pt.co = (co[0], co[1], co[2], 1.0)
    curve = bpy.data.objects.new("ik_curve", cd)
    coll.objects.link(curve)
    curve.parent = rig
    RigUtils.add_spline_ik(arm, names[-1], curve, chain_count=3)
    # A deformer binding: a mesh whose vertex groups name two of the chain's bones.
    me = bpy.data.meshes.new("skin_mesh")
    me.from_pydata([(0, 0, 0), (0, 2, 1), (0, 4, 0)], [], [(0, 1, 2)])
    skinned = bpy.data.objects.new("skin_mesh", me)
    coll.objects.link(skinned)
    skinned.parent = rig
    for n in names[:2]:
        skinned.vertex_groups.new(name=n)
    skinned.modifiers.new("Armature", "ARMATURE").object = arm
    # An unrecognized driver shape: a scripted driver with TWO variables -> opaque.
    fc2 = RigUtils.add_transform_driver(
        driven, "scale", 2, ctrl_a, "LOC_Y", expression="a + b", var_name="a"
    )
    RigUtils.add_transform_var(fc2, "b", ctrl_b, "LOC_Z")
    # Blender's own show and hide: a flag says HIDDEN, so what the graph's
    # visibility states is 1 minus it. One in the viewport and a render alike,
    # one the two say differently, and one through a remap.
    hidden, split, stepped = empty("hidden"), empty("split"), empty("stepped")
    for o in (hidden, split, stepped):
        o.parent = rig
    for o, path, expr in (
        (hidden, "hide_viewport", "a"),
        (hidden, "hide_render", "a"),
        (split, "hide_viewport", "a * 2.0 + -1.0"),
        (split, "hide_render", "a"),
        (stepped, "hide_viewport", "a"),
    ):
        fc3 = RigUtils._driver_add(o, path)
        fc3.driver.type, fc3.driver.expression = "SCRIPTED", expr
        RigUtils.add_prop_var(fc3, "a", ctrl_a, '["stretch"]')
        if o is stepped:
            for x, y in ((0.0, 1.0), (1.0, 0.0)):
                fc3.keyframe_points.insert(x, y).interpolation = "LINEAR"

    data = RigGraphExtractor().extract()
    graph = RigGraph.from_dict(data)

    def recs(shape, op):
        return [r for r in graph.records if r.shape == shape and r.op == op]

    check("graph is well formed", graph.problems() == [], str(graph.problems()[:3]))
    check("graph is the shape it declares", RigGraph.validate(data).errors == [], str(RigGraph.validate(data).errors[:3]))
    check("source is blender", data["source"]["app"] == "blender")
    cov = graph.coverage()
    check(
        "every driver is accounted for",
        cov["seen"] > 0 and cov["unaccounted"] == 0 and cov["uncensused"] == {},
        str(cov),
    )
    ids = {n.id for n in graph.nodes}
    check(
        "ids are the exporter's prim paths",
        "/rig/driven" in ids and "/rig/rig_skeleton" in ids,
        str(sorted(ids))[:200],
    )
    shows = {
        r.target: (r.op, r.params, len(r.provenance))
        for r in graph.records
        if r.shape == "channel" and r.target.endswith(".visibility")
    }
    check(
        "a driven hide flag is read as what shows the object, viewport and render alike one record",
        shows
        == {
            "/rig/hidden.visibility": ("linear", {"scale": -1.0, "offset": 1.0}, 2),
            "/rig/split.visibility": ("linear", {"scale": -2.0, "offset": 2.0}, 1),
            "/rig/stepped.visibility": (
                "curve",
                {"points": [[0.0, 0.0, 0.0, 0.0], [1.0, 1.0, 0.0, 0.0]], "interp": "linear"},
                1,
            ),
        },
        str(shows),
    )
    blends = recs("transform", "blend")
    check(
        "CHILD_OF pair -> one blend with weighted spaces",
        len(blends) == 1
        and {s["id"]: s["weight"] for s in blends[0].sources}
        == {"/rig/ctrl_a": 1.0, "/rig/ctrl_b": 0.25},
        str([(r.target, r.sources) for r in blends])[:300],
    )
    aims = recs("transform", "aim")
    check(
        "TRACK_TO -> aim at the target with local axes",
        len(aims) == 1
        and aims[0].target["id"] == "/rig/aimed"
        and aims[0].params["aim_axis"] == [1.0, 0.0, 0.0],
        str([(r.target, r.params) for r in aims])[:300],
    )
    lin = [r for r in recs("channel", "linear") if not r.target.endswith(".visibility")]
    check(
        "a*k+b driver -> linear",
        len(lin) == 1
        and lin[0].target == "/rig/aimed.scale.y"
        and lin[0].params == {"scale": 2.0, "offset": 0.0}
        and lin[0].sources[0]["plug"] == "/rig/ctrl_a.translate.x",
        str([(r.target, r.params, r.sources) for r in lin])[:300],
    )
    spl = recs("transform", "spline_ik")
    check(
        "SPLINE_IK -> spline_ik over the chain with its curve",
        len(spl) == 1
        and len(spl[0].target["chain"]) == 3
        and spl[0].sources[0]["id"] == "/rig/ik_curve",
        str([(r.target, r.sources) for r in spl])[:300],
    )
    opq = recs("opaque", "opaque")
    skins = [
        (r.target, [src["id"] for src in r.sources], r.params, r.provenance)
        for r in recs("points", "skin")
    ]
    check(
        "ARMATURE modifier -> points/skin naming the bones its vertex groups bind (the binding, not the weights)",
        skins
        == [
            (
                {"id": "/rig/skin_mesh", "points": "all"},
                ["/rig/rig_skeleton/j_00", "/rig/rig_skeleton/j_01"],
                {"geometry": "mesh"},
                ["armature_modifier:skin_mesh.Armature"],
            )
        ],
        str(skins),
    )
    check(
        "a two-variable driver is opaque, never silent",
        any("/rig/driven" in r.target["ids"] for r in opq),
        str([r.params for r in opq])[:200],
    )
    check(
        "provenance names the owner and constraint/driver",
        all(r.provenance for r in graph.records),
    )

    # ---- where a chain ends, and the way a remap goes through its keys ------
    # Added: 2026-12-16. An IK's chain left out the joint its solver ends at, and Maya's
    # handle went to the last bone's head; a remap lost its handles.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    goal, given = empty("goal", (0, 4, 0)), empty("given")
    whole, bare = RigUtils.create_armature("whole"), RigUtils.create_armature("bare")
    for arm, points in ((whole, [(0, 0, 0), (0, 2, 1), (0, 4, 0), (0, 5, 0)]), (bare, [(0, 0, 0), (0, 2, 1), (0, 4, 0)])):
        bones = RigUtils.add_bone_chain(arm, points, prefix="j")
        ik = arm.pose.bones[bones[1]].constraints.new("IK")
        ik.target, ik.chain_count = goal, 2
    fc4 = RigUtils.add_transform_driver(given, "location", 0, goal, "LOC_X", expression="a", var_name="a")
    while fc4.keyframe_points:  # the two a new driver comes with
        fc4.keyframe_points.remove(fc4.keyframe_points[0])
    for x, y in ((0.0, 0.0), (2.0, 4.0)):
        fc4.keyframe_points.insert(x, y).interpolation = "BEZIER"
    for held, (left, right) in zip(fc4.keyframe_points, (((-1, 0), (1, 0)), ((1, 2), (3, 6)))):
        held.handle_left_type = held.handle_right_type = "FREE"
        held.handle_left, held.handle_right = left, right
    read = [RigGraph.from_dict(RigGraphExtractor().extract())][0].records
    chains = {r.target["chain"][0].split("/")[1]: (r.target["chain"], r.params.get("tip")) for r in read if r.op == "ik"}
    check(
        "an IK's chain ends at the joint that stands where it ends",
        chains["whole"] == (["/whole/j_00", "/whole/j_01", "/whole/j_02"], None),
        str(chains),
    )
    check(
        "where none does, at the tip of the last",
        chains["bare"][0] == ["/bare/j_00", "/bare/j_01"]
        and all(abs(a - b) < 1e-5 for a, b in zip(chains["bare"][1], (0.0, 5.0 ** 0.5, 0.0))),
        str(chains),
    )
    remap = next(r for r in read if r.op == "curve")
    slopes = [[round(math.tan(math.radians(v)) * bpy.context.scene.render.fps, 4) for v in point[2:]] for point in remap.params["points"]]
    check("a remap keeps the way it goes into and out of each key", slopes[0][1] == 0.0 and slopes[1][0] == 2.0, str(slopes))

    # ---- what the builder builds is read back as what it was built from ------
    # Added: 2026-12-16. A parent constraint came back as a point and an orient
    # constraint: the arm between the two nodes no longer swung as the space turned,
    # and a pulled FK hose's second control stood 0.95 cm off in Maya. Its weights
    # came back as the stack's influences.
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    held = [empty(n, at) for n, at in (
        ("s_a", (0, 0, 0)), ("s_b", (3, 0, 0)), ("s_c", (0, 3, 0)), ("both", (1, 1, 0)), ("placed", (1, 0, 1)),
        ("point", (2, 0, 0)), ("turned", (0, 0, 2)), ("apart", (2, 2, 0)),
    )]  # fmt: skip

    def blend(rid, owner, channels, spaces, compose):
        return {
            "id": rid, "shape": "transform", "op": "blend", "target": {"id": owner, "channels": channels},
            "sources": [{"id": s, "role": "space", "weight": w} for s, w in spaces],
            "params": {"compose": compose, "maintain_offset": True},
        }  # fmt: skip

    stated = [
        blend("b1", "/both", ["translate", "rotate"], [("/s_a", 0.5), ("/s_b", 0.3), ("/s_c", 0.2)], "matrix"),
        blend("b2", "/placed", ["translate"], [("/s_a", 1.0)], "matrix"),
        blend("b3", "/point", ["translate"], [("/s_a", 0.75), ("/s_b", 0.25)], "independent"),
        blend("b4", "/turned", ["rotate"], [("/s_b", 1.0)], "independent"),
        blend("b5", "/apart", ["translate"], [("/s_a", 1.0)], "independent"),
        blend("b6", "/apart", ["rotate"], [("/s_a", 1.0)], "independent"),
    ]
    RigGraphBuilder().build(
        {"version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
         "policy": {"fallback": "bake"}, "nodes": [{"id": f"/{o.name}"} for o in held], "records": stated},
        held,
    )  # fmt: skip

    def told(records):
        return sorted(
            (r["target"]["id"], r["target"]["channels"], r["params"]["compose"],
             [(s["id"], round(s["weight"], 4)) for s in r["sources"]])
            for r in records
        )  # fmt: skip

    again = told(r for r in RigGraphExtractor().extract()["records"] if r["op"] == "blend")
    check("a built blend is read back as the record it was built from", again == told(stated), again)

    # What a space carries in its turn, it carries whether or not the turn is taken too.
    bpy.data.objects["s_a"].rotation_euler.z = 1.5707963267948966
    bpy.context.view_layer.update()
    swung = {n: [round(v, 4) for v in bpy.data.objects[n].matrix_world.translation] for n in ("placed", "apart")}
    check(
        "an offset turns with its space where the record's compose is matrix, and holds still where it is not",
        swung == {"placed": [0.0, 1.0, 1.0], "apart": [2.0, 2.0, 0.0]},
        swung,
    )

    # ---- a REAL rig nobody here authored: Blender's own bundled Rigify -------
    # The fixture above is ours, so it can only test what we already thought of.
    # Rigify is the de-facto standard Blender rig and is generated headless in
    # seconds -- real-world complexity (measured when written: 706 bones, 533
    # constraints, 114 drivers) with no asset to download, no license to carry
    # and no vendored binary to drift. `coverage()` is the bar, not the plan: a
    # rig we cannot BUILD must still be read completely enough to bake honestly.
    from collections import Counter as _Counter

    bpy.ops.wm.read_factory_settings(use_empty=True)
    _rigify_ok = True
    try:
        bpy.ops.preferences.addon_enable(module="rigify")
        bpy.ops.object.armature_human_metarig_add()
        _meta = bpy.context.object
        bpy.ops.pose.rigify_generate()
        _gen = next(
            o for o in bpy.data.objects if o.type == "ARMATURE" and o is not _meta
        )
    except Exception as _e:
        _rigify_ok = False
        check(
            "rigify: the bundled addon generates a rig headless", False, repr(_e)[:200]
        )

    if _rigify_ok:
        _cons = sum(len(pb.constraints) for pb in _gen.pose.bones)
        _drv = len(_gen.animation_data.drivers) if _gen.animation_data else 0
        check(
            "rigify: generated a rig of production complexity (the fixture is worth testing against)",
            len(_gen.data.bones) > 300 and _cons > 200 and _drv > 50,
            f"bones={len(_gen.data.bones)} constraints={_cons} drivers={_drv}",
        )

        _rdata = RigGraphExtractor().extract()
        _rgraph = RigGraph.from_dict(_rdata)
        check(
            "rigify: the extracted graph is well formed",
            _rgraph.problems() == [] and RigGraph.validate(_rdata).errors == [],
            str(_rgraph.problems()[:3] + RigGraph.validate(_rdata).errors[:3]),
        )
        _rcov = _rgraph.coverage()
        check(
            "rigify: every driver is accounted for (0 unaccounted is the acceptance bar)",
            _rcov["seen"] > 0
            and _rcov["unaccounted"] == 0
            and _rcov["uncensused"] == {},
            str(_rcov),
        )
        check(
            "rigify: a rig this size cannot read as a handful of records",
            len(_rgraph.records) > 200,
            f"records={len(_rgraph.records)}",
        )
        _rops = _Counter((r.shape, r.op) for r in _rgraph.records)
        check(
            "rigify: its IK chains and tracked bones are read as ops, not all dumped to opaque",
            _rops[("transform", "blend")] > 100
            and _rops[("transform", "ik")] > 0
            and _rops[("transform", "aim")] > 0,
            str(_rops.most_common()),
        )
        check(
            "rigify: every record carries provenance (what it was read FROM)",
            all(r.provenance for r in _rgraph.records),
        )
        check(
            "rigify: the graph round-trips through plain values unchanged",
            RigGraph.from_dict(_rgraph.to_dict()).to_dict() == _rgraph.to_dict(),
        )

        # The planner must ACCOUNT for all of it -- built, baked or dropped --
        # and the component rule must hold: a rig this connected cannot come out
        # as hundreds of independent one-record rigs.
        from pythontk import RigCapability, RigPlanner
        import json as _json

        _cap = RigCapability.from_dict(
            _json.load(open(os.path.join(HERE, "rig_capability_blender.json")))
        )
        _plan = RigPlanner.plan(_rgraph, _cap)
        _decided = {e.record for e in _plan.report}
        check(
            "rigify: the plan decides EVERY record (nothing silently disappears)",
            _decided == {r.id for r in _rgraph.records},
            f"records={len(_rgraph.records)} decided={len(_decided)}",
        )
        check(
            "rigify: a built record is never left driving a baked node (the component rule holds)",
            not (
                set(_plan.build)
                & {
                    r.id
                    for r in _rgraph.records
                    if set(r.target_ids()) & set(_plan.bake)
                }
            ),
        )
        _sizes = sorted((len(c) for c in _rgraph.components()), reverse=True)
        check(
            "rigify: its records group into real rig components, not singletons",
            _sizes and _sizes[0] > 20,
            f"largest components={_sizes[:5]}",
        )
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for ln in lines if ln.startswith("OK"))
for ln in lines:
    print(ln)
print(
    f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})"
)
