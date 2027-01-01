"""blendertk bone shape test: the custom shape a bone is drawn by, and a mesh's loose edges, are
curves of the ``.ma`` that run where Blender draws them, and are back as they were, twice.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_widgets.py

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
from mathutils import Euler, Matrix, Vector  # noqa: E402

from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.rig_utils._rig_utils import RigUtils  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_widgets_")


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def add(name, data, to=None):
    obj = bpy.data.objects.new(name, data)
    (to or bpy.context.scene.collection).objects.link(obj)
    return obj


def write(name):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path)
    return path


def land(path):
    fresh()
    MayaSceneImport(log_level="WARNING").import_scene(path, use_cache=False, reduce_keys=False, scene_settings=True)
    bpy.context.view_layer.update()


def drawn(rig):
    """``{bone: the points its shape is drawn at, in the world}``, in centimeters, Y up."""
    out = {}
    for pose in rig.pose.bones:
        shape = pose.custom_shape
        if shape is None:
            continue
        data = shape.data
        points = [v.co for v in data.vertices] if hasattr(data, "vertices") else [p.co.to_3d() for line in data.splines for p in (line.bezier_points if line.type == "BEZIER" else line.points)]
        size = Vector(pose.custom_shape_scale_xyz) * (pose.bone.length if pose.use_custom_shape_bone_size else 1.0)
        stands = (pose.custom_shape_transform or pose).matrix
        at = rig.matrix_world @ stands @ Matrix.LocRotScale(pose.custom_shape_translation, pose.custom_shape_rotation_euler, size)
        out[pose.name] = np.array([(100 * p.x, 100 * p.z, -100 * p.y) for p in (at @ p for p in points)])
    return out


def stated(path):
    """``({joint: the points of its curves, in the world}, {node: its type}, {joint: its Draw Style})``."""
    text = ptk.MaText.load(path)
    values, out, styles = ptk.MaEval(text), {}, {}
    for joint in (n for n in text.nodes.values() if n.type == "joint"):
        styles[joint.name] = int(values.get(joint, "drawStyle") or 0)
        rows = [p[:3] for shape in ptk.MaMesh.under(values, joint) if text.is_a(shape, "nurbsCurve") for p in ptk.MaCurveShape.of(values, shape).points]
        if rows:
            out[joint.name] = np.array([ptk.MaMatrix.point(p, values.world(joint)) for p in rows])
    return out, {n.name: n.type for n in text.nodes.values() if text.is_a(n, "transform")}, styles


def one_way(a, b, near=1e-3):
    """Whether every point of *a* is one of *b*."""
    return all(np.linalg.norm(b - p, axis=1).min() < near for p in a)


def net(mesh):
    at = [tuple(round(v, 4) for v in p.co) for p in mesh.vertices]
    return sorted(at), sorted(tuple(sorted((at[a], at[b]))) for a, b in (e.vertices for e in mesh.edges))


def close(a, b):
    return sorted(a) == sorted(b) and all(len(a[k]) == len(b[k]) and np.abs(a[k] - b[k]).max() < 1e-3 for k in a)


SET = ("custom_shape_scale_xyz", "custom_shape_translation", "custom_shape_rotation_euler", "use_custom_shape_bone_size", "custom_shape_wire_width")


def held(rig):
    def plain(value):
        return [round(v, 5) for v in value] if hasattr(value, "__len__") else value

    return {
        pose.name: (pose.custom_shape and pose.custom_shape.name, pose.custom_shape_transform and pose.custom_shape_transform.name, *(plain(getattr(pose, name)) for name in SET), sorted({*pose.keys(), *pose.bone.keys()}))
        for pose in rig.pose.bones
    }


try:
    # ---- a rig made in Blender --------------------------------------------------------------------
    fresh()
    kept = bpy.data.collections.new("widgets")
    bpy.context.scene.collection.children.link(kept)
    ring = bpy.data.curves.new("WGT-ring", "CURVE")
    ring.dimensions = "3D"
    line = ring.splines.new("POLY")
    line.points.add(7)
    for i, point in enumerate(line.points):
        point.co = (math.cos(i * math.pi / 4), 0.1 * i, math.sin(i * math.pi / 4), 1)
    line.use_cyclic_u = True
    ring = add("WGT-ring", ring, kept)
    box = bpy.data.meshes.new("WGT-box")
    # an edge across, one apart, and a face: every edge of it is drawn
    box.from_pydata([(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1), (2, 0, 0), (2, 0, 2)], [(0, 1), (1, 2), (2, 3), (3, 0), (0, 2), (4, 5)], [])
    box = add("WGT-box", box, kept)
    wedge = bpy.data.meshes.new("WGT-wedge")
    wedge.from_pydata([(0, 0, 0), (1, 0, 0), (0, 0, 1)], [], [(0, 1, 2)])
    wedge = add("WGT-wedge", wedge, kept)
    kept.hide_viewport = True
    rig = RigUtils.create_armature("rig")
    names = RigUtils.add_bone_chain(rig, [(0, 0, 0), (0, 0.3, 2), (0.5, 0, 4), (0.5, 0, 5), (0.5, 1, 6)], prefix="b")
    rig.location, rig.rotation_euler = (1, 2, 0), (0, 0, 0.5)
    root, mid, tip, end = (rig.pose.bones[name] for name in names)
    root.custom_shape = ring  # as large as its bone is long
    mid.custom_shape, mid.use_custom_shape_bone_size = ring, False
    mid.custom_shape_scale_xyz, mid.custom_shape_translation, mid.custom_shape_rotation_euler = (2, 1, 3), (0, 1, 0.5), Euler((0.4, 0.2, 0.1))
    tip.custom_shape, tip.custom_shape_transform, tip.custom_shape_wire_width = box, mid, 3
    end.custom_shape = wedge
    bpy.context.view_layer.update()
    was, had, nets = drawn(rig), held(rig), {o.name: net(o.data) for o in (box, wedge)}
    nodes = {o.name: o.type for o in bpy.data.objects}
    for lap in (1, 2):
        path = write(f"native{lap}")
        now, types, styles = stated(path)
        check(f"lap {lap}: each bone's joint draws the curves Blender draws it by, where it does", sorted(now) == sorted(was) and all(one_way(was[k], now[k]) and one_way(now[k], was[k]) for k in was), {k: (was[k][:3], now.get(k, [])[:3]) for k in was})
        check(f"lap {lap}: and no bone of its own", set(styles.values()) == {2}, styles)
        check(f"lap {lap}: a shape is still the object it is", {k for k in types if k.startswith("WGT")} == {"WGT_ring", "WGT_box", "WGT_wedge"}, types)
        land(path)
        rig = next(o for o in bpy.data.objects if o.type == "ARMATURE")
        check(f"lap {lap}: each bone is drawn by that object again, as it was set", held(rig) == had, (had, held(rig)))
        check(f"lap {lap}: where it was", close(drawn(rig), was), drawn(rig))
        check(f"lap {lap}: and nothing is there but what was", {o.name: o.type for o in bpy.data.objects} == nodes, {o.name: o.type for o in bpy.data.objects})
        check(f"lap {lap}: a mesh of edges alone is one again", all(net(bpy.data.objects[name].data) == nets[name] for name in nets), {name: net(bpy.data.objects[name].data) for name in nets})

    # ---- its shapes left behind -------------------------------------------------------------------
    for name in list(nets) + ["WGT-ring"]:
        bpy.data.objects[name].users_collection[0].objects.unlink(bpy.data.objects[name])
    bpy.context.view_layer.update()
    for lap in (1, 2):
        path = write(f"alone{lap}")
        now, types, _styles = stated(path)
        check(f"lap {lap}: a rig sent without its shapes draws them all the same", sorted(now) == sorted(was) and all(one_way(was[k], now[k]) for k in was))
        check(f"lap {lap}: and no more nodes for them", not [k for k in types if k.startswith("WGT")], types)
        land(path)
        rig = next(o for o in bpy.data.objects if o.type == "ARMATURE")
        got = drawn(rig)
        check(f"lap {lap}: nor here: each is drawn by a shape of its own where it was", sorted(got) == sorted(was) and all(one_way(was[k], got[k]) and one_way(got[k], was[k]) for k in was), got)
        check(f"lap {lap}: as set, but for what its curves hold already", {k: v[-2:] for k, v in held(rig).items()} == {k: v[-2:] for k, v in had.items()}, held(rig))

    # ---- a joint Maya's own way: its shapes parented to it ----------------------------------------------
    source = os.path.join(tmp, "maya.ma")
    with open(source, "w", encoding="utf-8") as out:
        out.write("""//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "grp";
	setAttr ".s" -type "double3" 2 2 2 ;
