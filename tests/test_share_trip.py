# coding=utf-8
"""How much of a constraint a node takes, there and back twice: one influence, on the one
constraint that gives the whole of it. Several spaces over a node's own keys, aims by another
object's way up or turned from what they look at, and weights and strengths that math sets;
then what Maya has no one constraint for: two keyed influences in a row, a part of a size.

The Maya scene was written by Maya (``pythontk/tests/fixtures/ma_shares``), with where it
stands each node (centimeters); the other is made here, and held to Blender's own solve.

Run: blender -b --factory-startup --python blendertk/tests/test_share_trip.py
"""

import gzip
import json
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_share_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    UP = Matrix(((1, 0, 0), (0, 0, 1), (0, -1, 0)))  # Blender's world as Maya's

    def owner_of(name):
        if name in bpy.data.objects:
            return bpy.data.objects[name]
        return next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name in obj.pose.bones).pose.bones[name]

    def stands(names, frames):
        """``{(node, frame): [where it stands, and its three axes]}`` in Maya's centimeters; a
        bone's place alone, for its axes are its own."""
        out = {}
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            for name in names:
                owner = owner_of(name)
                held = owner.id_data.evaluated_get(deps).matrix_world
                if owner != owner.id_data:
                    held = held @ owner.id_data.evaluated_get(deps).pose.bones[name].matrix
                out[name, frame] = [UP @ held.col[at].to_3d() * 100.0 for at in ((3, 0, 1, 2) if owner == owner.id_data else (3,))]
        return out

    def filed(path, names, frames):
        """What :func:`stands` says of a file's nodes, and its text."""
        text = ptk.MaText.load(path)
        values, nodes, out = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}, {}
        for frame in frames:
            values.go(float(frame))
            for name in names:
                held = values.world(nodes[name])
                out[name, frame] = [Vector(held[at : at + 3]) for at in (12, 0, 4, 8)]
        return out, text

    def apart(got, want, near=2e-3):
        """``{node: (the furthest it is off, the frame)}`` of those off by more than *near*."""
        worst = {}
        for (name, frame), held in want.items():
            off = ptk.RigVerify.worst((a - b).length for a, b in zip(got[name, frame], held))
            if off > near and off > worst.get(name, (0.0,))[0]:
                worst[name] = round(off, 4), frame
        return worst

    def keys(owner):
        """``{what is keyed of *owner*: its keys' values}``."""
        root = "" if owner == owner.id_data else owner.path_from_id() + "."
        return {
            (fc.data_path[len(root) :], fc.array_index): [round(key.co[1], 4) for key in fc.keyframe_points]
            for fc in AnimUtils.get_fcurves([owner.id_data])
            if fc.data_path.startswith(root) and not fc.mute
        }

    def shares(owner):
        """``[(each constraint's type, its influence, the keys of that)]``."""
        held = keys(owner)
        return [(con.type, round(con.influence, 4), held.get((f'constraints["{con.name}"].influence', 0), [])) for con in owner.constraints]

    # ---- made in Maya -------------------------------------------------------------------------
    FIXTURE = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_shares")
    with gzip.open(FIXTURE + ".json.gz", "rt", encoding="utf-8") as handle:
        told = {int(frame): held for frame, held in json.load(handle).items()}
    path = os.path.join(tmp, "shares.ma")
    with gzip.open(FIXTURE + ".ma.gz", "rb") as packed, open(path, "wb") as handle:
        handle.write(packed.read())
    FRAMES, NAMES = tuple(told), list(told[1])
    BONES = {"switch_bone", "aim_bone"}
    truth = {(name, frame): [Vector(held[at : at + 3]) for at in ((12, 0, 4, 8) if name not in BONES else (12,))] for frame, nodes in told.items() for name, held in nodes.items()}
    PART = {"switch_part", "switch_keyed", "switch_dial", "switch_point", "switch_go", "switch_bone", "by_mel", "by_share"}

    def said(text):
        """``{constraint: (its type, how many it reads, how it mixes them)}``, and how many mix it."""
        values = ptk.MaEval(text)
        held = [node for node in text.nodes.values() if text.is_a(node, "constraint")]
        mixes = sum(node.type == "pairBlend" for node in text.nodes.values())
        return {node.name: (node.type, len(values.indices(node, "target")), values.number(node, "interpType") if len(values.indices(node, "target")) > 1 else None) for node in held}, mixes

    was = said(ptk.MaText.load(path))
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = apart(stands(NAMES, FRAMES), truth)
        check(f"{trip} trip: every node stands where Maya stood it, at every frame", off == {}, off)
        bare = [name for name in NAMES if not owner_of(name).constraints]
        check(f"{trip} trip: each is held live", bare == [], bare)
        baked = {name: many for name in NAMES if (many := max(map(len, keys(owner_of(name)).values()), default=0)) > 4}
        check(f"{trip} trip: and has no key it was not given", baked == {}, baked)

        bpy.context.scene.frame_set(1)
        stood = {obj.name.rpartition(".")[0]: obj for obj in bpy.data.objects if obj.get("rig_graph") == "mix"}
        check(f"{trip} trip: a stand holds several spaces taken in part, and none taken whole", set(stood) == PART, set(stood) ^ PART)
        loose = [obj for obj in stood.values() if not all((*obj.lock_location, *obj.lock_rotation, *obj.lock_scale))]
        check(f"{trip} trip: which no hand moves off its place", stood != {} and loose == [], loose)
        got = {name: shares(owner_of(name)) for name in ("switch_part", "switch_go", "switch_point", "aim_object")}
        want = {
            "switch_part": [("COPY_LOCATION", 0.6, []), ("COPY_ROTATION", 0.6, [])],
            "switch_go": [("COPY_LOCATION", 0.6, []), ("COPY_ROTATION", 0.6, [])],
            "switch_point": [("COPY_LOCATION", 0.2, [0.2, 0.9, 0.5])],
            "aim_object": [("TRACK_TO", 0.2, [0.2, 0.9, 0.5])],
        }
        check(f"{trip} trip: how much each takes is one influence, keyed as it was", got == want, got)

        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        there, text = filed(path, NAMES, FRAMES)
        off = apart(there, truth)
        check(f"{trip} trip: each stands so in the file written back", off == {}, off)
        now = said(text)
        check(f"{trip} trip: held by the constraints it had, mixed as they were", now == was, ({name: (was[0].get(name), now[0].get(name)) for name in {*was[0], *now[0]} if was[0].get(name) != now[0].get(name)}, was[1], now[1]))

    # ---- made in Blender ----------------------------------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    FRAMES = (1, 6, 12, 18, 24)

    def keyed(owner, name, *values):
        for frame, value in zip((1, 12, 24), values):
            setattr(owner, name, value)
            owner.keyframe_insert(name, frame=frame)

    def empty(name, *turns):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        for channel, values in zip(("location", "rotation_euler", "scale"), turns):
            keyed(obj, channel, *values)
        return obj

    first = empty("first", ((1, 0, 0), (1.5, 0.5, 1), (0.5, 1, 0)), ((0, 0, 0), (0.6, 0.2, 0.4), (0.1, 0.9, 0.3)))
    second = empty("second", ((-1, 0, 0.5), (-1, 1, 0.2), (0, 2, 1)), ((0.3, 0, 0), (0, 0.8, 0.2), (0.7, 0.1, 1.1)), ((1, 1, 1), (2, 1.5, 0.5), (1.5, 1, 2)))
    HELD = {
        "places": [("COPY_LOCATION", first, (0.0, 1.0, 0.3)), ("COPY_LOCATION", second, (0.0, 0.2, 0.9))],
        "turns": [("COPY_ROTATION", first, (0.0, 1.0, 0.3)), ("COPY_ROTATION", second, (0.0, 0.2, 0.9))],
        "parts": [("COPY_LOCATION", first, 0.6), ("COPY_LOCATION", second, 0.5)],
        "size": [("COPY_SCALE", second, (0.0, 1.0, 0.4))],
        "look": [("TRACK_TO", first, 0.5), ("LOCKED_TRACK", second, 0.5)],
        "chosen": [("COPY_LOCATION", first, 1.0)],
        # Its strength and whether it works at all, each keyed or driven of its own.
        "cut": [("COPY_LOCATION", first, (0.2, 0.9, 0.5), (False, True, False))],
        "cut_two": [("COPY_LOCATION", first, (0.2, 0.9, 0.5), (False, True, False)), ("COPY_LOCATION", second, (0.6, 0.3, 0.8), (True, False, True))],
        "cut_driven": [("COPY_LOCATION", first, 1.0, (False, True, False))],
        "cut_by": [("COPY_LOCATION", first, (0.2, 0.9, 0.5))],
        "cut_off": [("COPY_LOCATION", first, 0.7)],
        # What Blender itself keeps from none to all.
        "past": [("COPY_LOCATION", first, 1.0)],
        "past_two": [("COPY_LOCATION", first, 0.6), ("COPY_LOCATION", second, 0.5)],
    }
    DRIVEN = {"chosen": ("influence", "0.7 if 0.2 < amount < 0.9 else 0.3"), "cut_driven": ("influence", "amount * 0.5 + 0.2"), "cut_by": ("mute", "amount > 0.5"), "cut_off": ("mute", "amount > 0.5"), "past": ("influence", "amount * 2.0 - 0.4"), "past_two": ("influence", "amount * 2.0 - 0.4")}
    for name, cons in HELD.items():
        owner = empty(name, ((0, 0, 0), (0.2, 0.1, 0), (0, 0, 0.3)), ((0.1, 0, 0), (0, 0.4, 0.1), (0.2, 0.1, 0.5)), *([((1, 1, 1), (1.2, 0.8, 1), (1, 1, 1.5))] if name == "size" else []))
        for kind, target, influence, *mute in cons:
            con = owner.constraints.new(kind)
            for values in mute:
                keyed(con, "mute", *values)
            con.target = target
            if isinstance(influence, tuple):
                keyed(con, "influence", *influence)
            else:
                con.influence = influence
    dial = empty("dial")
    for frame, value in ((1, 0.0), (12, 1.0), (24, 0.35)):
        dial["amount"] = value
        dial.keyframe_insert('["amount"]', frame=frame)
    for name, (what, expression) in DRIVEN.items():  # the first: two comparisons in one, which no node of Maya's makes
        driver = bpy.data.objects[name].constraints[0].driver_add(what).driver
        var = driver.variables.new()
        driver.type, var.name, var.targets[0].id, var.targets[0].data_path = "SCRIPTED", "amount", dial, '["amount"]'
        driver.expression = expression
    made = os.path.join(tmp, "made.blend")  # a driver made in this run plays once its scene is read
    bpy.ops.wm.save_as_mainfile(filepath=made)
    bpy.ops.wm.open_mainfile(filepath=made)

    truth = stands(HELD, FRAMES)
    bpy.context.scene.frame_set(1)
    scene_was = {name: (shares(bpy.data.objects[name]), keys(bpy.data.objects[name])) for name in HELD if name not in ("chosen", "cut_off")}
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"made_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        off = apart(filed(path, HELD, FRAMES)[0], truth)
        check(f"{trip} trip: what Blender's constraints make stands so in the file", off == {}, off)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = apart(stands(HELD, FRAMES), truth)
        check(f"{trip} trip: and back in Blender", off == {}, off)
        bpy.context.scene.frame_set(1)
        now = {name: (shares(bpy.data.objects[name]), keys(bpy.data.objects[name])) for name in scene_was}
        check(f"{trip} trip: each is the constraints it was, over the keys it had", now == scene_was, {name: (scene_was[name], now[name]) for name in now if now[name] != scene_was[name]})
        chosen = bpy.data.objects["chosen"]
        live = [con.type for con in chosen.constraints], [curve.data_path for curve in (chosen.animation_data.drivers if chosen.animation_data else ())]
        check(f"{trip} trip: a strength no node of Maya's works out is worked out still", live[0] == ["COPY_LOCATION"] and len(live[1]) == 1, live)
        driven = {name: [(curve.data_path.rpartition(".")[2], curve.driver.expression.replace(curve.driver.variables[0].name, "amount")) for curve in bpy.data.objects[name].animation_data.drivers] for name in DRIVEN if bpy.data.objects[name].animation_data}
        wanted = {name: [DRIVEN[name]] for name in ("cut_driven", "cut_by", "past", "past_two")}
        check(f"{trip} trip: a driver is the one it was, of the one beside keys of the other too", {name: driven.get(name) for name in wanted} == wanted, driven)
        off = bpy.data.objects["cut_off"]
        check(f"{trip} trip: what a test switches off is so still, and has no key it was not given", [con.type for con in off.constraints] == ["COPY_LOCATION"] and len(driven["cut_off"]) == 1 and max(map(len, keys(off).values())) == 3, (driven, keys(off)))

    # ---- keyed past all of it and below none, and switched by a test ----------------------------
    with open(os.path.join(tmp, "made_first.ma"), encoding="utf-8") as handle:
        head, name, rest = handle.read().partition('createNode animCurveTU -n "cut_by_blendPoint1_influence0"')
    curve, node, rest = rest.partition("createNode")
    path = os.path.join(tmp, "past.ma")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(head + name + curve.replace("0.9 24.0 0.5", "1.9 24.0 -0.4") + node + rest)
    truth, _text = filed(path, ["cut_by"], range(1, 25))
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = apart(stands(["cut_by"], range(1, 25)), truth)
        many = max(map(len, keys(bpy.data.objects["cut_by"]).values()))
        check(f"{trip} trip: a strength keyed past all of it, that a test switches, is held live as Maya takes it", off == {} and many == 3, (off, many))
        path = os.path.join(tmp, f"past_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        off = apart(filed(path, ["cut_by"], range(1, 25))[0], truth)
        check(f"{trip} trip: and stands so in the file written back", off == {}, off)
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'PASS' if not failed else 'FAIL'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
