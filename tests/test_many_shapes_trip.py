# coding=utf-8
"""A transform that draws more than one thing, there and back, twice: every shape lands, each past the
first as an object under the first's, at no move; and home they are one transform with its shapes again.

The scene is one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_many.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_many_shapes_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_many_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_many")
    path = os.path.join(tmp, "many.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = json.load(held)

    def shapes(file):
        """``{a transform: its shapes, each its type and its name}`` of a file."""
        text = ptk.MaText.load(file)
        held = [node for node in text.nodes.values() if text.is_a(node, "transform") and not node.shared and text.is_a(node, "dagNode")]
        kids = {node.name: [text.nodes[kid] for kid in node.children] for node in held}
        return {name: sorted([kid.type, kid.name] for kid in rows if text.is_a(kid, "shape") and not kid.values.get("intermediateObject")) for name, rows in kids.items()}

    def played(file):
        """``{(frame, what): how far off}`` of each place and number the file gives otherwise than Maya did."""
        values, off = ptk.MaEval(ptk.MaText.load(file)), {}
        for frame, said in truth["frames"].items():
            values.go(float(frame))
            for name, want in said.items():
                node = next(iter(values.scene.find(name.split(".")[0])))
                got = values.get(node, name.split(".")[1]) if "." in name else values.world(node)
                far = float(np.abs(np.subtract(np.ravel(got).astype("f8"), np.ravel(want))).max())
                if far > 1e-3:
                    off[frame, name] = far
        return off

    want = {name: sorted([kind, shape] for kind, shape in held) for name, held in truth["shapes"].items()}
    check("the file is read as Maya plays it", not played(path), played(path))
    kinds = {
        "lamp": "MESH", "bulbShape": "LIGHT", "shade": "SURFACE", "glowShape": "LIGHT", "frame": "CURVE", "panelShape": "LIGHT", "pair": "LIGHT",
        "farShape": "LIGHT", "cage": "MESH", "ringShape": "CURVE", "twins": "MESH", "twoShape": "MESH", "all": "MESH", "sheetShape": "SURFACE",
        "bandShape": "CURVE", "sunShape": "LIGHT", "dim": "MESH", "offShape": "LIGHT", "kneeShape": "MESH", "twice": "MESH", "again": "MESH",
    }  # fmt: skip
    scene = path
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(scene, rig_mode="rig", use_cache=False)
        landed = {name: getattr(bpy.data.objects.get(name), "type", None) for name in kinds}
        check(f"{trip}: every shape lands, as what draws it", landed == kinds, {name: kind for name, kind in landed.items() if kinds[name] != kind})
        parts = [obj for obj in bpy.data.objects if obj.get("maya_node_type") == ptk.MaManyShapes.KIND]
        # The lamp turns about a point of its own, which is where it is here; its light shines from its node's frame.
        moved = {obj.name: float(np.abs(np.array(obj.matrix_parent_inverse @ obj.matrix_basis) - np.eye(4)).max()) for obj in parts if obj.parent_type == "OBJECT" and obj.parent.name != "lamp"}
        check(f"{trip}: each past the first at no move from it", len(parts) == 13 and all(obj.parent for obj in parts) and max(moved.values()) < 1e-5, (len(parts), moved))
        worn = {name: [slot.material.name for slot in bpy.data.objects[name].material_slots] for name in ("twins", "twoShape")}
        check(f"{trip}: in the material each wears", worn == {"twins": ["red"], "twoShape": ["blue"]}, worn)
        panel, sizes = bpy.data.objects["panelShape"], bpy.data.objects["panelShape"].matrix_world.to_scale()
        spread = [round(size * side * 100, 5) for size, side in zip(sizes, (panel.data.size, panel.data.size_y if panel.data.shape == "RECTANGLE" else panel.data.size))]
        check(f"{trip}: a light as large as the node it is drawn by makes it", spread == [4.0, 8.0], spread)
        bpy.context.scene.frame_set(1)
        bpy.context.view_layer.update()
        dark = {name: bpy.data.objects[name].hide_render for name in ("lamp", "bulbShape", "dim", "offShape", "pair", "farShape")}
        check(f"{trip}: at the frame it opens at, one dark hides itself alone", dark == {"lamp": False, "bulbShape": True, "dim": False, "offShape": True, "pair": True, "farShape": False}, dark)
        bpy.context.scene.frame_set(12)
        bpy.context.view_layer.update()
        dark = {name: bpy.data.objects[name].hide_render for name in dark}
        check(f"{trip}: and shows where it is played", dark == {"lamp": False, "bulbShape": False, "dim": False, "offShape": True, "pair": False, "farShape": False}, dark)
        bpy.context.scene.frame_set(1)
        scene = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(scene, params={"RIG_MODE": "rig"})
        home = shapes(scene)
        check(f"{trip}: home they are one transform with its shapes", home == want, {name: (home.get(name), want.get(name)) for name in {*home, *want} if home.get(name) != want.get(name)})
        check(f"{trip}: and stand and play as they did", not played(scene), played(scene))

    # ---- what a person does to one here is a node's: it stays one
    bpy.data.objects["glowShape"].location.x += 0.5
    bpy.data.objects["farShape"]["tag"] = 2.5
    bpy.data.objects["bandShape"].parent = None
    bpy.data.objects.remove(bpy.data.objects["offShape"])
    scene = os.path.join(tmp, "changed.ma")
    MayaBridge().write_transfer(scene, params={"RIG_MODE": "rig"})
    home = shapes(scene)
    check("one moved, one given something and one hung elsewhere are nodes of their own", [home.get(name) for name in ("glowShape", "farShape", "bandShape")] == [[["pointLight", "glowShapeShape"]], [["spotLight", "farShapeShape"]], [["nurbsCurve", "bandShapeShape"]]], {name: home.get(name) for name in ("glowShape", "farShape", "bandShape")})
    check("one deleted is gone, and the rest as they were", home.get("dim") == [["mesh", "dimShape"]] and home.get("twins") == want["twins"], home.get("dim"))
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
