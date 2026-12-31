# coding=utf-8
"""What drivers give a node beneath what it holds of its own (``Beneath``: a Maya animation layer
over a driven key, an expression, a math node or a wire): built, played, moved by hand and read
back. Every rotate order under every mirror, of an object that stands up by a turn and one that
does not, and a bone.

Run: blender -b --factory-startup --python blendertk/tests/test_rig_graph_beneath.py
"""

import itertools
import math
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


try:
    import bpy
    from mathutils import Euler, Matrix, Vector

    from blendertk.rig_utils._rig_graph_beneath import Beneath
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    AXES, KINDS = "xyz", {"translate": "location", "rotate": "rotation_euler", "scale": "scale"}
    #: How much of the dial (half a meter) each number is, and what is left of that.
    GIVES = {"translate": ((2.0, -3.0, 1.0), 0.5), "rotate": ((160.0, -60.0, 260.0), 0.5), "scale": ((3.0, 2.4, 1.0), 1.0)}

    def link(name, data=None):
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def records(node, kinds):
        """A wire off the dial to each number of *kinds* of *node*, beneath its own."""
        for kind in kinds:
            by, share = GIVES[kind]
            for axis, times in zip(AXES, by):
                yield {
                    "id": f"{node}.{kind}.{axis}", "shape": "channel", "op": "linear", "target": f"{node}.{kind}.{axis}",
                    "sources": [{"plug": "/dial.translate.x", "role": "a"}],
                    "params": {"scale": times, "offset": 0.0, "blend": share, "blend_adds": 1.0 if kind == "scale" else 0.0},
                }  # fmt: skip

    def graph(nodes, said):
        return {
            "version": 1, "source": {"app": "maya", "linear_unit": "m", "up_axis": "z", "census": {}}, "policy": {"fallback": "bake"},
            "nodes": [{"id": node} for node in ("/dial", *nodes)], "records": said,
        }  # fmt: skip

    def wanted(own, kinds):
        """The matrix of the numbers *own* holds and what the dial gives beneath them."""
        given = {kind: [dial.location.x * times * GIVES[kind][1] for times in GIVES[kind][0]] if kind in kinds else [1.0 if kind == "scale" else 0.0] * 3 for kind in KINDS}
        place = own.location + Vector(given["translate"])
        turn = Euler([angle + math.radians(more) for angle, more in zip(own.rotation_euler, given["rotate"])], own.rotation_mode)
        size = [a * b for a, b in zip(own.scale, given["scale"])]
        return Matrix.Translation(place) @ (own.delta_rotation_euler.to_matrix().to_4x4() if own == own.id_data else Matrix()) @ turn.to_matrix().to_4x4() @ Matrix.Diagonal((*size, 1.0))

    def told_failed(given):
        return [(entry["record"], str(entry.get("detail"))[:160]) for entry in given["report"] if entry.get("kind") == "failed"]

    def off(got, want):
        return max(abs(got[row][col] - want[row][col]) for row in range(4) for col in range(4))

    # Every order, every mirror, stood up as a root of a file that stands on Y is, and not. (Bug,
    # fixed 2026-12-27: a turn beneath layers on a mirrored node was another one, and one on a root
    # that turns by X between its other two was refused; each came baked.)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    dial = link("dial")
    dial.location.x = 0.5
    nodes = {}
    for up, order, signs in itertools.product((0.0, math.pi / 2), ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"), itertools.product((1, -1), repeat=3)):
        name = f"{'up' if up else 'as'}_{order}_{''.join('pm'[sign < 0] for sign in signs)}"
        obj = nodes[name] = link(name)
        obj.rotation_mode, obj.rotation_euler, obj.delta_rotation_euler = order, (0.3, -0.4, 0.9), (up, 0.0, 0.0)
        obj.scale, obj.location = (1.2 * signs[0], 0.8 * signs[1], 1.5 * signs[2]), (1.0, 2.0, 3.0)
    bpy.context.view_layer.update()
    said = [record for name in nodes for record in records(f"/{name}", ("translate", "rotate"))]
    result = RigGraphBuilder().build(graph([f"/{name}" for name in nodes], said), [dial, *nodes.values()])
    check("each is built", len(result["built"]) == len(said), told_failed(result)[:4])
    bpy.context.view_layer.update()
    before = {name: off(obj.matrix_world, wanted(obj, ("translate", "rotate"))) for name, obj in nodes.items()}
    check("its own and what is beneath it add up, angle by angle", max(before.values()) < 2e-6, {name: round(by, 4) for name, by in before.items() if by >= 2e-6})
    dial.location.x = 0.3
    for obj in nodes.values():
        obj.rotation_euler, obj.location = (-0.5, 0.7, -1.4), (0.0, -1.0, 0.5)
    bpy.context.view_layer.update()
    after = {name: off(obj.matrix_world, wanted(obj, ("translate", "rotate"))) for name, obj in nodes.items()}
    check("moved by hand, both, too", max(after.values()) < 2e-6, {name: round(by, 4) for name, by in after.items() if by >= 2e-6})
    stands = [obj for obj in bpy.data.objects if obj.get("rig_graph") == Beneath.KIND]
    check("one empty a node holds it", len(stands) == len(nodes), len(stands))

    def told(found):
        return {record["target"]: (record["op"], *(record["params"].get(word) for word in ("blend", "blend_adds"))) for record in found if record["shape"] == "channel"}

    back = RigGraphExtractor().extract([dial, *nodes.values()])["records"]
    sent, has = told(said), told(back)
    check("read back: each a driver of its channel, beneath its node's own", has == sent and len(back) == len(said), {plug: (sent.get(plug), has.get(plug)) for plug in {**sent, **has} if sent.get(plug) != has.get(plug)})

    # A bone, and a size, which multiplies.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    dial = link("dial")
    dial.location.x = 0.5
    arm = link("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    base, tip = (arm.data.edit_bones.new(name) for name in ("base", "tip"))
    base.head, base.tail, tip.head, tip.tail, tip.parent = (0, 0, 0), (0, 1, 0), (0, 2, 0), (0, 3, 0), base
    bpy.ops.object.mode_set(mode="OBJECT")
    bone, box = arm.pose.bones["tip"], link("box")
    bone.rotation_mode, arm.pose.bones["base"].rotation_mode, arm.pose.bones["base"].rotation_euler = "ZXY", "XYZ", (0.2, 0.5, 0.0)
    for own in (bone, box):
        own.location, own.rotation_euler, own.scale = (0.1, 0.2, 0.3), (0.3, -0.4, 0.9), (1.2, 0.8, -1.5)
    bpy.context.view_layer.update()
    said = [record for node in ("/arm/base/tip", "/box") for record in records(node, KINDS)]
    result = RigGraphBuilder().build(graph(["/arm", "/arm/base", "/arm/base/tip", "/box"], said), [dial, arm, box])
    check("a bone's and a size are built", len(result["built"]) == len(said), told_failed(result)[:4])
    for how in ("as built", "moved by hand"):
        if how != "as built":
            dial.location.x = 0.6
            for own in (bone, box):
                own.location, own.rotation_euler, own.scale = (0.0, -0.2, 0.1), (-0.3, 0.5, 1.9), (0.7, 1.1, -2.0)
        bpy.context.view_layer.update()
        local = arm.convert_space(pose_bone=bone, matrix=bone.matrix, from_space="POSE", to_space="LOCAL")
        apart = off(local, wanted(bone, KINDS)), off(box.matrix_world, wanted(box, KINDS))
        check(f"{how}: a bone's own numbers and an object's hold what they did, and it is added", max(apart) < 5e-6, apart)
    back = RigGraphExtractor().extract([dial, arm, box])["records"]
    sent, has = told(said), told(back)
    check("read back alike", has == sent, {plug: (sent.get(plug), has.get(plug)) for plug in {**sent, **has} if sent.get(plug) != has.get(plug)})

    # An axis a person switches off on what adds it gives its node nothing: no driver of that
    # channel is told, and the rest as they were. (Bug, fixed 2026-12-27: it came home over all its
    # node holds there of its own.)
    con = next(con for con in box.constraints if con.type == Beneath.ADDS["location"] and Beneath.adds(con))
    con.use_y = False
    found = RigGraphExtractor().extract([dial, arm, box])
    has = told(found["records"])
    less = {plug: how for plug, how in sent.items() if plug != "/box.translate.y"}
    check("an axis switched off is a driver less, and no word more", has == less and not [e for e in found.get("report") or () if "box" in str(e)], ({plug: (less.get(plug), has.get(plug)) for plug in {**less, **has} if less.get(plug) != has.get(plug)}, [str(e)[:200] for e in found.get("report") or ()][:3]))
    con.use_y = True

    # What it does not say: the node plays as keys, and the log names it.
    odd = link("odd")
    odd.rotation_mode = "QUATERNION"
    given = RigGraphBuilder().build(graph(["/odd"], [*records("/odd", ("rotate",))][:1]), [dial, odd])
    check("a turn that is no three angles is refused by name", "three angles" in str(told_failed(given)) and not given["built"], told_failed(given))
    check("and leaves nothing behind", [obj.name for obj in bpy.data.objects if obj.name.startswith("odd")] == ["odd"] and not odd.constraints, [obj.name for obj in bpy.data.objects])
    part = {**[*records("/odd", ("scale",))][0]}
    part["params"] = {**part["params"], "blend": 0.5}
    given = RigGraphBuilder().build(graph(["/odd"], [part]), [dial, odd])
    check("and so is a part of a size", "a part of a size" in str(told_failed(given)) and not given["built"], told_failed(given))
except Exception:
    traceback.print_exc()
    lines.append("FAIL raised")

for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if lines and all(line.startswith('OK') for line in lines) else 'FAIL'}===")
