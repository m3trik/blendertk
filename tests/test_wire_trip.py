# coding=utf-8
"""What a rig says with no node of its own, there and back twice, in a scene with no keys: a
matrix wired straight into an offset parent matrix (of a node and of a joint, at the root and
under a group), a driven key on every axis of a scale, a turn wired to a move and to a turn at
twice its rate. And a node the graph has no word for, whatever
its type: what it moves lands where it stands, and is said.

Bug/Fixed 2026-12-22: the first landed at the origin with no rig and no word, the driven key kept
its first axis alone, the turn moved its slider 57 times too far. In Blender a matrix on a node
at the root turned with that node's own turn, and one on a root joint missed its armature's place.

Run: blender -b --factory-startup --python blendertk/tests/test_wire_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_wire_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    JOINTS = ("bone", "shin")
    LED = ("rider", "held", *JOINTS)  # each by the control's matrix, wired straight in
    RIDES = (*LED, "grown", "slider", "dial", "made", "summed")

    def make(path):
        text = ptk.MaText.new()

        def node(name, t=(0, 0, 0), r=(0, 0, 0), kind="transform", above=None):
            made = text.make(kind, name, above)
            text.put(made, "t", *t, kind="double3")
            text.put(made, "r", *r, kind="double3")
            return made

        def turned(name, factor, into, plug):
            made = text.make("unitConversion", name)
            text.put(made, "cf", factor)
            text.wire(ctrl, "ry", made, "i")
            text.wire(made, "o", into, plug)

        ctrl = node("ctrl", (1, 2, 3), (0, 30, 0))
        group = node("group", (0, 5, 0), (0, 20, 0))
        for name, kind, above in (("rider", "transform", None), ("held", "transform", group), ("bone", "joint", None), ("shin", "joint", group)):
            text.wire(ctrl, "wm", node(name, (0, 1, 0), (10, 0, 0), kind, above), "opm")
        keys = text.make("animCurveUU", "grow", None, 'setAttr ".tan" 2', 'setAttr ".wgt" no')
        text.run(keys, "ktv[]", ["0", "1", "10", "3"], 2)
        text.wire(ctrl, "tx", keys, "i")
        grown = node("grown")
        for axis in "xyz":
            text.wire(keys, "o", grown, f"s{axis}")
        slider = node("slider")
        turned("shift", 57.295779513082323, slider, "tx")
        turned("gear", 2.0, slider, "rx")
        dial = node("dial")  # one of four numbers, which Blender holds as one property
        text.say(dial, 'addAttr -ci true -k true -sn "quad" -ln "quad" -at "compound" -nc 4', *(f'addAttr -ci true -k true -sn "quad{at}" -ln "quad{at}" -at "double" -p "quad"' for at in range(4)))
        for at in (0, 1, 3):
            text.put(dial, f"quad{at}", at + 0.5)
        text.wire(ctrl, "tx", dial, "quad2")
        text.wire(dial, "quad2", dial, "ty")
        composed = text.make("composeMatrix", "compose")
        text.put(composed, "it", 4, 5, 6, kind="double3")
        text.wire(composed, "omat", node("made"), "opm")
        summed = text.make("floatMath", "sum")
        text.wire(ctrl, "tx", summed, "_fa")
        text.put(summed, "_fb", 7)
        text.wire(summed, "of", node("summed"), "ty")
        text.write(path)

    def said(path, **put):
        """``({node: its world}, {node: what is wired into it})`` with *put* set on ``ctrl``."""
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        found = {node.name: node for node in text.nodes.values()}
        wires = {name: {plug: (text.nodes[uid].name, out) for plug, (uid, out) in found[name].sources.items()} for name in RIDES}
        for plug, value in put.items():
            text.put(found["ctrl"], plug, value)
        return {name: [round(v, 4) + 0.0 for v in values.world(found[name])] for name in RIDES}, wires

    def apart(was, now):
        return {name: (was[name], now[name]) for name in was if ptk.RigVerify.worst(abs(a - b) for a, b in zip(was[name], now[name])) > 2e-3}

    first = path = os.path.join(tmp, "first.ma")
    make(path)
    live = (*LED, "grown", "slider", "dial")
    rest, moved = said(path)[0], said(path, tx=6, ry=80)[0]
    check("the scene is the one meant", rest["slider"][12] == 30.0 and moved["grown"][0] == 2.2 and rest["made"][12:15] == [4, 5, 6], (rest, moved))
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)

        def stands(name):
            bpy.context.view_layer.update()
            rig = next((obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name in obj.pose.bones), None)
            at = rig.matrix_world @ rig.pose.bones[name].matrix if rig else bpy.data.objects[name].matrix_world
            size = () if rig else [v * 100 for v in at.to_scale()]
            return [round(v, 3) + 0.0 for v in (at.translation.x * 100, at.translation.z * 100, -at.translation.y * 100, *size)]

        def want(held, name):
            size = () if name in JOINTS else ptk.MaMatrix.parts(held[name])[0]
            return [round(v, 3) + 0.0 for v in (*held[name][12:15], *size)]

        off = {name: (stands(name), want(rest, name)) for name in RIDES if ptk.RigVerify.worst(abs(a - b) for a, b in zip(stands(name), want(rest, name))) > 2e-3}
        check(f"{trip} trip: each stands in Blender where Maya stands it", off == {}, off)
        quad = bpy.data.objects["dial"].get("quad")
        check(f"{trip} trip: four numbers, one of them driven, are one property", quad is not None and [round(v, 4) for v in quad] == [0.5, 1.5, 1.0, 3.5], dict(bpy.data.objects["dial"].items()))
        ctrl = bpy.data.objects["ctrl"]
        was = ctrl.location.copy(), ctrl.rotation_euler.copy()
        ctrl.location.x, ctrl.rotation_euler[1] = 0.06, 1.3962634015954636
        off = {name: (stands(name), want(moved, name)) for name in live if ptk.RigVerify.worst(abs(a - b) for a, b in zip(stands(name), want(moved, name))) > 2e-3}
        check(f"{trip} trip: and rides the control, live", off == {}, off)
        ctrl.location, ctrl.rotation_euler = was
        bpy.context.view_layer.update()
        path = os.path.join(tmp, f"home_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        now, wires = said(path)
        check(f"{trip} trip: home, each stands where it did", apart(rest, now) == {}, apart(rest, now))
        there = said(path, tx=6, ry=80)[0]
        check(f"{trip} trip: home, each rides as it did", apart({name: moved[name] for name in live}, there) == {}, apart({name: moved[name] for name in live}, there))
        straight = {name: wires[name].get("offsetParentMatrix") for name in LED}
        check(f"{trip} trip: home, each matrix is wired straight in", all(wire and wire[0] == "ctrl" for wire in straight.values()), straight)
        check(f"{trip} trip: home, the one of four is", "quad2" in wires["dial"] and "translateY" in wires["dial"], wires["dial"])
        check(f"{trip} trip: home, every axis is driven", sum(plug.startswith("scale") for plug in wires["grown"]) == 3, wires["grown"])
    told = ptk.MaReading(first)
    graph = told.graph()
    check("the graph has a word for every one", not [r for r in graph["records"] if r["op"] == "opaque"], graph["records"])
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
