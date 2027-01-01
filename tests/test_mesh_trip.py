# coding=utf-8
"""A mesh there and back: its normals, its shape keys with what holds them, and which of its
modifiers count, each as the other app's own.

Run: blender -b --factory-startup --python blendertk/tests/test_mesh_trip.py

Added: 2026-12-21
"""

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


tmp = tempfile.mkdtemp(prefix="btk_mesh_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.edit_utils.components import Components
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_utils import RigUtils

    def empty():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        return bpy.context.scene

    def grid(name, bend=0.4):
        """A bent, uneven sheet, whose normals tell the ways of weighing its faces apart."""
        points = [(x * (1 + 0.3 * y), y, bend * x * x + 0.2 * y * x) for y in range(4) for x in range(4)]
        faces = [(y * 4 + x, y * 4 + x + 1, y * 4 + x + 5, y * 4 + x + 4) for y in range(3) for x in range(3)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(points, [], faces)
        mesh.shade_smooth()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def points(obj):
        """Its points as it plays, in the world."""
        bpy.context.view_layer.update()
        held = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        rows = np.empty(len(held.data.vertices) * 3, "f4")
        held.data.vertices.foreach_get("co", rows)
        place = np.array(held.matrix_world)
        return rows.reshape(-1, 3) @ place[:3, :3].T + place[:3, 3]

    def home(name, span=None):
        """The scene stated, read as text, and landed in an empty scene: the text, what was said."""
        out = os.path.join(tmp, f"{name}.ma")
        stating = MaStating(list(bpy.context.scene.objects), span)
        stating.write(out)
        text = ptk.MaText.load(out)
        empty()
        MayaSceneImport().import_scene(out)
        return text, stating.notices

    def held_mesh(text, name):
        return ptk.MaMesh.of(ptk.MaEval(text), text.find(f"{name}Shape")[0])

    # ---- normals ------------------------------------------------------------------------------
    empty()
    plain, locked, sharp = grid("plain"), grid("locked"), grid("sharp")
    vertices = [loop.vertex_index for loop in locked.data.loops]
    turned = [(0.0, 0.6, 0.8) if v == 5 else corner.vector[:] for v, corner in zip(vertices, locked.data.corner_normals)]
    locked.data.normals_split_custom_set(turned)
    sharp.data.attributes.new("sharp_edge", "BOOLEAN", "EDGE").data[7].value = True
    was = {obj.name: Components.get_surface_check(obj) for obj in (plain, locked, sharp)}
    text, _said = home("normals")
    for name in ("plain", "sharp"):
        mesh = held_mesh(text, name)
        check(f"{name}: Maya is told how Blender weighs its faces, and no normal is locked", (mesh.method, mesh.normals) == (1, []), (mesh.method, mesh.normals[:4]))
    mesh = held_mesh(text, "locked")
    at = [loop.vertex_index for loop in bpy.data.objects["locked"].data.loops]
    check("a normal a person set is locked", {point for point, own in zip(at, mesh.normals) if own} >= {5}, mesh.normals)
    for name, before in was.items():
        obj = bpy.data.objects[name]
        report = Components.compare_surface(obj, before, ptk.SurfaceLimits(normals=0.12))
        check(f"{name}: home, it shades as it did", report.ok, report)
        check(f"{name}: home, its normals are its own only where they were", obj.data.has_custom_normals == (name == "locked"))
        check(f"{name}: home, nothing rides it", "vertexNormalMethod" not in obj.data and "vertexNormalMethod" not in obj)

    # Maya's own way of weighing them, kept through Blender with no word said of it.
    empty()
    scene = ptk.MaText.new()
    shape = scene.make("mesh", "mayaShape", scene.make("transform", "maya"))
    corners = [0, 1, 4, 3, 1, 2, 5, 4]
    ends, soft, sides = ptk.MaParts.edges(corners, [4, 4])
    ptk.MaParts(scene).mesh(shape, [(0, 0, 0), (1, 0, 0), (5, 2, 0), (0, 0, 1), (1, 0, 1), (5, 2, 1)], ends, [True] * len(ends), sides, [4, 4])
    path = scene.write(os.path.join(tmp, "maya.ma"))
    MayaSceneImport().import_scene(path)
    text, _said = home("maya")
    mesh = held_mesh(text, "maya")
    check("a mesh made in Maya returns as it was, none of its normals locked", (mesh.method, mesh.normals) == (3, []), (mesh.method, mesh.normals))

    # ---- shape keys ---------------------------------------------------------------------------
    empty()
    face = grid("face")
    face.shape_key_add(name="Basis")
    for name, way in (("smile", (0, 0, 1)), ("frown", (0, 0, -2)), ("off", (3, 0, 0)), ("whole", (0, 1, 0))):
        key = face.shape_key_add(name=name)
        for point in key.points:
            point.co = [a + b for a, b in zip(point.co, way)]
        key.value = 0.5
    group = face.vertex_groups.new(name="left side")
    for point in range(16):
        if point % 4 < 3:
            group.add([point], (1.0, 0.75, 0.25)[point % 4], "REPLACE")
    keys = face.data.shape_keys.key_blocks
    keys["smile"].vertex_group = keys["frown"].vertex_group = "left side"
    keys["off"].mute = True
    before = points(face).copy()
    text, said = home("keys")
    face = bpy.data.objects["face"]
    keys = face.data.shape_keys.key_blocks
    check("a shape key held to a vertex group, or muted, plays as it did", np.abs(points(face) - before).max() < 1e-5, np.abs(points(face) - before).max())
    check("its group is Maya's own weights, and returns under its name", [keys[name].vertex_group for name in ("smile", "frown", "off", "whole")] == ["left side", "left side", "", ""], [key.vertex_group for key in keys])
    check("once", [group.name for group in face.vertex_groups] == ["left side"], [group.name for group in face.vertex_groups])
    weights = {point: round(face.vertex_groups[0].weight(point), 4) for point in (0, 1, 2)}
    check("with its weights", weights == {0: 1.0, 1: 0.75, 2: 0.25}, weights)
    check("a point it does not hold is not in it", not any(member.group == 0 for member in face.data.vertices[3].groups))
    check("muted is muted, its value kept", (keys["off"].mute, round(keys["off"].value, 4), keys["smile"].mute) == (True, 0.5, False))
    check("and each moves as far as it did, its group apart", abs((keys["smile"].points[3].co - keys["Basis"].points[3].co).length - 1.0) < 1e-5)

    empty()
    clip = grid("clip")
    clip.shape_key_add(name="Basis")
    for name, height in (("up", 1.0), ("over", 3.0)):
        for point in clip.shape_key_add(name=name).points:
            point.co.z += height
    block = clip.data.shape_keys
    block.use_relative = False
    for key in block.key_blocks:
        key.interpolation = "KEY_LINEAR"
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 9
    for frame, time in ((1, 0.0), (9, block.key_blocks[-1].frame)):
        block.eval_time = time
        block.keyframe_insert("eval_time", frame=frame)
    want = {}
    for frame in (1, 4, 9):
        scene.frame_set(frame)
        want[frame] = points(clip).copy()
    text, said = home("absolute", (1, 9))
    clip, off = bpy.data.objects["clip"], {}
    for frame, before in want.items():
        bpy.context.scene.frame_set(frame)
        off[frame] = float(np.abs(points(clip) - before).max())
    check("shape keys that follow one another in time play as they did", ptk.RigVerify.worst(off.values()) < 5e-3, off)
    check("and are said to be applied", any("absolute shape keys" in one for one in said), said)

    # ---- which modifiers count ----------------------------------------------------------------
    empty()
    arm = RigUtils.create_armature("arm")
    (first, *_rest) = RigUtils.add_bone_chain(arm, [(0, 0, 0), (0, 2, 0)], prefix="b")
    for name, viewport, render in (("both", True, True), ("rendered", False, True), ("neither", False, False)):
        obj = grid(name)
        obj.vertex_groups.new(name=first).add(range(16), 1.0, "REPLACE")
        modifier = obj.modifiers.new("Armature", "ARMATURE")
        modifier.object, modifier.show_viewport, modifier.show_render = arm, viewport, render
        thick = grid(f"thick_{name}")
        modifier = thick.modifiers.new("Solidify", "SOLIDIFY")
        modifier.show_viewport, modifier.show_render = viewport, render
    before = {(obj.name, m.name): (m.show_viewport, m.show_render) for obj in bpy.data.objects for m in obj.modifiers}
    out = os.path.join(tmp, "modifiers.ma")
    stating = MaStating(list(bpy.context.scene.objects))
    stating.write(out)
    text = ptk.MaText.load(out)
    skins = {name: held_mesh(text, name).skin for name in ("both", "rendered", "neither")}
    skinned = {name: skin is not None and not ptk.MaDeforms.off(ptk.MaEval(text), skin) for name, skin in skins.items()}
    check("an Armature modifier binds where it is on, in a render too, and is a skin switched off where it is not", None not in skins.values() and skinned == {"both": True, "rendered": True, "neither": False}, skinned)
    counts = [len(held_mesh(text, f"thick_{name}").faces) for name in ("both", "rendered", "neither")]
    check("a modifier is applied where it is on, in a render too", counts[0] == counts[1] > counts[2] == 9, counts)
    check("a hidden one the file holds nothing of is said", any("1 object (thick_neither) leaves behind a modifier that is hidden" in one and "(Solidify)" in one for one in stating.notices), stating.notices)
    after = {(obj.name, m.name): (m.show_viewport, m.show_render) for obj in bpy.data.objects for m in obj.modifiers}
    check("the scene's switches are as they were", after == before, after)

    # Colors past a byte's steps came home cut to them, and a mesh a Build modifier builds up
    # landed as the nothing it is on the first frame (2026-12-23).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    painted = grid("painted")
    corners = len(painted.data.loops)
    fine = np.tile((2.5, 0.123456, 0.0, 1.0), (corners, 1)).astype("f4")
    steps = np.tile((1.0, 0.0, 1.0, 1.0), (corners, 1)).astype("f4")
    painted.data.color_attributes.new("fine", "FLOAT_COLOR", "CORNER").data.foreach_set("color", fine.ravel())
    painted.data.color_attributes.new("steps", "BYTE_COLOR", "CORNER").data.foreach_set("color", steps.ravel())
    risen = grid("risen")
    risen.modifiers.new("Rise", "BUILD").frame_duration = 10
    bpy.context.scene.frame_set(1)
    out = os.path.join(tmp, "painted.ma")
    stating = MaStating.save(out)
    check("a mesh that is built up is whole there, and named", len(held_mesh(ptk.MaText.load(out), "risen").faces) == len(risen.data.polygons) and any("(risen) lands whole" in line for line in stating.notices), stating.notices)
    check("and its modifier is on again", risen.modifiers["Rise"].show_viewport)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(out)
    colors = bpy.data.objects["painted"].data.color_attributes
    back = np.empty(corners * 4, "f4")
    colors["fine"].data.foreach_get("color", back)
    check("colors finer than a byte's, or past 1, come home as they were", colors["fine"].data_type == "FLOAT_COLOR" and np.abs(back - fine.ravel()).max() < 1e-5, (colors["fine"].data_type, back[:4]))
    check("and a byte's as a byte's", colors["steps"].data_type == "BYTE_COLOR", colors["steps"].data_type)
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
