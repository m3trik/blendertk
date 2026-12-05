"""blendertk light card renders headless test: each of the proof's cards
(``ptk.LightFactors.cards``) built by ``btk.LightStatements`` lights a 0.5
albedo card at 1 m in Cycles as Arnold rendered it when measured, within 5
percent and 0.01 in chromaticity, at scale_length 0.01 and 1. Reruns on a
Blender upgrade (the renders are small: 64 pixels, 64 samples).

Run: blender --background --factory-startup --python blendertk/tests/test_light_cards.py
"""

import math
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


def yxy(rgb):
    """Luminance and xy chromaticity of a linear Rec.709 color."""
    r, g, b = rgb
    x = 0.4124 * r + 0.3576 * g + 0.1805 * b
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    return y, (x / (x + y + z), y / (x + y + z))


def run():
    import bpy

    import pythontk as ptk
    import blendertk as btk

    tmp = tempfile.mkdtemp(prefix="cards_")

    def scene(s):
        """The 4 m card facing +Z, an ortho camera 0.5 m up framing 0.2 m, at
        scale_length *s*; an empty 1 m up for the light."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        sc = bpy.context.scene
        sc.unit_settings.system, sc.unit_settings.scale_length = "METRIC", s
        bu = 1.0 / s
        sc.world = bpy.data.worlds.new("World")  # dark: a new world's node tree lights at 0.05
        sc.world.color = (0.0, 0.0, 0.0)
        for node in sc.world.node_tree.nodes if sc.world.node_tree else ():
            if node.type == "BACKGROUND":
                node.inputs["Strength"].default_value = 0.0
        h = 2.0 * bu
        mesh = bpy.data.meshes.new("card")
        mesh.from_pydata([(-h, -h, 0), (h, -h, 0), (h, h, 0), (-h, h, 0)], [], [(0, 1, 2, 3)])
        card = bpy.data.objects.new("card", mesh)
        sc.collection.objects.link(card)
        mat = bpy.data.materials.new("cardMat")
        nodes = btk.MatUtils.get_node_tree(mat, create=True).nodes
        for node in list(nodes):
            nodes.remove(node)
        diffuse = nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
        diffuse.inputs["Roughness"].default_value = 0.0
        out = nodes.new("ShaderNodeOutputMaterial")
        mat.node_tree.links.new(diffuse.outputs["BSDF"], out.inputs["Surface"])
        mesh.materials.append(mat)
        cam_data = bpy.data.cameras.new("cam")
        cam_data.type, cam_data.ortho_scale = "ORTHO", 0.2 * bu
        cam_data.clip_start, cam_data.clip_end = 0.001 * bu, 10.0 * bu
        cam = bpy.data.objects.new("cam", cam_data)
        sc.collection.objects.link(cam)
        cam.location = (0, 0, 0.5 * bu)
        sc.camera = cam
        sc.render.engine = "CYCLES"
        sc.cycles.device, sc.cycles.samples = "CPU", 64
        sc.cycles.use_adaptive_sampling = sc.cycles.use_denoising = False
        sc.cycles.max_bounces = 0
        sc.cycles.light_sampling_threshold = 0.0
        sc.render.resolution_x = sc.render.resolution_y = 64
        sc.render.resolution_percentage = 100
        sc.view_settings.view_transform = "Standard"
        sc.render.image_settings.file_format = "OPEN_EXR"
        sc.render.image_settings.color_depth = "32"
        key = bpy.data.objects.new("key", None)
        sc.collection.objects.link(key)
        key.location = (0, 0, bu)
        return key

    def render(name):
        """The card's center (8 by 8 pixels) as ``(E, xy)``."""
        path = os.path.join(tmp, name + ".exr")
        bpy.context.scene.render.filepath = path
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(path)
        w = img.size[0]
        px = img.pixels[:]
        rgb = [sum(px[(y * w + x) * 4 + c] for y in range(28, 36) for x in range(28, 36)) / 64.0 for c in range(3)]
        bpy.data.images.remove(img)
        y, xy = yxy(rgb)
        return math.pi * y / 0.5, xy

    try:
        for card in ptk.LightFactors.cards():
            for s in (0.01, 1.0):
                case = f"{card['case']} at scale_length {s:g}"
                key = scene(s)
                obj, notices = btk.LightStatements.build(key, card["light"])
                if obj.type != "LIGHT":
                    check(f"{case}: built", False, notices)
                    continue
                e, xy = render(f"{len(lines)}")
                check(f"{case}: E within 5 percent of {card['E']}", abs(e / card["E"] - 1.0) < 0.05, f"{e:.6g}")
                check(f"{case}: xy within 0.01 of {card['xy']}", math.dist(xy, card["xy"]) < 0.01, xy)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


try:
    run()
except Exception as e:
    traceback.print_exc()
    check("light cards test raised", False, repr(e))

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
result = "PASS" if lines and all(line.startswith("OK") for line in lines) else "FAIL"
print(f"===RESULT: {result}=== ({passed}/{len(lines)})")
