"""blendertk bend deformers test (``_nonlinears.py``): Maya's bend, twist, flare, squash, sine
and wave made here, each a node group of Maya's own formula, or Blender's Simple Deform where
it works along an axis of an object; and a Simple Deform stated as one and made again.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_nonlinears.py

Added: 2026-12-21. Maya's truth is ``pythontk/tests/fixtures/ma_nonlinear.json``.
"""

import json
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
from mathutils import Matrix  # noqa: E402

from blendertk.env_utils.ma_file.ma_stating import MaStating  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_nonlinears_")
ANGLED = ("TWIST", "BEND")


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


def stated(path, names, frames):
    """``{(name, frame): where the file at path puts its points}``, by its deformers."""
    scene = ptk.MaText.load(path)
    values, out = ptk.MaEval(scene), {}
    node = {held.name: held for held in scene.nodes.values()}
    for frame in frames:
        values.go(frame)
        for name in names:
            mesh = ptk.MaMesh.of(values, node[f"{name}Shape"])
            at = np.array([ptk.MaMatrix.point(p, values.world(node[name])) for p in mesh.points])
            for step in mesh.deforms:
                at = ptk.MaNonLinear.of(values, step).moved(values, at)
            out[name, frame] = at
    return out


def kinds(path):
    """Each node of the file at *path* that is placed, deforms or keys, and its type, but the
    views every scene holds."""
    nodes = ptk.MaText.load(path).nodes.values()
    return {node.name: node.type for node in nodes if not node.default and node.type != "camera" and node.name not in ("persp", "top", "front", "side") and (node.parents or node.type == "nonLinear" or node.type.startswith("animCurve"))}


