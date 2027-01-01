"""blendertk sky test (``_skies.py``): the World that lights a scene is Arnold's sky dome in a
``.ma``, and a dome is the World it lights, each back as it was.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_skies.py

Added: 2026-12-21.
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

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above
from mathutils import Vector  # noqa: E402

from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.light_utils._light_utils import LightUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_skies_")
LOOKS = [Vector(v).normalized() for v in ((1, 0.2, 0.1), (-0.3, 1, 0.4), (0.2, -0.5, -1), (-1, -0.6, 0.7))]


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10
    return scene


def stand():
    """Something for a scene to hold."""
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("stand", bpy.data.meshes.new("stand")))


def panorama():
    """An image each of whose pixels says which way it is seen: a smooth one, so a render of
    a single ray tells its turn."""
    path = os.path.join(tmp, "sky.exr")
    if not os.path.exists(path):
        wide, high = 256, 128
        u, v = np.meshgrid((np.arange(wide) + 0.5) / wide, (np.arange(high) + 0.5) / high)
        lon, lat = (0.5 - u) * 2 * np.pi, (v - 0.5) * np.pi
        way = np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], -1) * 0.5 + 0.5
        image = bpy.data.images.new("sky", wide, high, float_buffer=True)
        image.pixels.foreach_set(np.concatenate([way, np.ones((high, wide, 1))], -1).astype("f4").ravel())
        image.filepath_raw, image.file_format = path, "OPEN_EXR"
        image.save()
        bpy.data.images.remove(image)
    return path


def lit(frame=1):
    """What a camera sees of the sky each way of ``LOOKS``."""
    scene = bpy.context.scene
    scene.frame_set(frame)
    held, back = scene.camera, scene.render.engine
    eye = bpy.data.objects.new("eye", bpy.data.cameras.new("eye"))
    scene.collection.objects.link(eye)
    eye.data.angle, scene.camera = math.radians(0.5), eye
    hidden = [o for o in scene.objects if o is not eye and not o.hide_render]
    for obj in hidden:
        obj.hide_render = True
    scene.render.engine, scene.cycles.samples, scene.cycles.use_denoising = "CYCLES", 1, False
    scene.render.resolution_x = scene.render.resolution_y = 1
    scene.render.image_settings.file_format, scene.render.image_settings.color_depth = "OPEN_EXR", "32"
    out = []
    for way in LOOKS:
        eye.rotation_euler = way.to_track_quat("-Z", "Y").to_euler()
        bpy.ops.render.render()
        path = os.path.join(tmp, "seen.exr")
        bpy.data.images["Render Result"].save_render(path)
        image = bpy.data.images.load(path, check_existing=False)
        image.colorspace_settings.is_data = True
        out.append(np.array(image.pixels[:3]))
        bpy.data.images.remove(image)
    for obj in hidden:
        obj.hide_render = False
    scene.camera, scene.render.engine = held, back
    camera = eye.data
    bpy.data.objects.remove(eye)
    bpy.data.cameras.remove(camera)
    return np.array(out)


def write(name):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path)
    return path


def land(path):
    fresh()
    MayaSceneImport(log_level="WARNING").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)


def state():
    """The scene's World as a person sees it, and what stands beside it."""
    bpy.context.scene.frame_set(1)
    world = bpy.context.scene.world
    held = {"name": world.name, "own": {k: world[k] for k in world.keys() if k != "cycles"}, "objects": sorted(o.name for o in bpy.data.objects)}
    nodes = world.node_tree.nodes
    held["strength"] = round(next(n for n in nodes if n.type == "BACKGROUND").inputs["Strength"].default_value, 5)
    held["color"] = [round(v, 5) for v in next(n for n in nodes if n.type == "BACKGROUND").inputs["Color"].default_value[:3]]
    held["turn"] = [[round(math.degrees(v), 3) + 0.0 for v in n.inputs["Rotation"].default_value] for n in nodes if n.type == "MAPPING"]
    held["rays"] = [getattr(world.cycles_visibility, ray) for ray in ("camera", "diffuse", "glossy", "transmission", "scatter")]
    held["keys"] = sorted((c.data_path.rpartition(".")[0], c.array_index, [(round(k.co[0], 2), round(k.co[1], 4), k.interpolation) for k in c.keyframe_points]) for c in AnimUtils.get_fcurves([world.node_tree]))
    return held


def trip(name, make):
    """*make*'s World to a ``.ma`` and back, twice: as it was each time."""
    scene = fresh()
    stand()
    world = scene.world = bpy.data.worlds.new("World")
    make(world)
    frames = (1, 5)
    was, seen = state(), [lit(f) for f in frames]
    for lap in (1, 2):
        path = write(f"{name}{lap}")
        land(path)
        now = state()
        check(f"{name}, lap {lap}: the World is as it was", now == was, {k: (was[k], now[k]) for k in was if was[k] != now[k]})
        off = ptk.RigVerify.worst(float(np.abs(a - lit(f)).max()) for a, f in zip(seen, frames))
        check(f"{name}, lap {lap}: and lights as it did", off < 0.02, off)
    return path


