"""blendertk Deformation test: a mesh that deforms by more than an armature or its
shape keys plays in every animated FBX Blender writes, or is named.

Run: blender --background --factory-startup --python blendertk/tests/test_deformation.py

Added: 2026-12-15 (over FBX, the one carrier between Blender and Maya, a mesh under a
wave, a hook or a displace landed frozen with nothing said).
"""

import logging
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
import numpy as np  # noqa: E402 -- after the sibling paths above
import pythontk as ptk  # noqa: E402

from blendertk.anim_utils.deformation import Deformation  # noqa: E402
from blendertk.env_utils.fbx_utils import FbxUtils  # noqa: E402

lines = []
FRAMES = (1, 7, 12, 24)


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


class Said(logging.Handler):
    """What a write logs, each line led by its level."""

    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(f"{record.levelname} {record.getMessage()}")


# ------------------------------------------------------------------- what is built
def empty_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.frame_start, scene.frame_end = 24, 1, 24
    return scene


def keyed(owner, path, first, last, index=-1):
    for frame, value in ((1, first), (24, last)):
        if index < 0:
            setattr(owner, path, value)
        else:
            getattr(owner, path)[index] = value
        owner.keyframe_insert(path, index=index, frame=frame)


def sheet(name, across=0.0):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8, size=2, location=(across, 0, 0))
    obj = bpy.context.active_object
    obj.name = name
    return obj


def empty(name, location=(0, 0, 0)):
    obj = bpy.data.objects.new(name, None)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def displaced(name, across=0.0, rise=1.0):
    obj = sheet(name, across)
    modifier = obj.modifiers.new("Displace", "DISPLACE")
    modifier.mid_level = 0.0
    keyed(modifier, "strength", 0.0, rise)
    return obj


def skinned(obj):
    """*obj* bent by a keyed joint."""
    across = obj.location.x
    rig = bpy.data.objects.new(f"{obj.name}_rig", bpy.data.armatures.new(f"{obj.name}_rig"))
    bpy.context.scene.collection.objects.link(rig)
    rig.location.x = across
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    root, tip = rig.data.edit_bones.new("root"), rig.data.edit_bones.new("tip")
    root.head, root.tail = (-1, 0, 0), (0, 0, 0)
    tip.head, tip.tail, tip.parent = (0, 0, 0), (1, 0, 0), root
    bpy.ops.object.mode_set(mode="OBJECT")
    pose = rig.pose.bones["tip"]
    pose.rotation_mode = "XYZ"
    keyed(pose, "rotation_euler", 0.0, math.radians(60), index=0)
    for bone, side in (("root", lambda x: x <= 0), ("tip", lambda x: x > 0)):
        obj.vertex_groups.new(name=bone).add([v.index for v in obj.data.vertices if side(v.co.x)], 1.0, "REPLACE")
    obj.parent = rig
    obj.matrix_parent_inverse = rig.matrix_world.inverted()
    bpy.context.view_layer.update()
    obj.modifiers.new("Armature", "ARMATURE").object = rig
    return obj


def keys(obj):
    """*obj* with one keyed shape."""
    obj.shape_key_add(name="Basis")
    raised = obj.shape_key_add(name="raised")
    for point in list(raised.data)[:20]:
        point.co.z += 0.7
    keyed(raised, "value", 0.0, 1.0)
    return obj


# --------------------------------------------------------------------- what is read
def points(names):
    """``{(frame, name): the points in world space}`` as the scene evaluates them."""
    scene, out = bpy.context.scene, {}
    now = scene.frame_current
    for frame in FRAMES:
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for name in names:
            evaluated = bpy.data.objects[name].evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            out[frame, name] = np.array([evaluated.matrix_world @ v.co for v in mesh.vertices])
            evaluated.to_mesh_clear()
    scene.frame_set(now)
    return out


def written(path, **opts):
    """What the write of the scene to *path* said of deforming meshes."""
    said, logger = Said(), logging.getLogger(FbxUtils.__module__)
    level = logger.level
    logger.addHandler(said)
    logger.setLevel(logging.INFO)
    scene = bpy.context.scene
    scene.frame_set(scene.frame_current)  # what was just keyed stands at its keys
    try:
        FbxUtils.export(
            path,
            selection_only=False,
            **{"bake_anim": True, "object_types": {"MESH", "EMPTY", "ARMATURE"}, **opts},
        )
    finally:
        logger.removeHandler(said)
        logger.setLevel(level)
    return [line for line in said.lines if "deform" in line.lower()]


