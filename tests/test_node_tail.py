# coding=utf-8
"""What ends an object as a Maya node ends (``NodeTail``): a fixed turn past its own, and a point
apart from its origin that it turns about. Each stands it where Maya's transform stands a node, by
its own channels as a person sets them, wherever it hangs; a constraint that does any more, or that
a person set for ends of their own, is none of them.

Run: blender -b --factory-startup --python blendertk/tests/test_node_tail.py
"""

import logging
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
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {str(detail)[:700]}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_node_tail_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils import Euler, Matrix, Vector

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._node_tail import NodeTail
    from blendertk.rig_utils._rig_root import RigRoot

    UP = np.array([[100.0, 0, 0, 0], [0, 0, 100.0, 0], [0, -100.0, 0, 0], [0, 0, 0, 1]])
    TURN, OFF = Euler((0.35, 0.61, -0.87)).to_matrix(), Vector((1.0, 0.5, -2.0))

    def empty(name="node", parent=None):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = parent
        return obj

    def held_by(kind):
        """What an object hangs under: nothing, an empty sized unevenly, a bone."""
        if kind == "nothing":
            return None
        if kind == "an uneven empty":
            over = empty("over")
            over.location, over.rotation_euler, over.scale = (1, 2, 3), (0.3, 0.2, 0.1), (1.5, 0.7, 1.2)
            return over
        data = bpy.data.armatures.new("arm")
        arm = bpy.data.objects.new("arm", data)
        bpy.context.scene.collection.objects.link(arm)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        bone = data.edit_bones.new("bone")
        bone.head, bone.tail = (0, 1, 0), (1, 2, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        arm.pose.bones["bone"].rotation_mode, arm.pose.bones["bone"].rotation_euler = "XYZ", (0.4, -0.2, 0.7)
        return arm

    def off(got, want):
        return float(np.abs(np.array(got) - np.array(want)).max())

    # -- each stands its object where Maya's transform does, by its channels as they are set -----------
    for kind in ("nothing", "an uneven empty", "a bone"):
        for turned, pivoted, stands in ((True, False, False), (False, True, False), (True, True, False), (True, True, True)):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            node = empty(parent=held_by(kind))
            if kind == "a bone":
                node.parent_type, node.parent_bone = "BONE", "bone"
            if turned:
                NodeTail.set_turn(node, TURN)
            if pivoted:
                NodeTail.set_pivot(node, OFF, stands=stands)
            wrong, untold = 0.0, 0.0
            for place, angles, size in (((0, 0, 0), (0, 0, 0), (1, 1, 1)), ((3, -1, 2), (0.4, 0.9, -0.5), (1, 1, 1)), ((1, 1, 1), (-1.2, 0.3, 2.2), (2, 0.5, 1.5)), ((0, 2, 0), (0.2, 0.1, 0.9), (-1, 1, -2))):
                node.location, node.rotation_euler, node.scale = place, angles, size
                bpy.context.view_layer.update()
                signs = Matrix.Diagonal([1.0 if by > 0 else -1.0 for by in size])
                bare = Euler(angles).to_matrix() @ (NodeTail.turn(node) if turned else Matrix.Identity(3))
                at = Vector(place) + (Vector() if stands else OFF if pivoted else Vector()) - (bare @ signs @ OFF if pivoted else Vector())
                want = Matrix.Translation(at) @ bare.to_4x4() @ Matrix.Diagonal((*size, 1.0))
                own = Matrix.LocRotScale(Vector(place), Euler(angles), Vector(size))
                hung = node.matrix_world.copy()
                for con in node.constraints:
                    con.enabled = False
                bpy.context.view_layer.update()
                over = node.matrix_world @ own.inverted()
                for con in node.constraints:
                    con.enabled = True
                wrong, untold = max(wrong, off(hung, over @ want)), max(untold, off(NodeTail.past(node, own), want))
            what = " and ".join(name for name, on in (("turned past its own", turned), ("about a point", pivoted), ("stood at it", stands)) if on)
            check(f"under {kind}, {what}: it stands as a Maya node does", wrong < 1e-4, wrong)
            check(f"under {kind}, {what}: and is told so", untold < 1e-4 and len(NodeTail.of(node)) == turned + pivoted + stands, (untold, NodeTail.of(node)))

    # -- a constraint of any other end is none of them ----------------------------------------------
    def ends(name, make, count):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        node, other = empty(), empty("other")
        make(node, other)
        bpy.context.view_layer.update()
        check(name, len(NodeTail.of(node)) == count, [con.name for con in NodeTail.of(node)])

    def pivot(node, other=None, **held):
        NodeTail.set_pivot(node, OFF)
        for name, value in held.items():
            setattr(node.constraints[-1], name, value)

    def after(node, other):
        NodeTail.set_pivot(node, OFF)
        node.constraints.new("COPY_LOCATION").target = other

    def reads(node, other):
        NodeTail.set_turn(node, TURN)
        node.constraints[-1].from_max_x = 1.0
        node.constraints[-1].to_max_x_rot += 0.5

    ends("a Pivot of its own ends an object, whoever made it", lambda node, other: pivot(node), 1)
    ends("one about another object does not", lambda node, other: pivot(node, target=other), 0)
    ends("nor one in part", lambda node, other: pivot(node, influence=0.5), 0)
    ends("nor one that turns past an angle alone", lambda node, other: pivot(node, rotation_range="X"), 0)
    ends("nor one another constraint follows", after, 0)
    ends("nor a Transformation that reads what it names", reads, 0)

    # -- a node of a file lands with its own channels, moved by hand as in Maya ------------------------
    def scene(*nodes):
        """A ``.ma`` of *nodes*, ``(name, what sets it)``, each a transform turned by three keys an angle."""
        text = ptk.MaText.new()
        for name, said in nodes:
            node = text.make("transform", name, None, *said)
            text.make("locator", f"{name}Shape", node)
            for axis, values in zip("XYZ", ((0, 70, -40), (10, -30, 50), (-15, 60, 35))):
                curve = text.make("animCurveTA", f"{name}_rotate{axis}")
                text.run(curve, "ktv[]", [str(v) for pair in zip((1, 9, 24), values) for v in pair], 2)
                text.wire(curve, "o", node, f"rotate{axis}")
        path = os.path.join(tmp, "scene.ma")
        text.write(path)
        return path

    three = lambda name, *by: f'setAttr ".{name}" -type "double3" {" ".join(map(str, by))}'  # noqa: E731
    HELD = (("axis", (three("ra", 20, 35, -50),)), ("points", (three("rp", 1, 0.5, -2), three("sp", -0.5, 1, 0.7), three("s", 1.5, 0.6, 2))))
    path = scene(*HELD)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    names = {obj.name for obj in bpy.data.objects if not obj.get("rig_graph")}
    # Bug, fixed 2026-12-27: each came with a key on every frame of all it turned by.
    keys = {obj.name: sorted({len(curve.keyframe_points) for layer in obj.animation_data.action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves}) for obj in map(bpy.data.objects.get, ("axis", "points"))}
    check("each angle keeps its own keys", keys == {"axis": [3], "points": [3]}, keys)
    check("what ends a node hangs a scene of no rig in no root", names == {"axis", "points"} and not any(map(RigRoot.is_root, bpy.data.objects)), names)
    text = ptk.MaText.load(path)
    values, wrong = ptk.MaEval(text), {}
    for name in ("axis",):
        node, obj = text.find(name)[0], bpy.data.objects[name]
        node.sources.clear()
        node.values["rotateX"], node.values["rotateY"], node.values["rotateZ"] = 33.0, -48.0, 71.0
        obj.animation_data_clear()
        obj.rotation_euler = [np.radians(by) for by in (33.0, -48.0, 71.0)]
        bpy.context.view_layer.update()
        wrong[name] = off(UP @ np.array(obj.matrix_world), np.reshape(ptk.MaEval(text).world(node), (4, 4)).T)
    check("turned by hand, it turns as Maya's does", not any(by > 1e-3 for by in wrong.values()), wrong)

    # -- what no constraint of Blender's does is placed by keys, and said so ----------------------------
    # Bug, fixed 2026-12-27: a pivot that plays was read as it rests: 2 to 7 cm off, unsaid.
    class Heard(logging.Handler):
        def emit(self, record):
            said.append(record.getMessage())

    said = []
    path = scene(("mirrored", (three("s", 1, 1, -1),)), ("driven", ()), ("keyed", ()))
    text = ptk.MaText.load(path)
    lead = text.make("transform", "lead")
    for name, of in (("mirrored", "X"), ("lead", "Y"), ("keyed", "X")):
        curve = text.make("animCurveTL", f"{name}_slides")
        text.run(curve, "ktv[]", [str(v) for pair in ((1, 0), (9, 2), (24, -1)) for v in pair], 2)
        text.wire(curve, "o", text.find(name)[0], "translateY" if name == "lead" else f"rotatePivot{of}")
    text.wire(lead, "translateY", text.find("driven")[0], "rotatePivotY")
    text.write(path)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    heard = Heard()
    MayaSceneImport.logger.addHandler(heard)
    try:
        MayaSceneImport().import_scene(path)
    finally:
        MayaSceneImport.logger.removeHandler(heard)
    values, wrong = ptk.MaEval(ptk.MaText.load(path)), {}
    for frame in (1, 5, 9, 17, 24):
        bpy.context.scene.frame_set(frame)
        values.go(float(frame))
        for name in ("mirrored", "driven", "keyed"):
            wrong[name] = max(wrong.get(name, 0.0), off(UP @ np.array(bpy.data.objects[name].matrix_world), np.reshape(values.world(values.scene.find(name)[0]), (4, 4)).T))
    check("a pivot that plays moves its node as in Maya", not any(by > 1e-2 for by in wrong.values()), wrong)
    told = [line for line in said if "about a pivot" in line]
    check("and the two no key of its own places are named", len(told) == 1 and "(mirrored, driven)" in told[0] and "(a driven pivot, a mirrored size)" in told[0], told)

    # -- and goes home as that node, a scene made here too ------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lone, about, other = empty("lone"), empty("about"), empty("other")
    NodeTail.set_turn(lone, TURN)
    NodeTail.set_pivot(lone, OFF)
    pivot(about, target=other)
    for obj in (lone, about):
        for frame, angle in ((1, 0.0), (12, 1.0), (24, -0.6)):
            obj.rotation_euler.x = angle
            obj.keyframe_insert("rotation_euler", index=0, frame=frame)
    home = os.path.join(tmp, "home.ma")
    MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
    text = ptk.MaText.load(home)
    values = ptk.MaEval(text)
    node = text.find("lone")[0]
    curves = sorted(name for name in node.sources if name.startswith(("translate", "rotate")))
    check("made here, it goes home with its keys on its own angles", curves == ["rotateX"], curves)
    said = values.three(node, "rotatePivot")
    check("and turns about its rotate pivot", max(abs(a - b) for a, b in zip(sorted(map(abs, said)), sorted(100.0 * abs(v) for v in OFF))) < 1e-2, said)
    apart = {}
    for frame in (1, 7, 12, 19, 24):
        bpy.context.scene.frame_set(frame)
        values.go(float(frame))
        apart[frame] = off(np.array(lone.matrix_world)[:3, 3], np.linalg.inv(UP)[:3, :3] @ values.world(node)[12:15])
    check("and stands there as it did", max(apart.values()) < 1e-4, apart)
    held = text.find("about")
    check("one that turns about another object has no pivot of its own", held and not any(abs(v) > 1e-6 for v in values.three(held[0], "rotatePivot")), held and values.three(held[0], "rotatePivot"))
except Exception:
    check("raised", False, traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed or not lines else 0)
