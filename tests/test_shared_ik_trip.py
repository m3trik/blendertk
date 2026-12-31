# coding=utf-8
"""Arms two IKs take, on one bone or over bones they share, posed by hand, from Blender to Maya's file and
home, twice (``pythontk.MaEval`` stands in for Maya, by its law).

Blender solves a bone by the first of its IKs that takes any of its goal, and of two chains that share
bones the upper one first, the other from the pose that leaves. Maya's handles know nothing of each other.
Bug, fixed 2026-12-30: each became a handle whatever else took its bones, and the two apps, alike as the arm
rested, stood up to 137 cm apart as a hand moved a goal, unsaid.

Run: blender -b --factory-startup --python blendertk/tests/test_shared_ik_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_shared_ik_trip_")
try:
    import bpy
    from mathutils import Vector
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    #: The arm's four bones, and a second branch off the second.
    ENDS = [Vector(at) for at in ((0, 0, 1.6), (0.35, -0.1, 1.6), (0.7, 0, 1.62), (1.0, -0.08, 1.6), (1.3, 0, 1.6))]
    BRANCH = [ENDS[2], Vector((1.0, 0.3, 1.7)), Vector((1.3, 0.35, 1.6))]
    #: How a hand moves the two goals, and where the arm's slider is set.
    HANDS = (((0, 0, 0), (0, 0, 0), 1.0), ((-0.08, 0, 0.1), (-0.15, -0.05, 0), 0.4), ((-0.1, 0.1, 0.2), (-0.3, 0.1, 0.2), 0.0), ((-0.2, -0.1, -0.2), (-0.5, -0.2, 0.3), 1.0), ((-0.05, 0.2, -0.1), (-0.3, 0.3, -0.2), 0.0))
    FRAMES = (1, 6, 12, 20)

    def node(name, data=None, parent=None):
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        made.parent = parent
        return made

    def keyed(values, interpolation="CONSTANT"):
        def play(con):
            for frame, value in values.items():
                con.influence = value
                con.keyframe_insert("influence", frame=frame)
            for curve in curves(con.id_data):
                for key in curve.keyframe_points:
                    key.interpolation = interpolation

        return play

    def slid(expression):
        def play(con):
            driver = con.driver_add("influence").driver
            driver.type, said = "SCRIPTED", driver.variables.new()
            said.name, said.targets[0].id, said.targets[0].data_path = "s", con.id_data.parent, '["to"]'
            driver.expression = expression

        return play

    def curves(rig):
        action = rig.animation_data.action if rig.animation_data else None
        return [curve for layer in action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves] if action else []

    def arm(name, *iks):
        """An arm held by *iks*: each ``(its bone, how many it turns, how much it takes, whether a pole holds it)``, and
        how many degrees off its pole."""
        root = node(f"{name}_root")
        root["to"] = 1.0
        rig = node(name, bpy.data.armatures.new(name), root)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")

        def bone(at, head, tail, over):
            made = rig.data.edit_bones.new(f"{name}_b{at}")
            made.head, made.tail, made.parent, made.use_connect = head, tail, over, over is not None
            made.align_roll(Vector((0, 0, 1)))
            return made

        over, held = None, []
        for at in range(4):
            over = bone(at, ENDS[at], ENDS[at + 1], over)
            held.append(over)
        over = held[1]
        for at in range(2):
            over = bone(5 + at, BRANCH[at], BRANCH[at + 1], over)
        bpy.ops.object.mode_set(mode="OBJECT")
        for at, (last, count, share, poled, *spun) in enumerate(iks):
            solved = [rig.pose.bones[f"{name}_b{last}"]]
            while len(solved) < count:
                solved.insert(0, solved[0].parent)
            start, end = solved[0].bone.head_local, solved[-1].bone.tail_local
            goal = node(f"{name}_goal{at}", parent=root)
            goal.location = end
            ik = solved[-1].constraints.new("IK")
            ik.name, ik.target, ik.chain_count, ik.iterations = f"IK{at}", goal, count, 500
            if poled:
                pole = node(f"{name}_pole{at}", parent=root)
                pole.location = (start + end) / 2 + Vector((0, -1, 0))
                ik.pole_target = pole
                along, first = (solved[0].bone.tail_local - start).normalized(), solved[0].bone.matrix_local.to_3x3().col[0]
                toward = (end - start).cross(pole.location - start).cross(along).normalized()
                angle = first.angle(toward)
                ik.pole_angle = (-angle if first.cross(toward).dot(along) > 0 else angle) + math.radians(sum(spun))
            if callable(share):
                share(ik)
            else:
                ik.influence = share

    #: Each arm by its name: those both apps stand alike, wherever a hand poses them...
    ALIKE = {
        "one_bone": ((1, 2, 1.0, 1), (1, 2, 1.0, 1)),
        "first_in_part": ((1, 2, 0.5, 1), (1, 2, 1.0, 1)),
        "second_in_part": ((1, 2, 1.0, 1), (1, 1, 0.5, 1)),
        "long": ((2, 3, 1.0, 1), (2, 3, 0.5, 1)),
        "turns": ((1, 2, keyed({1: 1.0, 9: 0.0}), 1), (1, 2, keyed({1: 0.0, 9: 1.0}), 1)),
        "slid": ((1, 2, slid("s"), 1), (1, 2, slid("1 - s"), 1)),
        "slid_under": ((1, 2, slid("s"), 1), (1, 2, 1.0, 1)),
        "stepped": ((1, 2, slid("s > 0.5"), 1), (1, 2, slid("s <= 0.5"), 1)),
        "stepped_apart": ((1, 2, slid("s > 0.5"), 1), (2, 2, slid("s <= 0.5"), 1)),
        "beside": ((1, 2, 1.0, 1), (2, 2, 1.0, 1)),
        "beside_spun": ((1, 2, 1.0, 1, 20.0), (2, 2, 1.0, 1, 100.0)),
        "upper_in_part": ((1, 2, 0.5, 1), (2, 2, 1.0, 1)),
        "fades": ((1, 2, keyed({1: 1.0, 20: 0.0}, "LINEAR"), 1), (1, 2, keyed({1: 0.0, 20: 1.0}, "LINEAR"), 1)),
        "lower_switched": ((1, 2, 1.0, 1), (2, 2, keyed({1: 1.0, 9: 0.0}), 1)),
        "lower_stepped": ((1, 2, 1.0, 1), (2, 2, slid("s > 0.5"), 1)),
    }
    #: ...those whose end alone they do, as of any chain no pole holds...
    ENDS_ALIKE = {"over": ((3, 4, 1.0, 0), (1, 2, 1.0, 1)), "over_part": ((1, 2, 0.5, 0), (3, 4, 1.0, 0))}
    #: ...and those no handles of Maya's play, by the IK the log names.
    KEYED = {
        "lower_in_part": ((1, 2, 1.0, 1), (2, 2, 0.5, 1)),
        "end_in_part": ((1, 2, 1.0, 0), (3, 4, 0.5, 0)),
        "inside": ((3, 4, 1.0, 0), (2, 2, 1.0, 1)),
        "branches": ((3, 4, 1.0, 0), (6, 4, 1.0, 0)),
    }
    ARMS = {**ALIKE, **ENDS_ALIKE, **KEYED}

    def posed(rest, hand):
        """``{goal: where a hand sets it}``."""
        return {name: at + Vector(hand[int(name[-1])]) for name, at in rest.items()}

    def held(rest):
        """``{(frame, hand, bone): its matrix in the world}``, of every arm posed by hand."""
        out, scene = {}, bpy.context.scene
        for frame in FRAMES:
            scene.frame_set(frame)
            for at, hand in enumerate(HANDS):
                for name, place in posed(rest, hand).items():
                    scene.objects[name].location = place
                for name in ARMS:
                    scene.objects[f"{name}_root"]["to"] = hand[2]
                    scene.objects[f"{name}_root"].update_tag()
                bpy.context.view_layer.update()
                deps = bpy.context.evaluated_depsgraph_get()
                for name in ARMS:
                    rig = scene.objects[name].evaluated_get(deps)
                    out.update({(frame, at, bone.name): rig.matrix_world @ bone.matrix for bone in rig.pose.bones})
        for name, place in rest.items():
            scene.objects[name].location = place
        for name in ARMS:
            scene.objects[f"{name}_root"]["to"] = 1.0
            scene.objects[f"{name}_root"].update_tag()
        scene.frame_set(1)
        return out

    def far(stands, wants):
        """``{arm: (centimeters, degrees)}`` of those that stand off, a chain no pole holds by its end alone."""
        out = {}
        for key, want in wants.items():
            name, part = key[2].rsplit("_", 1)
            place, axes = stands[key]
            if name in KEYED or name in ENDS_ALIKE and part != "b3":
                continue
            told = [Vector(want.col[at][:3]).normalized() for at in (1, 0)]
            end = place + axes[0] * 0.3105 if name in ENDS_ALIKE else place
            off = (end - (want.translation + told[0] * 0.3105 if name in ENDS_ALIKE else want.translation)).length * 100.0
            turn = 0.0 if name in ENDS_ALIKE else max(math.degrees(a.angle(b, 0.0)) for a, b in zip(axes, told))
            out[name] = tuple(map(max, out.get(name, (0.0, 0.0)), (off, turn)))
        return {name: gap for name, gap in out.items() if gap[0] > 0.01 or gap[1] > 0.05}

    def made(name):
        """What a rigger set: each IK, how much it takes, and whether a pole holds it."""
        rig = bpy.data.objects[name]
        led = {curve.data_path for curve in rig.animation_data.drivers} if rig.animation_data else ()
        share = lambda con: None if con.path_from_id("influence") in led else round(con.influence, 4)  # noqa: E731
        return [(bone.name, con.type, con.name, con.mute, share(con), con.pole_target.name if con.type == "IK" and con.pole_target else None) for bone in rig.pose.bones for con in bone.constraints], len(rig.pose.bones), len(curves(rig))

    class Heard(logging.Handler):
        def __init__(self):
            super().__init__()
            self.said = []

        def emit(self, record):
            self.said.append(record.getMessage())

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
    for name, iks in ARMS.items():
        arm(name, *iks)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tmp, "arms.blend"))
    bpy.ops.wm.open_mainfile(filepath=os.path.join(tmp, "arms.blend"))  # a driver made by a script is played anew
    rest = {obj.name: obj.location.copy() for obj in bpy.data.objects if "_goal" in obj.name}
    wants, was = held(rest), {name: made(name) for name in ARMS}
    for trip in ("first", "second"):
        path, bridge, heard = os.path.join(tmp, f"{trip}.ma"), MayaBridge(), Heard()
        bridge.logger.addHandler(heard)
        bridge.write_transfer(path, params={"RIG_MODE": "rig"})
        bridge.logger.removeHandler(heard)
        if trip == "first":
            for name in KEYED:
                named = [line for line in heard.said if f"{name}_b" in line and "is taken as motion" in line]
                check(f"first trip: {name}: no handles play it, so it is keyed, and named", bool(named), heard.said)
        ma = ptk.MaText.load(path)
        joints, values = {node.name: node for node in ma.nodes.values() if node.type == "joint"}, ptk.MaEval(ma)
        solved = {name for name in ARMS if values.ik_of(joints[f"{name}_b0"]) or (by := values.source(joints[f"{name}_b0"], "rotateX")) and by[0].type.endswith("Constraint")}
        check(f"{trip} trip: every other is live", solved == set(ARMS) - set(KEYED), solved ^ (set(ARMS) - set(KEYED)))
        stands = {}
        for at, hand in enumerate(HANDS):
            for name, place in posed(rest, hand).items():
                ma.put(ma.find(name)[0], "t", *place, kind="double3")  # its root holds the turn of the axes, and the unit
            for name in ARMS:
                root = ma.find(f"{name}_root")[0]
                if "to" in root.added:
                    ma.put(root, "to", hand[2])
            values = ptk.MaEval(ma)
            for frame in FRAMES:
                values.go(float(frame))
                for bone, joint in joints.items():
                    world = values.world(joint)
                    axes = [Vector((world[row], -world[row + 2], world[row + 1])).normalized() for row in (0, 4)]  # a joint's X runs along its bone
                    stands[frame, at, bone] = Vector((world[12], -world[14], world[13])) / 100.0, axes
        off = far(stands, wants)
        check(f"{trip} trip: each stands in Maya as here, wherever a hand poses it", not off, off)

        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        home = {key: (matrix.translation, [Vector(matrix.col[at][:3]).normalized() for at in (1, 0)]) for key, matrix in held(rest).items()}
        off = far(home, wants)
        check(f"{trip} trip: and at home", not off, off)
        for name in (*ALIKE, *ENDS_ALIKE):
            if "part" in name and not name.startswith(("first", "second")):
                continue  # a part of a solve over bones another takes: that one's twin chain takes it, and stands the same
            got = made(name)
            check(f"{trip} trip: {name} is the arm it was", got == was[name], [(a, b) for a, b in zip(was[name], got) if a != b])
except Exception:
    lines.append("FAIL the test itself -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
passed = sum(line.startswith("OK") for line in lines)
print(f"===RESULT: {'PASS' if passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
sys.stdout.flush()
os._exit(0 if passed == len(lines) else 1)
