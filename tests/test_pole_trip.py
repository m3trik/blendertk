# coding=utf-8
"""A pole vector that moves with no constraint on it, there and back, twice: its numbers keyed,
or driven by a control or by math, on chains whose start stands, is keyed, is held by a
constraint, or whose handle hangs under what turns; and, their start keyed, on one of three
bones and on one whose joints have no orientation of their own. Each chain stays live, its pole
and its start hold their keys on their own locations, and it returns as the one handle it was,
its joints with the angles they prefer. So does such a chain under a pole vector constraint,
one held by a constraint whose first joint has limits, and one with a joint of limits past
another that runs a little aside of its X.

Run: blender -b --factory-startup --python blendertk/tests/test_pole_trip.py
"""

import math
import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_pole_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_graph_folds import IkFold

    FRAMES, BETWEEN = (1, 6, 12, 18, 24), (1, 4, 9, 12, 17, 24)
    #: Each chain, and what drives its pole vector's Z (keys of its own where nothing does).
    CHAINS = {"keyed": None, "driven": "dial.tz", "worked": "half.ox", "rooted": None, "pinned": None, "under": None, "folded": None, "tied": "tie.ctz", "loose": None, "held": None, "aside": None}
    #: Those of three bones, which Blender's solver bends as Maya's from Maya's fold; those solved
    #: beside their own bones, whose keys run along no axis of theirs or whose first has limits; all
    #: whose start is keyed; and all whose start a constraint holds.
    FOLDED = ("folded", "tied", "held", "aside")
    BESIDE = ("loose", "held")
    SLID = ("rooted", "folded", "tied", "loose")
    PINNED = ("pinned", "held")
    LIMITED = {"held": (0, (-20, 20)), "aside": (2, (-30, 25))}  # which joint, and its turn about Y
    JOINTS = {name: [f"{name}{at}" for at in range(4 if name in FOLDED else 3)] for name in CHAINS}
    SWINGS, SLIDES = ((1, 5), (12, 25), (24, -15)), ((1, 0), (12, 4), (24, -3))

    def three(plug, values):
        return '    setAttr ".{}" -type "double3" {} {} {};\n'.format(plug, *values)

    def keyed(into, kind, *pairs):
        said, name = " ".join(f"{frame} {value}" for frame, value in pairs), into.replace(".", "_")
        return f'createNode animCurve{kind} -n "{name}";\n    setAttr ".tan" 18;\n    setAttr -s {len(pairs)} ".ktv[0:{len(pairs) - 1}]"  {said};\nconnectAttr "{name}.o" "{into}";\n'

    def constraint(kind, made, onto, plug, lead, *wires):
        """The constraint *made* that has the *plug* of the node *onto* follow the transform
        *lead*, by its own *wires* too."""
        said = f'createNode {kind}Constraint -n "{made}" -p "{onto}";\n'
        target = ((f"{lead}.t", "tg[0].tt"), (f"{lead}.rp", "tg[0].trp"), (f"{lead}.rpt", "tg[0].trt"), (f"{lead}.pm", "tg[0].tpm"))
        said += "".join(f'connectAttr "{source}" "{made}.{into}";\n' for source, into in (*target, (f"{onto}.pim", "cpim"), *wires))
        return said + "".join(f'connectAttr "{made}.ct{x}" "{onto}.{plug}{x}";\n' for x in "xyz")

    LEAN, LONG = math.degrees(math.atan2(3, 20)), math.hypot(20, 3)

    def chain(name, led, z):
        joints, ik, said = JOINTS[name], f"{name}_ik", ""
        turns = (-LEAN, LEAN, LEAN, 0) if name in FOLDED else (-LEAN, 2 * LEAN, 0)
        for at, (joint, turn) in enumerate(zip(joints, turns)):  # each runs its X down the chain, but the loose
            said += f'createNode joint -n "{joint}"' + (f' -p "{joints[at - 1]}"' if at else "") + ";\n"
            if name == "loose":
                said += three("t", (20, 0, 3 if at == 1 else -3) if at else (0, 0, z))
                continue
            said += three("t", (LONG, 0.6 if name == "aside" and at == 1 else 0, 0) if at else (0, 0, z)) + three("jo", (0, turn, 0))
        said += f'createNode ikEffector -n "{name}_end" -p "{joints[-2]}";\n'
        if name == "under":  # a handle under a group that turns about where the chain starts
            said += 'createNode transform -n "spin";\n' + three("t", (0, 0, z)) + keyed("spin.ry", "TA", (1, 0), (24, 40))
        said += f'createNode ikHandle -n "{ik}"' + (' -p "spin"' if name == "under" else "") + ";\n" + three("t", (24, 12, 6 if name == "under" else z + 6)) + three("pv", (0, 20, 5))
        for source, into in ((f"{name}0.msg", "hsj"), (f"{name}_end.hp", "hee"), ("solver.msg", "hsv")):
            said += f'connectAttr "{source}" "{ik}.{into}";\n'
        said += "".join(f'connectAttr "{joints[-1]}.t{x}" "{name}_end.t{x}";\n' for x in "xyz")
        said += keyed(f"{ik}.ty", "TL", (1, 12), (12, 18), (24, 8))
        if name == "tied":  # its plane held by a constraint
            said += 'createNode transform -n "knee";\n' + three("t", (10, 30, z + 20))
            return said + keyed(f"{name}0.tx", "TL", *SLIDES) + constraint("poleVector", "tie", ik, "pv", "knee", (f"{name}0.pm", "ps"), (f"{name}0.t", "crp"))
        said += f'connectAttr "{led}" "{ik}.pvz";\n' if led else keyed(f"{ik}.pvz", "TU", *SWINGS)
        if name == "keyed":
            said += keyed(f"{ik}.pvy", "TU", (1, 20), (24, 10))
        elif name in SLID:
            said += keyed(f"{name}0.tx", "TL", *SLIDES)
        elif name in PINNED:
            start, lead = joints[0], f"{name}_lead"
            said += f'createNode transform -n "{lead}";\n' + three("t", (0, 0, z)) + keyed(f"{lead}.tx", "TL", *SLIDES)
            said += constraint("point", f"{name}_pin", start, "t", lead, (f"{start}.rp", "crp"), (f"{start}.rpt", "crt"))
        if name in LIMITED:
            at, (least, most) = LIMITED[name]
            said += "".join(f'setAttr "{joints[at]}.{plug}" {value};\n' for plug, value in (("mnry", least), ("mxry", most), ("mrye", "yes"), ("xrye", "yes")))
        return said

    def places(values, text):
        """Where each joint stands at each of FRAMES, in Maya's centimeters."""
        out = {}
        for frame in FRAMES:
            values.go(frame)
            out.update({(joint, frame): values.world(text.find(joint)[0])[12:15] for name in CHAINS for joint in JOINTS[name]})
        return out

    def vectors(values, text):
        out = {}
        for frame in BETWEEN:
            values.go(frame)
            out.update({(name, frame): values.three(text.find(f"{name}_ik")[0], "poleVector") for name in CHAINS})
        return out

    def prefers(values, text):
        """The angles each joint starts from, in degrees."""
        return {joint: [round(math.degrees(v), 3) + 0.0 for v in values.three(text.find(joint)[0], "preferredAngle")] for name in CHAINS for joint in JOINTS[name]}

    def limits(values, text):
        """What each joint's own turn is held within, in degrees."""
        said = {joint: values.limits(text.find(joint)[0]) for name in CHAINS for joint in JOINTS[name]}
        return {joint: {plug: tuple(round(math.degrees(side), 3) for side in sides) for plug, sides in plugs.items()} for joint, plugs in said.items() if plugs}

    def stands():
        """The same, where the bones here stand."""
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            for name in CHAINS:
                for joint in JOINTS[name]:
                    arm, bone = here[joint]
                    x, y, z = arm.matrix_world @ bone.head
                    out[joint, frame] = (100.0 * x, 100.0 * z, -100.0 * y)
        return out

    def worst(name, a, b):
        return ptk.RigVerify.worst(math.dist(a[key], b[key]) for key in a if key[0].startswith(name))

    def curves(obj, *words):
        return [fc for fc in AnimUtils.get_fcurves(obj) if all(word in fc.data_path for word in words)]

    def held(obj, *words):
        """The keys of a location, by its axis: ``{1: [(frame, value), ...]}``."""
        return {fc.array_index: [(round(key.co[0]), round(key.co[1], 3)) for key in fc.keyframe_points] for fc in curves(obj, "location", *words)}

    source = os.path.join(tmp, "poles.ma")
    with open(source, "w", encoding="utf-8", newline="\n") as file:
        file.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
        file.write('createNode script -n "sceneConfigurationScriptNode";\n    setAttr ".b" -type "string" "playbackOptions -min 1 -max 24 -ast 1 -aet 24 ";\n')
        file.write('createNode ikRPsolver -n "solver";\ncreateNode transform -n "dial";\n' + keyed("dial.tz", "TL", *SWINGS))
        file.write('createNode multiplyDivide -n "half";\n' + three("i2", (0.5, 1, 1)) + 'connectAttr "dial.tz" "half.i1x";\n')
        file.write("".join(chain(name, led, 60 * at) for at, (name, led) in enumerate(CHAINS.items())))
    first = ptk.MaText.load(source)
    values = ptk.MaEval(first)
    want, points, starts = places(values, first), vectors(values, first), prefers(values, first)
    kinds = ("ikHandle", "ikEffector", "pointConstraint", "poleVectorConstraint", "multiplyDivide", "animCurveTU", "animCurveTL", "animCurveTA")
    census = Counter(node.type for node in first.nodes.values() if node.type in kinds)

    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        here = {bone.name: (obj, bone) for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones}
        got = stands()
        for name, led in CHAINS.items():
            last = JOINTS[name][-2]
            arm, bone = here.get(f"{last}.ik", here[last])
            live = [con for con in bone.constraints if con.type == "IK" and not con.mute]
            baked = [fc.data_path for fc in curves(arm, f'"{name}', "rotation")]
            check(f"lap {lap}, {name}: the chain is live", len(live) == 1 and not baked, ([con.type for con in bone.constraints], baked))
            # A bone turned to run to the next joint would play the keys of its place along other
            # axes, and Blender's solver turns a chain's first bone past any limit.
            check(f"lap {lap}, {name}: and solved beside its bones where they must stay as they are", (bone.name != last) == (name in BESIDE), bone.name)
            check(f"lap {lap}, {name}: and its start holds its own keys", name not in SLID or held(arm, f'"{name}0"') == {0: [*SLIDES]}, held(arm, f'"{name}0"'))
            off = worst(name, want, got)
            check(f"lap {lap}, {name}: and stands where Maya stands it", off < 0.05, f"{off:.4f} cm")
            pole = IkFold.pole(live[0])[0] if live else None  # a fold that leaves its plane has the chain bend toward a helper beside it
            if pole is None:
                continue
            # Maya's own numbers: its Z along what the handle hangs under, or the other way along the world's Y here.
            keys = held(pole)
            swings = {2: [*SWINGS]} if name == "under" else {1: [(frame, -value) for frame, value in SWINGS]}
            said = {} if led else {**swings, **({2: [(1, 20), (24, 10)]} if name == "keyed" else {})}
            check(f"lap {lap}, {name}: its pole's own location holds the keys", keys == said and not pole.hide_select, keys)
            drivers = [(fc.data_path, fc.array_index) for fc in (pole.animation_data.drivers if pole.animation_data else ())]
            check(f"lap {lap}, {name}: and what drives it", drivers == ([("location", 1)] if led and name != "tied" else []), drivers)
            handle = bpy.data.objects[f"{name}_ik"]
            check(f"lap {lap}, {name}: and nothing else does", not curves(handle, "poleVector"), [fc.data_path for fc in curves(handle)])

        blend, back = os.path.join(tmp, f"poles_{lap}.blend"), os.path.join(tmp, f"poles_{lap}.ma")
        bpy.ops.wm.save_as_mainfile(filepath=blend)
        MayaBridge().convert_scene(blend, back, params={"RIG_MODE": "rig", "INCLUDE_ANIMATION": True})
        text = ptk.MaText.load(back)
        now = ptk.MaEval(text)
        there = {name for name in CHAINS if [node.type for node in text.find(f"{name}_ik")] == ["ikHandle"]}
        check(f"lap {lap}: each returns as its handle", there == set(CHAINS), sorted(there))
        if there != set(CHAINS):
            break
        stood, points_now, angles = places(now, text), vectors(now, text), prefers(now, text)
        check(f"lap {lap}: and its joints with the angles they prefer", angles == starts, {joint: angle for joint, angle in angles.items() if angle != starts[joint]})
        check(f"lap {lap}: and with their limits", limits(now, text) == limits(values, first), limits(now, text))
        for name, led in CHAINS.items():
            off, apart = worst(name, want, stood), worst(name, points, points_now)
            check(f"lap {lap}, {name}: Maya stands it where it did", off < 1e-2, f"{off:.5f} cm")
            check(f"lap {lap}, {name}: by the same pole vector, between its keys too", apart < 1e-4, f"{apart:.6f}")
        found = Counter(node.type for node in text.nodes.values() if node.type in kinds)
        check(f"lap {lap}: with what it held, and no more", found == census, (dict(found), dict(census)))
        source = back
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