createNode joint -n "hip" -p "grp";
	setAttr ".t" -type "double3" 1 10 0 ;
	setAttr ".jo" -type "double3" 20 30 40 ;
createNode nurbsCurve -n "hipShape" -p "hip";
	setAttr -k off ".v";
	setAttr ".cc" -type "nurbsCurve" 1 2 0 no 3 3 0 1 2 3 1 0 0 0 2 0 0 0 3 ;
createNode nurbsCurve -n "hipShape1" -p "hip";
	setAttr -k off ".v";
	setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 5 0 0 0 5 0 ;
createNode joint -n "knee" -p "hip";
	setAttr ".t" -type "double3" 4 0 0 ;
	setAttr ".ds" 2 ;
createNode nurbsCurve -n "knee_ctl" -p "knee";
	setAttr -k off ".v";
	setAttr ".ls" 3 ;
	setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 1 1 0 1 1 1 ;
createNode joint -n "foot" -p "knee";
	setAttr ".t" -type "double3" 4 0 1 ;
createNode transform -n "wire";
createNode nurbsCurve -n "wireShape" -p "wire";
	setAttr -k off ".v";
	setAttr ".cc" -type "nurbsCurve" 1 1 0 no 3 2 0 1 2 1 1 0 1 1 1 ;
""")

    def shapes(path):
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        return {(n.name, shape.name, float(values.get(shape, "lineWidth"))) for n in text.nodes.values() if text.is_a(n, "transform") for shape in ptk.MaMesh.under(values, n)}

    was, types, styles = stated(source)
    path = source
    for lap in (1, 2):
        land(path)
        rig = next(o for o in bpy.data.objects if o.type == "ARMATURE")
        got = drawn(rig)
        check(f"lap {lap}: a joint's curves are its bone's shape, where Maya draws them", sorted(got) == ["hip", "knee"] and all(one_way(was[k], got[k]) and one_way(got[k], was[k]) for k in was), (was, got))
        check(f"lap {lap}: kept out of the view", all(not o.visible_get() for o in bpy.data.objects if o.name.startswith("WGT")))
        path = write(f"maya{lap}")
        now, again, drew = stated(path)
        check(f"lap {lap}: and its curves again, no node more", close(now, was) and again == types, again)
        check(f"lap {lap}: named and set as they were", shapes(path) == shapes(source), shapes(path))
        check(f"lap {lap}: each joint drawn as it was", drew == styles, drew)

    # ---- loose edges beside faces -----------------------------------------------------------------
    fresh()
    mixed = bpy.data.meshes.new("mixed")
    mixed.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (3, 0, 0), (4, 0, 0), (4, 0, 2), (9, 9, 9)], [(4, 5), (5, 6), (2, 4)], [(0, 1, 2, 3)])
    mixed.attributes.new("crease_edge", "FLOAT", "EDGE").data[1].value = 0.5
    add("mixed", mixed)
    add("twin", mixed)
    was = net(mixed)
    for lap in (1, 2):
        path = write(f"mixed{lap}")
        text = ptk.MaText.load(path)
        (shape,) = [n for n in text.nodes.values() if n.type == "mesh"]
        values = ptk.MaEval(text)
        check(f"lap {lap}: no edge of a Maya mesh is one no face has (Maya fails on it)", len(ptk.MaMesh.of(values, shape).edges) == 4)
        land(path)
        check(f"lap {lap}: a loose edge beside faces is one again", net(bpy.data.objects["mixed"].data) == was, net(bpy.data.objects["mixed"].data))
        check(f"lap {lap}: in the one mesh two objects draw", bpy.data.objects["mixed"].data == bpy.data.objects["twin"].data)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(line.startswith('OK') for line in lines)}/{len(lines)})")
sys.exit(0 if ok else 1)
