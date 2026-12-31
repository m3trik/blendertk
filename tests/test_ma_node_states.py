"""blendertk node states test (``DeformNumbers.FLAGS``): each setup of a Maya deformer that is switched off, as it stands
or as its node state plays, measured in Maya: made as modifiers hidden, or shown and hidden as it plays, in the view and
in a render, every point where Maya has it, and stated as that node state again; what a person hides, keys and drives of a
modifier here with it.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_node_states.py [-- a setup's name ...]

Added: 2026-12-29. Maya's truth is ``pythontk/tests/fixtures/ma_node_states_measured.json.gz``.
"""

import gzip
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
MONO = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(MONO, _repo))

import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport  # noqa: E402
from blendertk.rig_utils._deform_numbers import DeformNumbers  # noqa: E402
from blendertk.rig_utils._shape_weights import ShapeWeights  # noqa: E402

lines, heard = [], []
tmp = tempfile.mkdtemp(prefix="btk_ma_node_states_")
ONLY = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []

#: What takes the world Blender draws to Maya's, in centimeters.
BACK = np.array([[100.0, 0, 0], [0, 0, 100], [0, -100, 0]])
#: What is told of a setup, there and home, and is as it was before any node state: no such line of any other.
SAID = {"curve_painted_one": ("cluster switched off",), "curve_painted_keys": ("no hook and no shape key of Blender's does that (cluster)", "(no_builder): cluster pull"),
        }


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail != '' and not cond else ''}")
    print(lines[-1], flush=True)


class Heard(logging.Handler):
    #: Said of any uneven mesh a deformer moves, whichever.
    ELSE = "keeps custom normals still in Maya"

    def emit(self, record):
        if record.levelno >= logging.WARNING and self.ELSE not in record.getMessage():
            heard.append(record.getMessage())


def land(path):
    del heard[:]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)