def off(path, want):
    """The farthest any point of each mesh landed from *want*, the file read into
    an empty scene."""
    empty_scene()
    FbxUtils.import_fbx(path)
    got = points({name for _frame, name in want})
    return {
        name: float(max(np.abs(got[k] - want[k]).max() for k in want if k[1] == name))
        for name in {n for _f, n in want}
    }


tmp = tempfile.mkdtemp(prefix="btk_deformation_")
try:
    path = os.path.join(tmp, "deformation.fbx")

    # ------------------------------------------------- what curves deform plays
    scene = empty_scene()
    waved = sheet("waved")
    wave = waved.modifiers.new("Wave", "WAVE")
    wave.height, wave.width, wave.narrowness, wave.speed = 0.4, 1.2, 1.5, 0.1
    hooked = sheet("hooked", 4)
    hook = hooked.modifiers.new("Hook", "HOOK")
    hook.object = empty("puller", (4, 0, 0))
    hook.vertex_indices_set(range(20))
    hook.matrix_inverse = hook.object.matrix_world.inverted()
    keyed(hook.object, "location", 0.0, 1.0, index=2)
    latticed = sheet("latticed", 8)
    cage = bpy.data.objects.new("cage", bpy.data.lattices.new("cage"))
    scene.collection.objects.link(cage)
    cage.location, cage.scale = (8, 0, 0), (2, 2, 2)
    latticed.modifiers.new("Lattice", "LATTICE").object = cage
    keyed(cage, "rotation_euler", 0.0, 0.8, index=1)
    displaced("displaced", 12)
    shaped = keys(sheet("shaped", 16))
    shaped.modifiers.new("Subdivision", "SUBSURF").levels = 1
    names = ("waved", "hooked", "latticed", "displaced", "shaped")
    scene.frame_set(5)
    check("each mesh Blender reshapes with the frame is found", set(Deformation.moving()) == set(names), Deformation.moving())
    want = points(names)
    said = written(path)
    check("a write leaves the scene at its frame", scene.frame_current == 5, scene.frame_current)
    check("a mesh the file can be given is no warning", not [s for s in said if s.startswith("WARNING")], said)
    far = off(path, want)
    for name in names:
        check(f"{name}: plays in the FBX as it does in the scene", far[name] < 2e-4, far[name])

    # ------------------------------------------------------ under an armature
    empty_scene()
    skinned(displaced("under", 0, 0.3))
    found = Deformation.moving()
    check("a mover before the armature is sampled without it", found["under"].skinned and not found["under"].why, found)
    armature = bpy.data.objects["under"].modifiers["Armature"]
    want = points(["under"])
    # A skinned mesh is written in its bind pose: the modifiers are in the armature's order.
    said = written(path)
    check("an armature set aside to sample its mesh is shown again", armature.show_viewport and armature.show_render)
    far = off(path, want)
    check("what deforms before an armature plays under it", far["under"] < 1e-3, (far, said))

    # Blender reshapes a mesh only while it shows; the file holds it as it is here.
    empty_scene()
    shown = displaced("shown_later")
    for frame, hidden in ((1, True), (5, False)):
        shown.hide_viewport = shown.hide_render = hidden
        for path_ in ("hide_viewport", "hide_render"):
            shown.keyframe_insert(path_, frame=frame)
    want = {key: value for key, value in points(["shown_later"]).items() if key[0] >= 5}
    said = written(path)
    far = off(path, want)
    check("a mesh hidden as the file is written plays once it shows", far["shown_later"] < 2e-4, (far, said))
    empty_scene()
    shown = displaced("shown_later")
    for frame, hidden in ((1, True), (5, False)):
        shown.hide_viewport = hidden
        shown.keyframe_insert("hide_viewport", frame=frame)
    bpy.context.scene.frame_set(2)
    written(path)
    check("one shown to be sampled is hidden again after", shown.hide_viewport and bpy.context.scene.frame_current == 2)

    # ---------------------------------------------- what holds still is left alone
    empty_scene()
    still = sheet("still")
    still.modifiers.new("Subdivision", "SUBSURF").levels = 1
    skinned(sheet("skin_alone", 4))
    keys(sheet("keys_alone", 8))
    keyed(sheet("mover", 12), "location", 12.0, 14.0, index=0)
    hidden = displaced("switched_off", 16)
    hidden.modifiers[0].show_viewport = hidden.modifiers[0].show_render = False
    check("a still modifier, a skin, shape keys and a move are the file's own", Deformation.moving() == {}, Deformation.moving())

    # ------------------------------------ what no file can state is named, and why
    empty_scene()
    late = skinned(sheet("late"))
    modifier = late.modifiers.new("Displace", "DISPLACE")
    modifier.mid_level = 0.0
    keyed(modifier, "strength", 0.0, 0.5)
    both = skinned(displaced("both", 8, 0.3))  # moved before its armature and after it
    keyed(both.modifiers.new("Late", "DISPLACE"), "strength", 0.0, 0.5)
    still = skinned(displaced("still_after", 12, 0.3))
    still.modifiers.new("Subdivision", "SUBSURF").levels = 1
    built = sheet("built", 4)
    keyed(built.modifiers.new("Build", "BUILD"), "frame_start", 1.0, 1.0)
    built.modifiers["Build"].frame_duration = 24
    warned = " ".join(s for s in written(path) if s.startswith("WARNING"))
    check("a mover after the armature is named with the reason", "late: Displace (DISPLACE) (it deforms after its armature" in warned, warned)
    check("one that moves on both sides of it is named too", "both: " in warned and warned.count("after its armature") == 2, warned)
    check("what only smooths after the armature is no mover", "still_after" not in warned, warned)
    check("what was asked of a copy leaves none", len(bpy.data.objects) == 7 and len(bpy.data.meshes) == 4, (list(bpy.data.objects), list(bpy.data.meshes)))
    check("a mesh whose points change in number is named", "built: Build (BUILD) (its points change in number (" in warned, warned)
    check("every modifier is shown as it was", all(m.show_viewport for o in (late, built) for m in o.modifiers))

    # --------------------------------------------- a still write, and the samples
    empty_scene()
    displaced("displaced")
    written(path, bake_anim=False)
    check("a still write samples nothing", "Deformer" not in ptk.FbxFile.load(path).objects_census())
    moving, sample = Deformation.over(1, 24)
    samples, refused = sample(list(moving))
    held = samples["displaced"]
    check("a sample's time is its frame's, in seconds", math.isclose(held["times"][11], 12 / 24), held["times"][11])
    world = points(["displaced"])[12, "displaced"]
    check("a sample is the mesh's own shape at that frame", np.abs(held["points"][11] - world).max() < 1e-5 and not refused)
    most, Deformation.MOST_VALUES = Deformation.MOST_VALUES, 10
    try:
        samples, refused = sample(list(moving))
    finally:
        Deformation.MOST_VALUES = most
    check("more points than fit in memory are refused, not read", not samples and "more than is sampled" in refused["displaced"], refused)

    # ------------------------------------------- what has no face draws nothing
    # A hose's guide curve was sampled over a whole scene, minutes of it (2026-12-16).
    empty_scene()
    for name, bevel, across in (("guide", 0.0, 0), ("cable", 0.1, 4)):
        curve = bpy.data.curves.new(name, "CURVE")
        curve.dimensions, curve.bevel_depth = "3D", bevel
        curve.splines.new("POLY").points.add(3)
        for index, point in enumerate(curve.splines[0].points):
            point.co = (index, 0, 0, 1)
        obj = bpy.data.objects.new(name, curve)
        obj.location.x = across
        bpy.context.scene.collection.objects.link(obj)
        hook = obj.modifiers.new("Hook", "HOOK")
        hook.object = empty(f"{name}_puller", (across, 0, 0))
        hook.vertex_indices_set([0])
        bpy.context.view_layer.update()
        hook.matrix_inverse = hook.object.matrix_world.inverted() @ obj.matrix_world
        keyed(hook.object, "location", 0.0, 1.0, index=2)
    moving, sample = Deformation.over(1, 24)
    samples, refused = sample(list(moving))
    check("a curve with no surface is not sampled, one with a surface is", list(samples) == ["cable"] and not refused, (list(moving), list(samples), refused))
    want = points(["cable"])
    said = written(path, object_types={"MESH", "EMPTY", "ARMATURE", "OTHER"})
    check("neither is a warning", not [s for s in said if s.startswith("WARNING")] and not any("guide" in s for s in said), said)
    far = off(path, want)
    check("the cable plays as it does in the scene", far["cable"] < 1e-3, far)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
