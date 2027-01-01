# coding=utf-8
"""The attributes a person gives a control, there and back: each keeps its name, limits, rest
and choices, and its keys, on a transform and on a joint, and drives what it drove.

The ``addAttr`` lines are Maya 2025's own, as it saves them.

Run: blender -b --factory-startup --python blendertk/tests/test_given_trip.py
"""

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


GIVEN = """	addAttr -ci true -k true -sn "space" -ln "space" -dv 2 -min 0 -max 5 -en "world:hip=2:chest=5"
		-at "enum";
	addAttr -ci true -k true -sn "bend" -ln "bend" -dv 1.5 -min -10 -max 10 -smn -5
		-smx 5 -at "double";
	addAttr -ci true -k true -sn "foot_roll" -ln "foot_roll" -nn "foot roll" -at "double";
	addAttr -ci true -k true -sn "heel" -ln "heel" -nn "Heel, off the floor" -at "double";
	addAttr -ci true -k true -sn "count" -ln "count" -dv 3 -min 1 -max 8 -at "long";
	addAttr -ci true -k true -sn "on" -ln "on" -dv 1 -min 0 -max 1 -at "bool";
	addAttr -ci true -uac -sn "tint" -ln "tint" -at "float3" -nc 3;
	addAttr -ci true -sn "tintR" -ln "tintR" -dv 0.5 -min 0 -max 1 -at "float" -p "tint";
	addAttr -ci true -sn "tintG" -ln "tintG" -dv 0.5 -min 0 -max 1 -at "float" -p "tint";
	addAttr -ci true -sn "tintB" -ln "tintB" -dv 0.5 -min 0 -max 1 -at "float" -p "tint";
	addAttr -ci true -k true -sn "reach" -ln "reach" -at "double3" -nc 3;
	addAttr -ci true -k true -sn "reachX" -ln "reachX" -at "double" -p "reach";
	addAttr -ci true -k true -sn "reachY" -ln "reachY" -at "double" -p "reach";
	addAttr -ci true -k true -sn "reachZ" -ln "reachZ" -at "double" -p "reach";
	addAttr -ci true -sn "level" -ln "level" -at "long";
	addAttr -ci true -sn "stage" -ln "stage" -at "double";
	addAttr -ci true -sn "spot" -ln "spot" -at "double3" -nc 3;
	addAttr -ci true -sn "spotX" -ln "spotX" -at "double" -p "spot";
	addAttr -ci true -sn "spotY" -ln "spotY" -at "double" -p "spot";
	addAttr -ci true -sn "spotZ" -ln "spotZ" -at "double" -p "spot";
	setAttr -cb on ".stage" 2;
	setAttr -cb on ".spotX";
	setAttr -cb on ".spotY";
	setAttr -cb on ".spotZ";
"""
KEYED = ("space", "foot_roll", "tintG", "reachY")


def scene():
    """A transform and a joint, each with the attributes, four of them keyed and three driving."""
    text = ['//Maya ASCII 2025 scene', 'requires maya "2025";', "currentUnit -l centimeter -a degree -t film;", 'createNode transform -n "top";']
    wires = []
    for node, kind, above in (("ctl", "transform", "top"), ("root", "joint", "top"), ("hand", "joint", "root")):
        text.append(f'createNode {kind} -n "{node}" -p "{above}";')
        if node != "root":
            text.append(GIVEN.rstrip("\n"))
        if node == "hand":
            text.append('\tsetAttr ".t" -type "double3" 0 4 0 ;')
    for node in ("ctl", "hand"):
        for plug in KEYED:
            curve = f"{node}_{plug}"
            values = (0, 5, 2) if plug == "space" else (0.0, 0.75, 0.25)
            text += [
                f'createNode animCurveTU -n "{curve}";',
                '\tsetAttr ".tan" 1;' if plug != "space" else '\tsetAttr ".tan" 5;',
                '\tsetAttr ".wgt" no;',
                f'\tsetAttr -s 3 ".ktv[0:2]"  1 {values[0]} 10 {values[1]} 24 {values[2]};',
            ]
            if plug != "space":
                text += ['\tsetAttr -s 3 ".kix[0:2]"  1 0.5 1;', '\tsetAttr -s 3 ".kiy[0:2]"  0 0.8 0;', '\tsetAttr -s 3 ".kox[0:2]"  1 0.5 1;', '\tsetAttr -s 3 ".koy[0:2]"  0 0.8 0;']
            wires.append(f'connectAttr "{curve}.o" "{node}.{plug}";')
        text += [f'createNode transform -n "{node}_led" -p "top";', f'createNode multiplyDivide -n "{node}_by";', '\tsetAttr ".i2" -type "float3" 1 3 2 ;']
        for axis, plug in zip("xyz", ("space", "foot_roll", "reachY")):
            wires += [f'connectAttr "{node}.{plug}" "{node}_by.i1{axis}";', f'connectAttr "{node}_by.o{axis}" "{node}_led.t{axis}";']
    text += wires + ["select -ne :time1;", '\tsetAttr ".o" 1;', "select -ne :defaultRenderGlobals;", '\tsetAttr ".fs" 1;', '\tsetAttr ".ef" 24;', "// End of scene", ""]
    return "\n".join(text)


