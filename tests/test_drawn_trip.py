# coding=utf-8
"""What a rig sets of a shape's own attributes, and reads off them, there and back: a wire to
its display type, math to its color, an attribute a person gave it, a joint's curve's too; each
plays live and nothing is baked.

The scene is one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_drawn.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_drawn_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_drawn_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_drawn")
    path = os.path.join(tmp, "drawn.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): said for frame, said in json.load(held).items()}

    def data_of(node):
        obj = bpy.data.objects.get(node)
        if obj is not None and obj.type != "ARMATURE":
            return obj.data
        return next(pose.custom_shape.data for arm in bpy.data.objects if arm.pose for pose in arm.pose.bones if pose.name == node)

    def holds(plug, graph):
        """What Blender holds of Maya's *plug* now."""
        node, attr = plug.split(".")
        if attr in ("translateX", "translateY"):  # Y up there, Z up here
            place = bpy.data.objects[node].evaluated_get(graph).matrix_world.translation
            return (place.x if attr == "translateX" else place.z) * 100.0
        if not node.endswith("Shape"):
            return bpy.data.objects[node].evaluated_get(graph)[attr]
        held = data_of(node[: -len("Shape")]).evaluated_get(graph)
        return held["overrideColorRGB"][0] if attr == "overrideColorR" else held[attr]

    def rig(file):
        """``{what each record sets: what it reads}``, and the curves in time, of a file."""
        records = {r["target"]: sorted(s["plug"] for s in r["sources"]) for r in ptk.MaReading(file).graph()["records"] if r["shape"] == "channel"}
        return records, sorted(node.name for node in ptk.MaText.load(file).nodes.values() if node.type.startswith("animCurveT"))

    sent = rig(path)
    check("the file's rig sets six of its shapes' numbers, and reads two", (sum(".drawn." in t for t in sent[0]), sum(".drawn." in s for r in sent[0].values() for s in r)) == (5, 2), sent[0])
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        off = {}
        for frame, said in truth.items():
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for plug, want in said.items():
                got = holds(plug, graph)
                if not abs(got - want) <= (1.0 if isinstance(want, int) else 1e-3):  # a whole number rounds its own way in each
                    off[frame, plug] = got, want
        check(f"{trip}: every number plays as in Maya", not off, off)
        blocks = {data_of(node) for node in ("box", "mark", "hip")}
        driven = {(block.name, fc.data_path, fc.array_index) for block in blocks for fc in (block.animation_data.drivers if block.animation_data else ())}
        keyed = {(block.name, fc.data_path, fc.array_index) for block in blocks for fc in AnimUtils.get_fcurves(block)}
        check(f"{trip}: five are driven, and only the one keyed in Maya is keyed", len(driven) == 5 and [path for _name, path, _at in keyed] == ['["lift"]'], (driven, keyed))
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        check(f"{trip}: the same records return, and no key more", rig(path) == sent, rig(path))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path, rig_mode="bake", use_cache=False)
    check("baked by choice, what moved is keyed", {fc.data_path for fc in AnimUtils.get_fcurves(data_of("box"))} >= {'["wear"]', '["overrideDisplayType"]'}, [fc.data_path for fc in AnimUtils.get_fcurves(data_of("box"))])
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
