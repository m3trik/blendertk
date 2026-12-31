# coding=utf-8
"""Chains Maya's IK handles hold, posed by hand in Blender as they were in Maya, and home, twice
(``pythontk.MaEval`` stands in for Maya, by its law). A fixture is a scene Maya made, and beside it what a
hand did and how Maya stood each joint then: the X and Y of its axes, its place (centimeters).

- ``ma_knees``: legs whose knees leave their plane, by up to 18 cm, as Maya folds them.
- ``ma_shared_handles``: arms two or three handles share, each arm its own ``to`` to slide. Bug, fixed
  2026-12-30: a joint takes the handle solved last, by where its chain starts, then by *Priority*, then
  by its solver; 19 of the 28 stood up to 49 cm and 130 degrees off here, most of them unsaid. And the last
  of them, a chain of three bones on a bone another handle turns: how far it folds was read by its own
  bones, a loop to Blender, and it was keyed.

Run: blender -b --factory-startup --python blendertk/tests/test_posed_handles_trip.py
"""

import gzip
import json
import logging
import math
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


FIXTURES = ("ma_knees", "ma_shared_handles")

tmp = tempfile.mkdtemp(prefix="btk_posed_handles_trip_")
try:
    import bpy
    from mathutils import Vector
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    class Heard(logging.Handler):
        def __init__(self):
            super().__init__()
            self.said = []

        def emit(self, record):
            self.said.append(record.getMessage())

    def toward(at):
        """A point of Maya's, in Blender's axes."""
        return Vector((at[0], -at[2], at[1]))

    def limb(joint):
        return joint.rsplit("_", 1)[0]

    def gap(told, stands):
        """``{limb: (centimeters, degrees)}`` past what a solve told in keys of a fold may leave."""
        out = {}
        for want, here in zip(told["stands"], stands):
            for bone, row in want.items():
                place, axes = here[bone]
                turn = max(math.degrees(axis.normalized().angle(toward(row[at : at + 3]).normalized(), 0.0)) for axis, at in zip(axes, (0, 3)))
                out[limb(bone)] = tuple(map(max, out.get(limb(bone), (0.0, 0.0)), ((place - toward(row[6:])).length, turn)))
        return {name: far for name, far in out.items() if far[0] > 0.01 or far[1] > 0.05}

    def posed(now):
        """What a hand does: each control where it sets it, under what it hangs from, each slider at its number."""
        scene = bpy.context.scene
        for name, at in now.items():
            held = scene.objects[name.removesuffix(".to")]
            if held.name != name:
                held["to"] = float(at)
                held.update_tag()
                continue
            world = held.matrix_world.copy()
            world.translation = toward(at) / 100.0 + (held.parent.matrix_world.translation if held.parent else Vector())
            held.matrix_world = world
        bpy.context.view_layer.update()

    def played(told, owner):
        """Per pose, ``{bone: (its place, its axes as a joint has them)}``, centimeters."""
        stands = []
        for frame, now in told["poses"]:
            bpy.context.scene.frame_set(frame)
            posed(now)
            deps = bpy.context.evaluated_depsgraph_get()
            here = {bone: owner[bone].evaluated_get(deps) for bone in told["stands"][0]}
            here = {bone: rig.matrix_world @ rig.pose.bones[bone].matrix for bone, rig in here.items()}
            stands.append({bone: (matrix.translation * 100.0, [Vector(matrix.col[at][:3]) for at in (1, 0)]) for bone, matrix in here.items()})
        return stands

    def curves(rig):
        action = rig.animation_data.action if rig.animation_data else None
        return [curve for layer in action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves] if action else []

    def heard_by(owner, call):
        heard = Heard()
        owner.logger.addHandler(heard)
        try:
            call()
        finally:
            owner.logger.removeHandler(heard)
        return heard.said

    for fixture in FIXTURES:
        packed = os.path.join(ROOT, "pythontk", "tests", "fixtures", fixture)
        with gzip.open(packed + ".json.gz", "rt", encoding="utf-8") as handle:
            told = json.load(handle)
        path = os.path.join(tmp, f"{fixture}.ma")
        with gzip.open(packed + ".ma.gz", "rb") as read, open(path, "wb") as handle:
            handle.write(read.read())
        first = ptk.MaText.load(path)
        own = {joint.name for joint in first.nodes.values() if joint.type == "joint" and ptk.MaEval(first).source(joint, "rotateX")}
        held = {node.name for node in first.nodes.values() if node.type == "ikHandle"}
        count, stacks = sum(node.type == "joint" for node in first.nodes.values()), []
        for trip in ("first", "second"):
            says = f"{fixture}, {trip} trip:"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            importer = MayaSceneImport()
            said = heard_by(importer, lambda: importer.import_scene(path))
            owner = {bone.name: rig for rig in bpy.context.scene.objects if rig.type == "ARMATURE" for bone in rig.pose.bones}
            far = gap(told, played(told, owner))
            check(f"{says} each limb is held here as Maya holds it, wherever a hand poses it", not far, far)
            if trip == "first":
                named = {name for name in told["names"] if any(f"{name}_" in line and line.startswith("Rig diverged") for line in said)}
                check(f"{says} and is live", not named, said)
            led = {curve.data_path.split('"')[1] for rig in set(owner.values()) for curve in curves(rig) if "rotation" in curve.data_path}
            check(f"{says} with no key it had not", not led - own, led - own)
            stacks.append({bone: [(con.type, con.name, con.mute, round(con.influence, 4)) for con in owner[bone].pose.bones[bone].constraints] for bone in told["stands"][0]})

            bpy.context.scene.frame_set(1)
            posed(told["poses"][0][1])
            path, bridge = os.path.join(tmp, f"{fixture}_{trip}.ma"), MayaBridge()
            bridge.write_transfer(path, params={"RIG_MODE": "rig"})
            ma, stands = ptk.MaText.load(path), []
            for frame, now in told["poses"]:
                for name, at in now.items():
                    node = ma.find(name.removesuffix(".to"))[0]
                    ma.put(node, "to", at) if name.endswith(".to") else ma.put(node, "t", *at, kind="double3")
                values = ptk.MaEval(ma)
                values.go(float(frame))
                worlds = {bone: values.world(ma.find(bone)[0]) for bone in told["stands"][0]}
                stands.append({bone: (toward(world[12:15]), [toward(world[:3]), toward(world[4:7])]) for bone, world in worlds.items()})
            far = gap(told, stands)
            check(f"{says} and in Maya again", not far, far)
            types = {node.name: node.type for node in ma.nodes.values()}
            back = {name for name, kind in types.items() if kind == "ikHandle"}
            check(f"{says} each handle comes home, and no joint nobody made", (held - back, sum(kind == "joint" for kind in types.values())) == (set(), count), (held - back, back - held, count))
            left = {name for name, kind in types.items() if kind == "network"}
            check(f"{says} and nothing beside them", not left, left)
        if fixture == "ma_knees":  # off its plane by less than Blender's own solver leaves a leg in it, no joint of it is split
            near = ptk.MaText.load(path)
            near.put(near.find("clean_b1")[0], "ra", 0.0015, 0.0015, 0.0, kind="double3")
            near.write(path)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MayaSceneImport().import_scene(path)
            rig = next(rig for rig in bpy.context.scene.objects if rig.type == "ARMATURE" and "clean_b1" in rig.pose.bones)
            holds = [con.type for name in ("clean_b0", "clean_b1") for con in rig.pose.bones[name].constraints]
            check(f"{fixture}: a leg as good as planar is one IK, folded as any is", holds == ["IK", "TRANSFORM"], holds)
        differ = {bone: (was, stacks[1][bone]) for bone, was in stacks[0].items() if was != stacks[1][bone]}
        check(f"{fixture}: a second trip lands what the first did", not differ, differ)
except Exception:
    lines.append("FAIL the test itself -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
passed = sum(line.startswith("OK") for line in lines)
print(f"===RESULT: {'PASS' if passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
sys.stdout.flush()
os._exit(0 if passed == len(lines) else 1)
