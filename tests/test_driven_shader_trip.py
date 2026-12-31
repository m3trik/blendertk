# coding=utf-8
"""A shader's own numbers a rig works out, there and back: wired, by set-driven keys, by an
expression, a color whole; each plays live and nothing is baked.

The scene is one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_driven_shader.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_driven_shader_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_driven_shader_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_driven_shader")
    path = os.path.join(tmp, "driven_shader.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = {int(frame): said for frame, said in json.load(held).items()}
    #: Where Blender holds each of Maya's numbers.
    SOCKETS = {
        "specularRoughness": ("Roughness", None), "metalness": ("Metallic", None), "emission": ("Emission Strength", None), "coat": ("Coat Weight", None),
        **{f"emissionColor{c}": ("Emission Color", i) for i, c in enumerate("RGB")}, **{f"baseColor{c}": ("Base Color", i) for i, c in enumerate("RGB")},
    }  # fmt: skip

    def rig(file):
        """``{what each record sets: what it reads}``, and the curves in time, of a file."""
        reading = ptk.MaReading(file)
        records = {r["target"]: sorted(s["plug"] for s in r["sources"]) for r in reading.graph()["records"] if ".value" in str(r["target"])}
        text = ptk.MaText.load(file)
        return records, sorted(node.name for node in text.nodes.values() if node.type.startswith("animCurveT"))

    sent = rig(path)
    check("the file's rig sets seven of its shaders' numbers", len(sent[0]) == 7, sent[0])
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        off = {}
        for frame, said in truth.items():
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for plug, want in said.items():
                name, attr = plug.split(".")
                socket, part = SOCKETS[attr]
                tree = bpy.data.materials[name].evaluated_get(graph).node_tree
                got = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED").inputs[socket].default_value
                got = got if part is None else got[part]
                if not abs(got - want) <= 1e-3:
                    off[frame, plug] = got, want
        check(f"{trip}: every number plays as in Maya", not off, off)
        trees = [mat.node_tree for mat in bpy.data.materials if mat.node_tree and mat.node_tree.animation_data]
        driven = {(tree.name, fc.data_path, fc.array_index) for tree in trees for fc in tree.animation_data.drivers}
        from blendertk.anim_utils._anim_utils import AnimUtils

        keyed = {(tree.name, fc.data_path, fc.array_index) for tree in trees for fc in AnimUtils.get_fcurves(tree)}
        check(f"{trip}: seven are driven, and none of them keyed", len(driven) == 7 and not driven & keyed, (len(driven), driven & keyed))
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        check(f"{trip}: the same records return, and no key more", rig(path) == sent, rig(path))
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
