# coding=utf-8
"""IK chains Blender's own solver bends otherwise, there and back, twice: three and four joints,
joints held within limits, a twist, a pole that moves, a solve taken in part. Each stays live
under Blender's own IK, stands where Maya stands it, and returns as the one handle it was.

The scene was written by Maya (``ma_folds.ma.gz``), with where it stands each node
(``.json.gz``, centimeters).

Run: blender -b --factory-startup --python blendertk/tests/test_fold_trip.py
"""

import gzip
import json
import os
import random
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


tmp = tempfile.mkdtemp(prefix="btk_fold_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_root import RigRoot

    FIXTURE = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_folds")
    with gzip.open(FIXTURE + ".json.gz", "rt", encoding="utf-8") as handle:
        TRUTH = {int(frame): held for frame, held in json.load(handle).items()}
    first = os.path.join(tmp, "folds.ma")
    with gzip.open(FIXTURE + ".ma.gz", "rb") as packed, open(first, "wb") as handle:
        handle.write(packed.read())

    def apart(stands, near):
        worst = {}
        for frame, held in TRUTH.items():
            here = stands(frame)
            for name, matrix in held.items():
                off = ptk.RigVerify.worst(abs(a - b) for a, b in zip(here(name), matrix[12:15]))
                if off > near and off > worst.get(name, (0.0,))[0]:
                    worst[name] = (round(off, 4), frame)
        return worst

    def blender(frame):
        bpy.context.scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get()
        bones = {bone.name: obj for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}

        def at(name):
            if name in bpy.data.objects:
                spot = bpy.data.objects[name].evaluated_get(deps).matrix_world.translation
            else:
                obj = bones[name].evaluated_get(deps)
                spot = obj.matrix_world @ obj.pose.bones[name].head
            return spot[0] * 100.0, spot[2] * 100.0, -spot[1] * 100.0

        return at

    def maya(path):
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}

        def stands(frame):
            values.go(float(frame))
            return lambda name: values.world(nodes[name])[12:15]

        return stands

    def held(path):
        """What the file *path* says of each joint and handle, and the names of all its nodes."""
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        values.go(1.0)
        nodes = {node.name: node for node in text.nodes.values() if node.type in ("joint", "ikHandle") or node.name == "dial"}
        said = {
            "limits": {name: {plug: [None if side is None else round(side, 4) for side in sides] for plug, sides in values.limits(node).items()} for name, node in nodes.items()},
            "keys": {name: {plug: len(values.curve(values.keyed(node, plug)).xs) for plug in node.sources if values.keyed(node, plug) is not None} for name, node in nodes.items()},
            "preferred angles": {name: [round(v, 4) + 0.0 for v in values.three(node, "preferredAngle")] for name, node in nodes.items() if node.type == "joint"},
            "wires": {name: sorted(f"{plug} by {made[0].name}.{made[1]}" for plug in ("twist", "ikBlend", "poleVectorX") for made in [values.source(node, plug)] if made and not made[0].type.startswith("animCurve")) for name, node in nodes.items()},
            "twist": {name: round(values.number(node, "twist"), 3) for name, node in nodes.items() if node.type == "ikHandle"},
            "attributes": {name: sorted(node.added) for name, node in nodes.items()},
        }
        cameras = {"persp", "top", "front", "side"}  # Maya's own, of every scene
        placed = sorted(node.name for node in text.nodes.values() if text.is_a(node, "dagNode") and node.name.removesuffix("Shape") not in cameras)
        return said, placed

    def beside(curves):
        """Where, right beside a key of one of *curves*, it stands outside the hull of the keys on both sides and their
        handles. Bug, fixed 2026-12-29: Blender read 0 there where rounding left a trace of a cube in how far
        along the curve goes: a chain that stood just as it rests flashed. Fixed 2026-12-30: so did the thousandth it
        keeps a handle off its key by, where a fold ends straight up (a mirrored leg, on its third trip)."""
        out = []
        for fc in curves:
            keys = list(fc.keyframe_points)
            for a, b in zip(keys, keys[1:]):
                if a.interpolation == "BEZIER":
                    hull = [point[1] for point in (a.co, a.handle_right, b.handle_left, b.co)]
                    wide, places = b.co[0] - a.co[0], []
                    for at, way in ((a.co[0], 1.0), (b.co[0], -1.0)):
                        near = np.float32(at)
                        for _step in range(40):  # the numbers single precision has next to it, then farther and farther
                            near = np.nextafter(near, np.float32(way * 1e9))
                            places.append(float(near))
                        places += [float(np.float32(at + way * wide * 1e-6 * 1.2**step)) for step in range(75)]
                    out += [(fc.data_path, spot) for spot in places if a.co[0] < spot < b.co[0] and not min(hull) - 1e-5 <= fc.evaluate(spot) <= max(hull) + 1e-5]
        return out

    #: How many bones each handle bends, and what its name ends in: the chains whose first joint is held
    #: within limits, or whose solve is taken in part, are solved beside the bones.
    CHAINS = {"driven2": (2, ""), "first2": (2, ".ik"), "four4": (4, ""), "free3": (3, ""), "last3": (3, ""), "mid3": (3, ""), "one2": (2, ""), "part3": (3, ".ik"), "plain2": (2, ""), "pole3": (3, ""), "skew2": (2, ""), "turned3": (3, "")}
    SOLVED = {f"{name}_j{count - 1}{twin}": ["IK", "TRANSFORM"] for name, (count, twin) in CHAINS.items()}
    #: The bones past the first of each, the plain two-bone chain's too since 2026-12-30: Blender's
    #: solver bends it so, but stops 0.002 radians short of straight and centimeters short where it is pulled past that.
    FOLDED = sorted(f"{name}_j{at}{twin}" for name, (count, twin) in CHAINS.items() for at in range(1, count))
    path = first
    was, driven = held(first), None
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        bpy.context.view_layer.update()
        off = apart(blender, 2e-2)
        check(f"{trip} trip: every joint stands in Blender where Maya stood it, at every frame", off == {}, off)
        keyed = sorted({curve.data_path for action in bpy.data.actions for layer in action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves if "pose.bones" in curve.data_path and "part3_j0" not in curve.data_path and not curve.mute})
        check(f"{trip} trip: no key is on a joint a handle turns", keyed == [], keyed)
        stacks = {bone.name: [(con.type, con.name, con.mute) for con in bone.constraints] for obj in bpy.data.objects if obj.pose for bone in obj.pose.bones if bone.constraints}
        solved = {name: [kind for kind, *_rest in stack] for name, stack in stacks.items() if "IK" in [kind for kind, *_rest in stack]}
        check(f"{trip} trip: Blender's own solver turns every chain, on", solved == SOLVED and not any(mute for stack in stacks.values() for *_kind, mute in stack), solved)
        folds = sorted(name for name, stack in stacks.items() if ("TRANSFORM", "Fold", False) in stack)
        check(f"{trip} trip: each bone past the first is stood at Maya's fold by one constraint", folds == FOLDED, folds)
        more = {name: stack for name, stack in stacks.items() if name.split("_")[0] not in ("first2", "part3") and any(kind not in ("IK", "TRANSFORM") for kind, *_rest in stack)}
        check(f"{trip} trip: and nothing else is on a chain that is solved whole", more == {}, more)
        curves = sorted(fc.data_path for obj in bpy.data.objects if obj.animation_data for fc in obj.animation_data.drivers)
        driven = driven or curves
        check(f"{trip} trip: with the same drivers each time", curves == driven, sorted({*curves} ^ {*driven}))
        astray = beside([fc for obj in bpy.data.objects if obj.animation_data for fc in obj.animation_data.drivers])
        check(f"{trip} trip: right beside its keys, too, a curve that tells a fold stands between them", astray == [], astray[:4])
        kept = [held for held in bpy.data.collections if held.get(RigRoot.HOME) == RigRoot.HELPERS]
        loose = [obj.name for obj in bpy.data.objects if obj.get("rig_graph") == "helper" and not (all(obj.lock_location) and [*obj.users_collection] == kept)]
        check(f"{trip} trip: what helps it stands in one collection, out of a hand's way", loose == [], loose)
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        off, (now, placed) = apart(maya(path), 2e-2), held(path)
        check(f"{trip} trip: and in the file written back", off == {}, off)
        for what, before in was[0].items():
            told = {name: (before.get(name), now[what].get(name)) for name in {*before, *now[what]} if before.get(name) != now[what].get(name)}
            check(f"{trip} trip: each returns with its {what}", told == {}, told)
        check(f"{trip} trip: with no node more or less", placed == was[1], sorted({*placed} ^ {*was[1]}))
    # ------------------------------------------------ made in Blender: its own solver bends these
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from mathutils import Vector

    def armature(name, places, lifted, **limits):
        """A chain of bones through *places* its own IK bends, with a goal and a pole."""
        rig = bpy.data.objects.new(name, bpy.data.armatures.new(name))
        bpy.context.scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        over = None
        for at, (head, tail) in enumerate(zip(places, places[1:])):
            bone = rig.data.edit_bones.new(f"{name}_b{at}")
            bone.head, bone.tail, bone.parent, bone.use_connect = head, tail, over, over is not None
            over = bone
        last = over.name
        bpy.ops.object.mode_set(mode="OBJECT")
        ends = []
        for word, place in (("goal", places[-1]), ("pole", Vector(places[1]) + Vector((0.0, -2.0, 0.0)))):
            end = bpy.data.objects.new(f"{name}_{word}", None)
            bpy.context.scene.collection.objects.link(end)
            end.location = place
            ends.append(end)
        con = rig.pose.bones[last].constraints.new("IK")
        con.target, con.pole_target, con.chain_count, con.iterations = *ends, len(places) - 1, 77
        con.pole_angle = -1.5707963
        for bone, (axis, least, most) in limits.items():
            bone = rig.pose.bones[f"{name}_{bone}"]
            setattr(bone, f"use_ik_limit_{axis}", True)
            setattr(bone, f"ik_min_{axis}", least)
            setattr(bone, f"ik_max_{axis}", most)
        ends[0].location.z += lifted

    armature("long", [(0, 0, 0), (0, -0.4, 1), (0, -0.3, 2), (0, 0, 3)], 0.0)  # its goal where it ends: how Maya would bend it from there is another way
    armature("held", [(3, 0, 0), (3, -0.4, 1), (3, 0, 2)], 0.1, b1=("x", -0.2, 1.5))

    def bends():
        out = {}
        for rig in (obj for obj in bpy.data.objects if obj.type == "ARMATURE"):
            for bone in rig.pose.bones:
                for con in bone.constraints:
                    out[bone.name] = con.type, con.mute, getattr(con, "chain_count", None), getattr(con, "iterations", None)
        return out

    def stand():
        deps = bpy.context.evaluated_depsgraph_get()
        rigs = [obj.evaluated_get(deps) for obj in bpy.data.objects if obj.type == "ARMATURE"]
        return {bone.name: rig.matrix_world @ bone.tail for rig in rigs for bone in rig.pose.bones}

    bpy.context.view_layer.update()
    made, stood = bends(), stand()
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"own_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        bpy.context.view_layer.update()
        check(f"{trip} trip: a chain Blender's own solver bends returns to that solver, as it was set", bends() == made, (made, bends()))
        off = {name: round((place - stood[name]).length, 5) for name, place in stand().items() if name not in stood or not (place - stood[name]).length <= 2e-3}
        check(f"{trip} trip: and stands where it stood", off == {}, off)
    # ------------------------------------------------ the curves of a fold, near each of its corners
    # Bug, fixed 2026-12-25: a corner's own value was lost with the key it stood on: the pole up to 8 degrees off from there on.
    import math

    from blendertk.rig_utils._rig_graph_folds import FoldKey, IkFold
    from blendertk.rig_utils._rig_utils import RigUtils

    def turned(orient):
        def matrix(angles):
            return np.array(ptk.MaMatrix.rotation(list(angles), 0)).reshape(4, 4)[:3, :3].T

        return lambda angles: matrix(orient) @ matrix(angles)

    prefers = [[math.radians(v) for v in angles] for angles in ((23.5, 25.8, -1.2), (-19.1, -40.0, 13.0), (-2.4, 20.8, -10.1))]
    orients = ((0.5, -0.2, 0.1), (0.4, -0.6, 0.1), (0.6, -0.5, 0.6))
    fold = IkFold([np.eye(3)] * 3, [(4.3, 0, 0), (2.8, 0, 0), (4.4, 0, 0)], [*map(turned, orients)], prefers, [None] * 3)
    fold.told()
    (angle, sides), curves, off = fold.beside(), [], {}
    for keys in sides:
        curves.append(RigUtils._driver_add(bpy.data.objects.new("curve", None), "location", 0))
        IkFold.write(curves[-1], keys)
    for corner in (math.sqrt(1.0 - (far / fold.length) ** 2) for far in fold._bend.corners()):
        for place in (corner + step * 2.5e-4 for step in (-3, -2, -1, 1, 2, 3)):
            if 0.0 < place < 0.9985:
                angles = fold._bend.reached(math.sqrt(1.0 - place * place) * fold.length)
                by = Vector([curve.evaluate(place * IkFold.SPAN) for curve in curves]).angle(Vector(fold._aside(angle, angles)))
                if by > 1e-3:
                    off[round(place, 5)] = round(math.degrees(by), 3)
    check("a pole told by keys keeps to the fold, past each of its corners", all(len(keys) > 2 for keys in sides) and off == {}, off)
    # Wherever a line of a fold starts and ends, there straight up: 0 is no value of any of these.
    any_place, told = random.Random(4), []
    for _ in range(400):
        low, high = sorted(any_place.uniform(0.0, 1.0) for _end in range(2))
        lifted = RigUtils._driver_add(bpy.data.objects.new("lifted", None), "location", 0)
        keys = [FoldKey(low, 3.0, after=(2.0 * (high - low) / 3.0, 0.1)), FoldKey(high, 3.4, before=(0.0, 0.2))]
        IkFold.write(lifted, keys)
        told.append((lifted, len(keys)))
    astray = [spot for _path, spot in beside([held for held, _count in told])]
    check("the curves of a fold stand between their keys right beside each, wherever one ends straight up", astray == [], (len(astray), astray[:6]))
    check("and hold every key they were given", [len(held.keyframe_points) for held, _count in told] == [count for _held, count in told], told)

    # Bug, fixed 2026-12-28: each trip home leaves a joint's axes a few millionths of a radian off, and
    # the third time such a chain landed that was read as a lean: its pole played, and it came baked.
    flat = ((0.0, 0.46, 0.0), (0.0, -1.1, 0.0), (0.0, 0.96, 0.0))
    leans = [turned(lean)((0.0, 0.0, 0.0)) for lean in ((3e-6, 0.0, -4e-6), (-5e-6, 0.0, 2e-6), (4e-6, 0.0, 5e-6))]
    fold = IkFold(leans, [(4.47, 2e-6, -1e-6), (5.0, -3e-6, 2e-6), (3.16, 1e-6, 1e-6)], [*map(turned, flat)], [(0.0, 0.0, 0.0)] * 3, [None] * 3)
    goes = [max(key.value for key in keys) - min(key.value for key in keys) for keys in (*fold.told(), *fold.beside()[1])]
    check("a chain that is flat but for what a bone's rest holds folds flat", sum(by > IkFold.STILL for by in goes) == 2, goes)
except Exception:
    lines.append("FAIL the test itself -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
passed = sum(line.startswith("OK") for line in lines)
print(f"===RESULT: {'PASS' if passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
sys.stdout.flush()
os._exit(0 if passed == len(lines) else 1)