tmp = tempfile.mkdtemp(prefix="btk_given_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils

    FRAMES = (1, 4, 10, 17, 24)

    def held(path):
        """``({node: {attribute: what is said of it}}, {(node, plug, frame): value}, keys)``."""
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}
        said = {name: {attr: (nodes[name].added[attr][1], text.about(nodes[name], attr)) for attr in nodes[name].added if attr in GIVEN} for name in ("ctl", "hand")}
        played = {}
        for frame in FRAMES:
            values.go(float(frame))
            for name in ("ctl", "hand"):
                played.update({(name, plug, frame): float(values.number(nodes[name], plug, 0.0)) for plug in KEYED})
                played.update({(f"{name}_led", f"translate{axis}", frame): float(values.number(nodes[f"{name}_led"], f"translate{axis}", 0.0)) for axis in "XYZ"})
        curves = {node.name: len(values.run(node, "keyTimeValue", 2)) for node in nodes.values() if node.type.startswith("animCurve")}
        return said, played, curves

    source = os.path.join(tmp, "given.ma")
    with open(source, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(scene())
    said, played, curves = held(source)
    check("the scene plays what it is meant to", played["ctl_led", "translateX", 10] == 5.0 and played["hand_led", "translateY", 10] == 2.25, played)
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        objects = bpy.data.objects
        arm = next(obj for obj in objects if obj.type == "ARMATURE")
        for holder in (objects["ctl"], arm.pose.bones["hand"]):
            kept = holder.id_properties_ui("space").as_dict()
            check(f"{trip}: a choice is one here, by its words", [(item[4], item[1]) for item in kept["items"]] == [(0, "world"), (2, "hip"), (5, "chest")] and kept["default"] == 2, kept)
            kept = holder.id_properties_ui("bend").as_dict()
            check(f"{trip}: a number has its limits", [kept[word] for word in ("min", "max", "soft_min", "soft_max", "default")] == [-10, 10, -5, 5, 1.5], kept)
            check(f"{trip}: a name with a space is itself", "foot roll" in holder.keys() and "foot_roll" not in holder.keys(), list(holder.keys()))
            kept = holder[NodeUtils.MAYA_KEYING_PROP].to_dict()
            check(f"{trip}: which Maya keeps no keys on is noted", kept == {"tint": "hidden", "level": "hidden", "stage": "shown", "spot": "shown"}, kept)
            kept = holder[NodeUtils.MAYA_NICE_NAMES_PROP].to_dict()
            check(f"{trip}: what an artist has Maya call one is noted", kept == {"heel": "Heel, off the floor"}, kept)
            check(f"{trip}: a color is one", holder.id_properties_ui("tint").as_dict()["subtype"] == "COLOR")
        wrong = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            for name, holder in (("ctl", objects["ctl"].evaluated_get(deps)), ("hand", arm.evaluated_get(deps).pose.bones["hand"])):
                here = {"space": holder["space"], "foot_roll": holder["foot roll"], "tintG": holder["tint"][1], "reachY": holder["reach"][1]}
                wrong.update({(name, plug, frame): (played[name, plug, frame], value) for plug, value in here.items() if not abs(played[name, plug, frame] - value) <= 1e-4})
                led = objects[f"{name}_led"].evaluated_get(deps).location
                wrong.update({(f"{name}_led", axis, frame): (played[f"{name}_led", f"translate{axis}", frame], led[at]) for at, axis in enumerate("XYZ") if not abs(played[f"{name}_led", f"translate{axis}", frame] - led[at]) <= 1e-3})
        check(f"{trip}: each plays as it did, and drives", not wrong, wrong)
        home = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
        again = held(home)
        check(f"{trip}: each is said as it was", again[0] == said, (again[0], said))
        wrong = {key: (value, again[1][key]) for key, value in played.items() if not abs(value - again[1][key]) <= 1e-3}
        check(f"{trip}: each plays as it did, home", not wrong, wrong)
        check(f"{trip}: with the keys it had, and no other", sorted(again[2].values()) == sorted(curves.values()), again[2])
        source = home
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
