# coding=utf-8
"""Numbered images that play, there and home twice: each material draws the image Maya draws at
every frame (rendered), nothing is keyed that was not, and the file that goes home says the same
numbers in as many nodes. Then the same of a scene Blender made.

The scene and what Maya draws of it are ``ma_sequences`` in ``pythontk/tests/fixtures``:
``{frame: {file node: the number of the image it shows}}``, the images themselves made here.

Run: blender -b --factory-startup --python blendertk/tests/test_sequence_trip.py
"""

import gzip
import json
import math
import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []
STEP = 12  # how much redder each image is than the one before


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_sequence_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    IMAGES = os.path.join(tmp, "images").replace("\\", "/")
    os.makedirs(IMAGES)
    for number in range(18):
        made = bpy.data.images.new("made", 4, 4)
        made.pixels[:] = [(number * STEP + 20) / 255.0, 0.0, 0.0, 1.0] * 16
        made.filepath_raw, made.file_format = f"{IMAGES}/reel.{number:04d}.png", "PNG"
        made.save()

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_sequences")
    with gzip.open(fixture + ".ma.gz", "rt", encoding="utf-8") as said:
        text = said.read().replace("@IMAGES@", IMAGES)
    sent = os.path.join(tmp, "sent.ma")
    with open(sent, "w", encoding="utf-8", newline="\n") as plain:
        plain.write(text)
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as said:
        truth = {int(frame): row for frame, row in json.load(said).items()}

    #: (One multDoubleLinear comes home as the multiplyDivide each product is.)
    KINDS = ("file", "expression", "animCurveTU", "animCurveUU", "place2dTexture", "locator")

    def whole(value):
        """*value* as Maya rounds it: a half away from zero."""
        return int(math.copysign(math.floor(abs(value) + 0.5), value))

    def numbers(source):
        """``{frame: {file node: the number it shows}}`` of the Maya file *source*, worked out."""
        scene = ptk.MaText.load(source)
        values, files = ptk.MaEval(scene), [node for node in scene.nodes.values() if node.type == "file"]
        found = {}
        for frame in truth:
            values.go(float(frame))
            found[frame] = {node.name: whole(values.number(node, "frameExtension")) + int(values.number(node, "frameOffset")) for node in files}
        return found, Counter(node.type for node in scene.nodes.values())

    def drawn(names):
        """``{frame: {name: the number of the image drawn}}``: each named image node of the scene's
        materials on a plane of its own, under a camera a pixel to a plane. (The scene is spent.)"""
        scene, found, planes = bpy.context.scene, {}, []
        for obj in list(scene.objects):
            obj.hide_render = True
        nodes = {node.name: (mat, node) for mat in bpy.data.materials if CoreUtils.node_tree_of(mat) for node in mat.node_tree.nodes if node.type == "TEX_IMAGE"}
        for at, name in enumerate(names):
            mat, node = nodes[name]
            shown = mat.copy()
            tree = shown.node_tree
            glow, out = tree.nodes.new("ShaderNodeEmission"), next(n for n in tree.nodes if n.type == "OUTPUT_MATERIAL")
            tree.links.new(tree.nodes[name].outputs["Color"], glow.inputs["Color"])
            tree.links.new(glow.outputs[0], out.inputs["Surface"])
            mesh = bpy.data.meshes.new("shown")
            mesh.from_pydata([(at, -4, 0), (at + 1, -4, 0), (at + 1, 4, 0), (at, 4, 0)], [], [(0, 1, 2, 3)])
            mesh.uv_layers.new(name="map1")
            mesh.materials.append(shown)
            planes.append(bpy.data.objects.new("shown", mesh))
            scene.collection.objects.link(planes[-1])
        lens = bpy.data.cameras.new("lens")
        lens.type, lens.ortho_scale = "ORTHO", len(names)
        camera = bpy.data.objects.new("lens", lens)
        camera.location = (len(names) / 2, 0, 5)
        scene.collection.objects.link(camera)
        scene.camera, render = camera, scene.render
        render.engine, scene.cycles.samples, scene.cycles.use_denoising = "CYCLES", 1, False
        render.resolution_x, render.resolution_y, render.resolution_percentage = len(names), 4, 100
        scene.view_settings.view_transform, render.image_settings.file_format = "Raw", "OPEN_EXR"
        render.filepath, go = os.path.join(tmp, "drawn.exr"), CoreUtils.frame_player()
        for frame in truth:
            go(frame)
            bpy.ops.render.render(write_still=True)
            image = bpy.data.images.load(render.filepath)
            red = np.array(image.pixels[:]).reshape(-1, 4)[:, 0]
            bpy.data.images.remove(image)
            srgb = np.where(red <= 0.0031308, red * 12.92, 1.055 * np.power(np.maximum(red, 1e-9), 1 / 2.4) - 0.055)
            data = {name for name in names if nodes[name][1].image.colorspace_settings.name != "sRGB"}
            found[frame] = {name: round(((red if name in data else srgb)[at] * 255 - 20) / STEP) for at, name in enumerate(names)}
        return found

    def apart(has, want):
        """Where *has* shows another image than *want*: ``{node: [(frame, has, want)]}``."""
        off = {}
        for frame, row in want.items():
            for name, number in row.items():
                if has[frame].get(name) != number:
                    off.setdefault(name, []).append((frame, has[frame].get(name), number))
        return off

    says, had = numbers(sent)
    check("the reader works out the numbers Maya draws", not apart(says, truth), apart(says, truth))

    homes = []
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(sent)
        sent = os.path.join(tmp, f"home{lap}.ma")
        MayaBridge().write_transfer(sent, params={"RIG_MODE": "rig"})
        home, has = numbers(sent)
        check(f"lap {lap}: home, each file node shows what it did", not apart(home, truth), apart(home, truth))
        counts = {kind: (had[kind], has[kind]) for kind in KINDS if had[kind] != has[kind]}
        check(f"lap {lap}: home with the nodes it left with", not counts, counts)
        homes.append(has)
        shows = drawn(sorted(truth[1]))
        check(f"lap {lap}: Blender draws each image Maya draws", not apart(shows, truth), apart(shows, truth))
    check("and with no more of any kind a lap", homes[0] == homes[1], (homes[0] - homes[1], homes[1] - homes[0]))

    # The same of a scene Blender made: its *Offset* keyed and driven, of which it cuts what is over.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 12
    made = {
        "still": (4, 1, 1, False),
        "endless": (0, 3, 1048574, False),
        "held": (2, 4, 3, False),
        "cyclic": (3, 2, 4, True),
        "ramp": (0, 1, 1, True),
        "eased": (0, 1, 1, True),
        "steps": (0, 1, 1, True),
        "plays_moved": (0, 1, 1048574, False),
        "driven": (0, 1, 1, True),
        "coded": (0, 1, 1, True),
    }
    KEYS = {"ramp": ((1, 1), (11, 7), "LINEAR"), "eased": ((1, 8), (12, 1), "BEZIER"), "steps": ((1, 3), (5, 9), (9, 2), "CONSTANT"), "plays_moved": ((1, 0), (6, 3), "LINEAR")}
    by = bpy.data.objects.new("ctrl", None)
    scene.collection.objects.link(by)
    by["page"] = 0.0
    for frame, value in ((1, 0.0), (12, 2.0)):
        by["page"] = value
        by.keyframe_insert('["page"]', frame=frame)
    for name, (offset, start, count, cyclic) in made.items():
        mat = bpy.data.materials.new(name + "_mat")
        tree = CoreUtils.node_tree_of(mat, create=True)
        node = tree.nodes.new("ShaderNodeTexImage")
        node.name = node.label = name + "_file"
        node.image = bpy.data.images.load(f"{IMAGES}/reel.0001.png")
        node.image.source = "SEQUENCE"
        tree.links.new(node.outputs["Color"], next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"])
        user = node.image_user
        user.frame_offset, user.frame_start, user.frame_duration, user.use_cyclic, user.use_auto_refresh = offset, start, count, cyclic, True
        for frame, value in KEYS.get(name, ())[:-1]:
            user.frame_offset = value
            user.keyframe_insert("frame_offset", frame=frame)
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        mesh.uv_layers.new(name="UVMap")
        mesh.materials.append(mat)
        scene.collection.objects.link(bpy.data.objects.new(name, mesh))
        if name == "coded":  # a curve made from code cuts what a person's rounds
            points = CoreUtils.bag_of(tree).fcurves.new(user.path_from_id("frame_offset"), index=0).keyframe_points
            for frame, value in ((1, 1.0), (11, 5.0)):
                points.insert(frame, value).interpolation = "LINEAR"
        if name == "driven":
            driver = tree.driver_add(user.path_from_id("frame_offset")).driver
            var = driver.variables.new()
            var.name, var.targets[0].id, var.targets[0].data_path = "page", by, '["page"]'
            driver.expression = "page * 3 + 1"

    def curves_of(node):
        """The curves that move the number of the image *node* shows."""
        held = node.id_data.animation_data
        if held is None or held.action is None:
            return []
        return [curve for layer in held.action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves if curve.data_path == node.image_user.path_from_id("frame_offset")]

    for name, keys in KEYS.items():
        node = bpy.data.materials[name + "_mat"].node_tree.nodes[name + "_file"]
        for curve in curves_of(node):
            for key in curve.keyframe_points:
                key.interpolation = keys[-1]

    def stands():
        """What each image node says of its sequence, and the keys of its number."""
        found = {}
        for name in made:
            node = bpy.data.materials[name + "_mat"].node_tree.nodes[name + "_file"]
            user, drivers = node.image_user, node.id_data.animation_data.drivers if node.id_data.animation_data else ()
            keys = [[(round(key.co[0], 3), round(key.co[1], 3), key.interpolation) for key in curve.keyframe_points] for curve in curves_of(node)]
            found[name] = (user.frame_offset if not keys and not drivers else None, user.frame_start, user.frame_duration, user.frame_duration == 1 or user.use_cyclic, keys, len(drivers))
        return found

    names = sorted(name + "_file" for name in made)
    left, sent = stands(), os.path.join(tmp, "made1.ma")
    kept = os.path.join(tmp, "made.blend")
    bpy.ops.wm.save_as_mainfile(filepath=kept)
    MayaBridge().write_transfer(sent, params={"RIG_MODE": "rig"})
    want = drawn(names)
    for lap in (1, 2):
        home, _has = numbers(sent)
        check(f"Blender's own, lap {lap}: Maya shows what Blender draws", not apart(home, want), apart(home, want))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(sent)
        back = stands()
        off = {name: (left[name], back[name]) for name in made if left[name] != back[name] and name != "coded"}
        check(f"Blender's own, lap {lap}: home as it left", not off, off)
        sent = os.path.join(tmp, f"made{lap + 1}.ma")
        MayaBridge().write_transfer(sent, params={"RIG_MODE": "rig"})
        shows = drawn(names)
        check(f"Blender's own, lap {lap}: home, it draws what it did", not apart(shows, want), apart(shows, want))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
