"""blendertk lattices test (``_lattices.py``): Maya's ``ffd`` made as a Blender lattice, and
Blender's Lattice stated as an ``ffd``, each bending as it did and coming back as it was.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_lattices.py

Added: 2026-12-21. Maya's truth is ``pythontk/tests/fixtures/ma_lattice.json``.
"""

import gzip
import json
import logging
import os
import random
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

from blendertk.env_utils.ma_file._own_moves import OwnMoves  # noqa: E402
from blendertk.env_utils.ma_file.ma_stating import MaStating  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.node_utils._node_utils import NodeUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_lattices_")
LINEAR, SPLINE, CARDINAL, ROUND = "KEY_LINEAR", "KEY_BSPLINE", "KEY_CARDINAL", "KEY_CATMULL_ROM"


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def drawn(name, frame):
    """Where *name*'s points show, in Maya's axes and centimeters."""
    bpy.context.scene.frame_set(frame)
    obj = bpy.data.objects[name]
    held = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    at = np.array([v.co for v in held.data.vertices], "f8")
    place = np.array(obj.matrix_world, "f8")
    return (at @ place[:3, :3].T + place[:3, 3])[:, [0, 2, 1]] * (100.0, 100.0, -100.0)


def stated(path, name, frame):
    """Where the file at *path* puts the points of the mesh *name*, by its last ``ffd``."""
    scene = ptk.MaText.load(path)
    values = ptk.MaEval(scene)
    values.go(frame)
    node = {held.name: held for held in scene.nodes.values()}
    step = values.source(node[f"{name}Shape"], "inMesh")[0]
    held = ptk.MaLattice.of(values, step)
    at = values.world(node[name])
    lattice, rest = (values.world(scene.nodes[shape.parents[0]]) for shape in (held.lattice, held.base))
    points = ptk.MaMesh.of(values, node[f"{name}ShapeOrig"]).points
    return np.array([held.deform(ptk.MaMatrix.point(p, at), lattice, rest) for p in points])


def kinds(path):
    """``{name: type}`` of what the file at *path* holds of a scene's own."""
    held = ("transform", "mesh", "lattice", "baseLattice", "ffd", "animCurveTA", "animCurveTL", "animCurveTU")
    scene = ptk.MaText.load(path)
    return {n.name: n.type for n in scene.nodes.values() if n.type in held and n.name not in ("persp", "top", "front", "side")}