def home(name):
    path = os.path.join(tmp, f"{name}.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    return path


def drawn(name, frame):
    """The points of the object *name* in Maya's world, as Blender draws them."""
    bpy.context.scene.frame_set(int(float(frame) // 1), subframe=float(frame) % 1)
    bpy.context.view_layer.update()
    held = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get())
    if held.type == "MESH":
        rows = [vertex.co[:] for vertex in held.data.vertices]
    else:
        given = held.evaluated_geometry()  # held on to: its curves go with it
        rows = [point.position[:] for point in given.curves.points]
    world = np.array(held.matrix_world, "f8")
    return (np.array(rows, "f8") @ world[:3, :3].T + world[:3, 3]) @ BACK.T


def stated(path):
    """``at(a node, a frame)``: the same as the file at *path* says them, by Maya's laws."""
    values = ptk.MaEval(ptk.MaText.load(path))
    nodes = values.scene.nodes

    def at(name, frame):
        values.go(float(frame))
        (owner,) = values.scene.find(name)
        (shape,) = [nodes[uid] for uid in owner.children if nodes[uid].type in ("mesh", "nurbsCurve") and not values.get(nodes[uid], "intermediateObject")]
        if shape.type == "mesh":
            rows = ptk.MaDeforms.points(values, shape)
        else:
            curve = ptk.MaCurveShape.of(values, shape)
            rows = None if curve.behind else np.array(curve.points, "f8")[:, :3]
        world = np.reshape(values.world(owner), (4, 4))
        return np.full((1, 3), np.inf) if rows is None else rows @ world[:3, :3] + world[3, :3]

    return at


def off(at, truth):
    """``(how far the farthest point *at* tells (``at(a node, frame)``) is from Maya's, where)``."""
    far = [(0.0, "")]
    for frame, rows in truth.items():
        for shape, want in rows.items():
            name, want = shape.replace("Shape", ""), np.reshape(want, (-1, 3))
            if name in bpy.data.objects and bpy.data.objects[name].type in ("MESH", "CURVE") and shape not in CAGES:
                got = at(name, float(frame))[: len(want)]
                far.append((float(np.abs(got - want).max()) if got.shape == want.shape else np.inf, f"{name}@{frame}"))
    return max(far)


#: The shapes of the setups that are lattices: their points are held by what they bend.
CAGES = ("ffd1LatticeShape", "pullLatticeShape")


def plays():
    """``{an object's name, a modifier's, or a shape key's: [the paths of its flags that are keyed or driven]}``."""
    out = {}
    for obj in bpy.data.objects:
        anim = obj.animation_data
        paths = {fc.data_path for fc in (*(anim.drivers if anim else ()), *AnimUtils.get_fcurves([obj]))}
        for modifier in obj.modifiers:
            held = [flag for flag in DeformNumbers.FLAGS if f"{modifier.path_from_id()}.{flag}" in paths]
            if held:
                out[obj.name, modifier.name] = held
        for block in getattr(getattr(obj.data, "shape_keys", None), "key_blocks", ()):
            if ShapeWeights.hidden(block) not in (True, False):
                out[obj.name, block.name] = ["mute"]
    return out


def weights():
    """``{a shape key's name: (its value, its keys, how it is muted: whether, or that something plays it)}``."""
    out = {}
    for keys in bpy.data.shape_keys:
        for block in keys.key_blocks[1:]:
            curves = [fc for fc in AnimUtils.get_fcurves([keys]) if fc.data_path == block.path_from_id("value")]
            hidden = ShapeWeights.hidden(block)
            out[block.name] = round(block.value, 5), [tuple(round(v, 5) for v in key.co) for fc in curves for key in fc.keyframe_points], hidden if hidden in (True, False) else "plays"
    return out


def switched_on(path):
    """:func:`stated` of the file at *path* with every node state of it back to none, and where each point is."""
    ma = ptk.MaText.load(path)
    for node in ma.nodes.values():
        if "nodeState" in node.values:
            ma.put(node, "nds", 0)
    on = os.path.join(tmp, "switched_on.ma")
    ma.write(on)
    return stated(on)


def states(path):
    """``{a deformer's name: how its node state is said}`` in the file at *path*: by keys, by what it is wired to,
    or whether it is off; of a blend shape too, with the keys of each of its weights."""
    ma = ptk.MaText.load(path)
    values = ptk.MaEval(ma)
    kinds = {*ptk.MaDeformNumbers.EASED, "nonLinear", "softMod", "blendShape"}
    out = {}
    for node in ma.nodes.values():
        if node.type in kinds:
            source = values.source(node, "nodeState")
            curve = values.keyed(node, "nodeState")
            out[node.name] = "keyed" if curve is not None else "wired" if source is not None else ptk.MaDeforms.off(values, node)
        for target in ptk.MaBlendShape(values, node).targets() if node.type == "blendShape" else ():
            curve = values.keyed(node, target.plug)
            keys = "wired" if curve is None and values.source(node, target.plug) is not None else round(values.number(node, target.plug), 5) if curve is None else [(round(float(x), 3), round(float(y), 5)) for x, y in zip(values.curve(curve).xs, values.curve(curve).ys)]
            out[node.name, target.plug] = keys, ptk.MaBlendShape(values, node).hidden(target.plug)
    return out


# ---------------------------------------------------------------- what a person makes here
def empty_scene():
    del heard[:]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    return scene


def add(name, data=None, at=(0.0, 0.0, 0.0)):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = at
    return obj


def grid(name="m", at=(0.0, 0.0, 0.0)):
    import bmesh

    mesh, made = bpy.data.meshes.new(name), bmesh.new()
    bmesh.ops.create_grid(made, x_segments=4, y_segments=4, size=1.0)
    made.to_mesh(mesh)
    made.free()
    return add(name, mesh, at)


def lattice(name="cage"):
    data = bpy.data.lattices.new(name)
    data.points_u = data.points_v = data.points_w = 2
    for kind in ("u", "v", "w"):
        setattr(data, f"interpolation_type_{kind}", "KEY_LINEAR")
    obj = add(name, data)
    obj.scale = (3.0, 3.0, 3.0)
    return obj


def bent(point):
    return (point.co_deform.x + 0.3, point.co_deform.y, point.co_deform.z + 0.1) if point.co_deform.x > 0.0 else tuple(point.co_deform)


def with_lattice():
    held, cage = grid(), lattice()
    for point in cage.data.points:
        point.co_deform = bent(point)
    modifier = held.modifiers.new("Lattice", "LATTICE")
    modifier.object = cage
    return modifier


def with_bend():
    modifier = grid().modifiers.new("SimpleDeform", "SIMPLE_DEFORM")
    modifier.deform_method, modifier.angle, modifier.deform_axis = "BEND", 1.0, "Z"
    return modifier


def with_smooth():
    held = grid()
    held.shape_key_add(name="Basis")
    key = held.shape_key_add(name="up")
    for at, point in enumerate(key.data):
        point.co.z += 0.5 * (at % 3 == 0)
    key.value = 1.0
    modifier = held.modifiers.new("CorrectiveSmooth", "CORRECTIVE_SMOOTH")
    modifier.rest_source, modifier.iterations = "ORCO", 4
    return modifier


def with_armature(parented=True):
    held, data = grid(), bpy.data.armatures.new("arm")
    arm = add("arm", data)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, x in (("a", 0.0), ("b", 1.0)):
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = (x, 0.0, 0.0), (x, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, taken in (("a", range(0, 12)), ("b", range(12, 25))):
        held.vertex_groups.new(name=name).add([at for at in taken if at < len(held.data.vertices)], 1.0, "REPLACE")
    pose = arm.pose.bones["b"]
    pose.rotation_mode = "XYZ"
    pose.rotation_euler = (0.3, 0.4, 0.0)
    held.parent = arm if parented else None
    modifier = held.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm
    return modifier


def hooked(held, taken):
    hand = add("hand", at=(1.0, 0.0, 0.0))
    bpy.context.view_layer.update()
    modifier = held.modifiers.new("Hook", "HOOK")
    modifier.object, modifier.matrix_inverse = hand, hand.matrix_world.inverted() @ held.matrix_world
    modifier.vertex_indices_set(taken)
    hand.location.z = 0.7
    return modifier


def with_curve_hook():
    data = bpy.data.curves.new("m", "CURVE")
    data.dimensions = "3D"
    line = data.splines.new("POLY")
    line.points.add(4)
    for at, point in enumerate(line.points):
        point.co = (at * 0.5, 0.0, 0.0, 1.0)
    return hooked(add("m", data), [2, 3, 4])


def with_lattice_hook():
    cage = with_lattice().object
    return hooked(cage, [at for at, point in enumerate(cage.data.points) if point.co.x > 0.0])


MADE = {
    "lattice": with_lattice, "bend": with_bend, "smooth": with_smooth, "armature": with_armature, "armature_apart": lambda: with_armature(False),
    "curve_hook": with_curve_hook, "lattice_hook": with_lattice_hook,
}  # fmt: skip


def keyed(modifier, flags=DeformNumbers.FLAGS):
    for frame, shown in ((3, False), (9, True), (14, False)):
        for flag in flags:
            setattr(modifier, flag, shown)
            modifier.keyframe_insert(flag, frame=frame)


def driven(modifier):
    knob = add("knob", at=(0.0, 3.0, 0.0))
    for frame, x in ((2, 0.0), (20, 2.0)):
        knob.location.x = x
        knob.keyframe_insert("location", index=0, frame=frame)
    for flag in DeformNumbers.FLAGS:
        driver = modifier.driver_add(flag).driver
        var = driver.variables.new()
        var.name, var.type = "a", "TRANSFORMS"
        var.targets[0].id, var.targets[0].transform_type, var.targets[0].transform_space = knob, "LOC_X", "LOCAL_SPACE"
        driver.expression = f"{var.name} >= 1.0"


def hidden(modifier):
    modifier.show_viewport = modifier.show_render = False


def look():
    """``(where every point is at each of some frames, {a modifier: how it is shown, and what plays that})``."""
    points, shown = {}, {}
    for frame in (1, 3, 8, 9, 13, 14, 20, 24):
        points[str(frame)] = {obj.name: drawn(obj.name, frame).tolist() for obj in bpy.data.objects if obj.type in ("MESH", "CURVE")}
    bpy.context.scene.frame_set(1)
    for obj in bpy.data.objects:
        for modifier in obj.modifiers:
            played = {flag: [curve for curve in curves] for flag, curves in DeformNumbers.showing(modifier).items()}
            rows = {flag: [[tuple(point.co) for point in curve.keyframe_points] if curve.driver is None else curve.driver.expression for curve in curves] for flag, curves in played.items()}
            if rows or not modifier.show_viewport:
                shown[obj.name, modifier.type if modifier.type != "NODES" else "NODES"] = rows or [modifier.show_viewport, modifier.show_render]
    return points, shown


def person(name, how):
    """What a person made here and *how* it is shown, home by Maya's laws, and back as it was."""
    empty_scene()
    modifier = MADE[name]()
    how(modifier)
    said, label = {"keyed": "keyed", "driven": "wired", "hidden": True}[how.__name__], f"{how.__name__} by a person: {name}"
    points, shown = look()
    del heard[:]
    path = home(f"person_{name}_{how.__name__}")
    near = " (m) bends near to how it does here, not the same" if name == "smooth" and how is not hidden else "\0"  # as Maya's own smoothing goes
    check(f"{label}: home, nothing is told short", not [line for line in heard if near not in line], heard)
    check(f"{label}: the scene is as it was", look() == (points, shown), (shown, look()[1]))
    check(f"{label}: home, the node state says it", said in states(path).values(), states(path))
    far = off(stated(path), points)
    check(f"{label}: home, every point is where it was", far[0] < 0.01 or name == "smooth", far)
    land(path)
    again = look()
    far = max((float(np.abs(np.subtract(again[0][frame][of], rows)).max()), f"{of}@{frame}") for frame, held in points.items() for of, rows in held.items())
    check(f"{label}: back, every point is where it was", far[0] < 0.01, far)
    check(f"{label}: back, it is shown by what showed it", list(again[1].values()) == list(shown.values()) and shown, (shown, again[1]))


def mutes():
    """Shape keys a person mutes, each lot its own way: a blend shape of each lot, whose node state that is, and back as they were."""
    empty_scene()
    held = grid()
    held.shape_key_add(name="Basis")
    for at, name in enumerate(("a", "gone", "b", "c", "plain")):
        key = held.shape_key_add(name=name)
        for point in list(key.data)[at * 5 : at * 5 + 5]:
            point.co.z += 0.5 + 0.1 * at
        key.value = 0.8
    keys = held.data.shape_keys
    for frame, value in ((1, 0.0), (20, 1.0)):
        keys.key_blocks["a"].value = value
        keys.key_blocks["a"].keyframe_insert("value", frame=frame)
    keys.key_blocks["gone"].mute = True
    for name in ("a", "b"):
        for frame, idle in ((1, True), (6, False), (15, True)):
            keys.key_blocks[name].mute = idle
            keys.key_blocks[name].keyframe_insert("mute", frame=frame)
    knob = add("knob", at=(0.0, 3.0, 0.0))
    for frame, x in ((2, 0.0), (20, 2.0)):
        knob.location.x = x
        knob.keyframe_insert("location", index=0, frame=frame)
    driver = keys.key_blocks["c"].driver_add("mute").driver
    var = driver.variables.new()
    var.name, var.type = "a", "TRANSFORMS"
    var.targets[0].id, var.targets[0].transform_type, var.targets[0].transform_space = knob, "LOC_X", "LOCAL_SPACE"
    driver.expression = "a >= 1.0"

    points, _shown = look()
    was = weights()
    path = home("mutes")
    check("mutes by a person: home, nothing is told short", not heard, heard)
    said = states(path)
    check("mutes by a person: home, a node state for each lot, and one hidden is a target hidden",
          sorted((str(how), sum(len(at) == 2 and at[0] == name for at in said if isinstance(at, tuple))) for name, how in said.items() if isinstance(name, str)) == [("False", 1), ("keyed", 3), ("wired", 1)]
          and [how for how in said.values() if isinstance(how, tuple) and how[1]] == [(0.8, True)], said)
    far = off(stated(path), points)
    check("mutes by a person: home, every point is where it was", far[0] < 0.01, far)
    land(path)
    far = max((float(np.abs(np.subtract(look()[0][frame][of], rows)).max()), f"{of}@{frame}") for frame, held in points.items() for of, rows in held.items())
    check("mutes by a person: back, every point is where it was", far[0] < 0.01, far)
    check("mutes by a person: back, each by its own keys and its own mute", weights() == was, (was, weights()))
    empty_scene()
    held = grid()
    for name in ("Basis", "a", "b"):
        held.shape_key_add(name=name).mute = name != "Basis"
    said = states(home("mutes_all"))
    check("all muted by a person: each a target hidden, as a key by itself is", said["blendShape1"] is False and [how[1] for how in said.values() if isinstance(how, tuple)] == [True, True], said)


def apart(text):
    """Two blend shapes of one mesh, both switched off, once a person has shown a key of the first here and added one: the
    first works again, what it had hidden hidden, the other is off still, and the new key is a blend shape of its own."""
    path = os.path.join(tmp, "apart_sent.ma")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    land(path)
    held = bpy.data.objects["m"]
    held.data.shape_keys.key_blocks["v"].mute = False
    key = held.shape_key_add(name="mine", from_mix=False)
    key.data[9].co.z += 1.0
    key.value = 0.5
    points, was = look()[0], weights()
    path = home("apart")
    said = {of: how if isinstance(how, bool) else how[1] for of, how in states(path).items()}
    want = {"shp": False, ("shp", "weight[0]"): True, ("shp", "weight[1]"): False, "other": True, ("other", "weight[0]"): False, "blendShape1": False, ("blendShape1", "weight[0]"): False}
    check("a key shown of one switched off: home, that one works again, and the other does not", said == want, said)
    far = off(stated(path), points)
    check("a key shown of one switched off: home, every point is where it was", far[0] < 0.01, far)
    land(path)
    far = max((float(np.abs(np.subtract(look()[0][frame][of], rows)).max()), f"{of}@{frame}") for frame, held in points.items() for of, rows in held.items())
    check("a key shown of one switched off: back, every point is where it was", far[0] < 0.01, far)
    check("a key shown of one switched off: back, each has its own keys and its own mute", weights() == was, (was, weights()))


def grouped(text):
    """Bug, fixed 2026-12-30: the groups the targets of a blend shape are sorted into in Maya were gone, unsaid.
    They are home as they were, one in another, a key made here outside them, in that same blend shape."""
    ma, path = ptk.MaText.parse(text.encode()), os.path.join(tmp, "grouped_sent.ma")
    blend = next(node for node in ma.nodes.values() if node.type == "blendShape")
    plugs = first, second, _third = [target.plug for target in ptk.MaBlendShape(ptk.MaEval(ma), blend).targets()]
    held = [{"name": "lips", "within": 1, "targets": [first]}, {"name": "mouth", "within": -1, "targets": []}, {"name": "eyes", "within": -1, "targets": [second]}]
    ptk.MaBlendShape.state_groups(ma, blend, held, plugs)
    ma.write(path)
    for lap in (1, 2):
        land(path)
        check(f"targets in groups: lap {lap}: nothing is told short", not heard, heard)
        if lap == 2:
            bpy.data.objects["m"].shape_key_add(name="mine", from_mix=False).data[9].co.z += 1.0
        path = home(f"grouped{lap}")
        ma = ptk.MaText.load(path)
        values, blends = ptk.MaEval(ma), [node for node in ma.nodes.values() if node.type == "blendShape"]
        said = [ptk.MaBlendShape(values, node).groups() for node in blends]
        check(f"targets in groups: lap {lap}: home, they are sorted as they were", said == [held], said)
        targets = [target.plug for node in blends for target in ptk.MaBlendShape(values, node).targets()]
        check(f"targets in groups: lap {lap}: home, a key made here is a target beside them", len(targets) == lap + 2, targets)


def beside():
    """What is hidden beside what else a person's scene holds: home switched off, or named."""
    empty_scene()
    held = with_armature().id_data
    cage = lattice()
    for point in cage.data.points:
        point.co_deform = bent(point)
    modifier = held.modifiers.new("Lattice", "LATTICE")
    modifier.object = cage
    held.modifiers.move(1, 0)
    hidden(modifier)
    points, shown = look()
    path = home("before_skin")
    check("hidden before a skin: home, it is off and the skin is on", states(path) == {"Lattice": True, "skinCluster1": False}, states(path))
    check("hidden before a skin: nothing is told short", not heard, heard)
    far = off(stated(path), points)
    check("hidden before a skin: every point is where it was", far[0] < 0.01, far)
    land(path)
    check("hidden before a skin: back, it is hidden there", [(m.type, m.show_viewport) for m in bpy.data.objects["m"].modifiers if m.type != "NODES"] == [("LATTICE", False), ("ARMATURE", True)], look()[1])

    empty_scene()
    hidden(with_lattice())
    bpy.data.objects["m"].modifiers.new("Wave", "WAVE")
    home("beside_wave")
    check("hidden beside what the file cannot hold: it is named", any("1 object (m) leaves behind a modifier that is hidden" in line and "(Lattice)" in line for line in heard), heard)

    # Bug, fixed 2026-12-29: one hidden in the view alone came home at work, as it renders, and nothing said so.
    for how in ("still", "keyed"):
        empty_scene()
        modifier = with_lattice()
        if how == "keyed":
            keyed(modifier, DeformNumbers.FLAGS[:1])
        else:
            modifier.show_viewport = False
        path = home(f"view_{how}")
        check(f"hidden in the view alone, {how}: home, it is at work", states(path) == {"Lattice": False}, states(path))
        check(f"hidden in the view alone, {how}: that is said", len(heard) == 1 and "1 object (m) is bent there by a modifier wherever the view or a render shows it" in heard[0] and "(Lattice)" in heard[0], heard)

    empty_scene()
    first = with_lattice().id_data
    second = add("n", first.data, at=(4.0, 0.0, 0.0))
    modifier = second.modifiers.new("Lattice", "LATTICE")
    modifier.object = bpy.data.objects["cage"]
    hidden(modifier)
    hidden(first.modifiers[0])
    path = home("shared")
    check("hidden on two objects of one mesh: each keeps its own", list(states(path).values()) in ([True], [True, True]), states(path))
    check("and that they part is said", any("2 objects (m, n) part from others of one mesh" in line for line in heard), heard)

    empty_scene()
    held = with_curve_hook().id_data
    hand = add("other", at=(2.0, 0.0, 0.0))
    modifier = held.modifiers.new("Faded", "HOOK")
    modifier.object, modifier.falloff_type, modifier.falloff_radius = hand, "SMOOTH", 0.5
    modifier.vertex_indices_set([0, 1])
    hidden(modifier)
    points, _shown = look()
    path = home("faded")
    check("a hidden hook no cluster is: the one beside it is stated", states(path) == {"Hook": False}, states(path))
    check("and it is named", any("(m) leaves behind a modifier that is hidden" in line and "(Faded)" in line for line in heard), heard)
    far = off(stated(path), points)
    check("and every point is where it was", far[0] < 0.01, far)


def shared(text):
    """A mesh under two transforms, its deformer switched off, is one mesh there and back (Bug, fixed 2026-12-29:
    it was, and the log said each left with a mesh of its own)."""
    path = os.path.join(tmp, "shared_sent.ma")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text + 'createNode transform -n "m_i";\n\tsetAttr ".t" -type "double3" 6 0 0 ;\nparent -s -nc -r -add "|m|mShape" "m_i" ;\nparent -s -nc -r -add "|m|mShapeOrig" "m_i" ;\n')
    land(path)
    path = home("shared_off")
    ma = ptk.MaText.load(path)
    under = [sorted(ma.nodes[uid].name for uid in shape.parents) for shape in ma.find("mShape")]
    check("a mesh under two transforms, its deformer off: home, it is one mesh, off", under == [["m", "m_i"]] and set(states(path).values()) == {True}, (under, states(path)))
    check("and none is said to have its own", not heard, heard)


try:
    from blendertk.anim_utils._anim_utils import AnimUtils  # noqa: E402

    for logger in (MayaSceneImport.logger, MayaBridge.logger):
        logger.addHandler(Heard())
    fixture = os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_node_states_measured.json.gz")
    with gzip.open(fixture, "rt", encoding="utf-8") as fh:
        scenes = json.load(fh)

    for name, held in scenes.items():
        if ONLY and name not in ONLY:
            continue
        began = time.time()
        source, truth = os.path.join(tmp, "scene.ma"), held["truth"]
        with open(source, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(held["ma"])
        wanted, back = states(source), switched_on(source)
        try:
            for lap in (1, 2):
                land(source)
                told, far = list(heard), off(drawn, truth)
                check(f"{name}: lap {lap}: every point is where Maya has it", far[0] < 0.01, far)
                check(f"{name}: lap {lap}: nothing is told short", not [line for line in told if not any(said in line for said in SAID.get(name, ()))], told)
                playing = plays()
                if lap == 1:
                    first = playing
                check(f"{name}: lap {lap}: what shows it plays in the view and in a render alike", all(len(held) == 2 or held == ["mute"] for held in playing.values()) and playing == first, playing)
                if name == "cluster_through_slid":
                    helpers = [obj.name for obj in bpy.data.objects if obj.get("rig_graph") == "math"]
                    check(f"{name}: lap {lap}: both its flags read one number, worked out once", len(helpers) == 1, helpers)
                if name.endswith(("_keys", "_driven", "_ramp", "_slid")) and not name.startswith("curve_painted"):
                    check(f"{name}: lap {lap}: it plays", playing != {}, playing)
                del heard[:]
                source = home(f"{name}{lap}")
                far = off(stated(source), truth)
                check(f"{name}: lap {lap}: home, every point is where Maya has it", far[0] < 0.01, far)
                check(f"{name}: lap {lap}: home, nothing is told short", not [line for line in heard if not any(said in line for said in SAID.get(name, ()))], heard)
                said = states(source)
                if name not in SAID:
                    check(f"{name}: lap {lap}: home, each is off, keyed or driven as it was", said == wanted, (wanted, said))
                if name.startswith("shape_") and name.endswith("_one"):
                    at, on = switched_on(source), {frame: {"mShape": back("m", float(frame)).tolist()} for frame in truth}
                    check(f"{name}: lap {lap}: home, switched on again it is what that of the file is", off(at, on)[0] < 1e-4 < off(at, truth)[0], (off(at, on), off(at, truth)))
        except Exception:
            check(f"{name}: no error", False, traceback.format_exc()[-1500:])
        print(f"{name}: {time.time() - began:.1f} s", flush=True)
    if not ONLY or "grouped" in ONLY:
        grouped("".join(line for line in scenes["shape_behind_keys"]["ma"].splitlines(True) if '.nds"' not in line))
    if not ONLY or "beside" in ONLY:
        beside()
    if not ONLY or "shared" in ONLY:
        shared(scenes["cluster_still"]["ma"].replace('connectAttr "ctl.mode" "pull.nds";', 'setAttr "pull.nds" 1;'))
    if not ONLY or "mutes" in ONLY:
        mutes()
    if not ONLY or "apart" in ONLY:
        apart(scenes["shape_two_both_one"]["ma"])
    for name in MADE:
        for how in (keyed, driven, hidden):
            if not ONLY or f"person_{name}" in ONLY:
                try:
                    person(name, how)
                except Exception:
                    check(f"{name} {how.__name__}: no error", False, traceback.format_exc()[-1500:])
except Exception:
    check(f"no error: {traceback.format_exc()}", False)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"===RESULT: {'PASS' if lines and not any(line.startswith('FAIL') for line in lines) else 'FAIL'}===")
