# coding=utf-8
"""Limbs whose bones are rolled off the plane they bend in, posed by hand far from where they rest,
from Blender to Maya's file and home, twice (``pythontk.MaEval`` stands in for Maya, by its law).

Blender's IK bends a limb about a hinge; Maya's along a line in its joints' angles, which leaves
that hinge where it is no axis of the knee's. What a scene plays shows little of it: a leg stood
to 0.0002 cm at rest, and 1 cm off as a hand folded it. Bug, fixed 2026-12-30.

The other way, legs Maya made whose knees leave their plane: ``test_posed_handles_trip.py``.

Run: blender -b --factory-startup --python blendertk/tests/test_knee_trip.py
"""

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


tmp = tempfile.mkdtemp(prefix="btk_knee_trip_")
try:
    import bpy
    from mathutils import Euler, Quaternion, Vector
    import pythontk as ptk

    from blendertk.anim_utils.key_stash._key_stash import KeyStash
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    HIP, KNEE, ANKLE = Vector((0.1, 0.02, 1.1)), Vector((0.14, -0.22, 0.62)), Vector((0.12, 0.06, 0.17))
    LINE = (ANKLE - HIP).normalized()
    AHEAD = ((KNEE - HIP) - LINE * (KNEE - HIP).dot(LINE)).normalized()
    POLE = KNEE + AHEAD * 1.1 + LINE * 0.1
    HINGE = (KNEE - HIP).cross(ANKLE - KNEE).normalized()
    FRAMES = (1, 7, 18)
    #: How a hand moves the goal and the pole: a little, folded, all but shut, stretched.
    HANDS = (((0, 0, 0), (0, 0, 0)), ((0.02, -0.1, 0.26), (0, 0, 0)), ((-0.15, -0.3, 0.2), (0.3, 0, 0.2)), ((0, 0, 0.55), (0, 0, 0)), ((0.2, 0.1, 0.45), (0.5, 0.3, -0.3)), ((0, 0.02, -0.115), (0.2, 0, 0)))

    def node(name, data=None, parent=None):
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        made.parent = parent
        return made

    def leg(name, *steps, roll=20.0, shin=None, mode="QUATERNION", size=(1, 1, 1), bones=2, spin=0.0):
        """A leg of *bones* and a foot, its bones rolled *roll* degrees off the plane they bend in
        (its last by *shin*), under a root of *size*."""
        root = node(f"{name}_root")
        root.scale = size
        rig = node(name, bpy.data.armatures.new(name), root)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        places, over = (HIP, KNEE, ANKLE), None
        for at in range(bones):
            bone = rig.data.edit_bones.new(f"{name}_b{at}")
            bone.head, bone.tail, bone.parent, bone.use_connect = places[at], places[at + 1], over, over is not None
            bone.align_roll(bone.vector.normalized().cross(HINGE))
            bone.roll += math.radians(roll if at == 0 or shin is None else shin)
            over = bone
        foot = rig.data.edit_bones.new(f"{name}_foot")
        foot.head, foot.tail, foot.parent = places[bones], places[bones] + Vector((0, -0.2, -0.02)), over
        bpy.ops.object.mode_set(mode="OBJECT")
        goal, pole = node(f"{name}_goal", parent=root), node(f"{name}_pole", parent=root)
        goal.location, pole.location = places[bones], POLE
        for bone in rig.pose.bones:
            bone.rotation_mode = mode
        limb = [rig.pose.bones[f"{name}_b{at}"] for at in range(bones)]
        ik = limb[-1].constraints.new("IK")
        ik.target, ik.pole_target, ik.chain_count, ik.iterations = goal, pole, bones, 500
        first, along = limb[0].bone.matrix_local.to_3x3().col[0], (places[1] - places[0]).normalized()
        toward = (places[bones] - places[0]).cross(POLE - places[0]).cross(along).normalized()  # which way its pole is
        angle = first.angle(toward)
        ik.pole_angle = (-angle if first.cross(toward).dot(along) > 0 else angle) + math.radians(spin)
        for step in steps:
            step(rig, limb, ik, root)

    def turned(bone, turn, frame=None):
        path = "rotation_quaternion" if bone.rotation_mode == "QUATERNION" else "rotation_euler"
        turn = turn.to_quaternion() if isinstance(turn, Euler) else turn
        setattr(bone, path, turn if path.endswith("quaternion") else turn.to_euler(bone.rotation_mode))
        if frame is not None:
            bone.keyframe_insert(path, frame=frame)

    def knee_keys(rig, limb, ik, root):
        """The knee keyed about its own bend, as matching FK to IK leaves it."""
        own = limb[1].bone.matrix_local.to_3x3().transposed() @ HINGE
        for frame, angle in ((1, 0.0), (12, 0.5), (24, 0.2)):
            turned(limb[1], Quaternion(own, angle), frame)

    def hip_keys(rig, limb, ik, root):
        for frame, turn in ((1, (0.3, 0.4, -0.2)), (12, (-0.2, 0.6, 0.3)), (24, (0.5, -0.5, 0.1))):
            turned(limb[0], Euler(turn), frame)

    def hip_posed(rig, limb, ik, root):
        turned(limb[0], Euler((0.5, 0.6, -0.4)))

    def fades(rig, limb, ik, root):
        for frame, share in ((1, 1.0), (12, 1.0), (13, 0.0), (24, 0.0)):
            ik.influence = share
            ik.keyframe_insert("influence", frame=frame)

    def part(rig, limb, ik, root):
        ik.influence = 0.5

    def switch(rig, limb, ik, root):
        root["ik"] = 1.0
        driver = ik.driver_add("influence").driver
        driver.type, said = "AVERAGE", driver.variables.new()
        said.name, said.targets[0].id, said.targets[0].data_path = "m", root, '["ik"]'

    def wired(rig, limb, ik, root):
        root["fk"] = 0.0
        driver = limb[1].driver_add("rotation_euler", 0).driver
        driver.type, said = "AVERAGE", driver.variables.new()
        said.name, said.targets[0].id, said.targets[0].data_path = "m", root, '["fk"]'

    def copied(rig, limb, ik, root):
        """The knee turned by a control, each in its own axes, before the IK that covers it."""
        con = limb[1].constraints.new("COPY_ROTATION")
        con.target, con.target_space, con.owner_space = node(f"{rig.name}_control", parent=root), "LOCAL", "LOCAL"
        limb[1].constraints.move(1, 0)

    def parked(rig, limb, ik, root):
        """One channel of the knee keyed, and those keys put by; it rests turned on the others."""
        for frame, angle in ((1, 0.1), (12, 0.8), (24, 0.3)):
            limb[1].rotation_euler[0] = angle
            limb[1].keyframe_insert("rotation_euler", index=0, frame=frame)
        KeyStash.active().stash(objects=[rig.name], time_range=(1, 24), label=rig.name, metadata={})
        rig.animation_data.action = None
        limb[1].rotation_euler = (0.1, 0.3, -0.2)

    def put_by():
        """``{leg: (which channels its parked keys are of, the turn they give its knee at some frames)}``."""
        out = {}
        for clip in KeyStash.active().clips:
            bone = bpy.data.objects[clip.label].pose.bones[f"{clip.label}_b1"]
            rows = {index: keys for _name, path, index, keys in KeyStash.active().key_curves(clip.clip_id) if path.endswith("_b1\"].rotation_euler")}
            turns = [Euler([rows[at].evaluate(frame) if at in rows else own for at, own in enumerate(bone.rotation_euler)], bone.rotation_mode).to_quaternion() for frame in (1, 5, 12, 18, 24)]
            out[clip.label] = sorted((index, len(keys.keys)) for index, keys in rows.items()), turns
        return out

    #: Each leg by its name: what is done to it, and how it is made.
    LEGS = {
        "clean": ((), {"roll": 0.0}),
        "off7": ((), {"roll": 7.0}),
        "off40": ((), {"roll": 40.0, "mode": "XYZ"}),
        "shin": ((), {"roll": 0.0, "shin": 25.0}),
        "spun": ((), {"spin": 15.0}),
        "mirrored": ((), {"size": (-1, 1, 1)}),
        "uneven": ((), {"size": (1.0, 1.3, 0.8)}),
        "lone": ((), {"bones": 1}),
        "part": ((part,), {}),
        "switch": ((switch,), {}),
        "keyed": ((knee_keys,), {}),
        "switched_keys": ((knee_keys, switch), {}),
        "faded": ((knee_keys, fades), {}),
        # Maya turns the first joint along where a limb opens past how it starts.
        "hip_posed": ((hip_posed,), {}),
        "hip_posed_clean": ((hip_posed,), {"roll": 0.0, "mode": "XYZ"}),
        "hip_keys": ((knee_keys, hip_keys, switch), {}),
        "hip_keys_clean": ((knee_keys, hip_keys, switch), {"roll": 0.0, "mode": "XYZ"}),
        # What a wire says is of the axes the knee has: no solve of Maya's bends it so.
        "wired": ((wired, switch), {"mode": "XYZ"}),
        # Rolled so little that it stands within what a record is held to, it is live, and how far it does is said.
        "wired_near": ((wired, switch), {"mode": "XYZ", "roll": 0.1}),
        # A constraint Maya has no word for, which the IK hides as the scene stands: it was given the
        # nearest word, and stood 173 degrees off as a hand let go of the IK.
        "copied": ((copied, switch), {"roll": 0.0}),
        "parked": ((parked, switch), {"mode": "XYZ"}),
    }
    KEYED = {"wired", "copied"}
    NEAR = {"wired_near": (0.25, 0.45)}

    def curves(rig):
        action = rig.animation_data.action if rig.animation_data else None
        return [curve for layer in action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves] if action else []

    def held():
        """``{(frame, hand, bone): its matrix in the world}``, of every leg posed by hand."""
        out, scene = {}, bpy.context.scene
        for frame in FRAMES:
            scene.frame_set(frame)
            for at, (goal, pole) in enumerate(HANDS):
                for name, (_steps, how) in LEGS.items():
                    scene.objects[f"{name}_goal"].location = (ANKLE if how.get("bones") != 1 else KNEE) + Vector(goal)
                    scene.objects[f"{name}_pole"].location = POLE + Vector(pole)
                bpy.context.view_layer.update()
                deps = bpy.context.evaluated_depsgraph_get()
                for name in LEGS:
                    rig = scene.objects[name].evaluated_get(deps)
                    out.update({(frame, at, bone.name): rig.matrix_world @ bone.matrix for bone in rig.pose.bones})
            for name, (_steps, how) in LEGS.items():
                scene.objects[f"{name}_goal"].location, scene.objects[f"{name}_pole"].location = (ANKLE if how.get("bones") != 1 else KNEE), POLE
        scene.frame_set(1)
        return out

    def off(places, wants):
        """``{leg: (how far its worst joint stands off, centimeters, and turned off, degrees)}``."""
        out = {}
        for key, want in wants.items():
            place, axes = places[key]
            told = [Vector(want.col[at][:3]).normalized() for at in (1, 0)]
            turn = max(math.degrees(a.angle(b, 0.0)) for a, b in zip(axes, told))
            far, name = (place - want.translation).length * 100.0, key[2].rsplit("_", 1)[0]
            out[name] = tuple(map(max, out.get(name, (0.0, 0.0)), (far, turn)))
        return out

    def past(name, gap):
        """Whether a leg stands farther off than it may."""
        return any(a > b for a, b in zip(gap, NEAR.get(name, (0.01, 0.05))))

    def made(name):
        """What a rigger set: each bone's rest, its constraints, its keys."""
        rig = bpy.data.objects[name]
        keys = sorted((curve.data_path, curve.array_index, [tuple(round(v, 4) + 0.0 for v in key.co) for key in curve.keyframe_points]) for curve in curves(rig))
        bones = {bone.name: ([round(v, 4) + 0.0 for row in bone.bone.matrix_local for v in row], bone.rotation_mode, [(con.type, getattr(con, "chain_count", 0)) for con in bone.constraints]) for bone in rig.pose.bones}
        own = [round(v, 3) + 0.0 for bone in rig.pose.bones for v in bone.matrix_basis.to_quaternion()] if not keys else None
        return bones, own, keys

    class Heard(logging.Handler):
        def __init__(self):
            super().__init__()
            self.said = []

        def emit(self, record):
            self.said.append(record.getMessage())

    bpy.ops.wm.read_factory_settings(use_empty=True)
    KeyStash.set_persistence(None)  # the store is read again from the scene
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
    for name, (steps, how) in LEGS.items():
        leg(name, *steps, **how)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tmp, "legs.blend"))
    bpy.ops.wm.open_mainfile(filepath=os.path.join(tmp, "legs.blend"))  # a driver made by a script is played anew
    KeyStash.set_persistence(None)
    wants, was, waits = held(), {name: made(name) for name in LEGS}, put_by()
    live = [name for name in LEGS if name not in KEYED]
    for trip in ("first", "second"):
        path, bridge, heard = os.path.join(tmp, f"{trip}.ma"), MayaBridge(), Heard()
        bridge.logger.addHandler(heard)
        bridge.write_transfer(path, params={"RIG_MODE": "rig"})
        bridge.logger.removeHandler(heard)
        if trip == "first":
            named = [line for line in heard.said if "wired_b0" in line and "keys" in line]
            check("first trip: a knee a wire turns off its axes is keyed, and named", bool(named), heard.said)
            named = [line for line in heard.said if "copied_b1" in line and "is keyed" in line]
            check("first trip: so is one a constraint Maya has no word for turns under an IK that lets go", bool(named), heard.said)
            named = [line for line in heard.said if "stand apart" in line and "wired_near_b0" in line]
            check("first trip: and where it is off them by next to nothing, live, and how far it stands off said", bool(named), heard.said)
        ma = ptk.MaText.load(path)
        joints = {node.name: node for node in ma.nodes.values() if node.type == "joint"}
        solved = {name for name in LEGS if ptk.MaEval(ma).ik_of(joints[f"{name}_b0"]) is not None}
        check(f"{trip} trip: each but those has a handle", solved == set(live), set(live) ^ solved)
        places = {}
        for frame, at, bone in wants:
            places.setdefault((frame, at), []).append(bone)
        stands = {}
        for (frame, at), bones in places.items():
            for name, (_steps, how) in LEGS.items():
                for what, rest, by in (("goal", ANKLE if how.get("bones") != 1 else KNEE, HANDS[at][0]), ("pole", POLE, HANDS[at][1])):
                    ma.put(ma.find(f"{name}_{what}")[0], "t", *(rest + Vector(by)), kind="double3")  # its root holds the turn of the axes, and the unit
            values = ptk.MaEval(ma)
            values.go(float(frame))
            for bone in bones:
                world = values.world(joints[bone])
                axes = [Vector((world[row], -world[row + 2], world[row + 1])).normalized() for row in (0, 4)]  # a joint's X runs along its bone
                stands[frame, at, bone] = Vector((world[12], -world[14], world[13])) / 100.0, axes
        far = {name: gap for name, gap in off(stands, wants).items() if name in live and past(name, gap)}
        check(f"{trip} trip: each stands in Maya as here, wherever a hand poses it", not far, far)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        KeyStash.set_persistence(None)
        now = put_by()
        far = {name: (rows, now.get(name)) for name, rows in waits.items() if name not in now or now[name][0] != rows[0] or any(1.0 - abs(a.dot(b)) > 1e-7 for a, b in zip(now[name][1], rows[1]))}
        check(f"{trip} trip: keys put by of one channel are of that one, and turn the knee as they did", list(waits) == ["parked"] and not far, far)
        home = {key: (matrix.translation, [Vector(matrix.col[at][:3]).normalized() for at in (1, 0)]) for key, matrix in held().items()}
        far = {name: gap for name, gap in off(home, wants).items() if name in live and past(name, gap)}
        check(f"{trip} trip: and at home", not far, far)
        for name in live:
            got = made(name)
            check(f"{trip} trip: {name} is the leg it was", got == was[name], [(a, b) for a, b in zip(was[name], got) if a != b])
except Exception:
    lines.append("FAIL the test itself -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
passed = sum(line.startswith("OK") for line in lines)
print(f"===RESULT: {'PASS' if passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
sys.stdout.flush()
os._exit(0 if passed == len(lines) else 1)