def land(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport(log_level="WARNING").import_payload(path, scene_settings=True)


def write(name):
    path = os.path.join(tmp, f"{name}.ma")
    said = MaStating(list(bpy.context.scene.objects), span=(1, 10))
    said.write(path)
    return path, said


def cube(name, x, size=1.0, cuts=3):
    bpy.ops.mesh.primitive_cube_add(size=size, location=(x, 0, 0))
    obj = bpy.context.object
    obj.name = obj.data.name = name
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.subdivide(number_cuts=cuts)
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj


def lattice(name, x, count, keys, size=1.2, move=0.1):
    """A Lattice sized since an object held it, as the UI makes one."""
    obj = bpy.data.objects.new(name, bpy.data.lattices.new(name))
    bpy.context.scene.collection.objects.link(obj)
    data = obj.data
    for names, values in ((ptk.LatticeKeys.COUNTS, count), (ptk.LatticeKeys.KINDS, keys)):
        for prop, value in zip(names, values):
            setattr(data, prop, value)
    obj.location, obj.scale = (x, 0, 0), (size,) * 3
    for point in data.points:
        point.co_deform = [v + random.uniform(-move, move) for v in point.co_deform]
    return obj


def bend(obj, by, name="Lattice"):
    modifier = obj.modifiers.new(name, "LATTICE")
    modifier.object = by
    return modifier


def held(name):
    """What a Lattice object is, by what a person sees of it."""
    obj = bpy.data.objects[name]
    at, data = NodeUtils.lattice_cube(obj), obj.data
    points = (np.array([p.co_deform for p in data.points]) - at[:3, 3]) / np.diag(at)[:3]
    size = np.array(obj.matrix_world.to_scale()) * np.diag(at)[:3]
    names = (*ptk.LatticeKeys.COUNTS, *ptk.LatticeKeys.KINDS)
    return [getattr(data, prop) for prop in names], np.vstack((points, size, obj.location, obj.matrix_world.to_scale())), dict(data.items()), sorted(obj.keys())


try:
    # ---- Maya's, made here and stated again -------------------------------------------------------
    source = os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_lattice.ma")
    with open(source.replace(".ma", ".json"), encoding="utf-8") as handle:
        truth = json.load(handle)
    land(source)
    cases = ("soft", "lean", "puff", "wave", "spill", "spread", "fade")
    for name in cases:
        off = ptk.RigVerify.worst(np.abs(drawn(name, frame) - np.array(truth[f"{name}@{frame}"])).max() for frame in (1, 10))
        check(f"{name} bends here as in Maya", off < 1e-3, off)
    worn = {name: bpy.data.objects[name].modifiers[0].type for name in cases}
    check("one that bends by its cells alone is Blender's own Lattice, any other a cage", [worn[n] for n in cases] == ["LATTICE"] * 2 + ["NODES"] * 5, worn)
    path, _said = write("maya_back")
    check("stated again, every node of it is as it was", kinds(path) == kinds(source), set(kinds(path).items()) ^ set(kinds(source).items()))
    off = {f"{name}@{frame}": np.abs(stated(path, name, frame) - np.array(truth[f"{name}@{frame}"])).max() for name in cases for frame in (1, 10)}
    check("and bends as it did", ptk.RigVerify.worst(off.values()) < 1e-3, off)

    # ---- Blender's, stated and made again ------------------------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    random.seed(3)
    bend(cube("plain", 0), lattice("plain_by", 0, (2, 2, 2), (SPLINE,) * 3))
    bend(cube("mixed", 3), lattice("mixed_by", 3, (2, 3, 2), (CARDINAL, LINEAR, ROUND)))
    bend(cube("curved", 6), lattice("curved_by", 6, (3, 2, 2), (SPLINE, SPLINE, LINEAR)))
    bend(cube("wide", 9, 2.0), lattice("wide_by", 9, (3, 3, 3), (LINEAR,) * 3))  # it reaches past its lattice
    slides = lattice("slides_by", 12, (3, 2, 2), (LINEAR,) * 3, 2.0)
    modifier = bend(cube("slides", 12), slides, "squash")
    for frame, at in ((1, -0.2), (10, 0.3)):
        slides.location.z, modifier.strength = at, 0.5 - at
        slides.keyframe_insert("location", index=2, frame=frame)
        modifier.keyframe_insert("strength", frame=frame)
    both = lattice("both_by", 15, (2, 2, 2), (LINEAR,) * 3, 4.0, 0.3)
    for i in range(2):
        bend(cube(f"both{i}", 14.4 + 1.2 * i), both)
    keyed = cube("keyed", 18)
    keyed.shape_key_add(name="Basis")
    up = keyed.shape_key_add(name="up")
    for point in up.data:
        point.co.z += 0.3 * point.co.x
    up.value = 0.7
    bend(keyed, lattice("keyed_by", 18, (3, 3, 3), (LINEAR,) * 3, 2.0))
    lattice("lone", 21, (3, 2, 4), (SPLINE, LINEAR, CARDINAL))
    part = lattice("part_by", 24, (3, 3, 3), (LINEAR,) * 3)
    hook = part.modifiers.new("Hook", "HOOK")
    hook.object = bpy.data.objects.new("pull", None)
    bpy.context.scene.collection.objects.link(hook.object)
    hook.vertex_indices_set([0, 1])
    bend(cube("part", 24), part)  # hooked in part: a cluster on its points
    eased = lattice("eased_by", 27, (2, 2, 2), (LINEAR,) * 3)
    weighed = eased.vertex_groups.new(name="soft")
    weighed.add([4, 5], 0.4, "REPLACE")
    weighed.add([6, 7], 1.0, "REPLACE")
    hook = eased.modifiers.new("Hook", "HOOK")
    hook.object, hook.vertex_group = bpy.data.objects.new("ease", None), "soft"
    bpy.context.scene.collection.objects.link(hook.object)
    hook.vertex_indices_set(range(4, 8))
    for frame, at in ((1, 0.0), (10, 0.5)):  # by its vertex group: a cluster's weights
        hook.object.location.x = at
        hook.object.keyframe_insert("location", index=0, frame=frame)
    bend(cube("eased", 27), eased)
    fades = lattice("fades_by", 30, (3, 3, 3), (LINEAR,) * 3)
    hook = fades.modifiers.new("Hook", "HOOK")
    hook.object, hook.falloff_type, hook.falloff_radius = bpy.data.objects.new("fade", None), "SMOOTH", 40.0
    bpy.context.scene.collection.objects.link(hook.object)
    hook.vertex_indices_set([0, 1])
    bend(cube("fades", 30), fades)  # with a falloff: no cluster is
    rounded = lattice("rounded_by", 33, (3, 3, 3), (SPLINE,) * 3)
    for frame, at in ((1, 0.0), (10, 0.4)):  # each point of the ffd that bends so would play: thousands
        rounded.data.points[25].co_deform[2] = 0.5 + at
        rounded.data.points[25].keyframe_insert("co_deform", index=2, frame=frame)
    bend(cube("rounded", 33), rounded)
    bpy.context.view_layer.update()
    meshes = [obj.name for obj in bpy.context.scene.objects if obj.type == "MESH"]
    by = [obj.name for obj in bpy.context.scene.objects if obj.type == "LATTICE"]
    here = {(name, frame): drawn(name, frame) for name in meshes for frame in (1, 5, 10)}
    bpy.context.scene.frame_set(1)  # what plays and lands still is held at the scene's first frame
    was = {name: held(name) for name in by}
    bpy.context.scene.frame_set(10)
    path, said = write("blender_sent")
    types = kinds(path)
    check("each is one live ffd, two meshes one shares", sorted(types.values()).count("ffd") == 9, [n for n, k in types.items() if k == "ffd"])
    for name, within in (("plain", 1e-3), ("mixed", 1e-3), ("curved", 0.2), ("wide", 1e-3), ("slides", 1e-3), ("both1", 1e-3)):
        off = ptk.RigVerify.worst(np.abs(stated(path, name, frame) - here[name, frame]).max() for frame in (1, 5, 10)) if name != "both1" else 0.0
        check(f"{name} bends in Maya as here", off < within, off)
    applied = [line for line in said.notices if "fades" in line]
    why = "2 lattices (fades_by, rounded_by) land still", "a hook that fades", "keys on its points, kept where its Interpolation is Linear"
    check("one told near its curve says so, and those the file has nothing for that they are applied, and why", any("curved_by" in line for line in said.notices) and len(applied) == 2 and all(word in applied[0] for word in why) and "(fades, rounded)" in applied[1] and "applied (Lattice)" in applied[1] and len(said.notices) == 3, said.notices)
    check("and no point of theirs is keyed", not [name for name, kind in types.items() if kind.startswith("animCurve") and name.startswith("rounded_by")], len(types))
    land(path)
    for name in meshes:
        off = ptk.RigVerify.worst(np.abs(drawn(name, frame) - here[name, frame]).max() for frame in (1, 5, 10))
        check(f"{name} is back as it was", off < 2e-3, off)
    bpy.context.scene.frame_set(1)
    for name in by:
        now, before = held(name), was[name]
        same = now[0] == before[0] and np.abs(now[1] - before[1]).max() < 1e-4 and now[2:] == before[2:]
        check(f"{name} is back, the Lattice it was", same, (now, before))
    squash = bpy.data.objects["slides"].modifiers
    check("its modifier has its name and its keys", [m.name for m in squash] == ["squash"] and bpy.data.objects["slides"].animation_data is not None)

    # ---- one before the skin of a mesh its own object moves too -----------------------------------
    # The mesh stands where its object does until its skin, so the file can say the bend; it was
    # applied, as of a mesh its skin alone places. Added: 2026-12-23.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    moved = cube("moved", 0)
    data = bpy.data.armatures.new("arm")
    arm = bpy.data.objects.new("arm", data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    data.edit_bones.new("bone").tail = (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    moved.vertex_groups.new(name="bone").add(range(len(moved.data.vertices)), 1.0, "REPLACE")
    bend(moved, lattice("moved_by", 0, (2, 2, 2), (LINEAR,) * 3, 3.0, 0.3))
    moved.modifiers.new("Armature", "ARMATURE").object = arm
    OwnMoves.wear(moved)
    OwnMoves.stand(moved, np.eye(4), None, np.eye(4))
    turned = arm.pose.bones["bone"]
    turned.rotation_mode = "XYZ"
    for frame, at, turn in ((1, 0.0, 0.0), (10, 0.4, 0.6)):
        moved.location.x, turned.rotation_euler.x = at, turn
        moved.keyframe_insert("location", index=0, frame=frame)
        turned.keyframe_insert("rotation_euler", index=0, frame=frame)
    here = {frame: drawn("moved", frame) for frame in (1, 5, 10)}
    path, said = write("moved_sent")
    check("a bend before the skin of a mesh its object moves too is told as one", "ffd" in kinds(path).values() and not any("applied" in line for line in said.notices), said.notices)
    land(path)
    off = ptk.RigVerify.worst(np.abs(drawn("moved", frame) - here[frame]).max() for frame in here)
    check("and the mesh is back as it was", off < 2e-3, off)

    # ---- what moves a lattice's points and has no like here -----------------------------------------
    # Bug, fixed 2026-12-29: a cluster refused there was left out, and nothing said.
    class Heard(logging.Handler):
        def emit(self, record):
            heard.append(record.getMessage())

    heard = []
    MayaSceneImport().logger.addHandler(Heard())
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_lattice_points.ma.gz"), "rb") as packed:
        ma = ptk.MaText.parse(packed.read())
    for shear, words in ((0.0, []), (0.4, ["1 lattice (grouped_ffdLattice) arrives without what only Maya works out moves of its points (cluster: shear on its handle)."])):
        ma.put(ma.find("grouped_clHandle")[0], "shearXY", shear)
        path = ma.write(os.path.join(tmp, "points.ma"))
        del heard[:]
        land(path)
        said = [line for line in heard if "lattice" in line]
        check(f"what moves a lattice's points is {'named' if words else 'here'}{' where it is not here' if words else ''}", said == words, heard)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
