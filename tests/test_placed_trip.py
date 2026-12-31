# coding=utf-8
"""What a scene draws by more than its objects, there and back: collections an Empty places,
meshes on points, what Geometry Nodes place, objects that share a name, shape keys under a
modifier. Everything the scene draws, at three frames, is what the scene back home draws.

Run: blender -b --factory-startup --python blendertk/tests/test_placed_trip.py

Added: 2026-12-23
"""

import gzip
import json
import logging
import math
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


tmp = tempfile.mkdtemp(prefix="btk_placed_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils.kdtree import KDTree

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 5, 10)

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
        return scene

    def put(obj, group=None):
        (group or bpy.context.scene.collection).objects.link(obj)
        return obj

    def box(name, size=1.0, group=None, at=(0, 0, 0)):
        """A box whose corners tell every turn of it apart."""
        points = [(x * size, y * size * 1.5, z * size * 2) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(points, [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
        obj = put(bpy.data.objects.new(name, mesh), group)
        obj.location = at
        return obj

    def sheet(name, sides=3, group=None):
        points = [(x - 1.0, y - 1.0, 0.2 * x * y) for y in range(sides) for x in range(sides)]
        faces = [(y * sides + x, y * sides + x + 1, (y + 1) * sides + x + 1, (y + 1) * sides + x) for y in range(sides - 1) for x in range(sides - 1)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(points, [], faces)
        return put(bpy.data.objects.new(name, mesh), group)

    def slide(obj, *rows, path="location", index=0):
        for frame, value in rows:
            obj.path_resolve(path)[index] = value
            obj.keyframe_insert(path, index=index, frame=frame)

    def drawn():
        """Every point the scene draws at each frame."""
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            graph, rows = bpy.context.evaluated_depsgraph_get(), [np.zeros((0, 3))]
            for held in graph.object_instances:
                if held.object.type != "MESH":
                    continue
                mesh = held.object.data
                points = np.empty(len(mesh.vertices) * 3, "f4")
                mesh.vertices.foreach_get("co", points)
                place = np.array(held.matrix_world)
                rows.append(points.reshape(-1, 3) @ place[:3, :3].T + place[:3, 3])
            out[frame] = np.concatenate(rows)
        return out

    def apart(was, now, near=2e-4):
        """``{frame: (points then, points now, how far the farthest is from the nearest of the other)}``, where farther than *near*."""

        def farthest(of, near):
            tree = KDTree(len(near))
            for index, point in enumerate(near):
                tree.insert(point, index)
            tree.balance()
            return ptk.RigVerify.worst([0.0, *(tree.find(point)[2] for point in of)]) if len(near) else math.inf

        out = {}
        for frame in FRAMES:
            a, b = was[frame], now[frame]
            if len(a) or len(b):
                far = max(farthest(a, b), farthest(b, a))
                if len(a) != len(b) or far > near:
                    out[frame] = len(a), len(b), round(far, 5)
        return out

    def home(name, **asked):
        """The scene saved whole, read as text, and landed in an empty scene: the text, what was said."""
        out, heard = os.path.join(tmp, f"{name}.ma"), Heard()
        logger = logging.getLogger(f"placed_{name}")
        logger.addHandler(heard)
        logger.propagate = False
        MaStating.save(out, logger=logger, **asked)
        text = ptk.MaText.load(out)
        empty()
        MayaSceneImport().import_scene(out)
        return text, heard.lines

    def trip(name, what, sampled=False, **asked):
        """*sampled*: played by a few shapes near enough of its own, as near as the writer says (``MaStating.NEAR``)."""
        was = drawn()
        near = {"near": MaStating.NEAR * float(np.linalg.norm(np.ptp(np.array([tuple(point) for point in was[FRAMES[0]]]), axis=0)))} if sampled else {}
        bpy.context.scene.frame_set(FRAMES[1])
        before = sorted((o.name, len(o.modifiers), o.type) for o in bpy.data.objects), len(bpy.data.meshes), len(bpy.data.node_groups)
        out = os.path.join(tmp, f"{name}_again.ma")
        MaStating.save(out)
        after = sorted((o.name, len(o.modifiers), o.type) for o in bpy.data.objects), len(bpy.data.meshes), len(bpy.data.node_groups)
        check(f"{what}: the write leaves the scene as it was", before == after and all(not v for v in apart(was, drawn()).values()), (before, after))
        text, said = home(name, **asked)
        off = apart(was, drawn(), **near)
        check(f"{what}: home, everything drawn is drawn there, at every frame", not off, off)
        return text, said

    def kinds(text, *names):
        return {name: sum(node.type == name for node in text.nodes.values()) for name in names}

    # ---- a collection an Empty places -------------------------------------------------------
    def library(scene, linked):
        """A box, a light, an Empty and a mesh its armature turns as the scene plays."""
        lib = bpy.data.collections.new("prop")
        if linked:
            scene.collection.children.link(lib)
        paint = bpy.data.materials.new("paint")
        CoreUtils.node_tree_of(paint, create=True).nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.8, 0.1, 0.05, 1.0)
        box("crate", group=lib, at=(0, 3, 0)).data.materials.append(paint)
        lamp = put(bpy.data.objects.new("lamp", bpy.data.lights.new("lamp", "POINT")), lib)
        lamp.data.energy, lamp.location = 500.0, (0, 0, 3)
        mark = put(bpy.data.objects.new("mark", None), lib)
        mark.empty_display_type = "SPHERE"
        arm = put(bpy.data.objects.new("rig", bpy.data.armatures.new("rig")), lib if linked else None)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        bone = arm.data.edit_bones.new("root")
        bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        if not linked:
            scene.collection.objects.unlink(arm)
            lib.objects.link(arm)
        skin = box("skinned", group=lib, at=(4, 0, 0))
        skin.vertex_groups.new(name="root").add(range(8), 1.0, "REPLACE")
        skin.modifiers.new("Armature", "ARMATURE").object = arm
        pose = arm.pose.bones["root"]
        pose.rotation_mode = "XYZ"
        for frame, turn in ((1, 0.0), (10, 90.0)):
            pose.rotation_euler = (0, 0, math.radians(turn))
            pose.keyframe_insert("rotation_euler", frame=frame)
        for index, at in enumerate(((10, 0, 0), (0, 20, 0))):
            shown = put(bpy.data.objects.new(f"shown{index}", None))
            shown.instance_type, shown.instance_collection = "COLLECTION", lib
            shown.location, shown.rotation_euler = at, (0, 0, math.radians(30.0 * index))
        slide(bpy.data.objects["shown1"], (1, 0.0), (10, 5.0))
        return lib

    for linked in (True, False):
        where = "left out of the view" if linked else "in no scene"
        scene = empty()
        library(scene, linked)
        if linked:
            bpy.context.view_layer.layer_collection.children["prop"].exclude = True
        text, said = trip(f"collection_{linked}", f"a collection {where}, placed twice")
        lights = [o for o in bpy.context.scene.objects if o.type == "LIGHT"]
        want = 3 if linked else 2  # its own beside the two placed
        check(f"a collection {where}: its light lights each place", len(lights) == want and all(abs(o.data.energy - 500.0) < 0.5 for o in lights), [(o.name, o.data.energy) for o in lights])
        crates = [o for o in bpy.context.scene.objects if o.type == "MESH" and "crate" in o.name]
        worn = {round(o.active_material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value[0], 3) if o.active_material else None for o in crates}
        check(f"a collection {where}: what it wears is worn in each place", len(crates) == want and worn == {0.8}, worn)
        marks = [o.empty_display_type for o in bpy.context.scene.objects if o.type == "EMPTY" and "mark" in o.name]
        check(f"a collection {where}: an Empty that marks a place marks each", marks == ["SPHERE"] * want, marks)
        if linked:
            check("one skin deforms the mesh and what shows it: one shape draws all", kinds(text, "skinCluster", "blendShape") == {"skinCluster": 1, "blendShape": 0}, kinds(text, "skinCluster", "blendShape"))
            worn = sorted((o.name, m.type) for o in bpy.context.scene.objects if "skinned" in o.name for m in o.modifiers)
            check("and home, one is bent and the others show it, live", worn == [("shown0_skinned", "NODES"), ("shown1_skinned", "NODES"), ("skinned", "ARMATURE")], worn)
            was = drawn()
            out = os.path.join(tmp, "round.ma")
            MaStating.save(out)
            again = ptk.MaText.load(out)
            check("and out again it is one shape in three places", kinds(again, "mesh", "skinCluster", "blendShape") == kinds(text, "mesh", "skinCluster", "blendShape"), kinds(again, "mesh", "skinCluster", "blendShape"))
            empty()
            MayaSceneImport().import_scene(out)
            off = apart(was, drawn())
            check("and home a second time, drawn as it was", not off, off)
        text, said = home(f"unlit_{linked}", lights=False)
        check(f"a collection {where}: no light is stated where none is asked for", not any(text.is_a(node, "light") for node in text.nodes.values()))

    # ---- a Maya scene: a skinned mesh and one a lattice bends, each drawn a second time ------
    # Maya's own points of each at three frames (``ma_instances.json``), in its centimeters, Y up.
    fixtures = os.path.join(ROOT, "pythontk", "tests", "fixtures")
    path = os.path.join(tmp, "instances.ma")
    with gzip.open(os.path.join(fixtures, "ma_instances.ma.gz")) as packed, open(path, "wb") as out:
        out.write(packed.read())
    with gzip.open(os.path.join(fixtures, "ma_instances.json.gz")) as packed:
        told = json.load(packed)
    for turn in ("from Maya", "from Maya, out and back"):
        empty()
        MayaSceneImport().import_scene(path)
        off = {}
        for frame, rows in told.items():
            bpy.context.scene.frame_set(int(frame))
            graph = bpy.context.evaluated_depsgraph_get()
            for name, points in rows.items():
                seen = bpy.data.objects[name].evaluated_get(graph)
                mesh = seen.to_mesh()
                place, want = np.array(seen.matrix_world), np.array(points) * 0.01
                now = np.array([v.co[:] for v in mesh.vertices]) @ place[:3, :3].T + place[:3, 3]
                far = np.abs(now - np.stack((want[:, 0], -want[:, 2], want[:, 1]), 1)).max()
                if not far <= 2e-6:
                    off[frame, name] = float(far)
        check(f"{turn}: each place of a deformed mesh draws the points Maya draws there", not off, off)
        worn = {name: bpy.data.objects[name].active_material.name for name in ("arm", "armB", "ball", "ballB")}
        check(f"{turn}: each place wears its own material", worn == {"arm": "red", "armB": "blue", "ball": "red", "ballB": "red"}, worn)
        path = os.path.join(tmp, "instances_home.ma")
        MaStating.save(path)

    # ---- meshes on the points and faces of another ------------------------------------------
    for how in ("VERTS", "FACES"):
        empty()
        points = sheet("points")
        child = box("child", 0.3)
        child.parent = points
        points.instance_type = how
        slide(points, (1, 0.0), (10, 2.0))
        trip(f"on_{how.lower()}", f"a mesh on the {how.lower()} of another")

    # ---- what Geometry Nodes place ------------------------------------------------------------
    scene = empty()
    base = sheet("scatter")
    base.data.materials.append(bpy.data.materials.new("ground"))
    green = bpy.data.materials.new("green")
    tree = bpy.data.node_groups.new("scatter", "GeometryNodeTree")
    for way in ("INPUT", "OUTPUT"):
        tree.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
    start, end, place, cube, paint, join = (
        tree.nodes.new(kind)
        for kind in ("NodeGroupInput", "NodeGroupOutput", "GeometryNodeInstanceOnPoints", "GeometryNodeMeshCube", "GeometryNodeSetMaterial", "GeometryNodeJoinGeometry")
    )
    cube.inputs["Size"].default_value = (0.2, 0.3, 0.4)
    paint.inputs["Material"].default_value = green
    for a, b in ((start.outputs[0], place.inputs["Points"]), (cube.outputs[0], paint.inputs[0]), (paint.outputs[0], place.inputs["Instance"]), (place.outputs[0], join.inputs[0]), (start.outputs[0], join.inputs[0]), (join.outputs[0], end.inputs[0])):
        tree.links.new(a, b)
    base.modifiers.new("Scatter", "NODES").node_group = tree
    slide(place.inputs["Scale"], (1, 1.0), (10, 2.0), path="default_value")
    text, said = trip("nodes", "what Geometry Nodes place")
    worn = {slot.material.name for o in bpy.context.scene.objects if o.type == "MESH" for slot in o.material_slots if slot.material}
    check("what Geometry Nodes place: and wears what the nodes gave it", worn == {"ground", "green"}, worn)
    check("what Geometry Nodes place: the log names what is applied, and nothing the write added", any("Scatter" in line for line in said) and not any("realized" in line for line in said), said)

    # ---- objects that share a name --------------------------------------------------------------
    for index, name in enumerate(("one", "two")):
        empty()
        held = box("Cube", 1.0 + index)
        slide(held, (1, 5.0 * index), (10, 5.0 * index + 4.0))
        held["note"] = name
        lamp = put(bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT")))
        lamp.data.energy = 100.0 * (index + 1)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tmp, f"{name}.blend"))
    scene = empty()
    for name in ("one", "two"):
        with bpy.data.libraries.load(os.path.join(tmp, f"{name}.blend"), link=True) as (_there, here):
            here.objects = ["Cube", "Lamp"]
        for obj in here.objects:
            put(obj)
    mine = box("Cube", 3.0)
    slide(mine, (1, -5.0), (10, -9.0))
    mine["note"] = "mine"
    mine.hide_viewport = mine.hide_render = True
    was = drawn()
    text, said = home("shared")
    off = apart(was, drawn())
    check("three objects of one name: each stands and plays as its own", not off, off)
    now = {o.get("note"): (o.hide_viewport or o.hide_get(), round(o.dimensions.x, 3)) for o in bpy.context.scene.objects if o.type == "MESH"}
    check("three objects of one name: each says its own, and one alone is hidden", now == {"one": (False, 1.0), "two": (False, 2.0), "mine": (True, 3.0)}, now)
    lit = sorted(round(o.data.energy) for o in bpy.context.scene.objects if o.type == "LIGHT")
    check("two lights of one name: each lights as its own", lit == [100, 200], lit)

    # ---- shape keys under a modifier -------------------------------------------------------------
    def keyed(name, kind, **settings):
        obj = sheet(name)
        obj.shape_key_add(name="Basis")
        smile, open_ = (obj.shape_key_add(name=key) for key in ("Smile", "Open"))
        smile.points[4].co.z += 1.0
        open_.points[8].co = open_.points[8].co * 1.5
        open_.vertex_group = obj.vertex_groups.new(name="held").name
        obj.vertex_groups["held"].add([8], 0.5, "REPLACE")
        for key, rows in ((smile, ((1, 0.0), (10, 1.0))), (open_, ((1, 0.8), (5, 0.1), (10, 0.6)))):
            for frame, value in rows:
                key.value = value
                key.keyframe_insert("value", frame=frame)
        modifier = obj.modifiers.new("Shaper", kind)
        for setting, value in settings.items():
            setattr(modifier, setting, value)
        return obj

    for kind, settings in (("SUBSURF", {"levels": 2}), ("ARRAY", {"count": 3}), ("MIRROR", {"use_axis": (False, False, True), "use_mirror_merge": False})):
        empty()
        keyed("face", kind, **settings)
        text, said = trip(f"keys_{kind.lower()}", f"shape keys under a {kind.title()}")
        [face] = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        keys = face.data.shape_keys
        check(f"shape keys under a {kind.title()}: both are keys still, by name", keys is not None and [k.name for k in keys.key_blocks[1:]] == ["Smile", "Open"], keys and [k.name for k in keys.key_blocks])
        from blendertk.anim_utils._anim_utils import AnimUtils

        counts = {fc.data_path: len(fc.keyframe_points) for fc in AnimUtils.get_fcurves([keys])} if keys else {}
        check(f"shape keys under a {kind.title()}: played by the keys they were given", sorted(counts.values()) == [2, 3], counts)

    empty()
    keyed("slab", "SOLIDIFY", thickness=0.3)
    text, said = trip("keys_solidify", "shape keys a Solidify thickens", sampled=True)
    check("shape keys a Solidify thickens are no sum of it: applied, and said", any("shape keys" in line and "Shaper" in line for line in said), said)

    empty()
    waved = keyed("flag", "WAVE", height=0.4, speed=0.5, use_x=False)
    text, said = trip("keys_wave", "shape keys on a mesh a Wave moves up and down")
except Exception:  # noqa: BLE001
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - len(failed)}/{len(lines)})")
sys.stdout.flush()
os._exit(bool(failed))