def imaged(world, rotation=(0, 0, 0)):
    ground, mapping = LightUtils.world_nodes(world, panorama())
    mapping.inputs["Rotation"].default_value = [math.radians(v) for v in rotation]
    return ground, mapping


try:
    # ---- a World to a dome and back ---------------------------------------------------------------
    def flat(world):
        world.name = "Dusk"
        ground, _mapping = LightUtils.world_nodes(world)
        ground.inputs["Color"].default_value, ground.inputs["Strength"].default_value = (0.2, 0.3, 0.6, 1), 1.5

    path = trip("flat", flat)
    scene = ptk.MaText.load(path)
    dome = scene.find("DuskShape")[0]
    check("a World is a sky dome by its name", dome.type == "aiSkyDomeLight" and scene.nodes[dome.parents[0]].name == "Dusk")
    check("the file asks for Arnold", any("aiSkyDomeLight" in line and "mtoa" in line for line in scene.head), scene.head)

    check("one color has no turn", not dome.parents or not scene.nodes[dome.parents[0]].values.get("rotate"), scene.nodes[dome.parents[0]].values)

    trip("turned", lambda world: imaged(world, (0, 0, 40)))
    trip("tilted", lambda world: imaged(world, (20, -35, 140)))

    def keyed(world):
        ground, mapping = imaged(world, (0, 0, 10))
        for frame, level, angle in ((1, 0.5, 10), (6, 2.0, 200), (10, 1.0, 560)):
            ground.inputs["Strength"].default_value = level
            ground.inputs["Strength"].keyframe_insert("default_value", frame=frame)
            mapping.inputs["Rotation"].default_value[2] = math.radians(angle)
            mapping.inputs["Rotation"].keyframe_insert("default_value", frame=frame)

    trip("keyed", keyed)

    def by_empty(world):
        _ground, mapping = imaged(world, (0, 0, 25))
        empty = bpy.data.objects.new("turns_it", None)
        bpy.context.scene.collection.objects.link(empty)
        empty.rotation_euler = 0.3, 0.2, 0.9
        coords = mapping.inputs["Vector"].links[0].from_node
        coords.object = empty
        world.node_tree.links.new(coords.outputs["Object"], mapping.inputs["Vector"])

    trip("by an empty", by_empty)

    def staged(world):
        ground, _mapping = imaged(world)
        world["btk_hdri_intensity"], world["btk_hdri_exposure"], world["mood"] = 0.5, 2.0, "calm"
        ground.inputs["Strength"].default_value = 2.0
        world.cycles_visibility.camera = world.cycles_visibility.glossy = False

    fresh()
    stand()
    bpy.context.scene.world = bpy.data.worlds.new("World")
    staged(bpy.context.scene.world)
    land(write("staged"))
    now = state()
    check("its level stays split in intensity and stops", (now["own"].get("btk_hdri_intensity"), now["own"].get("btk_hdri_exposure"), now["strength"]) == (0.5, 2.0, 2.0), now)
    check("what a person gave it is there", now["own"].get("mood") == "calm", now["own"])
    check("what rays see it is as it was", now["rays"] == [False, True, False, True, True], now["rays"])

    fresh()
    stand()
    world = bpy.context.scene.world = bpy.data.worlds.new("World")
    ground = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    path = write("fresh")
    check("a World as Blender makes it is no dome", not any(n.type == "aiSkyDomeLight" for n in ptk.MaText.load(path).nodes.values()), [*ground.inputs["Color"].default_value])

    # ---- a dome to a World and back -----------------------------------------------------------------
    HEAD = '//Maya ASCII 2025 scene\nrequires maya "2025";\nrequires -nodeType "aiSkyDomeLight" "mtoa" "5.4.5";\ncurrentUnit -l centimeter -a degree -t film;\n'
    IMAGE = f'createNode file -n "file1";\n\tsetAttr ".ftn" -type "string" "{panorama().replace(chr(92), "/")}";\nconnectAttr "file1.oc" "{{0}}.sc";\n'

    def dome(name, said, more=""):
        path = os.path.join(tmp, f"{name}.ma")
        with open(path, "w", encoding="utf-8") as held:
            held.write(HEAD + said + more)
        return path

    alone = 'createNode transform -n "sky";\n\tsetAttr ".r" -type "double3" 0 30 0 ;\ncreateNode aiSkyDomeLight -n "skyShape" -p "sky";\n\tsetAttr ".intensity" 0.5;\n\tsetAttr ".ai_exposure" 1;\n\tsetAttr ".resolution" 2048;\n'
    land(dome("alone", alone, IMAGE.format("skyShape")))
    world = bpy.context.scene.world
    check("a dome alone is the World, no object", (world.name, len(bpy.data.objects)) == ("sky", 0), (world.name, [o.name for o in bpy.data.objects]))
    check("its settings only Arnold has ride it by name", world.get("resolution") == 2048, dict(world.items()))
    check("the HDR Manager reads it", (LightUtils.get_world_hdri() or {}).get("exposure") == 1.0 and LightUtils.get_world_hdri()["intensity"] == 0.5, LightUtils.get_world_hdri())
    stand()
    back = ptk.MaText.load(write("alone_back"))
    held = {n: back.find("skyShape")[0].values.get(n) for n in ("intensity", "aiExposure", "resolution")}
    check("and goes back with them", held == {"intensity": 0.5, "aiExposure": 1.0, "resolution": 2048}, held)
    turned = np.degrees(ptk.MaEval(back).three(back.find("sky")[0], "rotate"))
    check("turned as it was", np.allclose(turned, (0, 30, 0), atol=1e-3), list(turned))

    # 2026-12-21: a dome of one color came back turned a quarter, and one something places twice.
    FLAT = '\tsetAttr ".sc" -type "float3" 0.2 0.4 0.6 ;\n'
    turning = 'createNode transform -n "sky"{};\n\tsetAttr ".r" -type "double3" 0 30 0 ;\ncreateNode aiSkyDomeLight -n "skyShape" -p "sky";\n' + FLAT
    for name, said, nodes in (
        ("flat_turned", turning.format(""), {"sky": []}),
        ("flat_under", 'createNode transform -n "rig";\n' + turning.format(' -p "rig"'), {"rig": [], "sky": ["rig"]}),
        ("flat_still", 'createNode transform -n "rig";\n' + turning.format(' -p "rig"').replace("0 30 0", "0 0 0"), {"rig": [], "sky": ["rig"]}),
    ):
        path = dome(name, said)
        for lap in (1, 2):
            land(path)
            if lap == 1:
                stand()
            path = write(f"{name}{lap}")
            back = ptk.MaText.load(path)
            tree = {n.name: [back.nodes[u].name for u in n.parents] for n in back.nodes.values() if n.type == "transform" and (n.name == "rig" or "sky" in n.name)}
            turned = [round(math.degrees(v), 3) for v in ptk.MaEval(back).three(back.find("sky")[0], "rotate")]
            check(f"{name}, lap {lap}: a dome of one color has the node it had, turned as it was", tree == nodes and turned == [0.0, 0.0 if "still" in name else 30.0, 0.0], (tree, turned))
            check(f"{name}, lap {lap}: and no other", [n.parents and back.nodes[n.parents[0]].name for n in back.nodes.values() if n.type == "aiSkyDomeLight"] == ["sky"])

    parts = 'createNode transform -n "rig";\n\tsetAttr ".r" -type "double3" 10 20 0 ;\n\tsetAttr ".t" -type "double3" 300 0 50 ;\n'
    under = parts + 'createNode transform -n "sky" -p "rig";\n\tsetAttr ".t" -type "double3" 0 100 0 ;\n\tsetAttr ".r" -type "double3" 0 30 5 ;\ncreateNode aiSkyDomeLight -n "skyShape" -p "sky";\n'
    want = ptk.MaEval(ptk.MaText.load(dome("under", under, IMAGE.format("skyShape"))))
    node = want.scene.find("sky")[0]
    turn = np.array(want.world(node)).reshape(4, 4)[:3, :3].T
    seen = np.array([ptk.MaSky.seen(turn, "y") @ np.array(way) for way in LOOKS]) * 0.5 + 0.5
    for lap in (1, 2):
        land(os.path.join(tmp, "under.ma") if lap == 1 else path)
        check(f"lap {lap}: a dome something places keeps its node, where it was", {o.name: o.parent and o.parent.name for o in bpy.data.objects} == {"rig": None, "sky": "rig"}, [o.name for o in bpy.data.objects])
        off = float(np.abs(lit() - seen).max())
        check(f"lap {lap}: and the World turns with it, wherever it stands", off < 0.02, off)
        bpy.data.objects["rig"].rotation_euler.z += 0.5
        moved = float(np.abs(lit() - seen).max())
        check(f"lap {lap}: live", moved > 0.05, moved)
        bpy.data.objects["rig"].rotation_euler.z -= 0.5
        path = write(f"under{lap}")
        back = ptk.MaText.load(path)
        tree = {n.name: (n.type, [back.nodes[u].name for u in n.parents]) for n in back.nodes.values() if n.parents or n.name == "rig"}
        check(f"lap {lap}: stated again, its nodes are as they were", tree.get("skyShape") == ("aiSkyDomeLight", ["sky"]) and tree.get("sky") == ("transform", ["rig"]), tree)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    keep = os.environ.get("BTK_KEEP")
    if keep:
        shutil.copytree(tmp, keep, dirs_exist_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
