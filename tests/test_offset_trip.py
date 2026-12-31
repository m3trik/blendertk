# coding=utf-8
"""Maya's constraints that keep an offset, there and back twice: aims by each way up, by axes
that are none of the node's own, and what holds a node or turns it, in every rotate order.
Each arrives live, stands where Maya stands it, and returns as the constraint it was.

The Maya scene was written by Maya (``pythontk/tests/fixtures/ma_offsets``), with where it
stands each node (centimeters).

Run: blender -b --factory-startup --python blendertk/tests/test_offset_trip.py
"""

import gzip
import json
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


tmp = tempfile.mkdtemp(prefix="btk_offset_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FIXTURE = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_offsets")
    with gzip.open(FIXTURE + ".json.gz", "rt", encoding="utf-8") as handle:
        TRUTH = {int(frame): held for frame, held in json.load(handle).items()}
    path = os.path.join(tmp, "offsets.ma")
    with gzip.open(FIXTURE + ".ma.gz", "rb") as packed, open(path, "wb") as handle:
        handle.write(packed.read())
    KINDS = ("aimConstraint", "parentConstraint", "orientConstraint")
    #: Aimed by axes that are none of the node's own six, which Blender's aim is an axis and a
    #: turn of: they return so, playing the same.
    SLANTED = ("slanted", "slanted_up")

    def apart(stands):
        """``{node: (its worst distance, the frame)}`` of those off Maya's: where it stands
        and a centimeter out along each of its axes (a joint's place alone)."""
        worst = {}
        for frame, held in TRUTH.items():
            here = stands(frame)
            for name, matrix in held.items():
                off = here(name, matrix)
                if off > 2e-3 and off > worst.get(name, (0.0,))[0]:
                    worst[name] = (round(off, 4), frame)
        return worst

    def blender(frame):
        bpy.context.scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get()
        bones = {bone.name: obj for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}

        def off(name, matrix):
            if name in bpy.data.objects:
                held = bpy.data.objects[name].evaluated_get(deps).matrix_world
                got = [held.translation * 100.0, *(held.col[at].to_3d().normalized() for at in range(3))]
                want = [matrix[12:15], *(matrix[at : at + 3] for at in (0, 4, 8))]
            else:
                obj = bones[name].evaluated_get(deps)
                got, want = [(obj.matrix_world @ obj.pose.bones[name].head) * 100.0], [matrix[12:15]]
            return ptk.RigVerify.worst(abs(a - b) for g, w in zip(got, want) for a, b in zip((g[0], g[2], -g[1]), w))

        return off

    def filed(path):
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}

        def stands(frame):
            values.go(float(frame))
            return lambda name, matrix: ptk.RigVerify.worst(abs(a - b) for a, b in zip(values.world(nodes[name]), matrix))

        held, turn = {}, lambda node: values._offset_turn(node, "offset" if node.type != "parentConstraint" else "target[0].targetOffsetRotate")
        for node in text.nodes.values():
            if node.type in KINDS:
                aimed = [v for word in ("aimVector", "upVector") for v in values.three(node, word)] if node.type == "aimConstraint" else []
                if node.type == "aimConstraint" and values.number(node, "worldUpType") == 4:
                    aimed = aimed[:3]  # with no way up its up axis is none
                held[node.name] = node.type, [round(v, 4) + 0.0 for v in (*aimed, *turn(node))]
        return stands, held, {name for name in nodes if name in TRUTH[1]}, sorted(node.name for node in text.nodes.values() if node.type in ("transform", "joint"))

    _stands, was, _found, nodes = filed(path)
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        report = MayaSceneImport().import_scene(path)
        bpy.context.view_layer.update()
        off = apart(blender)
        check(f"{trip} trip: every node stands in Blender where Maya stood it, at every frame", off == {}, off)
        live = {obj.name for obj in bpy.data.objects if obj.constraints} | {bone.name for obj in bpy.data.objects if obj.pose for bone in obj.pose.bones if bone.constraints}
        moved = {name.rpartition("_")[0] for name in was}
        check(f"{trip} trip: each is held live", moved <= live, sorted(moved - live))
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        stands, now, _found, after = filed(path)
        off = apart(stands)
        check(f"{trip} trip: and in the file written back", off == {}, off)
        apart_of = {
            name: (was.get(name), now.get(name))
            for name in {*was, *now}
            if name.rpartition("_")[0] not in SLANTED
            and (name not in was or name not in now or was[name][0] != now[name][0] or ptk.RigVerify.worst(abs(a - b) for a, b in zip(was[name][1], now[name][1])) > 2e-3)
        }
        check(f"{trip} trip: each is the constraint it was, by the same axes and offset", apart_of == {}, apart_of)
        check(f"{trip} trip: and no node is there beside them", set(after) <= set(nodes), set(after) - set(nodes))
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'PASS' if not failed else 'FAIL'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