def land(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport(log_level="WARNING").import_payload(path, scene_settings=True)


def write(name):
    path = os.path.join(tmp, f"{name}.ma")
    MaStating(list(bpy.context.scene.objects), span=(1, 10)).write(path)
    return path


def tube(name, x, size=(1, 1, 3)):
    bpy.ops.mesh.primitive_cube_add(size=2, location=(x, 0, 0))
    obj = bpy.context.object
    obj.name = obj.data.name = name
    obj.data.transform(Matrix.Diagonal((*size, 1)))
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.subdivide(number_cuts=5)
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj


def deform(obj, method, axis, factor, origin=None, limits=(0, 1), name="SimpleDeform"):
    modifier = obj.modifiers.new(name, "SIMPLE_DEFORM")
    modifier.deform_method, modifier.deform_axis, modifier.origin, modifier.limits = method, axis, origin, limits
    setattr(modifier, "angle" if method in ANGLED else "factor", factor)
    return modifier


def held(obj):
    """What each modifier of *obj* is, by what a person sees of it, and its keys (the bridge
    lands those of the object's own place: ``test_ma_keys.py``)."""
    out = []
    for m in obj.modifiers:
        said = [m.name, m.type]
        if m.type == "SIMPLE_DEFORM":
            by = m.angle if m.deform_method in ANGLED else m.factor
            said += [m.deform_method, m.deform_axis, m.origin and m.origin.name, *(round(v, 4) + 0.0 for v in (by, *m.limits))]
        out.append(said)
    anim = obj.animation_data
    if anim is None or anim.action is None:
        return out, []
    curves = anim.action.layers[0].strips[0].channelbags[0].fcurves
    return out, sorted((c.data_path, [(round(k.co[0], 3), round(k.co[1], 4) + 0.0, k.interpolation) for k in c.keyframe_points]) for c in curves if c.data_path.startswith("modifiers"))


def far(one, other, names, frames):
    """How far apart *one* and *other* put any point of each of *names*."""
    return {name: ptk.RigVerify.worst(float(np.abs(one[name, f] - other[name, f]).max()) for f in frames) for name in names}


try:
    # ---- Maya's, made here and stated again -------------------------------------------------------
    source = os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_nonlinear.ma")
    with open(source.replace(".ma", ".json"), encoding="utf-8") as handle:
        truth = {(name.partition("@")[0], int(name.partition("@")[2])): np.array(at) for name, at in json.load(handle)["scene"].items()}
    names, frames = sorted({name for name, _frame in truth}), (1, 10)
    path = source
    for lap in (1, 2):
        land(path)
        off = far({(n, f): drawn(n, f) for f in frames for n in names}, truth, names, frames)
        for name in names:
            check(f"lap {lap}: {name} deforms here as in Maya", off[name] < 1e-3, off[name])
        worn = {name: [m.type for m in bpy.data.objects[name].modifiers] for name in names}
        simple = {name for name in names if worn[name] == ["SIMPLE_DEFORM"]}
        check(f"lap {lap}: one along an axis of an object is a Simple Deform, any other a node group", simple == {"own", "held"}, worn)
        objects = list(bpy.data.objects.keys())
        check(f"lap {lap}: the handle of a Simple Deform is no object", not {"twist7Handle", "curlHandle"} & set(objects), objects)
        came, path = path, write(f"lap{lap}")
        check(f"lap {lap}: stated again, every node of it is as it was", kinds(path) == kinds(came), set(kinds(path).items()) ^ set(kinds(came).items()))
        off = far(stated(path, names, frames), truth, names, frames)
        check(f"lap {lap}: and deforms as it did", ptk.RigVerify.worst(off.values()) < 1e-3, off)

    # ---- Blender's, stated and made again ------------------------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    around = bpy.data.objects.new("around", None)
    bpy.context.scene.collection.objects.link(around)
    around.location, around.rotation_euler = (0.4, 0.2, -0.5), (0.3, 0.2, 0.1)
    at = 0
    for method in ("TWIST", "BEND", "TAPER"):
        for axis in "XYZ":
            deform(tube(f"{method}_{axis}".lower(), at), method, axis, 0.9)
            at += 4
    deform(tube("part", 40), "BEND", "X", 1.2, limits=(0.6, 0.9), name="Lean")
    deform(tube("by", 1), "TWIST", "X", -0.7, around)
    keyed = deform(tube("keyed", 44), "TWIST", "Z", 0.0, name="Turn")
    for frame, value in ((1, 0.0), (6, 2.0), (10, -1.0)):
        keyed.angle = value
        keyed.keyframe_insert("angle", frame=frame)
    pair = tube("both", 48)
    deform(pair, "TWIST", "Z", 1.0, name="Wring")
    deform(pair, "BEND", "X", 0.8, name="Curl")
    slides = tube("slides", 52)  # it moves against what it is deformed by, so its bounds do
    deform(slides, "TAPER", "Z", -0.6, around)
    for frame, value in ((1, 0.0), (10, 1.5)):
        slides.location.z = value
        slides.keyframe_insert("location", index=2, frame=frame)
    deform(tube("stretch", 56), "STRETCH", "Z", 0.5)
    frames, every = (1, 4, 10), [o.name for o in bpy.data.objects if o.type == "MESH"]
    before = {(name, frame): drawn(name, frame) for frame in frames for name in every}
    bpy.context.scene.frame_set(1)
    were = {name: held(bpy.data.objects[name]) for name in every}
    path = write("simple")
    live = [name for name in every if name != "stretch"]
    off = far(stated(path, live, frames), before, live, frames)
    check("each is stated as the deformer that moves it alike", ptk.RigVerify.worst(off.values()) < 2e-3, off)
    curves = [n for n in ptk.MaText.load(path).nodes.values() if n.type == "animCurveTA" and n.name.startswith("Turn")]
    check("a keyed one is keyed on both its ends", len(curves) == 2, [n.name for n in curves])
    for lap in (1, 2):
        land(path)
        off = far({(n, f): drawn(n, f) for f in frames for n in every}, before, every, frames)
        check(f"lap {lap}: each deforms as it did", ptk.RigVerify.worst(off.values()) < 5e-3, off)
        bpy.context.scene.frame_set(1)
        now = {name: held(bpy.data.objects[name]) for name in every if name != "stretch"}
        apart = {name: (were[name], now[name]) for name in now if were[name] != now[name]}
        check(f"lap {lap}: each is the Simple Deform it was, its keys its own", not apart, apart)
        empties = {o.name for o in bpy.data.objects if o.type == "EMPTY"}
        check(f"lap {lap}: nothing stands beside them", empties == {"around"}, empties)
        path = write(f"simple{lap}")

    # A group a person rewired went home as the deformer it was made of (2026-12-23).
    from blendertk.env_utils.ma_file._nonlinears import GROUPS, _Bent

    bpy.ops.wm.read_factory_settings(use_empty=True)
    groups = {}
    for name in ("as_made", "moved", "rewired", "muted"):
        obj = tube(name, 4.0 * len(groups))
        handle = bpy.data.objects.new(f"{name}_handle", None)
        bpy.context.scene.collection.objects.link(handle)
        handle.location = obj.location
        modifier = GROUPS["flare"].wear(obj, f"{name}_flare", {"handle": handle, "endFlareX": 3.0, "endFlareZ": 3.0, "startFlareX": 1.0, "startFlareZ": 1.0, "lowBound": -1.0, "highBound": 1.0, "envelope": 1.0})
        groups[name] = modifier.node_group = modifier.node_group.copy()
    place = {name: next(node for node in tree.nodes if node.bl_idname == "GeometryNodeSetPosition") for name, tree in groups.items()}
    place["moved"].location, place["moved"].label = (900.0, 0.0), "last"
    place["muted"].mute = True
    tree, socket = groups["rewired"], place["rewired"].inputs["Offset"]
    half = tree.nodes.new("ShaderNodeVectorMath")
    half.operation = "SCALE"
    tree.links.new(socket.links[0].from_socket, half.inputs[0])
    half.inputs["Scale"].default_value = 0.25
    tree.links.new(half.outputs[0], socket)
    known = [name for name, tree in groups.items() if GROUPS["flare"].is_one(tree)]
    check("a group is Maya's deformer while it computes what that does, wherever its nodes lie", known == ["as_made", "moved"], known)
    # Bug/Fixed 2026-12-23: a Blender that had made no group of the kind yet could not ask.
    known = [name for name, tree in groups.items() if _Bent("flare").is_one(tree)]
    check("in a file just opened too", known == ["as_made", "moved"], known)
    check("and asking makes no group", len(bpy.data.node_groups) == 5, [g.name for g in bpy.data.node_groups])
    bends = [name for name, kind in kinds(write("groups")).items() if kind == "nonLinear"]
    check("one that computes otherwise is part of its mesh", len(bends) == 2, bends)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
