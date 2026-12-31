# coding=utf-8
"""A mesh shown smooth, there and home twice: a cage under a Subdivision crosses as the cage with
Maya's smooth mesh preview on, and is the same cage under the same modifier at home, whatever moves
it; and a skin outlives every modifier a file can only hold applied.

Run: blender -b --factory-startup --python blendertk/tests/test_smooth_trip.py

Added: 2026-12-24
"""

import gzip
import json
import logging
import math
import os
import re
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


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_smooth_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils.kdtree import KDTree

    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 6, 12)

    class Heard(logging.Handler):
        def __init__(self):
            super().__init__()
            self.lines = []

        def emit(self, record):
            if record.levelno >= logging.WARNING:
                self.lines.append(record.getMessage())

    def empty():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = FRAMES[0], FRAMES[-1]

    def put(obj):
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def sheet(name, wide=4, high=2, size=1.0, at=(0, 0, 0), rough=0.15):
        """A bent sheet of *wide* by *high* faces, about its own middle."""
        points = [((x - wide / 2) * size, (y - high / 2) * size, rough * ((x * 7 + y * 3) % 5 - 2) * size) for y in range(high + 1) for x in range(wide + 1)]
        row = wide + 1
        faces = [(y * row + x, y * row + x + 1, (y + 1) * row + x + 1, (y + 1) * row + x) for y in range(high) for x in range(wide)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(points, [], faces)
        mesh.shade_smooth()
        mesh.uv_layers.new(name="map").uv.foreach_set("vector", [n for loop in mesh.loops for n in mesh.vertices[loop.vertex_index].co[:2]])
        obj = put(bpy.data.objects.new(name, mesh))
        obj.location = at
        return obj

    def arm(name="rig", sides=("",)):
        """Two bones along X for each of *sides*, the second swinging."""
        held = put(bpy.data.objects.new(name, bpy.data.armatures.new(name)))
        bpy.context.view_layer.objects.active = held
        bpy.ops.object.mode_set(mode="EDIT")
        for side in sides:
            way = -1.0 if side == ".R" else 1.0
            for bone, start, end in (("upper", 0.0, 1.0), ("lower", 1.0, 2.0)):
                made = held.data.edit_bones.new(bone + side)
                made.head, made.tail = (way * start, 0, 0), (way * end, 0, 0)
                if bone == "lower":
                    made.parent = held.data.edit_bones["upper" + side]
        bpy.ops.object.mode_set(mode="OBJECT")
        for side in sides:
            pose = held.pose.bones["lower" + side]
            pose.rotation_mode = "XYZ"
            for frame, angle in ((1, 0.0), (6, 1.1), (12, -0.4)):
                pose.rotation_euler[2] = angle * (-1.0 if side == ".R" else 1.0)
                pose.keyframe_insert("rotation_euler", index=2, frame=frame)
        return held

    def bind(obj, held, sides=("",)):
        """Weigh *obj* to *held*, smoothly about each elbow."""
        for side in sides:
            for bone in ("upper", "lower"):
                obj.vertex_groups.new(name=bone + side)
        for vertex in obj.data.vertices:
            side = sides[0] if len(sides) == 1 or vertex.co.x >= 0 else sides[1]
            lower = min(max(abs(vertex.co.x) - 0.5, 0.0), 1.0)
            for bone, weight in (("upper", 1.0 - lower), ("lower", lower)):
                if weight:
                    obj.vertex_groups[bone + side].add([vertex.index], weight, "REPLACE")
        modifier = obj.modifiers.new("Armature", "ARMATURE")
        modifier.object = held
        return modifier

    def smooth(obj, levels=2, render=3, name="Subdivision", **settings):
        modifier = obj.modifiers.new(name, "SUBSURF")
        modifier.levels, modifier.render_levels = levels, render
        for setting, value in settings.items():
            setattr(modifier, setting, value)
        return modifier

    def set_of(modifier):
        return {p.identifier: getattr(modifier, p.identifier) for p in modifier.bl_rna.properties if not p.is_readonly and p.identifier != "is_active" and p.type in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM")}

    def subdivisions():
        """``{object: the settings of each Subdivision it wears}``."""
        return {obj.name: [set_of(m) for m in obj.modifiers if m.type == "SUBSURF"] for obj in bpy.context.scene.objects if obj.type == "MESH"}

    def drawn():
        """``{frame: {object: the points it draws}}``."""
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in bpy.context.scene.objects:
                if obj.type == "MESH":
                    seen = obj.evaluated_get(graph)
                    points = np.empty(len(seen.data.vertices) * 3, "f4")
                    seen.data.vertices.foreach_get("co", points)
                    place = np.array(seen.matrix_world)
                    out.setdefault(frame, {})[obj.name] = points.reshape(-1, 3) @ place[:3, :3].T + place[:3, 3]
        return out

    def farthest(of, near):
        tree = KDTree(len(near))
        for index, point in enumerate(near):
            tree.insert(point, index)
        tree.balance()
        return max((tree.find(point)[2] for point in of), default=0.0) if len(near) else math.inf

    def apart(was, now, near=2e-4):
        """``{(frame, object): (points then, points now, how far the farthest is from the nearest of the other)}``."""
        out = {}
        for frame, said in was.items():
            for name, a in said.items():
                b = now[frame].get(name, np.zeros((0, 3)))
                far = max(farthest(a, b), farthest(b, a)) if len(a) and len(b) else math.inf
                if len(a) != len(b) or far > near:
                    out[frame, name] = len(a), len(b), round(far, 5)
        return out

    def there(name):
        """The scene as a file, read as text, and what was said."""
        out, heard = os.path.join(tmp, f"{name}.ma"), Heard()
        logger = logging.getLogger(f"smooth_{name}")
        logger.addHandler(heard)
        logger.propagate = False
        MaStating.save(out, logger=logger)
        return ptk.MaText.load(out), heard.lines

    def shape_of(text, name):
        node = next(node for node in text.nodes.values() if node.name == name and text.is_a(node, "transform"))
        return next(text.nodes[uid] for uid in node.children if text.nodes[uid].type == "mesh" and not text.nodes[uid].values.get("intermediateObject"))

    def shown(text, name):
        """``(displaySmoothMesh, smoothLevel, the level it renders at)`` of the mesh *name* draws."""
        values, shape = ptk.MaEval(text), shape_of(text, name)
        level = int(values.get(shape, "smoothLevel"))
        return int(values.get(shape, "displaySmoothMesh")), level, level if values.get(shape, "useSmoothPreviewForRender") else int(values.get(shape, "renderSmoothLevel"))

    def laps(what, name, near=2e-4, same=True):
        """Both laps of the scene: what it draws is drawn, by the same Subdivisions (*same*); the
        first file, and what was said of it."""
        was, had, cages = drawn(), subdivisions(), {obj.name: len(obj.data.vertices) for obj in bpy.context.scene.objects if obj.type == "MESH"}
        first = None
        for lap in (1, 2):
            text, said = there(f"{name}{lap}")
            if lap == 1:
                check(f"{what}: the write leaves the scene as it was", subdivisions() == had and not apart(was, drawn()), (had, subdivisions()))
                first = text, said
            empty()
            MayaSceneImport().import_scene(os.path.join(tmp, f"{name}{lap}.ma"))
            off = apart(was, drawn(), near)
            check(f"{what}: lap {lap}, everything is drawn as it was, at every frame", not off, off)
            if same:
                now = subdivisions()
                check(f"{what}: lap {lap}, by the same Subdivision", now == had, {n: (had.get(n), now.get(n)) for n in {**had, **now} if had.get(n) != now.get(n)})
                points = {obj.name: len(obj.data.vertices) for obj in bpy.context.scene.objects if obj.type == "MESH"}
                check(f"{what}: lap {lap}, of the same cage", points == cages, (cages, points))
        return first

    # ---- a character: a skin, then a Subdivision ------------------------------------------------
    # Bug, fixed 2026-12-24: it arrived in Maya with no skin, and came home with no point.
    empty()
    body = sheet("body")
    bind(body, arm())
    smooth(body, 2, 3)
    text, said = laps("a skin under a Subdivision", "skin")
    check("a skin under a Subdivision: Maya shows it at its levels", shown(text, "body") == (2, 2, 3), shown(text, "body"))
    check("a skin under a Subdivision: its cage is skinned", [n.type for n in text.nodes.values()].count("skinCluster") == 1 and len(ptk.MaMesh.of(ptk.MaEval(text), shape_of(text, "body")).points) == 15)
    check("a skin under a Subdivision: nothing is told as applied", not any("applied" in line for line in said), said)
    check("a skin under a Subdivision: its limit surface, which Maya does not show, is told", any("Limit Surface" in line and "body" in line for line in said), said)

    # ---- shape keys, creases, materials by face, UVs ----------------------------------------------
    empty()
    face = sheet("face", 3, 3)
    face.shape_key_add(name="Basis")
    for name, at, rows in (("smile", 5, ((1, 0.0), (12, 1.0))), ("frown", 10, ((1, 1.0), (6, 0.2), (12, 0.6)))):
        key = face.shape_key_add(name=name)
        key.points[at].co.z += 0.8
        for frame, value in rows:
            key.value = value
            key.keyframe_insert("value", frame=frame)
    face.data.attributes.new("crease_edge", "FLOAT", "EDGE").data[6].value = 0.6
    face.data.attributes.new("crease_vert", "FLOAT", "POINT").data[9].value = 0.9
    for name in ("skin", "lips"):
        face.data.materials.append(bpy.data.materials.new(name))
    face.data.polygons.foreach_set("material_index", [0, 1, 0, 1, 1, 0, 0, 0, 1])
    smooth(face, 2, 2, boundary_smooth="PRESERVE_CORNERS", uv_smooth="SMOOTH_ALL", use_limit_surface=False)
    text, said = laps("shape keys under a Subdivision", "keys")
    check("shape keys under a Subdivision: of the cage", {n.type for n in text.nodes.values()} >= {"blendShape"} and shown(text, "face") == (2, 2, 2), shown(text, "face"))
    values, shape = ptk.MaEval(text), shape_of(text, "face")
    check("shape keys under a Subdivision: a border that keeps its corners, a map that keeps nothing", [int(values.get(shape, n)) for n in ("osdVertBoundary", "osdFvarBoundary")] == [1, 2])
    check("shape keys under a Subdivision: nothing is said", not said, said)
    face = bpy.data.objects["face"]
    held = [slot.name for slot in face.material_slots], [p.material_index for p in face.data.polygons]
    check("shape keys under a Subdivision: each face wears what it wore", [held[0][i] for i in held[1]] == [("skin", "lips")[i] for i in [0, 1, 0, 1, 1, 0, 0, 0, 1]], held)

    # ---- half a mesh, mirrored --------------------------------------------------------------------
    empty()
    half = sheet("half", 2, 2, at=(0, 0, 0))
    half.data.transform(__import__("mathutils").Matrix.Translation((1, 0, 0)))
    half.modifiers.new("Mirror", "MIRROR")
    bind(half, arm(sides=(".L", ".R")), (".L", ".R"))
    smooth(half, 1, 1)
    was = drawn()
    text, said = there("mirrored")
    check("a mirrored half, then its skin and a Subdivision: the whole cage is skinned", len(ptk.MaMesh.of(ptk.MaEval(text), shape_of(text, "half")).points) == 15 and shown(text, "half") == (2, 1, 1), shown(text, "half"))
    check("a mirrored half: that it is applied is said, and the Subdivision is not", any("Mirror" in line and "applied" in line for line in said) and not any("Subdivision" in line and "applied" in line for line in said), said)
    empty()
    MayaSceneImport().import_scene(os.path.join(tmp, "mirrored.ma"))
    off = apart(was, drawn())
    check("a mirrored half: home, it is drawn as it was, at every frame", not off, off)
    check("a mirrored half: home, under its skin and its Subdivision", [m.type for m in bpy.data.objects["half"].modifiers] == ["ARMATURE", "SUBSURF"], [m.type for m in bpy.data.objects["half"].modifiers])

    # ---- what stands after the skin ----------------------------------------------------------------
    # Bug, fixed 2026-12-24: whatever did, the mesh came with no skin, and home with no point.
    # Posed alike on both sides it is the same: a mirror's own groups are flipped with it.
    AFTER = {
        "MIRROR": (("MIRROR", {}),),
        "SOLIDIFY": (("SOLIDIFY", {"thickness": 0.1}),),
        "Subdivision, then SOLIDIFY": (("SUBSURF", {"levels": 1}), ("SOLIDIFY", {"thickness": 0.1})),
        "Simple Subdivision": (("SUBSURF", {"levels": 1, "subdivision_type": "SIMPLE"}),),
        "BEVEL": (("BEVEL", {"width": 0.05, "limit_method": "NONE"}),),
        "ARRAY": (("ARRAY", {"count": 2, "relative_offset_displace": (0, 1.2, 0)}),),
        "REMESH": (("REMESH", {"mode": "SHARP", "octree_depth": 4, "use_remove_disconnected": False}),),
    }
    for what, worn in AFTER.items():
        empty()
        sides = (".L", ".R") if what == "MIRROR" else ("",)
        coat = sheet("coat", 2, 2)
        coat.data.transform(__import__("mathutils").Matrix.Translation((1, 0, 0)))
        bind(coat, arm(sides=sides), sides)
        for kind, settings in worn:
            modifier = coat.modifiers.new(kind.title(), kind)
            for setting, value in settings.items():
                setattr(modifier, setting, value)
        was = drawn()
        text, said = there("after_" + what.split()[0].lower())
        check(f"{what} after a skin: what plays apart is said", any("coat" in line and worn[-1][0].title() in line for line in said), said)
        empty()
        MayaSceneImport().import_scene(os.path.join(tmp, "after_" + what.split()[0].lower() + ".ma"))
        now = drawn()
        check(f"{what} after a skin: no point is lost", len(was[1]["coat"]) == len(now[1]["coat"]), (len(was[1]["coat"]), len(now[1]["coat"])))
        off = [max(farthest(was[frame]["coat"], now[frame]["coat"]), farthest(now[frame]["coat"], was[frame]["coat"])) for frame in FRAMES]
        moved = max(farthest(was[6]["coat"], was[1]["coat"]), farthest(was[1]["coat"], was[6]["coat"]))
        swung = max(farthest(now[6]["coat"], now[1]["coat"]), farthest(now[1]["coat"], now[6]["coat"]))
        check(f"{what} after a skin: at rest as it was, and moved by its bones", off[0] < 2e-4 and swung > 0.5 * moved, (off, moved, swung))
        if what == "MIRROR":
            check(f"{what} after a skin: as it was at every frame", max(off) < 2e-4, off)
        elif what not in ("ARRAY", "REMESH"):  # a copy swings about its first's bones; and Blender remeshes each pose anew
            check(f"{what} after a skin: near it at every frame", max(off) < 0.35 * moved, (off, moved))

    # ---- a Subdivision its skin stands after ---------------------------------------------------------
    empty()
    dense = sheet("dense", 2, 2)
    bind(dense, arm())
    smooth(dense, 1, 1)
    dense.modifiers.move(1, 0)
    was = drawn()
    text, said = there("before")
    check("a Subdivision ahead of a skin: what it makes is skinned", shown(text, "dense")[0] == 0 and any("Subdivision" in line and "applied" in line for line in said), said)
    empty()
    MayaSceneImport().import_scene(os.path.join(tmp, "before.ma"))
    off = apart(was, drawn())
    check("a Subdivision ahead of a skin: drawn as it was at every frame", not off, off)

    # ---- one mesh of several objects, and what each hides of its own ---------------------------------
    empty()
    ONES = {
        "bare": None,
        "two": dict(levels=2, render=2),
        "two_again": dict(levels=2, render=2),
        "one": dict(levels=1, render=4, name="Smoother", quality=5),
        "hidden": dict(levels=2, render=2, show_viewport=False, show_render=False),
        "hidden_deep": dict(levels=3, render=1, show_viewport=False, show_render=False, use_creases=False),
        "in_render": dict(levels=1, render=2, show_viewport=False),
        "in_view": dict(levels=1, render=2, show_render=False),
        "none": dict(levels=0, render=2),
    }
    data = sheet("bare", 2, 2).data
    for at, (name, settings) in enumerate(ONES.items()):
        obj = bpy.data.objects["bare"] if settings is None else put(bpy.data.objects.new(name, data))
        obj.location.x = 5.0 * at
        if settings is not None:
            smooth(obj, **settings)
    text, said = laps("one mesh under several Subdivisions", "shared")
    says = {name: shown(text, name) for name in ONES}
    check(
        "one mesh under several Subdivisions: each is shown as it is",
        says == {"bare": (0, 2, 2), "two": (2, 2, 2), "two_again": (2, 2, 2), "one": (2, 1, 4), "hidden": (0, 2, 2), "hidden_deep": (0, 3, 1), "in_render": (2, 0, 2), "in_view": (2, 1, 0), "none": (2, 0, 2)},
        says,
    )
    check("one mesh under several Subdivisions: two alike draw one shape", shape_of(text, "two") is shape_of(text, "two_again"))
    check("one mesh under several Subdivisions: and one mesh at home", bpy.data.objects["two"].data == bpy.data.objects["two_again"].data and len(bpy.data.meshes) == 8, len(bpy.data.meshes))

    # ---- something on it, something that shapes it as it plays, and a collection that holds it ----------
    # What stands on a surface stands on what is shown of it, and in Maya on its cage: so a surface
    # something here stands on crosses as it is shown, where no skin bends its cage.
    empty()
    ground = sheet("ground", 4, 4)
    for frame, height in ((1, 0.0), (12, 1.5)):
        ground.location.z = height
        ground.keyframe_insert("location", index=2, frame=frame)
    smooth(ground, 1, 1, use_limit_surface=False)
    pin = put(bpy.data.objects.new("pin", None))
    pin.location = (1.3, 0.3, 2.0)
    pin.constraints.new("SHRINKWRAP").target = ground

    def stands(name):
        out = []
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            out.append(np.array(bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.translation))
        return np.array(out)

    text, said = there("stood_on")
    values = ptk.MaEval(text)
    check("a smooth mesh something stands on: it is the mesh that is shown", shown(text, "ground")[0] == 0 and len(ptk.MaMesh.of(values, shape_of(text, "ground")).points) == 81 and any("Subdivision" in line and "applied" in line for line in said), said)
    check("a smooth mesh something stands on: which it still stands on", any(node.type == "geometryConstraint" for node in text.nodes.values()) and not any("Rig" in line for line in said), said)

    empty()
    skin = sheet("skin", 16, 12, 0.25, rough=0.01)
    bind(skin, arm())
    smooth(skin, 1, 2)
    pin = put(bpy.data.objects.new("pin", None))
    pin.location = (1.0, 0.2, 0.05)
    pin.constraints.new("SHRINKWRAP").target = skin
    at = stands("pin")
    text, said = laps("a skinned smooth mesh something stands on", "stood_on_skin")
    check("a skinned smooth mesh something stands on: it is a cage, held to by what stands on it, which is said", shown(text, "skin") == (2, 1, 2) and any("skin" in line and "stands on it" in line for line in said), said)
    check("a skinned smooth mesh something stands on: which stands live, and at home where it did", any(node.type == "geometryConstraint" for node in text.nodes.values()) and np.abs(stands("pin") - at).max() < 1e-3, np.abs(stands("pin") - at).max())

    empty()
    flag = sheet("flag", 4, 2)
    waved = flag.modifiers.new("Wave", "WAVE")
    waved.height, waved.speed = 0.4, 0.3
    smooth(flag, 1, 2, use_limit_surface=False)
    laps("a Wave under a Subdivision", "waved", near=2e-3)

    empty()
    group = bpy.data.collections.new("prop")
    hero = sheet("hero")
    held = arm()
    bind(hero, held)
    smooth(hero, 1, 2, use_limit_surface=False)
    for obj in (hero, held):
        bpy.context.scene.collection.objects.unlink(obj)
        group.objects.link(obj)
    bpy.context.scene.collection.children.link(group)
    place = put(bpy.data.objects.new("place", None))
    place.instance_type, place.instance_collection, place.location = "COLLECTION", group, (0, 5, 0)

    def every():
        """How many points each mesh the scene draws has, a placed one's too, with their middles."""
        out = []
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            for seen in bpy.context.evaluated_depsgraph_get().object_instances:
                if seen.object.type == "MESH":
                    points = np.array([seen.matrix_world @ vertex.co for vertex in seen.object.data.vertices])
                    out.append((frame, len(points), *(float(round(n, 3)) + 0.0 for n in (*points.min(axis=0), *points.max(axis=0)))))
        return sorted(out)

    was = every()
    text, said = there("placed")
    empty()
    MayaSceneImport().import_scene(os.path.join(tmp, "placed.ma"))
    now = every()
    check("a skinned smooth mesh a collection places again: both are smooth, and stand as they did", [row[:2] for row in was] == [row[:2] for row in now] and np.abs(np.subtract(was, now)).max() < 2e-3, (was, now))

    # ---- a rivet Maya made: it stands on the cage, whatever is shown --------------------------------------
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_rivets.ma.gz"), "rt", encoding="utf-8") as packed:
        words = packed.read()
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_rivets.json.gz"), "rt", encoding="utf-8") as packed:
        truth = json.load(packed)
    marked, count = re.subn(r'(createNode mesh -n "\w+"[^;]*;\n\trename [^\n]*\n)', r'\1\tsetAttr ".dsm" 2;\n\tsetAttr ".lev" 1;\n', words)
    sent = os.path.join(tmp, "rivets.ma")
    with open(sent, "w", encoding="utf-8") as out:
        out.write(marked)
    for lap in (1, 2):
        empty()
        heard = Heard()
        MayaSceneImport().import_scene(sent)
        worn = {obj.name: [m.show_viewport for m in obj.modifiers if m.type == "SUBSURF"] for obj in bpy.context.scene.objects if obj.type == "MESH"}
        check(f"a rivet on a smooth mesh: lap {lap}, its cage is shown, the Subdivision off", count and [False] in worn.values(), (count, worn))
        off = {}
        for frame, said in truth.items():
            bpy.context.scene.frame_set(int(frame))
            for name, wanted in said.items():
                obj = bpy.data.objects.get(name)
                if obj is not None and "." not in name:
                    x, y, z = np.array(obj.matrix_world.translation) * 100.0
                    off[name] = max(off.get(name, 0.0), float(np.abs(np.subtract((x, z, -y), wanted[16:19] or wanted[12:15])).max()))
        check(f"a rivet on a smooth mesh: lap {lap}, each stands where Maya has it", off and max(off.values()) < 2e-3, {name: by for name, by in off.items() if by >= 2e-3})
        sent = os.path.join(tmp, f"rivets{lap}.ma")
        logger = logging.getLogger("smooth_rivets")
        logger.propagate = False
        MaStating.save(sent, logger=logger)
        text = ptk.MaText.load(sent)
        values = ptk.MaEval(text)
        looks = Counter((int(values.get(node, "displaySmoothMesh")), int(values.get(node, "smoothLevel"))) for node in text.nodes.values() if node.type == "mesh" and not values.get(node, "intermediateObject"))
        check(f"a rivet on a smooth mesh: lap {lap}, Maya shows it smooth again", set(looks) == {(2, 1)}, looks)

    # ---- levels keyed as the scene plays -------------------------------------------------------------------
    empty()
    played = smooth(sheet("played"), 2, 2, use_limit_surface=False)
    for frame, level in ((1, 0), (12, 2)):
        played.levels = level
        played.keyframe_insert("levels", frame=frame)
    bpy.context.scene.frame_set(12)
    text, said = there("played")
    check("a Subdivision whose levels are keyed: as at the scene's first frame, whatever frame it is sent from, and said", shown(text, "played") == (2, 0, 2) and any("played.Subdivision.levels" in line and ptk.MaUnread.HELD_AT in line for line in said), (shown(text, "played"), said))

    # ---- hard edges, and what only shades what is shown ------------------------------------------------
    empty()
    crate = sheet("crate", 3, 3)
    crate.data.attributes.new("sharp_edge", "BOOLEAN", "EDGE").data.foreach_set("value", [i % 3 == 0 for i in range(len(crate.data.edges))])
    smooth(crate, 1, 1, use_limit_surface=False)
    flat = sheet("flat", 2, 2, at=(0, 6, 0))
    flat.data.shade_flat()
    smooth(flat, 1, 1, use_limit_surface=False)
    shaded = sheet("shaded", 3, 3, at=(6, 0, 0))
    smooth(shaded, 1, 1, use_limit_surface=False)
    shaded.modifiers.new("Weighted Normal", "WEIGHTED_NORMAL")
    was, had = drawn(), subdivisions()

    def hard():
        """How many edges of what each draws are hard, and how many of its faces flat."""
        graph, out = bpy.context.evaluated_depsgraph_get(), {}
        for obj in bpy.context.scene.objects:
            marks = [obj.evaluated_get(graph).data.attributes.get(name) for name in ("sharp_edge", "sharp_face")]
            out[obj.name] = [sum(value.value for value in mark.data) if mark else 0 for mark in marks]
        return out

    sharp = hard()
    text, said = there("hard")
    check("hard edges stay hard on what Maya shows", [int(ptk.MaEval(text).get(shape_of(text, "crate"), n)) for n in ("useGlobalSmoothDrawType", "smoothDrawType", "propagateEdgeHardness")] == [0, 0, 1])
    check("what only shades it after its Subdivision is left behind, and said", shown(text, "shaded") == (2, 1, 1) and any("Weighted Normal" in line and "shaded" in line and "flat" in line and "crate" not in line for line in said), said)
    empty()
    MayaSceneImport().import_scene(os.path.join(tmp, "hard.ma"))
    check("hard edges: home, drawn as it was, as hard", not apart(was, drawn()) and hard() == sharp and subdivisions() == had, (sharp, hard(), apart(was, drawn()), had, subdivisions()))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}=== ({len(lines) - len(failed)}/{len(lines)})")
sys.stdout.flush()
os._exit(bool(failed))
