# coding=utf-8
"""Math longer than one Blender driver holds (256 characters), there and back: live in both
apps, and one expression again on the way home. And a chain of it: a program reads a node, a
matrix the program, another program the node that matrix moves.

Run: blender -b --factory-startup --python blendertk/tests/test_math_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_math_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 7, 12, 24)
    LONG = " + ".join(f"sin(.I[{i % 2}] * 0.{i + 11}) * {i + 1}.25" for i in range(40))
    SCENE = f'''//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "top";
createNode transform -n "dial" -p "top";
	addAttr -ci true -k true -sn "mix" -ln "mix" -at "double";
	setAttr -k on ".mix";
createNode transform -n "moved" -p "top";
createNode transform -n "shown" -p "top";
createNode locator -n "shownShape" -p "shown";
createNode animCurveTL -n "dial_tx";
	setAttr -s 2 ".ktv[0:1]"  1 0 24 10;
createNode animCurveTU -n "dial_mix";
	setAttr -s 2 ".ktv[0:1]"  1 3 24 -5;
createNode expression -n "long";
	setAttr -s 2 ".in";
	setAttr -s 3 ".out";
	setAttr ".ixp" -type "string" ".O[0] = {LONG};\\n.O[1] = ({LONG}) * 2.0;\\n.O[2] = {LONG} > 0;";
createNode unitConversion -n "turned";
	setAttr ".cf" 0.017453292519943295;
connectAttr "dial_tx.o" "dial.tx";
connectAttr "dial_mix.o" "dial.mix";
connectAttr "dial.tx" "long.in[0]";
connectAttr "dial.mix" "long.in[1]";
connectAttr "long.out[0]" "moved.tx";
connectAttr "long.out[1]" "turned.i";
connectAttr "turned.o" "moved.rz";
connectAttr "long.out[2]" "shown.v";
select -ne :time1;
	setAttr ".o" 1;
select -ne :defaultRenderGlobals;
	setAttr ".fs" 1;
	setAttr ".ef" 24;
// End of scene
'''
    DEGREES = 57.29577951308232
    PLUGS = (("moved", "translateX"), ("moved", "rotateZ"), ("shown", "visibility"))

    def maya(path):
        """What each plug holds in the file *path*, by frame, and its text."""
        text, held = ptk.MaText.load(path), {}
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}
        for frame in FRAMES:
            values.go(float(frame))
            held.update({(name, attr, frame): float(values.number(nodes[name], attr, 1.0)) * (DEGREES if attr == "rotateZ" else 1.0) for name, attr in PLUGS})
        return held, text

    def here():
        """The same in the open Blender scene, in Maya's units."""
        held, objects = {}, bpy.data.objects
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            moved, shown = (objects[name].evaluated_get(deps) for name in ("moved", "shown"))
            held["moved", "translateX", frame] = moved.location.x
            held["moved", "rotateZ", frame] = [v * DEGREES for v in moved.rotation_euler]
            held["shown", "visibility", frame] = float(not shown.hide_viewport)
        return held

    def off(want, got):
        def apart(a, b):  # a turn on whichever axis carries it here
            return min(abs(abs(a) - abs(v)) for v in b) if isinstance(b, list) else abs(a - b)

        return {key: (want[key], got[key]) for key in want if not apart(want[key], got[key]) <= 2e-3}

    source = os.path.join(tmp, "long.ma")
    with open(source, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(SCENE)
    want, _text = maya(source)
    check("the scene tells the frames apart", len({round(v, 3) for v in want.values()}) > 6, want)

    for trip in ("there", "there again"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        objects = bpy.data.objects
        drivers = [(o.name, fc.data_path, fc.driver.expression) for o in objects if o.animation_data for fc in o.animation_data.drivers]
        check(f"{trip}: live, in more than one driver", {n for n, _p, _e in drivers} >= {"moved", "shown"} and len(drivers) > 4, [d[:2] for d in drivers])
        check(f"{trip}: each is one Blender takes", all(len(said) <= 256 for _n, _p, said in drivers))
        check(f"{trip}: nothing baked", not getattr(objects["moved"].animation_data, "action", None))
        wrong = off(want, here())
        check(f"{trip}: each holds what Maya's does", not wrong, wrong)
        home = os.path.join(tmp, f"{trip.replace(' ', '_')}.ma")
        MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
        got, text = maya(home)
        wrong = {key: (want[key], got[key]) for key in want if not abs(want[key] - got[key]) <= 2e-3}
        check(f"{trip}, and home: the same", not wrong, wrong)
        kinds = sorted((node.name, node.type) for node in text.nodes.values() if node.type in ("transform", "expression") and node.name not in ("persp", "top", "front", "side"))
        check(f"{trip}, and home: no piece of the math is a node", [n for n, t in kinds if t == "transform"] == ["dial", "moved", "shown"], kinds)
        keys = [node.name for node in text.nodes.values() if node.type.startswith("animCurve")]
        check(f"{trip}, and home: only the dial is keyed", len(keys) == 2, keys)
        source = home

    # Bug: a matrix that reads what a program works out was built before the program, and read
    # nothing: its node stood still in Blender, and was baked. A program that reads where that node
    # stands comes after both. Fixed: 2026-12-24
    CHAIN = '''//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "lead";
	setAttr ".ro" 2;
createNode locator -n "leadShape" -p "lead";
createNode transform -n "held";
	setAttr ".t" -type "double3" 3 1 2;
createNode locator -n "heldShape" -p "held";
createNode transform -n "last";
createNode locator -n "lastShape" -p "last";
createNode animCurveTA -n "lead_rx";
	setAttr -s 2 ".ktv[0:1]"  1 10 24 200;
createNode animCurveTA -n "lead_ry";
	setAttr -s 2 ".ktv[0:1]"  1 -30 24 70;
createNode animCurveTA -n "lead_rz";
	setAttr -s 2 ".ktv[0:1]"  1 40 24 -250;
createNode decomposeMatrix -n "seen";
createNode expression -n "turns";
	setAttr -s 3 ".in";
	setAttr -s 3 ".out";
	setAttr ".ixp" -type "string" "float $s = 0; int $i; for ($i = 0; $i < 3; $i++) $s += .I[0] * 10; .O[0] = $s; .O[1] = .I[1] * 60 + $s; .O[2] = .I[2] * 90;";
createNode unitConversion -n "x";
	setAttr ".cf" 0.017453292519943295;
createNode unitConversion -n "y";
	setAttr ".cf" 0.017453292519943295;
createNode unitConversion -n "z";
	setAttr ".cf" 0.017453292519943295;
createNode composeMatrix -n "made";
createNode decomposeMatrix -n "seen_held";
createNode expression -n "sums";
	setAttr -s 2 ".in";
	setAttr ".ixp" -type "string" "float $s = 0; int $i; for ($i = 0; $i < 4; $i++) $s += .I[0] + .I[1]; .O[0] = $s;";
connectAttr "lead_rx.o" "lead.rx";
connectAttr "lead_ry.o" "lead.ry";
connectAttr "lead_rz.o" "lead.rz";
connectAttr "lead.wm" "seen.imat";
connectAttr "seen.oqx" "turns.in[0]";
connectAttr "seen.oqy" "turns.in[1]";
connectAttr "seen.oqz" "turns.in[2]";
connectAttr "turns.out[0]" "x.i";
connectAttr "turns.out[1]" "y.i";
connectAttr "turns.out[2]" "z.i";
connectAttr "x.o" "made.irx";
connectAttr "y.o" "made.iry";
connectAttr "z.o" "made.irz";
connectAttr "made.omat" "held.opm";
connectAttr "held.wm" "seen_held.imat";
connectAttr "seen_held.oty" "sums.in[0]";
connectAttr "seen_held.otz" "sums.in[1]";
connectAttr "sums.out[0]" "last.tx";
select -ne :time1;
	setAttr ".o" 1;
// End of scene
'''
    from mathutils import Matrix

    UPRIGHT = Matrix.Rotation(1.5707963267948966, 4, "X")

    def stood(path):
        """The world matrix of ``held`` and ``last`` in the file *path*, by frame."""
        text, held = ptk.MaText.load(path), {}
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}
        for frame in FRAMES:
            values.go(float(frame))
            for name in ("held", "last"):
                rows = values.world(nodes[name])
                held[name, frame] = Matrix([rows[k : k + 4] for k in range(0, 16, 4)]).transposed()
        return held

    def stands():
        held = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            for name in ("held", "last"):
                held[name, frame] = UPRIGHT.inverted() @ bpy.data.objects[name].matrix_world
        return held

    def far(want, got, unit):
        """How far each stands off, its place in centimeters and its axes, *unit* one of them in what *got* holds."""
        off = {}
        for key, matrix in want.items():
            place = (matrix.translation - got[key].translation / unit).length
            axes = max((matrix.col[i].xyz.normalized() - got[key].col[i].xyz.normalized()).length for i in range(3))
            if not max(place, axes) <= 5e-3:
                off[key] = (round(place, 4), round(axes, 4))
        return off

    source = os.path.join(tmp, "chain.ma")
    with open(source, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(CHAIN)
    want = stood(source)
    told = [round(want["last", frame][0][3], 2) for frame in FRAMES], [tuple(round(v, 2) for v in want["held", frame].translation) for frame in FRAMES]
    check("chain: the scene tells the frames apart", all(len(set(each)) == len(FRAMES) for each in told), told)
    for trip in ("there", "there again"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        keyed = [name for name in ("held", "last") if getattr(bpy.data.objects[name].animation_data, "action", None)]
        check(f"chain, {trip}: nothing baked", not keyed, keyed)
        wrong = far(want, stands(), 0.01)
        check(f"chain, {trip}: a matrix stands by what a program works out", not wrong, wrong)
        home = os.path.join(tmp, f"chain_{trip.replace(' ', '_')}.ma")
        MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
        wrong = far(want, stood(home), 1.0)
        check(f"chain, {trip}, and home: the same", not wrong, wrong)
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
