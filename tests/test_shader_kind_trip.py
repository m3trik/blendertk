# coding=utf-8
"""Each shader Maya makes with no plug-in, there and back: a Lambert returned as a Standard
Surface, with its diffuse in its color and lost off its map, and a Surface Shader arrived
black and lit. Each returns as itself with its own numbers, from the file alone, and is in
Blender what Maya draws. Added: 2026-12-22

The scene is one Maya wrote, held to what Maya gave each number
(``pythontk/tests/fixtures/ma_shader_kinds.ma.gz`` and ``.json.gz``).

Run: blender -b --factory-startup --python blendertk/tests/test_shader_kind_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_shader_kinds_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.mat_utils.mat_manifest import MatManifest
    from blendertk.node_utils._node_utils import NodeUtils

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_shader_kinds")
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as held:
        truth = json.load(held)
    for name in ("rock", "leaf", "sign"):
        image = bpy.data.images.new(name, 4, 4, alpha=True)
        image.filepath_raw, image.file_format = os.path.join(tmp, name + ".png"), "PNG"
        image.save()
    path = os.path.join(tmp, "start.ma")
    with gzip.open(fixture + ".ma.gz", "rt", encoding="utf-8") as packed, open(path, "w", encoding="utf-8", newline="\n") as plain:
        plain.write(packed.read().replace("C:/tex/", tmp.replace("\\", "/") + "/"))

    def said(file):
        """``{a shader: (its type, its reading)}``, and the rig's records, of a file."""
        reading, scene = ptk.MaReading(file), ptk.MaTextScene(ptk.MaText.load(file))
        materials = ptk.MaMaterials(scene, file)
        shaders = {name: scene.scene.find(name)[0] for name in truth}
        held = {name: (shader.type, materials.reading(shader)) for name, shader in shaders.items()}
        extra = {name: sorted(shader.added) for name, shader in shaders.items() if shader.added}
        return held, sorted((r["target"], r["sources"][0]["plug"], str(r["params"])) for r in reading.graph()["records"]), extra

    def alike(one, two):
        if isinstance(one, dict):
            return isinstance(two, dict) and set(one) == set(two) and all(alike(one[key], two[key]) for key in one)
        if isinstance(one, (list, tuple)):
            return len(one) == len(two) and all(map(alike, one, two))
        return abs(one - two) < 1e-4 if isinstance(one, float) else one == two

    def alone(file):
        """*file* with no word of the transfer's own in it."""
        with open(file, encoding="utf-8") as held:
            kept = [line for line in held if not line.startswith("//@")]
        with open(file, "w", encoding="utf-8", newline="\n") as held:
            held.writelines(kept)

    sent = said(path)
    check("the file's rig sets an opacity and a color", len(sent[1]) == 4, sent[1])
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        off, marks = {}, {}
        for frame in ("1", "5", "10"):
            bpy.context.scene.frame_set(int(frame))
            graph = bpy.context.evaluated_depsgraph_get()
            for name, held in truth.items():
                plays, mat = held["plays"][frame], bpy.data.materials[name].evaluated_get(graph)
                shader, sockets = MatManifest._shader(mat)
                flat = held["type"] == "surfaceShader"
                check(f"{trip}, {frame}: {name} is {'flat' if flat else 'lit'}", (shader.type == "EMISSION") == flat, shader.type)
                color = plays.get("outColor") or plays.get("color") or plays.get("baseColor")
                weight = plays.get("diffuse") or plays.get("base") or plays.get("baseWeight") or 1.0
                socket = sockets["Color" if flat else "Base Color"]
                if color == "file":  # on its image, as a gain
                    gain = 1.0 if not socket.links[0].from_node.type == "VECT_MATH" else socket.links[0].from_node.inputs["Scale"].default_value
                    if not abs(gain - weight) <= 1e-4:
                        off[frame, name, "gain"] = gain, weight
                    continue
                got = [part * (sockets["Strength"].default_value if flat else 1.0) for part in socket.default_value[:3]]
                if not alike(got, [part * weight for part in color]):
                    if ptk.RigVerify.worst(abs(a - b * weight) for a, b in zip(got, color)) > 1e-3:
                        off[frame, name, "color"] = got, color, weight
                clear = plays.get("outTransparency") or plays.get("transparency")
                cover = next((sockets[key].default_value for key in ("Opacity", "Alpha") if key in sockets), 1.0)
                if clear and clear != "file" and not abs(cover - (1.0 - clear[0])) <= 1e-3:
                    off[frame, name, "opacity"] = cover, clear
        check(f"{trip}: each is what Maya draws", not off, off)
        bpy.context.scene.frame_set(1)  # as the file was saved
        gray, off = tuple(bpy.types.Material.bl_rna.properties["diffuse_color"].default_array), {}
        for name in truth:  # a Solid view has no other color for it; one of an image is the image's to show
            held = MatManifest.reading(bpy.data.materials[name]).get("props") or {}
            color = [part * held.get("base_weight", 1.0) for part in held["base_color"]] if "base_color" in held else gray[:3]
            drawn = tuple(bpy.data.materials[name].diffuse_color)
            if not alike(drawn, [*(min(part, 1.0) for part in color), 1.0]):  # one seen through is drawn whole, to be found
                off[name] = drawn, color
        check(f"{trip}: a Solid view draws each in its shader's color", not off, off)
        check(f"{trip}: and not all in Blender's gray", len({tuple(bpy.data.materials[name].diffuse_color) for name in truth}) > 3)
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        alone(path)
        back = said(path)
        for name in truth:
            check(f"{trip}: {name} returns as itself", back[0][name][0] == sent[0][name][0], back[0][name][0])
            was, now = sent[0][name][1], back[0][name][1]
            check(f"{trip}: {name} states what it did", alike(was, now), {key: (was.get(key), now.get(key)) for key in {*was, *now} if not alike(was.get(key), now.get(key))})
        check(f"{trip}: the same records return", back[1] == sent[1], back[1])
        check(f"{trip}: no shader is given an attribute", not back[2], back[2])

    # The color a person gives a Solid view is no shader's: it alone is said, and stays.
    byhand = next(name for name in truth if bpy.data.materials[name].diffuse_color[0] != bpy.data.materials[name].diffuse_color[1])
    bpy.data.materials[byhand].diffuse_color = (0.125, 0.75, 0.25, 0.5)
    for trip in ("by hand", "by hand, again"):
        path = os.path.join(tmp, "byhand.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        alone(path)
        check(f"{trip}: it alone is said", said(path)[2] == {byhand: ["materialDiffuseColor"]}, said(path)[2])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        check(f"{trip}: it is home", alike(tuple(bpy.data.materials[byhand].diffuse_color), (0.125, 0.75, 0.25, 0.5)), tuple(bpy.data.materials[byhand].diffuse_color))

    # One nobody set is its shader's still, once a person edits that here: none is said, and it follows.
    edited = next(name for name in truth if name != byhand and MatManifest.reading(bpy.data.materials[name]).get("props", {}).get("base_color") and bpy.data.materials[name].diffuse_color[0] != 0.8)
    shader = next(node for node in bpy.data.materials[edited].node_tree.nodes if "Base Color" in node.inputs or "Color" in node.inputs and node.type.startswith(("BSDF", "EMISSION")))
    shader.inputs["Base Color" if "Base Color" in shader.inputs else "Color"].default_value = (0.0, 0.75, 0.0, 1.0)
    path = os.path.join(tmp, "edited.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    alone(path)
    check("a shader edited here: only the color by hand is said", said(path)[2] == {byhand: ["materialDiffuseColor"]}, (edited, said(path)[2]))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
    held = MatManifest.shown(bpy.data.materials[edited])["diffuse_color"]
    check("and a Solid view draws it in its new color", held[1] > 0.5 > 0.1 > held[0] and alike(tuple(bpy.data.materials[edited].diffuse_color), held), (tuple(bpy.data.materials[edited].diffuse_color), held))

    # What no reading of a material states rides on it, by the name Maya has it by.
    path = os.path.join(tmp, "settings.ma")
    with gzip.open(os.path.join(os.path.dirname(fixture), "ma_shader_settings.ma.gz"), "rb") as packed, open(path, "wb") as plain:
        plain.write(packed.read())

    def noted(file):
        nodes = ptk.MaReading(file).nodes
        shaders = [node for node in nodes.scene.nodes.values() if node.type in ptk.MaShading.SHADERS and node.name.startswith("k_")]
        return {node.name: (node.type, *nodes.shader_notes(node), sorted(node.added)) for node in shaders}

    sent = noted(path)
    check("the file's shaders hold settings of their own", sum(bool(held[1]) for held in sent.values()) == 5, sent)
    for trip in ("once", "twice"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path, rig_mode="rig", use_cache=False)
        blinn = bpy.data.materials["k_blinn"]
        check(f"{trip}: a setting is on its material", abs(blinn.get("specularRollOff", 0.0) - 0.35) < 1e-6 and blinn.get("game_id") == 7, dict(blinn))
        check(f"{trip}: a shader with none gives its material none", not NodeUtils.given_properties(bpy.data.materials["k_plain"].keys()), list(bpy.data.materials["k_plain"].keys()))
        path = os.path.join(tmp, f"settings_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        alone(path)
        back = noted(path)
        for name in sent:
            check(f"{trip}: {name} holds what it did", alike(back.get(name), sent[name]), (back.get(name), sent[name]))
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
