# coding=utf-8
"""What follows a curve, there and back: its place along the curve crosses as the keys or the
dial that sets it, never baked, whichever app the scene was made in.

What was made in Maya is a scene Maya wrote, held to where Maya put each node
(``pythontk/tests/fixtures/ma_paths.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_path_trip.py
"""

import gzip
import json
import math
import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_path_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector
    from pythontk.file_utils.ma_file.ma_rig_reading import MaRigReading

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_groups import NodeGroup, NodeInputs

    STANDS = Matrix(((0.01, 0, 0, 0), (0, 0, -0.01, 0), (0, 0.01, 0, 0), (0, 0, 0, 1)))  # Maya's centimeters, Y up, here
    RIDES = ("motionPath", "addDoubleLinear")

    def home(name):
        out = os.path.join(tmp, f"{name}.ma")
        MayaBridge().write_transfer(out, params={"RIG_MODE": "rig"})
        return out, ptk.MaText.load(out)

    def at(frame):
        bpy.context.scene.frame_set(int(float(frame)), subframe=float(frame) % 1)
        bpy.context.view_layer.update()

    def world(obj):
        return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.copy()

    def keys_of(obj):
        return {fc.data_path: [round(v, 4) for key in fc.keyframe_points for v in key.co] for fc in AnimUtils.get_fcurves([obj])}

    def counted(text):
        return Counter(node.type for node in text.nodes.values() if node.type in RIDES)

    def apart(obj, numbers):
        """How far *obj* stands from Maya's *numbers*: ``(cm, the most of its axes)``."""
        here, there = world(obj), STANDS @ Matrix([numbers[i : i + 4] for i in range(0, 16, 4)]).transposed()
        axes = ptk.RigVerify.worst((here.col[i].xyz.normalized() - there.col[i].xyz.normalized()).length for i in range(3))
        return (here.translation - there.translation).length * 100, axes

    # ---- made in Maya -------------------------------------------------------------------------
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_paths")
    source = os.path.join(tmp, "ma_paths.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(source, "wb") as plain:
        plain.write(packed.read())
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = json.load(held)
    # A Follow Path has no field for these, nor for what its owner hangs in (``kid``): the Motion
    # Path group runs them, as live as the rest.
    SOLVED = ("kid", "param", "bank", "twist", "normal", "spun", "banked", "dialed", "lap", "corners", "bent", "spun_bone")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(source)
    objects = bpy.data.objects
    JOINTS = ("bone", "spun_bone")  # a joint's own axes are its bone's here: held to Maya's on the way home
    for name, frames in truth.items():
        if name in JOINTS:
            continue
        off = []
        for frame, numbers in frames.items():
            at(frame)
            off.append(apart(objects[name], numbers))
        check(f"{name} plays where Maya puts it", ptk.RigVerify.worst(d for d, _a in off) < 0.01 and ptk.RigVerify.worst(a for _d, a in off) < 1e-3, off)
        kinds = [con.type for con in objects[name].constraints]
        want = ["GEOMETRY_ATTRIBUTE"] if name in SOLVED else ["COPY_LOCATION"] if name == "still" else ["FOLLOW_PATH", "LOCKED_TRACK"]
        check(f"{name} is held as a person would hold it here", kinds == want, kinds)
        own = [path for path in keys_of(objects[name]) if path.startswith(("location", "rotation"))]
        check(f"{name} has no key it was not given", own == (["rotation_euler"] if name == "still" else []), own)
    groups = [tree.name for tree in bpy.data.node_groups if tree.bl_idname == "GeometryNodeTree"]
    check("what Follow Path has no field for is one node group, however many paths", groups == ["Motion Path"], groups)
    ridden = [obj.name for obj in objects if obj.name.endswith(".path") and obj.name[:-5] in SOLVED]
    check("which holds what it places itself, with no empty between", not ridden, ridden)
    spun = objects["spun.path_solve"].modifiers[0]
    given = NodeInputs(spun)
    inputs = {given.path(name): name for name in NodeGroup.sockets(spun.node_group) if name in given}
    named = {inputs[path]: values for path, values in keys_of(spun.id_data).items()}
    turned = [round(math.radians(200.0), 4) if value == 200 else value for value in (1.0, 0.0, 31.0, 200)]
    check("a twist is keyed where it was, on the input that says so", named == {"U Value": [1.0, 0.0, 31.0, 1.0], "Front Twist": turned}, named)
    driven = [inputs[fc.data_path] for fc in spun.id_data.animation_data.drivers]
    check("a twist a dial turns is driven by it", driven == ["Up Twist"], driven)
    placed = keys_of(objects["plain"])
    check("its place is keyed as it was, twice", placed == {'constraints["Follow Path"].offset_factor': [1.0, 0.0, 31.0, 1.0]}, placed)
    far = [obj.name for obj in objects if obj.location.length > 1e4 and obj.visible_get()]
    check("what gives a direction from far out is not shown: a view framing all stays on the scene", not far, far)
    check("a path a person named keeps its name", objects["kid"].constraints[0].name == "ride")
    bone = next(pose for obj in objects if obj.type == "ARMATURE" for pose in obj.pose.bones if pose.name == "bone")
    check("a joint copies what runs its path", [con.type for con in bone.constraints] == ["COPY_LOCATION", "COPY_ROTATION"], [con.type for con in bone.constraints])

    counted_by = {record["target"]["id"][1:]: record["params"] for record in MaRigReading(ptk.MaTextScene(ptk.MaText.load(source))).graph()["records"] if record["op"] == "path"}
    for trip in ("first", "second"):
        at(1)
        out, back = home(trip)
        want = Counter({"motionPath": len(truth), "addDoubleLinear": 3 * len(truth)})
        check(f"home, {trip}: each path once, made as Maya makes one", counted(back) == want, (counted(back), want))
        check(f"home, {trip}: no helper came along", not [node.name for node in back.nodes.values() if node.name.endswith(("_path", "_path_up", "_path_solve"))])
        graph = MaRigReading(ptk.MaTextScene(back)).graph()
        told = {record["target"]["id"][1:]: record["params"] for record in graph["records"] if record["op"] == "path"}
        check(f"home, {trip}: its bank is the numbers it was", told["banked"]["bank"] == {"scale": 60.0, "limit": 40.0}, told["banked"].get("bank"))
        twist = told["spun"]["twist"]
        check(f"home, {trip}: its twists are the number, the keys and the dial they were", twist["side"] == -25.0 and twist["up"] == {"plug": "/ctl.lean"} and [round(v, 3) for v in twist["front"]["keys"]["values"]] == [0.0, 200.0], twist)
        check(f"home, {trip}: a curve's own normal is its up", told["normal"]["up_ref"] == {"kind": "normal"}, told["normal"]["up_ref"])
        check(f"home, {trip}: a place counted by the curve's spans is still", {name for name, params in told.items() if params.get("parametric")} == {name for name, params in counted_by.items() if params.get("parametric")})
        values, off = ptk.MaEval(back), {}
        for frame in next(iter(truth.values())):
            values.go(float(frame))
            for name, frames in truth.items():
                got = values.world(back.find(name)[0])
                off[name] = ptk.RigVerify.worst((off.get(name, 0.0), *(abs(a - b) for a, b in zip(got, frames[frame]))))
        check(f"home, {trip}: each plays where it did", ptk.RigVerify.worst(off.values()) < 5e-3, {k: v for k, v in off.items() if v >= 5e-3})
        kinds = {node.type for node in back.nodes.values() if node.name.endswith("_uValue")}, {node.type for node in back.nodes.values() if node.name.endswith("Twist")}
        check(f"home, {trip}: keyed by the curves Maya keys one by", kinds == ({"animCurveTL"}, {"animCurveTA"}), kinds)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(out)

    # ---- made in Blender ----------------------------------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 25

    def way(name, turned=(0.0, 0.0, 0.0)):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions, data.twist_mode, data.resolution_u = "3D", "Z_UP", 128  # as smooth as Maya plays it
        spline = data.splines.new("BEZIER")
        spline.bezier_points.add(2)
        for point, place in zip(spline.bezier_points, ((0, 0, 0), (2, 1, 0.5), (4, 0, 0))):
            point.co, point.handle_left_type, point.handle_right_type = place, "AUTO", "AUTO"
        obj = bpy.data.objects.new(name, data)
        obj.rotation_euler = turned
        scene.collection.objects.link(obj)
        return obj

    def rider(name, curve, **said):
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        obj.data.from_pydata([(0, 0, 0), (0.2, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
        scene.collection.objects.link(obj)
        con = obj.constraints.new("FOLLOW_PATH")
        con.target = curve
        for word, value in said.items():
            setattr(con, word, value)
        return obj, con

    def keyed(con, *keys):
        for frame, value in keys:
            con.offset_factor = value
            con.keyframe_insert("offset_factor", frame=frame)

    _obj, con = rider("placed", way("way_placed"), use_fixed_location=True, use_curve_follow=True, forward_axis="FORWARD_X", up_axis="UP_Z")
    keyed(con, (1, 0.0), (25, 1.0))
    clock = way("way_clock")
    clock.data.path_duration = 50
    rider("clocked", clock, use_curve_follow=True, forward_axis="FORWARD_Y", up_axis="UP_Z")
    for frame, value in ((1, 5.0), (25, 45.0)):
        clock.data.eval_time = value
        clock.data.keyframe_insert("eval_time", frame=frame)
    obj, con = rider("own_turn", way("way_own"), use_fixed_location=True, use_curve_follow=False)
    keyed(con, (1, 0.2), (25, 0.8))
    for frame, value in ((1, 0.0), (25, 1.5)):
        obj.rotation_euler.z = value
        obj.keyframe_insert("rotation_euler", index=2, frame=frame)
    # Bug, fixed 2026-12-23: keys on its own offset were read as the number it stands at.
    _obj, con = rider("offset", way("way_offset"), use_curve_follow=True, forward_axis="FORWARD_Y", up_axis="UP_Z")
    for frame, value in ((1, -10.0), (25, -80.0)):
        con.offset = value
        con.keyframe_insert("offset", frame=frame)
    RIDERS, FRAMES = ("placed", "clocked", "own_turn", "offset"), (1, 7, 13, 25)
    before = {}
    for frame in FRAMES:
        at(frame)
        before[frame] = {name: world(bpy.data.objects[name]) for name in RIDERS}
    at(1)
    out, back = home("made_here")
    check("made here: each goes as a path, keyed twice", counted(back)["motionPath"] == 4, counted(back))
    held = [ptk.MaEval(back).key_curve(node, 24.0).to_dict() for node in back.nodes.values() if node.name.endswith("_uValue")]
    check("made here: the curve's own clock is keys of the place", sorted([round(v, 3) for v in curve["values"]] for curve in held) == [[0.0, 1.0], [0.1, 0.8], [0.1, 0.9], [0.2, 0.8]], held)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(out)
    for name in RIDERS:
        off = 0.0
        for frame in FRAMES:
            at(frame)
            off = max(off, ptk.RigVerify.worst(abs(a - b) for one, other in zip(world(bpy.data.objects[name]), before[frame][name]) for a, b in zip(one, other)))
        check(f"made here: {name} returns to where it played", off < 2e-3, off)
        held = [con.type for con in bpy.data.objects[name].constraints]
        check(f"made here: {name} is still on its path", held == ["FOLLOW_PATH"], held)

    # ---- made in Blender, over a place, a turn, a size or keys of its own ---------------------
    # Added: 2026-12-23. Follow Path adds the path's place to its owner's own: each came to Maya
    # baked, a path there giving a node the whole of its place.
    from blendertk.rig_utils._rig_graph_stacks import StackProgram

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 25
    PLACE, TURN, SIZE = (0.3, 0.5, -0.2), (0.5, -0.3, 1.1), (1.2, 0.8, 1.5)
    PLACES, TURNS = ((0.3, 0.5, -0.2), (0, 1, 0.4), (-0.5, 0.1, 0)), ((0, 0, 0), (0.6, 0.2, -0.4), (1, -0.5, 0.9))
    SIZES = ((1, 1, 1), (1.5, 0.7, 1.2), (0.8, 1.1, 2))
    HALVES = (1, 3.5, 7, 12.5, 13, 18.5, 22, 25)
    FOLLOWS = {"use_curve_follow": True, "forward_axis": "FORWARD_Y", "up_axis": "UP_Z"}
    FIXED = {"use_fixed_location": True, **FOLLOWS}

    def keys(held, word, values, frames=(1, 13, 25)):
        for frame, value in zip(frames, values):
            setattr(held, word, value)
            held.keyframe_insert(word, frame=frame)

    def rides(name, own=(), parent=None, on=None, going=(0.1, 0.8), **said):
        """*name* on a way of its own, or *on* that one, with each of *own* set, or keyed."""
        obj, con = rider(name, on or way(f"{name}_way"), **{**FIXED, **said})
        obj.parent = parent
        for word, value in dict(own).items():
            keys(obj, word, value) if isinstance(value[0], tuple) else setattr(obj, word, value)
        if going:
            keys(con, "offset_factor" if con.use_fixed_location else "offset", going, (1, 25))
        return obj, con

    def thing(name, **own):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        for word, value in own.items():
            keys(obj, word, value) if isinstance(value[0], tuple) else setattr(obj, word, value)
        return obj

    def pose(name):
        """An armature of two bones, off the world: its second."""
        data = bpy.data.armatures.new(name)
        held = bpy.data.objects.new(name, data)
        scene.collection.objects.link(held)
        held.location, held.rotation_euler = (0.5, 0, 0.2), (0, 0, 0.4)
        bpy.context.view_layer.objects.active = held
        bpy.ops.object.mode_set(mode="EDIT")
        above = None
        for k in range(2):
            made = data.edit_bones.new(f"{name}_{k}")
            made.head, made.tail, made.roll, made.parent = (0.2 * k, 0, k), (0.2 * k, 0.3, k + 0.9), 0.3 * k, above
            above = made
        bpy.ops.object.mode_set(mode="OBJECT")
        for one in held.pose.bones:
            one.rotation_mode = "XYZ"
        return held.pose.bones[f"{name}_1"]

    def found(name):
        return bpy.data.objects.get(name) or next(one for obj in bpy.data.objects if obj.type == "ARMATURE" for one in obj.pose.bones if one.name == name)

    def stood(name):
        one = found(name)
        if isinstance(one, bpy.types.Object):
            return world(one)
        held = one.id_data.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return held.matrix_world @ held.pose.bones[name].matrix

    def told(name):
        """What a person finds on *name*: its constraints with all they are set to, its own
        channels, its keys, and the clock of the curve it rides."""
        one, stem = found(name), ""
        if not isinstance(one, bpy.types.Object):
            stem = one.path_from_id() + "."
        rows = lambda held, stem="": {(fc.data_path[len(stem) :], fc.array_index): [round(v, 3) for key in fc.keyframe_points for v in key.co] for fc in AnimUtils.get_fcurves([held]) if fc.data_path.startswith(stem)}
        own = rows(one.id_data, stem)
        cons = []
        for con in one.constraints:
            said = {word: round(value, 3) if isinstance(value, float) else value for word, value in StackProgram.settings(con).items() if (con.path_from_id(word)[len(stem) :], 0) not in own}
            cons.append((con.type, con.name, said, None if (con.path_from_id("influence")[len(stem) :], 0) in own else round(con.influence, 3), con.target.name if getattr(con, "target", None) else None))
        clock = next((con.target.data for con in one.constraints if con.type == "FOLLOW_PATH"), None)
        rolls = clock and (clock.resolution_u, clock.twist_mode, [round(point.tilt, 3) for spline in clock.splines for point in spline.bezier_points])
        return {"constraints": cons, "own": [[round(v, 3) + 0.0 for v in getattr(one, word)] for word in ("location", "rotation_euler", "scale")], "keys": own, "clock": clock and (clock.path_duration, rows(clock)), "rolls": rolls}

    rides("own_place", {"location": PLACE})
    rides("own_rot", {"rotation_euler": TURN})
    rides("own_size", {"scale": SIZE})
    rides("own_keys", {"location": PLACES, "rotation_euler": TURNS, "scale": SIZES}, forward_axis="TRACK_NEGATIVE_X", up_axis="UP_Y")
    rides("own_apart", {"location": PLACES, "rotation_euler": TURNS}, use_curve_follow=False)
    cart = thing("cart", location=((0, 0, 0), (1, 1, 0), (0, 2, 1)), rotation_euler=((0, 0, 0), (0, 0.5, 1), (0.3, 0, 2)))
    rides("under", {"location": PLACES}, parent=cart)
    rides("under_apart", {"location": PLACES, "rotation_euler": TURN}, parent=cart, use_curve_follow=False)
    borne = way("way_borne", (0.2, 0, 0.3))
    keys(borne, "location", ((0, 0, 0), (1, 1, 1), (0, 0, 2)))
    rides("on_a_moving_way", {"location": PLACES}, on=borne)
    big = way("way_big", (0.4, 0.3, 0.9))
    big.scale = (2, 2, 2)
    rides("on_a_big_way", {"location": PLACE, "rotation_euler": TURN}, on=big)
    rides("shifted", {"location": PLACE}, use_fixed_location=False, going=(-10.0, -80.0))
    line = way("way_train")
    line.data.path_duration = 50
    keys(line.data, "eval_time", (5.0, 25.0), (1, 25))
    for name, back in (("engine", 0.0), ("wagon", -9.0)):
        rides(name, {"location": PLACE}, on=line, use_fixed_location=False, going=None, offset=back)
    _obj, con = rides("in_part", {"location": PLACES})
    keys(con, "influence", (0.0, 1.0, 0.4))
    obj, _con = rides("then_aimed", {"location": PLACE})
    con = obj.constraints.new("DAMPED_TRACK")
    con.target, con.track_axis = thing("eye", location=((3, 3, 3), (0, 4, 1), (1, 1, 5))), "TRACK_X"
    obj, _con = rides("read")
    held = rider("reads", way("way_reads"), **FIXED)[0].constraints
    held.remove(held[0])
    made = held.new("COPY_LOCATION")
    made.target = obj
    # A curve as Blender makes one: it rolls what follows it the least it can, and is drawn in few steps.
    rolls = {"rolled": ("MINIMUM", 0.0, 64), "tilted": ("MINIMUM", 0.6, 64), "rolled_flat": ("TANGENT", 0.0, 64), "as_made": ("MINIMUM", 0.0, 12)}
    for name, (mode, tilt, steps) in rolls.items():
        curve = way(f"way_{name}")
        curve.data.twist_mode, curve.data.resolution_u = mode, steps
        for point, height in zip(curve.data.splines[0].bezier_points[1:], (0.0, 0.0) if name == "rolled_flat" else (1.5, 0.3)):
            point.co.z = height
        curve.data.splines[0].bezier_points[1].tilt = tilt
        rides(name, {"location": PLACES}, on=curve)
    one = pose("limb")
    keys(one, "location", PLACES)
    con = one.constraints.new("FOLLOW_PATH")
    con.target = way("way_limb")
    for word, value in FIXED.items():
        setattr(con, word, value)
    keys(con, "offset_factor", (0.1, 0.8), (1, 25))

    OWN = ("own_place", "own_rot", "own_size", "own_keys", "own_apart", "under", "under_apart", "on_a_moving_way", "on_a_big_way", "shifted", "engine", "wagon", "in_part", "then_aimed", "read", *rolls, "limb_1")
    was, before, all_there = {name: told(name) for name in OWN}, {}, sorted(obj.name for obj in bpy.data.objects)
    for frame in HALVES:
        at(frame)
        before[frame] = {name: stood(name) for name in (*OWN, "reads")}
    for trip in ("first", "second"):
        at(1)
        out, back = home(f"own_{trip}")
        values = ptk.MaEval(back)
        baked = [node.name for node in back.nodes.values() if node.type.startswith("animCurveT") and len(values.key_curve(node, 24.0).to_dict()["times"]) > 3]
        check(f"over its own, {trip}: nothing was baked", not baked, baked)
        if trip == "first":
            left = {name: bpy.data.objects[f"way_{name}"].data.resolution_u for name in rolls}
            check("a send leaves each curve drawn as it was, and nothing of its own", left == {name: steps for name, (_mode, _tilt, steps) in rolls.items()} and sorted(obj.name for obj in bpy.data.objects) == all_there, left)
        paths = [node.name for node in back.nodes.values() if node.type == "motionPath"]
        check(f"over its own, {trip}: each is on a path in Maya", len(paths) == len(OWN), paths)
        there = {node.name for node in back.nodes.values() if back.is_a(node, "transform")}
        more = sorted(name for name in there - {"limb_0", "limb_1"} - set(all_there) if not back.find(name)[0].type.endswith("Constraint"))
        check(f"over its own, {trip}: nothing stands in Maya's outliner that did not here", not more, more)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(out)
        check(f"over its own, {trip}: no object more", sorted(obj.name for obj in bpy.data.objects) == all_there, sorted({obj.name for obj in bpy.data.objects} ^ set(all_there)))
        off = {}
        for frame in HALVES:
            at(frame)
            for name, want in before[frame].items():
                off[name] = max(off.get(name, 0.0), *(abs(a - b) for one, other in zip(stood(name), want) for a, b in zip(one, other)))
        check(f"over its own, {trip}: each plays where it did, half frames too", max(off.values()) < 2e-3, {name: far for name, far in off.items() if far >= 2e-3})
        for name in OWN:
            now = told(name)
            check(f"over its own, {trip}: {name} is as a person left it", now == was[name], {word: (was[name][word], now[word]) for word in now if now[word] != was[name][word]})

    # ---- past an end of an open curve ----------------------------------------------------------
    # Bug, fixed 2026-12-24: Blender goes on along the last step it drew, here 12 a span, and the
    # file said the way the curve itself ends: up to 29 cm off, unsaid.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 25

    def steps(name, turned=(0.0, 0.0, 0.0)):
        curve = way(name, turned)
        curve.data.resolution_u, points = 12, curve.data.splines[0].bezier_points
        curve.data.use_path = True  # a bone given it later finds it no path until the curve is touched
        for point, out in ((points[0], (0.5, 1.5, 1)), (points[2], (0, 0.5, -2))):
            point.handle_left_type = point.handle_right_type = "FREE"
            point.handle_left, point.handle_right = (point.co + Vector(out) * by for by in ((-1, 1) if point == points[0] else (1, -1)))
        return curve

    ON = {name: steps(f"way_{name}", turned) for name, turned in {"past": (0, 0, 0), "early": (0.3, 0, 0.5), "past_apart": (0.3, 0, 0.5), "past_clocked": (0, 0, 0), "past_moved": (0, 0, 0), "limb": (0, 0, 0)}.items()}
    keys(ON["past_moved"], "location", PLACES)
    keys(ON["past_moved"], "rotation_euler", TURNS)
    ahead, _con = rides("past", {"rotation_euler": TURNS}, on=ON["past"], going=(0.2, 1.6))
    rides("early", {"rotation_euler": TURN}, on=ON["early"], going=(-0.6, 0.5), forward_axis="TRACK_NEGATIVE_X")
    rides("past_apart", {"location": PLACES}, on=ON["past_apart"], going=(-0.3, 1.5), use_curve_follow=False)
    rides("past_clocked", on=ON["past_clocked"], going=(20.0, -150.0), use_fixed_location=False)
    rides("past_moved", on=ON["past_moved"], going=(0.5, 1.5))
    thing("led").constraints.new("COPY_LOCATION").target = ahead
    con = pose("limb").constraints.new("FOLLOW_PATH")
    con.target = ON["limb"]
    for word, value in FIXED.items():
        setattr(con, word, value)
    keys(con, "offset_factor", (0.3, 1.4), (1, 25))
    PAST = ("past", "early", "past_apart", "past_clocked", "past_moved", "limb_1", "led")
    was, before, all_there = {name: told(name) for name in PAST}, {}, sorted(obj.name for obj in bpy.data.objects)
    for frame in HALVES:
        at(frame)
        before[frame] = {name: stood(name) for name in PAST}
    for trip in ("first", "second"):
        at(1)
        out, back = home(f"past_{trip}")
        values, off = ptk.MaEval(back), {}
        baked = [node.name for node in back.nodes.values() if node.type.startswith("animCurveT") and len(values.key_curve(node, 24.0).to_dict()["times"]) > 3]
        check(f"past an end, {trip}: nothing was baked", not baked, baked)
        for frame in (1, 25):  # each is past its end at one of them
            values.go(float(frame))
            for name in PAST:
                got = values.world(back.find(name)[0])
                there = STANDS @ Matrix([got[k : k + 4] for k in range(0, 16, 4)]).transposed()
                off[name, frame] = round((there.translation - before[frame][name].translation).length, 5)
        past = {(name, 25) for name in PAST if name != "early"} | {(name, 1) for name in ("early", "past_apart", "past_clocked")}
        far = {key: by for key, by in off.items() if by > (2e-3 if key in past else 1.2e-2)}  # within it, Blender's chords
        check(f"past an end, {trip}: each goes on in Maya as it does here", not far, far)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(out)
        check(f"past an end, {trip}: no object more", sorted(obj.name for obj in bpy.data.objects) == all_there, sorted({obj.name for obj in bpy.data.objects} ^ set(all_there)))
        off = {}
        for frame in HALVES:
            at(frame)
            for name, want in before[frame].items():
                off[name] = max(off.get(name, 0.0), *(abs(a - b) for one, other in zip(stood(name), want) for a, b in zip(one, other)))
        check(f"past an end, {trip}: each plays where it did, half frames too", max(off.values()) < 2e-3, off)
        for name in PAST:
            now = told(name)
            check(f"past an end, {trip}: {name} is as a person left it", now == was[name], {word: (was[name][word], now[word]) for word in now if now[word] != was[name][word]})

    # Bug, fixed 2026-12-29: what measures a curve up to a nearest place whose own record was taken
    # back read the empty that had stood there, gone: a fault, in place of its refusal.
    path, met = os.path.join(tmp, "numbers.ma"), {}
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_curve_numbers.ma.gz")) as fixture, open(path, "wb") as out:
        out.write(fixture.read())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    said = ptk.RigVerify.unbuilt
    with mock.patch.object(ptk.RigVerify, "unbuilt", lambda record, error: met.update({record.name or record.id: error}) or said(record, error)):
        MayaSceneImport().import_scene(path)
    check("what reads a place that was taken back is refused, by name", met and all(isinstance(error, ptk.RigRefusal) for error in met.values()), {name: repr(error) for name, error in met.items() if not isinstance(error, ptk.RigRefusal)})

    # Bug, fixed 2026-12-29: one hidden in the view alone, or some of the time, was keyed for not standing as it should, its eye never named.
    # One that a driver hides by what another data-block plays was then told to be as it is on this frame.
    from blendertk.rig_utils._rig_graph_paths import CURVE_POINT, MOTION_PATH

    for scene, node, group, kind in (("ma_hung_paths", "runs_banked", MOTION_PATH, "motionPath"), ("ma_curve_points", "at_pmm_moves", CURVE_POINT, "pointOnCurveInfo")):
        path = os.path.join(tmp, f"{scene}.ma")
        with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", f"{scene}.ma.gz")) as fixture, open(path, "wb") as out:
            out.write(fixture.read())
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        held = next(held for held in bpy.data.objects[f"{node}.path_solve"].modifiers if group.worn(held))
        for how in ("in the view alone", "by a driver", "some of the time"):
            if how == "by a driver":
                dial = bpy.data.objects.new("dial", bpy.data.meshes.new("dial"))
                bpy.context.scene.collection.objects.link(dial)
                for frame, shown in ((1, 1), (5, 0)):
                    dial.data["on"] = shown
                    dial.data.keyframe_insert('["on"]', frame=frame)
                for eye in ("show_viewport", "show_render"):
                    driver = held.driver_add(eye).driver
                    driver.type, reads = "SUM", driver.variables.new().targets[0]
                    reads.id, reads.data_path = dial, 'data["on"]'
            else:
                for eye in ("show_viewport", "show_render"):
                    held.driver_remove(eye)
            if how == "some of the time":
                for frame, shown in ((1, True), (5, False)):
                    for eye in ("show_viewport", "show_render"):
                        setattr(held, eye, shown)
                        held.keyframe_insert(eye, frame=frame)
            held.show_viewport, held.show_render = how != "in the view alone", True
            with mock.patch.object(MayaBridge().logger, "warning") as warns:
                text = home("eyes")[1]
            sources = {text.nodes[uid].type for uid, _plug in text.find(node)[0].sources.values()}
            said = [str(call.args[0]) for call in warns.call_args_list if node in str(call.args[0])]
            check(f"a {group.name} hidden {how}: its node is keyed, and the log says why", kind not in sources and "animCurveTL" in sources and any("hidden" in line and (how != "by a driver" or how in line) for line in said), (sources, said))

    # A group a person changed is no longer what it says: read as no path, never as one it is not.
    tree = MOTION_PATH.tree()
    check("the group is known by what it is", MOTION_PATH.is_one(tree))
    tree.name = "mine"
    check("whatever it is called", MOTION_PATH.is_one(tree))
    next(node for node in tree.nodes if node.bl_idname == "GeometryNodeSetSplineResolution").inputs["Resolution"].default_value = 3
    check("and is another once changed", not MOTION_PATH.is_one(tree))
except Exception:
    lines.append("FAIL  the suite broke: " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
sys.stdout.flush()
os._exit(1 if failed else 0)
