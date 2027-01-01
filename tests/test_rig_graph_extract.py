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
    from pythontk import KeyCurve, RigGraph
    from blendertk.mat_utils._mat_utils import MatUtils
    from blendertk.rig_utils._rig_graph_folds import IkFold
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
    for con in (c1, c2):  # one that takes a size computes what no parent constraint does
        con.use_scale_x = con.use_scale_y = con.use_scale_z = False
    RigUtils.track_to(aimed, ctrl_a, track_axis="TRACK_X", up_axis="UP_Y")
    # Each control is read under its parent, where its own channels are told: read in the
    # world (the helper's default) it is no channel of its node (below, "a transform variable").
    fc = RigUtils.add_transform_driver(
        aimed, "scale", 1, ctrl_a, "LOC_X", space="LOCAL_SPACE", expression="a * 2.0 + 0.0", var_name="a"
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
    # A driver of TWO variables is one expression over both; one the graph's grammar
    # cannot say (an attribute of a value) is opaque.
    fc2 = RigUtils.add_transform_driver(
        driven, "scale", 2, ctrl_a, "LOC_Y", space="LOCAL_SPACE", expression="a + b", var_name="a"
    )
    RigUtils.add_transform_var(fc2, "b", ctrl_b, "LOC_Z", "LOCAL_SPACE")
    RigUtils.add_transform_driver(driven, "scale", 0, ctrl_a, "LOC_X", expression="a.real", var_name="a")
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
    def rounded(params):  # a slope's angle, to the places its sum of steps keeps
        points = params.get("points")
        return {**params, "points": [[round(v, 6) + 0.0 for v in p] for p in points]} if points else params

    shows = {
        r.target: (r.op, rounded(r.params), len(r.provenance))
        for r in graph.records
        if r.shape == "channel" and r.target.endswith(".visibility")
    }
    # A driver's curve goes on past its keys as Blender's does by default: along its ends.
    lean = round(math.degrees(math.atan(1.0 / 24.0)), 6)
    check(
        "a driven hide flag is read as what shows the object, viewport and render alike one record",
        shows
        == {
            # Blender cuts what a driver gives a flag toward none, Maya rounds it (15.61).
            "/rig/hidden.visibility": ("expr", {"expr": "a < 1.0"}, 2),
            "/rig/split.visibility": ("expr", {"expr": "a * 2.0 - 1.0 < 1.0"}, 1),
            "/rig/stepped.visibility": (
                "curve",
                {"points": [[0.0, 0.4999, lean, 0.0], [1.0, 1.4999, 0.0, lean]], "interp": "linear", "pre": "linear", "post": "linear"},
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
    # A chain starts on its curve (Maya's Root on curve) unless Chain Offset takes the curve
    # along to it: said only where it does, so a chain as Blender makes one says nothing.
    check("a chain that starts on its curve says nothing of it", len(spl) == 1 and not {"root_on_curve", "carried"} & set(spl[0].params), str(spl[0].params if spl else None))
    _held_off = next(c for c in arm.pose.bones[names[-1]].constraints if c.type == "SPLINE_IK")
    _held_off.use_chain_offset = True
    _off = [r for r in RigGraphExtractor().extract()["records"] if r["op"] == "spline_ik"]
    _held_off.use_chain_offset = False
    # Blender's Spline IK stands every bone of its chain and sizes it, as well as turning
    # it: the record says so, and the size only where no axis passes the bone's own through.
    _held_off.y_scale_mode = "BONE_ORIGINAL"
    _sized = [r for r in RigGraphExtractor().extract()["records"] if r["op"] == "spline_ik"]
    _held_off.y_scale_mode = "FIT_CURVE"
    check(
        "a Spline IK gives each bone its place and its turn, and its size where it sets one",
        len(spl) == 1 and spl[0].target["channels"] == ["translate", "rotate", "scale"] and _sized[0]["target"]["channels"] == ["translate", "rotate"],
        str([spl[0].target["channels"] if spl else None, [r["target"]["channels"] for r in _sized]]),
    )
    check("one Chain Offset takes its curve along to says so", len(_off) == 1 and _off[0]["params"].get("carried") is True and "root_on_curve" not in _off[0]["params"], str([r["params"] for r in _off])[:300])
    # Fit Curve (Blender's default) stands each joint at its share of the curve's length:
    # the record's ``stretch``. It crossed as a plain chain and came back Bone Original.
    # Added: 2026-12-20
    _FIT = {"enabled": True, "mode": "arc_length"}

    def _splines():
        return [r for r in RigGraphExtractor().extract()["records"] if r["op"] == "spline_ik"]

    check(
        "a Spline IK that fits its curve says so, and one that keeps each bone's own length says nothing",
        len(spl) == 1 and spl[0].params.get("stretch") == _FIT and "stretch" not in _sized[0]["params"],
        str([spl[0].params if spl else None, [r["params"] for r in _sized]])[:300],
    )
    _held_off.use_even_divisions = True
    _even = _splines()
    _held_off.use_even_divisions = False
    check(
        "Even Divisions is each joint's share of the curve, said where the bones' own lengths give another",
        len(_even) == 1 and [round(v, 6) for v in _even[0]["params"]["stretch"].get("shares") or ()] == [0.0, 0.333333, 0.666667, 1.0],
        str([r["params"] for r in _even])[:300],
    )
    _sides = {}
    for _mode, _bulge in (("INVERSE_PRESERVE", 1.0), ("VOLUME_PRESERVE", 1.0), ("VOLUME_PRESERVE", 3.0)):
        _held_off.xz_scale_mode, _held_off.bulge = _mode, _bulge
        _sides[_mode, _bulge] = [r["params"]["stretch"].get("side") for r in _splines()]
    check(
        "what a fitted bone's X and Z take of its length is the power they take it to (Inverse Scale, Volume Preservation)",
        _sides == {("INVERSE_PRESERVE", 1.0): [-1.0], ("VOLUME_PRESERVE", 1.0): [-0.5], ("VOLUME_PRESERVE", 3.0): [-1.5]},
        str(_sides),
    )
    # What no word of the graph says is named, never dropped: a bulge held between bounds,
    # a curve whose radii size the bones.
    _held_off.bulge, _held_off.use_bulge_max = 1.0, True
    _bound = RigGraphExtractor().extract()["records"]
    _held_off.use_bulge_max, _held_off.xz_scale_mode = False, "NONE"
    sp.points[1].radius = 2.0
    _wide = RigGraphExtractor().extract()["records"]
    sp.points[1].radius = 1.0
    for _what, _read in (("a bulge held between bounds", _bound), ("a curve whose radii size its bones", _wide)):
        check(
            f"a Spline IK with {_what} is said as itself, opaque",
            not [r for r in _read if r["op"] == "spline_ik"] and [r["params"]["origin"]["node_type"] for r in _read if r["op"] == "opaque"].count("SPLINE_IK") == 1,
            str([(r["op"], r["params"].get("origin")) for r in _read if r["op"] in ("spline_ik", "opaque")])[:300],
        )
    check("the chain reads as it did once each is set back", [r["params"] for r in _splines()] == [dict(spl[0].params)], str(_splines())[:300])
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
                ["/rig/rig_skeleton/j_00", "/rig/rig_skeleton/j_00/j_01"],
                {"geometry": "mesh"},
                ["armature_modifier:skin_mesh.Armature"],
            )
        ],
        str(skins),
    )
    check(
        "a driver the grammar cannot say is opaque, never silent",
        any(r.target == "/rig/driven.scale.x" and "scale[0]" in r.params["origin"]["node"] for r in opq),
        str([r.params for r in opq])[:200],
    )
    both = [r for r in recs("channel", "expr") if r.target == "/rig/driven.scale.z"]
    check(
        "a two-variable driver is one expression over both",
        len(both) == 1
        and both[0].params == {"expr": "a + b"}
        and [(s["role"], s["plug"]) for s in both[0].sources] == [("a", "/rig/ctrl_a.translate.y"), ("b", "/rig/ctrl_b.translate.z")],
        str([(r.target, r.params, r.sources) for r in both])[:300],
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
    poled, pole = RigUtils.create_armature("poled"), empty("pole", (0, 2, 3))
    for arm, points in ((whole, [(0, 0, 0), (0, 2, 1), (0, 4, 0), (0, 5, 0)]), (bare, [(0, 0, 0), (0, 2, 1), (0, 4, 0)]), (poled, [(0, 0, 0), (0, 2, 1), (0, 4, 0)])):
        bones = RigUtils.add_bone_chain(arm, points, prefix="j")
        ik = arm.pose.bones[bones[1]].constraints.new("IK")
        ik.target, ik.chain_count = goal, 2
        if arm is poled:
            ik.pole_target = pole
    for axis, sides in ((0, (((-1, 0), (2 / 3, 0)), ((4 / 3, 8 / 3), (3, 6)))), (1, (((-1, 0), (1, 0)), ((1, 2), (3, 6))))):
        fc4 = RigUtils.add_transform_driver(given, "location", axis, goal, "LOC_X", expression="a", var_name="a")
        while fc4.keyframe_points:  # the two a new driver comes with
            fc4.keyframe_points.remove(fc4.keyframe_points[0])
        for x, y in ((0.0, 0.0), (2.0, 4.0)):
            fc4.keyframe_points.insert(x, y).interpolation = "BEZIER"
        for held, (left, right) in zip(fc4.keyframe_points, sides):
            held.handle_left_type = held.handle_right_type = "FREE"
            held.handle_left, held.handle_right = left, right
    read = [RigGraph.from_dict(RigGraphExtractor().extract())][0].records
    chains = {r.target["chain"][0].split("/")[1]: (r.target["chain"], r.params.get("tip")) for r in read if r.op == "ik"}
    check(
        "an IK's chain ends at the joint that stands where it ends",
        chains["whole"] == (["/whole/j_00", "/whole/j_00/j_01", "/whole/j_00/j_01/j_02"], None),
        str(chains),
    )
    check(
        "where none does, at the tip of the last",
        chains["bare"][0] == ["/bare/j_00", "/bare/j_00/j_01"]
        and all(abs(a - b) < 1e-5 for a, b in zip(chains["bare"][1], (0.0, 5.0 ** 0.5, 0.0))),
        str(chains),
    )
    # Added: 2026-12-19. Every IK said Maya's rotate plane solver, whose plane a pole
    # holds: a chain with no pole is the one each app's own solver bends (15.26).
    solvers = {r.target["chain"][0].split("/")[1]: r.params.get("solver") for r in read if r.op == "ik"}
    check(
        "an IK says the solver its pole makes it: a plane where one holds it, a single chain where none does",
        solvers == {"whole": "single_chain", "bare": "single_chain", "poled": "rotate_plane"},
        str(solvers),
    )
    remap = next(r for r in read if r.op == "curve")
    slopes = [[round(math.tan(math.radians(v)) * bpy.context.scene.render.fps, 4) for v in point[2:]] for point in remap.params["points"]]
    check("a remap keeps the way it goes into and out of each key", slopes[0][1] == 0.0 and slopes[1][0] == 2.0, str(slopes))
    # Bug, fixed 2026-12-24: a slope says no handle's length, so one of its own came home as another curve.
    whole_keys = next(r for r in read if r.op == "expr" and any("keys" in source for source in r.sources))
    held_curve = KeyCurve.from_dict(next(source["keys"] for source in whole_keys.sources if "keys" in source))
    check("and one whose handles have a length of their own is told whole", abs(held_curve.evaluate(0.5) - fc4.evaluate(0.5)) < 1e-5 and "keyed(" in whole_keys.params["expr"], str((held_curve.evaluate(0.5), fc4.evaluate(0.5), whole_keys.params)))

    # ---- a driver on a bone's own channel, and one reading a bone -------------
    # Added: 2026-12-18. A stretching spline chain's bones scale by drivers on their own
    # channels: each was opaque, and every record that shared a node with it baked.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    knob = empty("knob")
    knob["pull"] = 1.0
    limb = RigUtils.create_armature("limb")
    bones = RigUtils.add_bone_chain(limb, [(0, 0, 0), (0, 2, 0), (0, 4, 0)], prefix="b")
    limb.pose.bones[bones[0]]["give"] = 0.0
    limb.pose.bones[bones[1]].rotation_mode = "XYZ"  # one that turns by a quaternion holds no angle to read
    fc5 = limb.pose.bones[bones[1]].driver_add("scale", 1)
    fc5.driver.type, fc5.driver.expression = "SCRIPTED", "a * 2.0"
    RigUtils.add_prop_var(fc5, "a", knob, '["pull"]')
    fc6 = limb.pose.bones[bones[1]].driver_add("location", 0)
    fc6.driver.type, fc6.driver.expression = "SCRIPTED", "a + b"
    RigUtils.add_prop_var(fc6, "a", limb, f'pose.bones["{bones[0]}"].scale[2]')
    RigUtils.add_prop_var(fc6, "b", limb, f'pose.bones["{bones[0]}"]["give"]')
    fc7 = limb.pose.bones[bones[0]].driver_add('["give"]')
    fc7.driver.type, fc7.driver.expression = "SCRIPTED", "a"
    swing = fc7.driver.variables.new()
    swing.name, swing.type = "a", "TRANSFORMS"
    swing.targets[0].id, swing.targets[0].bone_target = limb, bones[1]
    swing.targets[0].transform_type, swing.targets[0].transform_space = "ROT_Z", "TRANSFORM_SPACE"
    read = RigGraph.from_dict(RigGraphExtractor().extract()).records
    told = sorted(
        (r.op, r.target, sorted(s.get("plug", "") for s in r.sources), r.params.get("scale", r.params.get("expr")))
        for r in read if r.shape == "channel"
    )  # fmt: skip
    check(
        "a driver on a bone's channel or property drives that bone's, and a variable reading a bone reads it",
        told == sorted([
            ("linear", f"/limb/{bones[0]}/{bones[1]}.scale.y", ["/knob.pull"], 2.0),
            ("expr", f"/limb/{bones[0]}/{bones[1]}.translate.x", [f"/limb/{bones[0]}.give", f"/limb/{bones[0]}.scale.z"], "a + b"),
            ("linear", f"/limb/{bones[0]}.give", [f"/limb/{bones[0]}/{bones[1]}.rotate.z"], 1.0),
        ]),
        told,
    )
    check("none of them is opaque", not [r.id for r in read if r.op == "opaque"], [r.provenance for r in read if r.op == "opaque"])

    # ---- a slot of a vector property, read and built ---------------------------
    # Added: 2026-12-20. A driver reading one slot of a vector property (["aim"][1]) was
    # unreadable, and the builder made a property of its own for a slot (an effector's
    # pivotOffsetX), which held no key: a keyed pivot read 0.
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    aimer, follower = empty("aimer"), empty("follower")
    aimer["aim"] = (0.0, 2.0, 0.0)
    fc8 = follower.driver_add("location", 2)
    fc8.driver.type, fc8.driver.expression = "SCRIPTED", "a * 3.0"
    RigUtils.add_prop_var(fc8, "a", aimer, '["aim"][1]')
    graph = RigGraphExtractor().extract()
    slot = [(r["op"], [s.get("plug") for s in r["sources"]]) for r in graph["records"] if r["shape"] == "channel"]
    declared = next(n for n in graph["nodes"] if n["id"] == "/aimer").get("attrs", {}).get("aimY", {})
    check("a driver reading a slot of a vector reads its plug, said of the vector", slot == [("linear", ["/aimer.aimY"])] and (declared.get("of"), declared.get("at")) == ("aim", 1), (slot, declared))
    follower.driver_remove("location", 2)
    RigGraphBuilder().build(graph, [aimer, follower])
    rebuilt = [(v.targets[0].data_path) for d in (follower.animation_data.drivers if follower.animation_data else []) for v in d.driver.variables]
    bpy.context.view_layer.update()
    check("built again, it reads the slot in the vector, and the vector holds no slot apart", rebuilt == ['["aim"][1]'] and "aimY" not in aimer.keys() and abs(follower.location[2] - 6.0) < 1e-6, (rebuilt, list(aimer.keys()), follower.location[2]))

    # ---- what the builder builds is read back as what it was built from ------
    # Added: 2026-12-16. A parent constraint came back as a point and an orient
    # constraint: the arm between the two nodes no longer swung as the space turned,
    # and a pulled FK hose's second control stood 0.95 cm off in Maya. Its weights
    # came back as the stack's influences.
    from pythontk import RigLanding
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

    # ---- a node a matrix places in its parent's stead ---------------------
    # Added: 2026-12-18. Maya's ``K * X * inverse(parent)`` on a node's offset parent
    # matrix lands as one Child Of in the owner's own space, and is read back as itself.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    marm = RigUtils.create_armature("mskel", collection=coll)
    mbones = RigUtils.add_bone_chain(marm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="m")
    mlead, mholder = empty("m_lead", (2, 0, 1)), empty("m_holder", (0, 0, 3))
    mboxed = empty("m_boxed", (1, 0, 0))
    mboxed.parent = mholder
    bpy.context.view_layer.update()
    mids = ["/mskel/" + "/".join(mbones[: i + 1]) for i in range(2)]

    def placed(rid, owner, parent, name):
        return {
            "id": rid, "shape": "transform", "op": "matrix", "target": {"id": owner, "channels": ["offset_parent"]},
            "sources": [{"id": "/m_lead", "role": "a"}, {"id": parent, "role": "b"}],
            "params": {"expr": "a * inverse(b)"}, "name": name,
        }  # fmt: skip

    RigGraphBuilder().build(
        {"version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
         "policy": {"fallback": "bake"},
         "nodes": [{"id": f"/{o.name}"} for o in (mlead, mholder)] + [{"id": "/m_holder/m_boxed"}] + [{"id": i, "kind": "joint"} for i in mids],
         "records": [placed("m1", mids[1], mids[0], "bone_MMX"), placed("m2", "/m_holder/m_boxed", "/m_holder", "boxed_MMX")]},
        [marm, mlead, mholder, mboxed],
    )  # fmt: skip
    mread = sorted(
        (r["name"], r["target"]["id"].rsplit("/", 1)[-1], r["target"]["channels"], [(s["id"].rsplit("/", 1)[-1], s["role"]) for s in r["sources"]], r["params"])
        for r in RigGraphExtractor().extract()["records"] if r["op"] == "matrix"
    )  # fmt: skip
    # The bone was built by its own axes (no landing said a joint's) and is read by its joint's
    # (``RigUtils`` turns one into the other): that turn is the link's constant, stated.
    turned = [0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    check(
        "a Child Of in its owner's own space is read back as the network that placed it, under its name",
        mread == sorted([
            ("bone_MMX", mbones[1], ["offset_parent"], [("m_lead", "a"), (mbones[0], "b")], {"expr": "k0 * a * inverse(b)", "constants": [turned]}),
            ("boxed_MMX", "m_boxed", ["offset_parent"], [("m_lead", "a"), ("m_holder", "b")], {"expr": "a * inverse(b)"}),
        ]),
        mread,
    )  # fmt: skip

    # ---- a transform variable is its node's channel only where it reads one ------
    # Added: 2026-12-19. A transform variable reads its target's matrix: the target's
    # Delta Location is in the place it reads (a frozen Maya control's pivot lands
    # there), and told to, it reads the world. Each was stated as the node's own
    # translate: the pivot went into the math, and a node's place in the world came
    # back as its place under its parent.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    v_slide, v_grp, v_tilt = empty("v_slide"), empty("v_grp", (1, 0, 0)), empty("v_tilt")
    v_slide.delta_location = (0.5, 0.0, 0.0)
    v_child = empty("v_child")
    v_child.parent = v_grp
    v_tilt.rotation_euler = (0.0, 0.0, 0.6)
    for name, read, space in (("v_out", v_slide, "WORLD_SPACE"), ("v_far", v_child, "WORLD_SPACE"), ("v_own", v_tilt, "LOCAL_SPACE")):
        fcv = empty(name).driver_add("rotation_euler", 0)
        fcv.driver.type, fcv.driver.expression = "SCRIPTED", "a * 2.0"
        RigUtils.add_transform_var(fcv, "a", read, "LOC_X", space)
    bpy.context.view_layer.update()
    v_read = {
        (r["target"].split(".")[0] if isinstance(r["target"], str) else r["target"]["ids"][0]): (
            r["op"], [s.get("plug") for s in r["sources"]], r["params"].get("scale"), r["params"].get("offset")
        )
        for r in RigGraphExtractor().extract()["records"]
    }
    check(
        "a variable reading an object's place reads its translate and the delta it stands at",
        v_read.get("/v_out") == ("linear", ["/v_slide.translate.x"], 2.0, 1.0),
        v_read.get("/v_out"),
    )
    check(
        "one told to read the world, or a turned object's own axes, reads no channel of its node",
        v_read.get("/v_far", ("", [""]))[1] == [None] and v_read.get("/v_own", ("",))[0] == "opaque",
        f"far={v_read.get('/v_far')} own={v_read.get('/v_own')}",
    )

    # ---- a place in the world is the graph's place measure -------------------------
    # Added: 2026-12-20. A transform variable reading a parented object's or a bone's
    # place in the world was opaque, so a rig made in Blender under a parent (the wheel
    # rig's travel, the shadow rig's caster) was baked. Its world is the graph's: the
    # node's ``place``, no frame between. So is a turn, told as Blender spells it (``pick``:
    # each app picks its own Euler of one), and the place of an object standing at a pivot of
    # its own (its Delta Location): both were opaque until 2026-12-22 (schema 15.60).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    w_grp, w_kid, w_off = empty("w_grp", (1, 2, 3)), empty("w_kid", (0.5, 0, 0)), empty("w_off")
    w_grp.rotation_euler = (0.0, 0.0, 0.7)
    w_off.delta_location = (0.25, 0.0, 0.0)
    for kid in (w_kid, w_off):
        kid.parent = w_grp
    w_arm = RigUtils.create_armature("w_skel", collection=coll)
    w_arm.parent = w_grp
    w_bones = RigUtils.add_bone_chain(w_arm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="w")
    for name, read, channel in (
        ("w_lx", w_kid, "LOC_X"), ("w_lz", w_kid, "LOC_Z"), ("w_bone", (w_arm, w_bones[1]), "LOC_Y"),
        ("w_turn", w_kid, "ROT_Z"), ("w_pivot", w_off, "LOC_X"),
    ):  # fmt: skip
        fcw = empty(name).driver_add("location", 0)
        fcw.driver.type, fcw.driver.expression = "SCRIPTED", "a * 2.0"
        if isinstance(read, tuple):
            RigUtils.add_transform_var(fcw, "a", read[0], channel, "WORLD_SPACE")
            fcw.driver.variables["a"].targets[0].bone_target = read[1]
        else:
            RigUtils.add_transform_var(fcw, "a", read, channel, "WORLD_SPACE")
    bpy.context.view_layer.update()
    w_data = RigGraphExtractor().extract()
    w_read = {
        (r["target"].split(".")[0] if isinstance(r["target"], str) else r["target"]["ids"][0]): (
            r["op"], [{k: v for k, v in s.items() if k != "role"} for s in r["sources"]], r["params"].get("scale")
        )
        for r in w_data["records"]
    }
    w_bone_id = RigGraphExtractor()._bone_id(w_arm, w_bones[1])
    check(
        "a variable reading a parented object's or a bone's place in the world reads the node's place",
        w_read.get("/w_lx") == ("linear", [{"measure": "place", "id": "/w_grp/w_kid", "part": "tx"}], 2.0)
        and w_read.get("/w_lz") == ("linear", [{"measure": "place", "id": "/w_grp/w_kid", "part": "tz"}], 2.0)
        and w_read.get("/w_bone") == ("linear", [{"measure": "place", "id": w_bone_id, "part": "ty"}], 2.0)
        and not RigGraph.from_dict(w_data).problems(),
        f"{w_read} {RigGraph.from_dict(w_data).problems()}",
    )
    check(
        "a turn read in the world, and the place of an object standing at a pivot of its own, read the node's place",
        w_read.get("/w_turn") == ("linear", [{"measure": "place", "id": "/w_grp/w_kid", "part": "rz", "order": "xyz", "pick": "near"}], 2.0)
        and w_read.get("/w_pivot") == ("linear", [{"measure": "place", "id": "/w_grp/w_off", "part": "tx"}], 2.0),
        f"turn={w_read.get('/w_turn')} pivot={w_read.get('/w_pivot')}",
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
        # A track beneath a bone that stretches is a stack of its own words: Maya's aim, told in
        # there, leans as that bone does. The eyes and lids hang from the neck, which stretches.
        _tracked = _Counter(r.op for r in _rgraph.records if any(word.startswith("DAMPED_TRACK") for word in r.provenance))
        check(
            "rigify: its IK chains and tracked bones are read as ops, not all dumped to opaque",
            # One that takes a stretched bone whole takes its size too, which no parent
            # constraint gives: a stack of its own words.
            _rops[("transform", "blend")] + _rops[("transform", "stack")] > 100
            and _rops[("transform", "blend")] > 0
            and _rops[("transform", "ik")] > 0
            and _tracked["stack"] + _tracked["aim"] >= 18
            and not _tracked["opaque"],
            f"{_rops.most_common()} tracked {_tracked.most_common()}",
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
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        _cap = RigCapability.from_dict(RigGraphBuilder.capability())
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
                    if set(r.baked_ids()) & set(_plan.bake)
                }
            ),
        )
        _sizes = sorted((len(c) for c in _rgraph.components()), reverse=True)
        check(
            "rigify: its records group into real rig components, not singletons",
            _sizes and _sizes[0] > 20,
            f"largest components={_sizes[:5]}",
        )
    # ---- a joint read through its frame is read as the joint ---------------------------
    # A joint the arrival pointed down its chain is read through a helper holding its own
    # axes (its frame): an IK's pole and a distance's end name the joint, as a
    # constraint's space does, and no node of the scene is that helper.
    from blendertk.node_utils._node_utils import NodeUtils

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    parm = RigUtils.create_armature("pskel", collection=coll)
    pnames = RigUtils.add_bone_chain(parm, [(0, 0, 0), (0, 1, 0), (0, 2, 0)], prefix="p")
    for bone in parm.data.bones:  # as arrival says a joint whose X it pointed down the chain
        NodeUtils.say_joint_turn(bone, NodeUtils.axes_turn("X", "Z"))
    iarm = RigUtils.create_armature("iskel", collection=coll)
    inames = RigUtils.add_bone_chain(iarm, [(3, 0, 0), (3, 1, 0.3), (3, 2, 0), (3, 3, 0)], prefix="i")
    igoal, pend, pout, pturned = empty("i_goal", (3, 2, 0)), empty("p_end", (0, 0, 3)), empty("p_out"), empty("p_turned")
    bpy.context.view_layer.update()
    pids = ["/pskel/" + "/".join(pnames[: i + 1]) for i in range(2)]
    iids = ["/iskel/" + "/".join(inames[: i + 1]) for i in range(3)]

    def pointed_axes(name):
        """The joint as its source holds it: X down the chain (the bone's Y)."""
        m = (parm.matrix_world @ parm.pose.bones[name].matrix).to_3x3().normalized()
        return [list(m.col[1]), list(m.col[2]), list(m.col[0])]

    pres = RigGraphBuilder().build(
        {
            "version": 1,
            "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
            "policy": {"fallback": "bake"},
            "nodes": [{"id": "/pskel"}, {"id": "/iskel"}, {"id": "/i_goal"}, {"id": "/p_end"}, {"id": "/p_out"}, {"id": "/p_turned"}]
            + [{"id": i, "kind": "joint"} for i in pids + iids],
            "records": [
                {
                    "id": "p_ik",
                    "shape": "transform",
                    "op": "ik",
                    "target": {"chain": iids, "channels": ["rotate"]},
                    "sources": [{"id": "/i_goal", "role": "goal"}, {"id": pids[1], "role": "pole"}],
                    "params": {"solver": "rotate_plane", "twist": 0.0},
                },
                {
                    "id": "p_far",
                    "shape": "channel",
                    "op": "expr",
                    "target": "/p_out.scale.x",
                    "sources": [{"measure": "distance", "id": pids[1], "to": "/p_end", "role": "a"}],
                    "params": {"expr": "a"},
                },
                {
                    "id": "p_turn",
                    "shape": "transform",
                    "op": "blend",
                    "target": {"id": "/p_turned", "channels": ["rotate"]},
                    "sources": [{"id": pids[1], "role": "space", "weight": 1.0}],
                    "params": {"maintain_offset": False},
                },
            ],
        },
        [parm, iarm, igoal, pend, pout, pturned],
        landing=RigLanding({i: {"1": pointed_axes(n)} for i, n in zip(pids, pnames)}, source_up_axis="z"),
    )
    pread = RigGraphExtractor().extract()
    pjoint = RigGraphExtractor()._bone_id(parm, pnames[1])
    ppole = [s["id"] for r in pread["records"] if r["op"] == "ik" for s in r["sources"] if s.get("role") == "pole"]
    pfar = [s for r in pread["records"] if r["target"] == "/p_out.scale.x" for s in r["sources"]]
    pturn = [s["id"] for r in pread["records"] if r["op"] == "blend" for s in r["sources"]]
    pends = [slot.bone_target for obj in bpy.data.objects if obj.animation_data for fc in obj.animation_data.drivers for var in fc.driver.variables if var.type == "LOC_DIFF" for slot in var.targets]
    pframes = [n["id"] for n in pread["nodes"] if n.get("path", "").endswith(".frame")]
    check(
        "a turn read through a pointed joint's frame is read as the joint's, as are a pole and a distance's end, which read the bone",
        sorted(pres["built"]) == ["p_far", "p_ik", "p_turn"]
        and bpy.data.objects.get(f"{pnames[1]}.frame") is not None
        and ppole == [pjoint]
        and pnames[1] in pends
        and [(s.get("measure"), s.get("id")) for s in pfar] == [("distance", pjoint)]
        and pturn == [pjoint]
        and not pframes,
        f"built={pres['built']} report={pres['report']} pole={ppole} distance={pfar} by {pends} turn={pturn} frame nodes={pframes} joint={pjoint}",
    )

    # ---- an aim is read back with the up it was built with -----------------------------
    # An up object is a Locked Track about the aim after the aim's Track To, and an up
    # object's axis the Z of a helper standing on the target: each is read back as the
    # aim's own up, and no part of either as a record or a node of its own.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    uaims = [empty(n, at) for n, at in (
        ("u_obj", (0, 0, 0)), ("u_axis", (0, 2, 0)), ("u_vec", (0, 4, 0)), ("u_goal", (3, 1, 0)), ("u_up", (0, 1, 2)),
    )]  # fmt: skip
    bpy.context.view_layer.update()

    def uaim(rid, owner, up_ref, up_axis=(0.0, 1.0, 0.0), up=()):
        return {
            "id": rid, "shape": "transform", "op": "aim", "target": {"id": owner, "channels": ["rotate"]},
            "sources": [{"id": "/u_goal", "role": "target", "weight": 1.0}, *up],
            "params": {"aim_axis": [1.0, 0.0, 0.0], "up_axis": list(up_axis), "up_ref": up_ref},
        }  # fmt: skip

    uup = ({"id": "/u_up", "role": "up"},)
    ustated = [
        uaim("a_obj", "/u_obj", {"kind": "object", "role": "up"}, (0.0, -1.0, 0.0), uup),
        uaim("a_axis", "/u_axis", {"kind": "object_axis", "role": "up", "axis": [0.0, 0.0, 1.0]}, up=uup),
        uaim("a_vec", "/u_vec", {"kind": "axis", "vector": [0.0, 1.0, 0.0]}, (0.0, 0.0, 1.0)),
    ]
    ures = RigGraphBuilder().build(
        {"version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
         "policy": {"fallback": "bake"}, "nodes": [{"id": f"/{o.name}"} for o in uaims], "records": ustated},
        uaims,
    )  # fmt: skip
    bpy.context.view_layer.update()  # as a scene is read: evaluated
    uread = RigGraphExtractor().extract()

    def uas(record):
        return (
            record["target"]["id"],
            record["params"].get("up_axis"),
            record["params"].get("up_ref"),
            [(s["id"], s["role"]) for s in record["sources"]],
        )

    ugot = sorted((uas(r) for r in uread["records"]), key=repr)
    check(
        "an aim is read back once, with the up object, the up object's axis or the vector it was built with",
        sorted(ures["built"]) == ["a_axis", "a_obj", "a_vec"]
        and ugot == sorted((uas(r) for r in ustated), key=repr)
        and sorted(n["id"] for n in uread["nodes"]) == sorted(f"/{o.name}" for o in uaims),
        f"built={ures['built']} read={ugot} nodes={sorted(n['id'] for n in uread['nodes'])}",
    )

    # ---- an aim at several targets is read back as one aim ---------------------------
    # Added: 2026-12-20. An aim at several targets tracks a helper standing at their
    # weighted mean (stacked Copy Locations): it was read back as an aim at the helper and
    # a blend on it, so the other app got a one-target aim and a point constraint on a
    # node it never had.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    waims = [empty(n, at) for n, at in (
        ("w_none", (0, 0, 0)), ("w_vec", (0, 2, 0)), ("w_axis", (0, 4, 0)),
        ("w_t1", (3, 1, 0)), ("w_t2", (3, -1, 1)), ("w_t3", (4, 0, -1)), ("w_up", (0, 1, 2)),
    )]  # fmt: skip
    bpy.context.view_layer.update()

    def waim(rid, owner, spaces, **params):
        return {
            "id": rid, "shape": "transform", "op": "aim", "target": {"id": owner, "channels": ["rotate"]},
            "sources": [{"id": s, "role": "target", "weight": w} for s, w in spaces] + params.pop("up", []),
            "params": {"aim_axis": [1.0, 0.0, 0.0], **params},
        }  # fmt: skip

    wstated = [
        waim("w1", "/w_none", [("/w_t1", 0.75), ("/w_t2", 0.25)]),
        waim("w2", "/w_vec", [("/w_t1", 0.5), ("/w_t2", 0.3), ("/w_t3", 0.2)], up_axis=[0.0, 0.0, 1.0], up_ref={"kind": "axis", "vector": [0.0, 1.0, 0.0]}),
        waim("w3", "/w_axis", [("/w_t2", 0.25), ("/w_t3", 0.75)], up_axis=[0.0, 1.0, 0.0], up_ref={"kind": "object_axis", "role": "up", "axis": [0.0, 0.0, 1.0]}, up=[{"id": "/w_up", "role": "up"}]),
    ]
    wres = RigGraphBuilder().build(
        {"version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}},
         "policy": {"fallback": "bake"}, "nodes": [{"id": f"/{o.name}"} for o in waims], "records": wstated},
        waims,
    )  # fmt: skip
    bpy.context.view_layer.update()
    wread = RigGraphExtractor().extract()

    def wsaid(record):
        return (
            record["op"], record["target"].get("id") if isinstance(record["target"], dict) else record["target"],
            [(s["id"], s["role"], round(s["weight"], 6) if isinstance(s.get("weight"), float) else s.get("weight")) for s in record["sources"]],
            record["params"].get("up_ref"),
        )  # fmt: skip

    wgot = sorted((wsaid(r) for r in wread["records"]), key=repr)
    wwant = sorted((wsaid({**r, "sources": [dict(s, weight=s.get("weight")) if s["role"] == "target" else s for s in r["sources"]]}) for r in wstated), key=repr)
    wcov = RigGraph.from_dict(wread).coverage()
    check(
        "an aim at several targets is read back as one aim at each, weighted as built, and no record or node names its helper",
        sorted(wres["built"]) == ["w1", "w2", "w3"]
        and wgot == wwant
        and sorted(n["id"] for n in wread["nodes"]) == sorted(f"/{o.name}" for o in waims)
        and wcov["unaccounted"] == 0
        and not RigGraph.from_dict(wread).problems(),
        f"built={wres['built']} read={wgot} nodes={sorted(n['id'] for n in wread['nodes'])} {wcov}",
    )

    # ---- a root bone's Child Of is measured ---------------------------------------------
    # Added: 2026-12-20. Its offset was read with an object's arithmetic (its inverse times
    # its own channels), which leaves out the armature's place and the bone's rest: a root
    # bone standing off a target set at its armature's place read as standing on it, so
    # the other app snapped it onto its target.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    carm = RigUtils.create_armature("c_skel", collection=coll)
    carm.location = (1.0, 2.0, 3.0)
    cbones = RigUtils.add_bone_chain(carm, [(0, 2, 0), (0, 3, 0)], prefix="c")
    clead = empty("c_lead")
    bpy.context.view_layer.update()
    clead.matrix_world = carm.matrix_world.copy()  # where Set Inverse leaves the bone's own channels its offset
    cheld = carm.pose.bones[cbones[0]].constraints.new("CHILD_OF")
    cheld.target, cheld.set_inverse_pending = clead, True
    cheld.use_scale_x = cheld.use_scale_y = cheld.use_scale_z = False
    bpy.context.view_layer.update()
    cstands = (clead.matrix_world.inverted() @ carm.matrix_world @ carm.pose.bones[cbones[0]].matrix).translation
    cread = [r for r in RigGraphExtractor().extract()["records"] if r["op"] == "blend"]
    check(
        "a root bone's Child Of standing off its target keeps its offset, measured",
        cstands.length > 1.0
        and [(r["target"]["id"], r["params"]["maintain_offset"], [s.get("offset") for s in r["sources"]]) for r in cread]
        == [(f"/c_skel/{cbones[0]}", True, [None])],
        f"stands {tuple(round(v, 4) for v in cstands)} read={[(r['target'], r['params'], r['sources']) for r in cread]}",
    )

    # ---- an IK's pole angle off its pole's plane, and an IK at part strength ---------
    # Added: 2026-12-20. A pole angle that stands a chain off the plane through its pole
    # was read as no twist, and Maya's solver stood the chain in that plane. The twist is
    # how far the chain's bend turns off its pole about the line to its end, as Maya's
    # handle says it (measured in Maya: that angle is its twist to 1e-6). An IK at part
    # strength is one that takes a share of its solve, as Maya's handle does (``ikBlend``),
    # its bones' own channels beneath it: with a pole both mix each joint's own turn (measured
    # 2026-12-23), with none Blender mixes toward its goal, which the record then says
    # (``blend_by``). It carries the IK's own words, by which that takes the same part again.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    kgoal, kpole = empty("k_goal", (1.2, 0.6, 0.2)), empty("k_pole", (1.0, -0.5, 3.0))
    kmade = {}
    for kname, kangle, kstrength in (("k_twisted", 0.6, 1.0), ("k_part", 0.0, 0.5)):
        karm = RigUtils.create_armature(kname, collection=coll)
        kbones = RigUtils.add_bone_chain(karm, [(0, 0, 0), (1, 0, 0.3), (2, 0, 0)], prefix="k")
        kik = karm.pose.bones[kbones[-1]].constraints.new("IK")
        kik.target, kik.pole_target, kik.chain_count, kik.pole_angle, kik.influence = kgoal, kpole, 2, kangle, kstrength
        kmade[kname] = (karm, kbones)
    bpy.context.view_layer.update()
    karm, kbones = kmade["k_twisted"]
    kpose = karm.pose.bones
    kstart, kmid, kend = (karm.matrix_world @ p for p in (kpose[kbones[0]].head, kpose[kbones[1]].head, kpose[kbones[1]].tail))
    kaxis = (kend - kstart).normalized()
    koff = [(p - kstart) - kaxis * kaxis.dot(p - kstart) for p in (kpole.matrix_world.translation, kmid)]
    ktwist = math.degrees(math.atan2(koff[0].cross(koff[1]).dot(kaxis), koff[0].dot(koff[1])))
    kread = RigGraphExtractor().extract()["records"]
    kiks = {r["target"]["chain"][0].split("/")[1]: r["params"].get("twist") for r in kread if r["op"] == "ik"}
    check(
        "an IK whose pole angle stands its chain off its pole's plane says the twist that turns it there",
        abs(ktwist) > 5.0 and "k_twisted" in kiks and abs(kiks["k_twisted"] - ktwist) < 5e-3,
        f"twist={ktwist} read={kiks}",
    )
    kopaque = [r["target"] for r in kread if r["op"] == "opaque"]
    check(
        "an IK at part strength takes that share of its solve, and carries the IK's own words",
        kopaque == []
        and [(r["params"].get("blend"), r["params"].get("blend_by"), "constraints" in r["params"]) for r in sorted((r for r in kread if r["op"] == "ik"), key=lambda r: r["target"]["chain"])]
        == [(0.5, None, True), (None, None, True)],
        f"read={kiks} opaque={kopaque}",
    )
    # One a switch or a key sets was read at full, its switch an opaque driver beside it (the
    # IK built whole where the switch was off) or its keys gone unsaid: its share is the
    # plug the driver reads as it is, the keys, or its own plug with the math that sets it a
    # record beside it. Added: 2026-12-20, a share since 2026-12-21.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    sgoal = empty("s_goal", (1.2, 0.6, 0.2))
    smade = {}
    for sname in ("s_driven", "s_keyed", "s_computed"):
        sarm = RigUtils.create_armature(sname, collection=coll)
        sbones = RigUtils.add_bone_chain(sarm, [(0, 0, 0), (1, 0, 0.3), (2, 0, 0)], prefix="s")
        sik = sarm.pose.bones[sbones[-1]].constraints.new("IK")
        sik.target, sik.chain_count = sgoal, 2
        smade[sname] = (sarm, sbones, sik)
    sarm, sbones, sik = smade["s_driven"]
    sarm["ik_fk"] = 1.0
    sdriver = sik.driver_add("influence").driver
    sdriver.type = "SCRIPTED"
    svar = sdriver.variables.new()
    svar.name, svar.targets[0].id, svar.targets[0].data_path = "a", sarm, '["ik_fk"]'
    sdriver.expression = "a"
    sarm3, _sbones3, sik3 = smade["s_computed"]  # by more than the plug as it is
    sarm3["ik_fk"] = 1.0
    sdriver = sik3.driver_add("influence").driver
    sdriver.type = "SCRIPTED"
    svar = sdriver.variables.new()
    svar.name, svar.targets[0].id, svar.targets[0].data_path = "a", sarm3, '["ik_fk"]'
    sdriver.expression = "a * a"
    karm2, kbones2, kik2 = smade["s_keyed"]
    kik2.keyframe_insert("influence", frame=1)
    kik2.influence = 0.0
    kik2.keyframe_insert("influence", frame=10)
    # A Spline IK at part strength the same: its strength is a share of its solve, mixed its
    # own way (``blend_by``), as an IK's own is.
    scurve = bpy.data.objects.new("s_curve", bpy.data.curves.new("s_curve", "CURVE"))
    coll.objects.link(scurve)
    sline = scurve.data.splines.new("NURBS")
    sline.points.add(2)
    for spoint, sat in zip(sline.points, ((0, 0, 0), (1, 0, 0.4), (2, 0, 0))):
        spoint.co = (*sat, 1.0)
    sparm = RigUtils.create_armature("s_spline", collection=coll)
    spbones = RigUtils.add_bone_chain(sparm, [(0, 0, 0), (1, 0, 0.3), (2, 0, 0)], prefix="s")
    spik = sparm.pose.bones[spbones[-1]].constraints.new("SPLINE_IK")
    spik.target, spik.chain_count, spik.influence = scurve, 2, 0.5
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    sread = RigGraphExtractor().extract()["records"]
    siks = {r["target"]["chain"][0].split("/")[1]: r["params"].get("blend") for r in sread if r["op"] == "ik"}
    sopaque = sorted((r["params"]["origin"]["node_type"], r["target"]["ids"]) for r in sread if r["op"] == "opaque")
    check(
        "an IK or a Spline IK a number, a switch, a key or a driver's math sets the strength of takes that as its share, the math a record of its own",
        sorted(siks) == ["s_computed", "s_driven", "s_keyed"]
        and siks["s_computed"] == {"plug": f"/s_computed/{'/'.join(smade['s_computed'][1])}/IK.ikBlend"}
        and [r["op"] for r in sread if "ikBlend" in str(r["target"])] == ["expr"]
        and siks["s_driven"] == {"plug": "/s_driven.ik_fk"}
        and [round(v, 6) for v in siks["s_keyed"]["keys"]["values"]] == [1.0, 0.0]
        and [(r["params"]["blend"], r["params"]["blend_by"]) for r in sread if r["op"] == "spline_ik"] == [(0.5, "goal")]
        and not sopaque,
        f"iks={siks} opaque={sopaque} targets={[r['target'] for r in sread]}",
    )

    # ---- a Child Of that takes some axes of its target ----------------------------------
    # Added: 2026-12-20. A Child Of's axis switches were not read, so one that leaves an
    # axis its owner's came back taking it. Blender keeps the owner's own place along a
    # location axis it leaves, as a Maya constraint that skips that axis does, where its
    # inverse holds no place along it (measured in both apps); with one there, or a turn
    # left (Blender takes none of the target's turn about it, Maya the rest of it), no
    # Maya constraint says it: a stack, what it computes said whole (schema 15.44).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    from mathutils import Matrix

    xlead = empty("x_lead")
    xmade = {}
    for xname, xoff, xinverse in (("x_loc", "use_location_x", (0, 0, 0)), ("x_far", "use_location_x", (3, 0, 0)), ("x_turn", "use_rotation_x", (0, 0, 0))):
        xowner = empty(xname, (1, 0.5, 0))
        xcon = xowner.constraints.new("CHILD_OF")
        xcon.target = xlead
        xcon.use_scale_x = xcon.use_scale_y = xcon.use_scale_z = False
        setattr(xcon, xoff, False)
        xcon.inverse_matrix = Matrix.Translation(xinverse).inverted()
        xmade[xname] = xcon
    xread = RigGraphExtractor().extract()["records"]
    xblends = {r["target"]["id"]: r["params"].get("skip") for r in xread if r["op"] == "blend"}
    xstacks = sorted(r["target"]["id"] for r in xread if r["op"] == "stack")
    check(
        "a Child Of that leaves a location axis its owner's skips that axis",
        xblends == {"/x_loc": {"translate": ["x"]}},
        f"blends={xblends} stacks={xstacks}",
    )
    check(
        "one whose inverse holds a place along it, or that leaves a turn, is said by what it computes",
        xstacks == ["/x_far", "/x_turn"],
        f"blends={xblends} stacks={xstacks}",
    )

    # Added: 2026-12-30. The turn an owner of no size stands at is in its channels, not in its matrix: read off
    # that, the offset it is held by was a turn of its own, and Maya stood it so once it grew.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    zcon = empty("z_kid", (1, 0.5, 0)).constraints.new("CHILD_OF")
    zcon.target, zcon.inverse_matrix = empty("z_lead", (2, 0, 1)), Matrix.Rotation(0.7, 4, "Y") @ Matrix.Translation((-2, 0, -1))
    zcon.use_scale_x = zcon.use_scale_y = zcon.use_scale_z = False
    zkid = zcon.id_data
    zkid.rotation_euler, zread = (0.3, -0.4, 0.5), []
    for zkid.scale in ((1, 1, 1), (0, 1, 1), (0, 0, 1), (0, 0, 0)):
        bpy.context.view_layer.update()
        zread.append([value for r in RigGraphExtractor().extract()["records"] for source in r["sources"] for part in ("translate", "rotate") for value in source["offset"][part]])
    check(
        "a Child Of on an object of no size is held by its own turn",
        len(zread[0]) > 5 and max(abs(a - b) for held in zread for a, b in zip(held, zread[0])) < 1e-5,
        str(zread),
    )

    # --- a material's tree: each driver on it is said, and its node is no object's ---
    # A driver on a tree that is no map's gain went unsaid, a lone gain driver was no rig
    # logic, and a material took the id of an object outside the scope. Added: 2026-12-19
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from blendertk.mat_utils.mat_manifest import MatManifest

    mcoll = bpy.context.scene.collection
    mfader = bpy.data.objects.new("mmat", None)  # named as the material is, outside the scope
    mfader["fade"] = 0.5
    mplane = bpy.data.objects.new("mplane", bpy.data.meshes.new("mplane"))
    for mobj in (mfader, mplane):
        mcoll.objects.link(mobj)
    mmat = bpy.data.materials.new("mmat")
    MatUtils.get_node_tree(mmat, create=True)
    mtree = mmat.node_tree
    mshader = next(node for node in mtree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    mtex = mtree.nodes.new("ShaderNodeTexImage")
    mtex.image = bpy.data.images.new("mmat_cutout", 4, 4, alpha=True)
    mtex.image.filepath = os.path.join(HERE, "temp_tests", "mmat_cutout.png")
    mtree.links.new(mtex.outputs["Alpha"], mshader.inputs["Alpha"])
    mplane.data.materials.append(mmat)

    def mdrive(path, index=-1):
        fc = mtree.driver_add(path, index) if index >= 0 else mtree.driver_add(path)
        fc.driver.type = "SCRIPTED"
        var = fc.driver.variables.new()
        var.name, var.type = "a", "SINGLE_PROP"
        var.targets[0].id_type, var.targets[0].id, var.targets[0].data_path = "OBJECT", mfader, '["fade"]'
        fc.driver.expression = "a * 0.5"
        return fc

    (mpath, _mindex), = MatManifest.gain(mmat, "opacity", make=True)
    check("a lone gain driver is no rig logic before it is driven", not RigGraphExtractor().has_rig_logic([mplane]))
    mdrive(mpath)
    check("a lone driver on a worn material's gain is rig logic", RigGraphExtractor().has_rig_logic([mplane]))
    # A number the shader holds that no reading names: no plug of the material.
    mrough = mdrive(f'nodes["{mshader.name}"].inputs[{list(mshader.inputs).index(mshader.inputs["Subsurface Scale"])}].default_value')
    mread = RigGraphExtractor().extract([mplane])
    mgraph = RigGraph.from_dict(mread)
    mids = [node["id"] for node in mread["nodes"]]
    mof = next((node["id"] for node in mread["nodes"] if node.get("kind") == "material"), None)
    check(
        "a material's id is no object's, one outside the scope read later included",
        mof is not None and len(mids) == len(set(mids)) and mof != "/mmat" and "/mmat" in mids and not mgraph.problems(),
        f"{mids} {mgraph.problems()}",
    )
    mopaque = [r for r in mread["records"] if r["op"] == "opaque"]
    mgains = [r for r in mread["records"] if str(r.get("target", "")).endswith(".opacity.gain")]
    check(
        "a driver on a worn tree that no plug of the material names is said once, on the material",
        len(mgains) == 1
        and len(mopaque) == 1
        and mopaque[0]["target"].partition(".")[0] == mof
        and mopaque[0]["provenance"] == [f"driver:mmat.{mrough.data_path}[0]"]
        and mread["source"]["census"].get("driver") == 2
        and mgraph.coverage()["unaccounted"] == 0,
        f"{[(r['op'], r['target'], r['provenance']) for r in mread['records']]} {mread['source']['census']} {mgraph.coverage()}",
    )
    # A color's gain held in three places, driven alike: one record, which says all three;
    # and a material two objects wear is read once.
    mtwin = bpy.data.objects.new("mtwin", bpy.data.meshes.new("mtwin"))
    mcoll.objects.link(mtwin)
    mtwin.data.materials.append(mmat)
    mmix = mtree.nodes.new("ShaderNodeMix")
    mmix.data_type, mmix.blend_type = "RGBA", "MULTIPLY"
    mmixed = {socket.identifier: socket for socket in mmix.inputs}
    mmixed["Factor_Float"].default_value = 1.0
    mtree.links.new(mtex.outputs["Color"], mmixed["A_Color"])
    mtree.links.new(next(s for s in mmix.outputs if s.identifier == "Result_Color"), mshader.inputs["Base Color"])
    mcolor = MatManifest.gain(mmat, "baseColor") or []
    for cpath, cindex in mcolor:
        mdrive(cpath, cindex)
    mread = RigGraphExtractor().extract([mplane, mtwin])
    mcolored = [r for r in mread["records"] if str(r.get("target", "")).endswith(".baseColor.gain")]
    check(
        "a color's gain driven alike in its three places is one record that says each, read once",
        len(mcolor) == 3
        and len(mcolored) == 1
        and len(mread["records"]) == 3
        and mread["source"]["census"].get("driver") == 5
        and len(mcolored[0]["provenance"]) == 3
        and len([r for r in mread["records"] if r["op"] == "opaque"]) == 1
        and RigGraph.from_dict(mread).coverage()["unaccounted"] == 0,
        f"{mcolor} {[(r['op'], r['target'], r['provenance']) for r in mread['records']]} {RigGraph.from_dict(mread).coverage()}",
    )
    # Bug, fixed 2026-12-29: one constraint in the scene, and no driver of a material was read: what it
    # played went as keys, and nothing said so.
    mheld = bpy.data.objects.new("mheld", None)
    mcoll.objects.link(mheld)
    mheld.constraints.new("COPY_LOCATION").target = mfader
    mbeside = RigGraphExtractor().extract([mheld, mplane, mtwin])
    msaid = lambda read: sorted((r["op"], str(r.get("target")), r["provenance"]) for r in read["records"] if r["provenance"][0].startswith("driver:mmat."))  # noqa: E731
    check("a constraint in the scene leaves each driver of a material read, once", msaid(mbeside) == msaid(mread) and len(msaid(mread)) == 3 and mbeside["source"]["census"].get("driver") == 5, (msaid(mbeside), mbeside["source"]["census"]))
    # Driven alike by what the grammar cannot say: one opaque, which says all three.
    for mfc in mtree.animation_data.drivers:
        if mfc.data_path == mcolor[0][0]:
            mfc.driver.expression = "a.real"
    mread = RigGraphExtractor().extract([mplane])
    mlost = [r for r in mread["records"] if r["op"] == "opaque" and "Mix" in r["provenance"][0]]
    check(
        "a color's gain no record says is one opaque that says each of its places",
        len(mlost) == 1 and len(mlost[0]["provenance"]) == 3 and RigGraph.from_dict(mread).coverage()["unaccounted"] == 0,
        f"{[(r['op'], r['provenance']) for r in mread['records']]} {RigGraph.from_dict(mread).coverage()}",
    )
    # One the shader holds in another unit than a reading's was no plug, so it was keyed; its
    # record says it in the reading's: a level of half is a whole weight. Fixed: 2026-12-22
    mdrive(f'nodes["{mshader.name}"].inputs[{list(mshader.inputs).index(mshader.inputs["Specular IOR Level"])}].default_value')
    mweights = [r for r in RigGraphExtractor().extract([mplane])["records"] if str(r.get("target", "")).endswith(".specular_weight.value")]
    check(
        "a number the shader holds in another unit is a record in the reading's",
        [r["op"] for r in mweights] == ["linear"] and abs(mweights[0]["params"]["scale"] - 1.0) < 1e-6 and not mweights[0]["params"]["offset"],
        f"{[(r['op'], r['params']) for r in mweights]}",
    )

    # --- two materials of one name are two nodes: the file's own and one linked from a
    # library. Each was told by the name they share, so the second took the first's node
    # and its gain's record set the other material. Added: 2026-12-19
    def named_alike(drive):
        """A plane wearing a new material ``shared`` whose opacity gain a driver sets by *drive*."""
        mat = bpy.data.materials.new("shared")
        MatUtils.get_node_tree(mat, create=True)
        tree = mat.node_tree
        shader = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.new("shared_cutout", 4, 4, alpha=True)
        tex.image.filepath = os.path.join(HERE, "temp_tests", "shared_cutout.png")
        tree.links.new(tex.outputs["Alpha"], shader.inputs["Alpha"])
        (path, _index), = MatManifest.gain(mat, "opacity", make=True)
        fc = tree.driver_add(path)
        fc.driver.type, fc.driver.expression = "SCRIPTED", drive
        return mat

    import tempfile

    bpy.ops.wm.read_factory_settings(use_empty=True)
    library = os.path.join(tempfile.mkdtemp(prefix="btk_rig_extract_"), "library.blend")
    bpy.data.libraries.write(library, {named_alike("frame * 0.25")}, fake_user=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    own = named_alike("frame * 0.5")
    with bpy.data.libraries.load(library, link=True) as (_held, linked):
        linked.materials = ["shared"]
    wearers = []
    for index, mat in enumerate((own, linked.materials[0])):
        plane = bpy.data.objects.new(f"wearer{index}", bpy.data.meshes.new(f"wearer{index}"))
        bpy.context.scene.collection.objects.link(plane)
        plane.data.materials.append(mat)
        wearers.append(plane)
    nread = RigGraphExtractor().extract(wearers)
    nmats = {node["path"]: node["id"] for node in nread["nodes"] if node.get("kind") == "material"}
    nsaid = sorted((RigGraph.split_plug(r["target"])[0], r["provenance"][0].split(".nodes", 1)[0]) for r in nread["records"])
    check(
        "two materials of one name are two nodes, each driver's record its own material's",
        own.name == linked.materials[0].name
        and sorted(nmats) == sorted({own.name_full, linked.materials[0].name_full})
        and nsaid == sorted((nmats[mat.name_full], f"driver:{mat.name_full}") for mat in (own, linked.materials[0]))
        and not RigGraph.from_dict(nread).problems(),
        f"{nmats} {nsaid} {[(r['op'], r['target']) for r in nread['records']]} {RigGraph.from_dict(nread).problems()}",
    )

    # An IK on an object, and a path that is no curve: a script may set them, and they move nothing.
    # They are kept as what they are, one record that drives nothing (RIG_GRAPH_SCHEMA 15.55).
    goal = bpy.data.objects.new("ik_goal", None)
    idle = bpy.data.objects.new("ik_idle", None)
    for obj in (goal, idle):
        bpy.context.scene.collection.objects.link(obj)
    goal.location = (4, 2, 1)
    for kind in ("IK", "SPLINE_IK", "FOLLOW_PATH"):
        idle.constraints.new(kind).target = goal
    idle.constraints.new("COPY_ROTATION").target = goal
    bpy.context.view_layer.update()
    iread = RigGraphExtractor().extract([goal, idle])
    check(
        "an IK on an object, or a path that is no curve, moves nothing and is kept as that, and the rest is read",
        tuple(idle.matrix_world.translation) == (0.0, 0.0, 0.0)
        and sorted((r["shape"], r["op"], len(r["params"].get("constraints", []))) for r in iread["records"]) == [("idle", "stack", 3), ("transform", "blend", 0)],
        [(r["shape"], r["op"], r["target"]) for r in iread["records"]],
    )

    # Bug/Fixed 2026-12-21: a rig's places were found again by its nodes' paths, cut at the last
    # colon: a bone or an armature with one in its name (a namespace kept from Maya) was met by
    # nothing, so nothing of it was sampled, and its rig was taken as built unchecked.
    for spelled, bone_name in (("colon_rig", "hero:arm"), ("hero:rig", "arm"), ("a:b", "c:d")):
        odd = RigUtils.create_armature(spelled)
        first, second = RigUtils.add_bone_chain(odd, [(0, 0, 0), (0, 2, 1), (0, 4, 0)], prefix=bone_name)[:2]
        odd.pose.bones[second].constraints.new("COPY_ROTATION").target = goal
        bpy.context.view_layer.update()
        said = RigGraphExtractor().section([1, 2])
        check(
            f"a bone is sampled whatever its name holds ({odd.name}, {second})",
            len(said["verify_samples"].get(RigGraphExtractor.node_id(odd, second)) or ()) == 2,
            sorted(said["verify_samples"]),
        )

    # Bugs, fixed 2026-12-23: a setting of a constraint that keys or a driver move was read as the
    # number it stood at; a path moved by both its clocks as if by one; a driver nothing in Maya
    # computes went without a word.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    over, rider, swung, late = empty("over"), empty("rider"), empty("swung", (1, 0, 0)), empty("late")
    swung.parent = over
    slid = RigUtils.create_armature("slid")
    bone_name = RigUtils.add_bone_chain(slid, [(0, 0, 0), (0, 2, 1)], prefix="slid")[0]
    along = rider.constraints.new("COPY_LOCATION")
    along.target, along.subtarget = slid, bone_name
    for frame, value in ((1, 0.0), (20, 1.0)):
        along.head_tail = value
        along.keyframe_insert("head_tail", frame=frame)
    way = bpy.data.objects.new("way", bpy.data.curves.new("way", "CURVE"))
    coll.objects.link(way)
    way.data.splines.new("BEZIER").bezier_points.add(1)
    way.data.splines[0].bezier_points[1].co = (4, 0, 0)
    ride = late.constraints.new("FOLLOW_PATH")
    ride.target = way
    for frame, value in ((1, 0.0), (20, 30.0)):
        ride.offset, way.data.eval_time = -value, value
        ride.keyframe_insert("offset", frame=frame)
        way.data.keyframe_insert("eval_time", frame=frame)
    driver = empty("reads").driver_add("location", 0).driver
    apart = driver.variables.new()
    apart.name, apart.type, driver.expression = "v", "LOC_DIFF", "v"
    for slot, obj in zip(apart.targets, (over, swung)):
        slot.id, slot.transform_space = obj, "LOCAL_SPACE"
    bpy.context.view_layer.update()
    told = RigGraphExtractor()
    records = told.extract(list(bpy.data.objects))["records"]
    held = [r["params"] for r in records if "/rider" in str(r["target"])]
    check("a setting of a constraint that keys move is read as what plays it, not as where it stands", len(held) == 1 and "head_tail" in str(held), held)
    for what in ("late", "reads"):
        named = [line for line in told.notices if f" {what}" in line and "keyed" in line]
        kept = [r["shape"] for r in records if f"/{what}" in str(r["target"])]
        check(f"what moves {what} is said to be none Maya can be given, and read as nothing else", len(named) == 1 and kept == ["opaque"], (named, kept))

    # A node's id is its path, its parent's by the path's parent: every bone said it hung under
    # its armature, and what a bone holds that it hung there too (2026-12-23).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    nest = bpy.data.objects.new("arm", bpy.data.armatures.new("arm"))
    bpy.context.collection.objects.link(nest)
    bpy.context.view_layer.objects.active = nest
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for name in ("hip", "knee", "toe.L"):
        bone = nest.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent = (0, 0, 0), (0, 1, 0), above
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    worn = bpy.data.objects.new("boot", None)
    bpy.context.collection.objects.link(worn)
    worn.parent, worn.parent_type, worn.parent_bone = nest, "BONE", "toe.L"
    for owner in (nest.pose.bones["toe.L"], worn):
        follows = owner.constraints.new("COPY_ROTATION")
        follows.target, follows.subtarget = nest, "hip"
    said = {node["id"] for node in RigGraphExtractor().extract([nest, worn])["nodes"]}
    check(
        "each bone hangs under the bone it hangs under, and what one holds under it",
        said == {"/arm", "/arm/hip", "/arm/hip/knee", "/arm/hip/knee/toe_L", "/arm/hip/knee/toe_L/boot"},
        said,
    )

    # Each driver no app can be given was said of the whole armature (2026-12-23): it is said of
    # the number it sets, and of the bone itself only where it moves it.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    held = bpy.data.objects.new("arm", bpy.data.armatures.new("arm"))
    bpy.context.collection.objects.link(held)
    bpy.context.view_layer.objects.active = held
    bpy.ops.object.mode_set(mode="EDIT")
    for name in ("lead", "follows"):
        bone = held.data.edit_bones.new(name)
        bone.head, bone.tail = (0, 0, 0), (0, 1, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    held.pose.bones["lead"]["dial"] = 1.0
    copies = held.pose.bones["follows"].constraints.new("COPY_ROTATION")
    copies.target, copies.subtarget = held, "lead"
    for path in ("custom_shape_wire_width", '["dial"]', "rotation_quaternion"):
        fc = held.pose.bones["lead"].driver_add(path, *((1,) if path.startswith("rot") else ()))
        fc.driver.expression = "frame.real"
    copies.driver_add("mute").driver.expression = "frame.real > 5"
    told = RigGraphExtractor()
    lost = {r["provenance"][0].partition(".pose.")[2]: r["target"] for r in told.extract([held])["records"] if r["op"] == "opaque"}
    check(
        "a driver no app can be given is said of the number it sets, or of the bone it moves",
        lost
        == {
            'bones["lead"].custom_shape_wire_width[0]': "/arm/lead.custom_shape_wire_width",
            'bones["lead"]["dial"][0]': "/arm/lead.dial",
            'bones["lead"].rotation_quaternion[1]': {"ids": ["/arm/lead"]},
            'bones["follows"].constraints["Copy Rotation"].mute[0]': {"ids": ["/arm/follows"]},
        },
        lost,
    )
    behind = [line for line in told.notices if "custom_shape_wire_width" in line]
    check("a driver of a number Maya has none of is said to stay behind, not keyed", len(behind) == 1 and "behind" in behind[0] and "keyed" not in behind[0], told.notices)

    # Bug, fixed 2026-12-23: a bone that takes an IK in part, then copies a place and a turn off
    # one helper, stopped the whole read (a name used for two things).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    data = bpy.data.armatures.new("limb")
    limb = bpy.data.objects.new("limb", data)
    coll.objects.link(limb)
    bpy.context.view_layer.objects.active = limb
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at in range(3):
        bone = data.edit_bones.new(f"b{at}")
        bone.head, bone.tail, bone.parent = (0, at, 0.1 * (at % 2)), (0, at + 1, 0.1 * ((at + 1) % 2)), above
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    goal, lead, space = empty("goal", (0.5, 2, 0)), empty("lead", (1, 0, 0)), empty("b1.space")
    space.parent = lead
    space["rig_graph"] = "space"
    held = limb.pose.bones["b1"].constraints
    solve = held.new("IK")
    solve.target, solve.chain_count, solve.influence = goal, 2, 0.5
    for kind in ("COPY_LOCATION", "COPY_ROTATION"):
        held.new(kind).target = space
    bpy.context.view_layer.update()
    ops = [r["op"] for r in RigGraphExtractor().extract()["records"]]
    check("an IK in part before a place and a turn copied off one helper is read", sorted(ops) == ["blend", "ik"], ops)

    # Bug, fixed 2026-12-23: a bone that copies another whole, then aims (a generated rig's tweak),
    # was read as two records of one turn: Maya measured the first without the second.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    lead, eye = empty("lead", (1, 0, 0)), empty("eye", (0, 4, 1))
    way = bpy.data.objects.new("way", bpy.data.curves.new("way", "CURVE"))
    coll.objects.link(way)
    way.data.splines.new("BEZIER").bezier_points.add(1)
    way.data.splines[0].bezier_points[1].co = (4, 0, 0)
    thin = way.copy()
    coll.objects.link(thin)
    thin.scale = (1, 2, 1)  # which leaves what rides it leaning
    twos = {
        "both": (("COPY_TRANSFORMS", lead), ("DAMPED_TRACK", eye)),
        "apart": (("COPY_LOCATION", lead), ("DAMPED_TRACK", eye)),
        "sized": (("COPY_TRANSFORMS", lead), ("COPY_SCALE", eye)),
        "ridden": (("FOLLOW_PATH", way), ("TRACK_TO", eye)),
        "swung": (("FOLLOW_PATH", way), ("DAMPED_TRACK", eye)),
        "bent": (("FOLLOW_PATH", thin), ("DAMPED_TRACK", eye)),
    }
    for name, held in twos.items():
        owner = empty(name, (0, 0 if name == "bent" else 1, 0))  # one with no place of its own is given all of a path's
        for kind, target in held:
            made = owner.constraints.new(kind)
            made.target = target
            if kind == "FOLLOW_PATH":
                made.use_curve_follow = made.use_fixed_location = True
    bpy.context.view_layer.update()
    graph = RigGraph.from_dict(RigGraphExtractor().extract())
    ops = {name: sorted(r.op for r in graph.records if r.target_ids() == [f"/{name}"]) for name in twos}
    check(
        "two constraints that turn, or size, one node are one record of what they make together",
        [ops[name] for name in ("both", "apart", "sized")] == [["stack"], ["aim", "blend"], ["stack"]] and not graph.problems(),
        (ops, graph.problems()),
    )
    check("a turn a path gives is beneath the aim after it, with its owner's own", ops["ridden"] == ops["swung"] == ["aim", "matrix"], ops)
    check("two no program says, of one turn, are said to be none of Maya's", ops["bent"] == ["opaque", "opaque"], ops)

    # Bug, fixed 2026-12-27: a person deletes what an aim goes by, or what measures a bent chain, and
    # the reader met a fault of its own.
    lost = empty("lost")
    lost.constraints.new("TRACK_TO")
    kinds = [r["op"] for r in RigGraphExtractor().extract()["records"] if "/lost" in str(r["target"])]
    check("an aim at nothing is beside no turn, and no fault", RigGraphExtractor.of_aim(lost, lost.constraints[0]) == [], kinds)
    start = empty("start")
    start["rig_graph"], start[IkFold.REACH] = "helper", 0.0
    for holder, path, kind in ((lost, "hide_render", "SINGLE_PROP"), (lost, "hide_viewport", "SINGLE_PROP"), (start, f'["{IkFold.REACH}"]', "LOC_DIFF")):
        holder.driver_add(path).driver.variables.new().type = kind
    lost.animation_data.drivers[0].driver.variables[0].targets[0].id = start
    check("a bent chain's helpers are those a person left of them", IkFold.ends(lost) == [start])

    # Reading the rig over a range walks the timeline, and a hidden object is not evaluated
    # where the frame comes back to: it is left standing where it stood.
    bpy.context.scene.frame_set(1)
    walker, held = empty("walker"), empty("held")
    for frame, x in ((1, 0.0), (20, 8.0)):
        walker.location.x = x
        walker.keyframe_insert("location", index=0, frame=frame)
    made = held.constraints.new("COPY_LOCATION")
    made.target = walker
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    walker.hide_viewport = held.hide_viewport = True
    stood = [round(o.matrix_world.translation.x, 4) for o in (walker, held)]
    RigGraphExtractor().section([1, 20])
    after = [round(o.matrix_world.translation.x, 4) for o in (walker, held)]
    check("a hidden rig object stands after a reading where it stood", after == stood, (stood, after))
    bpy.context.scene.frame_set(7)
    said = RigGraphExtractor().section([1, 20])
    stands = sorted(map(float, said["verify_samples"].get(RigGraphExtractor.node_id(held)) or ()))
    check("a section says where the scene stands, and is sampled there too", (said.get("verify_stood"), stands) == (7.0, [1.0, 7.0, 20.0]), (said.get("verify_stood"), stands))

    # Bug, fixed 2026-12-24: what one extraction knew of a plug (that it is a switch) it told the next.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.context.scene.collection
    dial, held = empty("dial", (0, 0, 0)), empty("held", (0, 0, 0)).constraints.new("COPY_LOCATION")
    held.target, reader, said = empty("lead", (1, 0, 0)), RigGraphExtractor(), []
    for value in (True, 0.4):
        if "on" in dial:
            del dial["on"]
            held.driver_remove("mute")
        dial["on"] = value
        curve = held.driver_add("mute")
        var = curve.driver.variables.new()
        var.name, var.targets[0].id, var.targets[0].data_path = "on", dial, '["on"]'
        curve.driver.type, curve.driver.expression = "SCRIPTED", "on"
        bpy.context.view_layer.update()
        said.append((reader.extract()["records"], RigGraphExtractor().extract()["records"]))
    check("an extractor reads a second scene as a new one does", said[1][0] == said[1][1] and said[0][0] != said[1][0], said)

    # Bug, fixed 2026-12-30: what keeps a driven size off none in Blender was a number of the driver's own words, one with a
    # constant that stood there: an expression's 0.1 went home 0.10000001, a driven key's 1e-6 as 0.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    dial, sized = (bpy.data.objects.new(name, None) for name in ("dial", "sized"))
    for obj in (dial, sized):
        bpy.context.scene.collection.objects.link(obj)
    for index, (words, keys) in enumerate((("a * 0.5 + 0.1", ()), ("a", ((0.0, 1e-6), (1.0, 1.0))), ("a * 0.5", ()))):
        curve = RigUtils._driver_add(sized, "scale", index)
        var = curve.driver.variables.new()
        var.name, var.type, var.targets[0].id, var.targets[0].transform_type = "a", "TRANSFORMS", dial, "LOC_X"
        curve.driver.type, curve.driver.expression = "SCRIPTED", words
        for x, y in keys:
            curve.keyframe_points.insert(x, y).interpolation = "LINEAR"
        RigUtils._keep_off_none(curve, 1e-10)
    bpy.context.view_layer.update()
    gives = list(sized.evaluated_get(bpy.context.evaluated_depsgraph_get()).scale)
    check("a driven size is kept off none", all(abs(size - want) <= 1e-7 * want for size, want in zip(gives, (0.1, 1e-6 + 1e-10, 1e-10))), gives)
    told = {record["target"][-1]: record["params"] for record in RigGraphExtractor().extract()["records"]}
    check("and says what drives it alone", told["x"]["scale"] == 0.5 and told["x"]["offset"] == 0.1 and abs(told["y"]["points"][0][1] - 1e-6) < 1e-12 and told["z"]["offset"] == 0.0, told)
    # Bug, fixed 2026-12-31: a turn copied onto a bone that takes no size, straight off another, came out as a program's
    # math wherever its parent is sized unevenly: along that one's own axes, which leans nothing of it.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    leant = RigUtils.create_armature("leant")
    bpy.context.view_layer.objects.active = leant
    with RigUtils._active_mode(leant, "EDIT"):
        for name, over in (("top", None), ("wide", "top"), ("free", "wide"), ("under", "wide"), ("aim_at", None)):
            bone = leant.data.edit_bones.new(name)
            bone.head, bone.tail, bone.parent = (0.0, 0.0, 0.0), (0.0, 0.3, 1.0), leant.data.edit_bones.get(over or "")
            bone.inherit_scale = "NONE" if name == "free" else "FULL"
    for name in ("free", "under"):
        made = leant.pose.bones[name].constraints.new("COPY_ROTATION")
        made.target, made.subtarget = leant, "aim_at"
    leant.pose.bones["wide"].scale, said = (1.0, 2.0, 0.6), {}
    for leans, size in (("no", 1.0), ("so", 3.0)):
        leant.pose.bones["top"].scale, leant.pose.bones["wide"].rotation_quaternion = (size, 1.0, 1.0), (0.9, 0.3, 0.1, 0.2)
        bpy.context.view_layer.update()
        said[leans] = {r["target"]["id"].rpartition("/")[2]: r["op"] for r in RigGraphExtractor().extract()["records"] if isinstance(r["target"], dict)}
    check("a turn off another bone is a constraint's where no size above leans it", said == {"no": {"free": "blend", "under": "stack"}, "so": {"free": "stack", "under": "stack"}}, said)
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))

passed = sum(1 for ln in lines if ln.startswith("OK"))
for ln in lines:
    print(ln)
print(
    f"===RESULT: {'PASS' if all(ln.startswith('OK') for ln in lines) else 'FAIL'}=== ({passed}/{len(lines)})"
)
