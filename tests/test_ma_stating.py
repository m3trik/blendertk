"""blendertk ``MaStating`` test: the open scene stated as the text of a ``.ma``, read back
with no Maya (``ptk.MaText``, ``ptk.MaEval``) and held against Blender's own scene.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_stating.py

Added: 2026-12-16. What Maya makes of such a file is the transfer matrix's
(``m3trik/tests/rig_transfer``).
"""

import contextlib
import gzip
import math
import os
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import blendertk as btk  # noqa: E402 -- after the sibling paths above
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above
from mathutils import Matrix, Vector  # noqa: E402

from blendertk.env_utils.ma_file.ma_making import MaMaking  # noqa: E402
from blendertk.env_utils.ma_file.ma_stating import MaStating  # noqa: E402
from blendertk.env_utils.ma_file._said import SceneSaid  # noqa: E402
from blendertk.node_utils._node_utils import NodeUtils  # noqa: E402
from blendertk.node_utils.data_nodes import DataNodes  # noqa: E402

lines = []
tmp = tempfile.mkdtemp(prefix="btk_ma_stating_")
#: Blender's world, in meters and z up, as Maya's: centimeters, y up.
UPRIGHT = np.array([[100.0, 0, 0, 0], [0, 0, 100.0, 0], [0, -100.0, 0, 0], [0, 0, 0, 1.0]])


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


def near(a, b, within=1e-3):
    a, b = np.asarray(a, "f8"), np.asarray(b, "f8")
    return a.shape == b.shape and bool(np.abs(a - b).max() <= within)


def empty():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def add(name, data=None, parent=None, at=(0, 0, 0)):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent, obj.location = parent, at
    return obj


def grid(name, across=1):
    """A strip of *across* quads along x, a meter each."""
    mesh = bpy.data.meshes.new(name)
    points = [(x, y, 0) for x in range(across + 1) for y in (0, 1)]
    mesh.from_pydata(points, [], [(2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1) for i in range(across)])
    mesh.uv_layers.new(name="map1")
    return mesh


def key(obj, path, *pairs):
    for frame, value in pairs:
        setattr(obj, path, value)
        obj.keyframe_insert(path, frame=frame)


class File:
    """What the open scene is stated as, read back."""

    def __init__(self, name, objects=None, span=None, options=None, looks=False, **sections):
        """*looks*: state the materials too, as a save does."""
        bpy.context.view_layer.update()
        self.stating = MaStating(list(objects or bpy.context.scene.objects), span, **(options or {}))
        if looks:
            self.stating.said = SceneSaid(self.stating.sent, media=os.path.join(tmp, f"{name}.media"))
        statements = {word: sections.pop(word) for word in ptk.MaLanding.STATEMENTS if word in sections}
        self.path = self.stating.write(os.path.join(tmp, f"{name}.ma"), sections, **statements)
        self.reading = ptk.MaReading(self.path)
        self.scene = self.reading.text
        self.values = ptk.MaEval(self.scene)

    def node(self, name):
        found = self.scene.find(name)
        return found[0] if found else None

    def path_of(self, name):
        """The path the file hangs the node *name* under, ``|a|b`` from the root."""
        node, names = self.node(name), []
        while node is not None:
            names.append(node.name)
            node = self.scene.nodes[node.parents[0]] if node.parents else None
        return "|" + "|".join(reversed(names))

    def world(self, name, frame=None):
        if frame is not None:
            self.values.go(frame)
        return np.array(self.values.world(self.node(name))).reshape(4, 4).T

    def of(self, node_type):
        return [node for node in self.scene.nodes.values() if node.type == node_type and not node.default]

    def points(self, shape, transform):
        """The points *shape* draws, in Maya's world, its deformers run."""
        mesh = ptk.MaMesh.of(self.values, self.node(shape))
        moved = mesh.points if mesh.skin is None else ptk.MaSkin(self.values, mesh.skin).moved(mesh.points)
        world = self.values.world(self.node(transform))
        return [ptk.MaMatrix.point(point, world) for point in moved]


def stood(obj, frame=None):
    """*obj*'s world in Maya's, its own axes as they are."""
    if frame is not None:
        bpy.context.scene.frame_set(frame)
    return UPRIGHT @ np.array(obj.matrix_world)


def drawn(obj):
    """The points *obj* draws, in Maya's world."""
    held = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    world = UPRIGHT @ np.array(held.matrix_world)
    return [(world @ np.array((*point.co, 1.0)))[:3] for point in held.data.vertices]


try:
    # ---- what the sender is told of units and faces --------------------------------
    scene = empty()
    scene.unit_settings.scale_length = 0.01
    scene.frame_start, scene.frame_end = 1, 10
    strip = add("strip", grid("strip", 2), at=(3, 0, 0))
    strip.data.materials.append(bpy.data.materials.new("one"))
    strip.data.materials.append(bpy.data.materials.new("two"))
    strip.data.polygons[1].material_index = 1
    strip.shape_key_add(name="rest")
    strip.shape_key_add(name="up").data[0].co.z = 1
    for frame, value in ((1, 0.0), (10, 1.0)):
        strip.data.shape_keys.key_blocks["up"].value = value
        strip.data.shape_keys.key_blocks["up"].keyframe_insert("value", frame=frame)
    twin = add("twin", strip.data, at=(0, 5, 0))
    said = File("as_it_is", span=(1, 10))
    check("one unit is the length the scene says", near(said.world("strip")[:3, 3], (3, 0, 0)), said.world("strip").tolist())
    meshes, before = len(bpy.data.meshes), [tuple(face.vertices) for face in strip.data.polygons]
    said = File("as_asked", span=(1, 10), options=dict(units=False, triangulate=True))
    check("one unit is a meter where the scene's own length is not asked for", near(said.world("strip")[:3, 3], (300, 0, 0)))
    (shape,) = [node for node in said.of("mesh") if not said.values.get(node, "intermediateObject")]
    held = ptk.MaMesh.of(said.values, shape)
    check("faces are cut into triangles", [len(face) for face in held.faces] == [3] * 4, held.faces)
    placed = said.reading.nodes.nodes.values()
    worn = {node.name: sorted(node.faces.get(face, 0) for face in range(4)) for node in placed if node.kind == "Mesh"}
    check(
        "a cut face wears what it wore, on each place the mesh is worn",
        worn == {"strip": [0, 0, 1, 1], "twin": [0, 0, 1, 1]},
        worn,
    )
    said.values.go(5)
    scene.frame_set(5)
    weight, up = said.values.number(said.of("blendShape")[0], "weight[0]"), strip.data.shape_keys.key_blocks["up"].value
    (key_said,) = said.reading.nodes.shapes(next(uid for uid, node in said.reading.nodes.nodes.items() if node.name == "strip"))
    check("a cut mesh plays its shape keys", abs(weight - up) < 1e-4 and list(key_said[3][0][1]) == [0], (weight, up, key_said))
    check(
        "the scene's own mesh is left as it was",
        (len(bpy.data.meshes), [tuple(face.vertices) for face in strip.data.polygons]) == (meshes, before),
    )

    # ---- places, and what plays -------------------------------------------------
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 20
    top = add("top", at=(1, 2, 3))
    top.rotation_euler = (0.3, -0.4, 0.5)
    kid = add("kid", grid("kid"), top, (0, 1, 0))
    kid.matrix_parent_inverse = Matrix.Translation((0.5, 0, 0))
    key(kid, "location", (1, (0, 1, 0)), (20, (4, 1, 0)))
    said = File("places", span=(1, 20))
    check(
        "each node stands where the scene has it, at every frame",
        all(near(said.world(o.name, frame), stood(o, frame)) for o in (top, kid) for frame in (1, 7, 20)),
        said.world("kid", 7).round(3).tolist(),
    )
    check("only what moves is keyed", [n.name for n in said.of("animCurveTL")] == ["kid_translateX"], [n.name for n in said.of("animCurveTL")])
    still = File("still")
    check("with no span nothing is", not still.of("animCurveTL"))

    told = File("told_z", span=(1, 20), options=dict(up="z"))
    check("a file says which way is up", (said.values.up, told.values.up) == ("y", "z"))
    flat = np.diag([100.0, 100.0, 100.0, 1.0])
    for frame in (1, 7, 20):
        scene.frame_set(frame)
        check(
            f"a Z-up file stands as the scene does, at {frame}",
            all(near(told.world(o.name, frame), flat @ np.array(o.matrix_world)) for o in (top, kid)),
            told.world("kid", frame).round(3).tolist(),
        )

    # ---- how a channel is held: what a rig reads and drives it by ------------------------
    # Measured, never assumed: each channel moved, the file written again, and the one
    # attribute it names read back as far as it says.
    scene = empty()
    top = add("top", at=(1, 2, 3))
    top.rotation_euler = (0.3, -0.4, 0.5)
    kid = add("kid", None, top, (0, 1, 0))
    kid.rotation_mode, kid.rotation_euler = "YXZ", (0.2, 0.1, -0.3)
    first = File("held")
    held = {}
    for obj, channel in ((top, "translate.z"), (top, "rotate.x"), (kid, "translate.x"), (kid, "rotate.y"), (kid, "scale.z")):
        made = next(m for n, m in first.stating.made.items() if n.name == obj.name and not n.bone)
        held[(obj.name, channel)] = first.stating.held(made, channel)
    wrong = []
    for (name, channel), got in held.items():
        path, index = MaStating.PATHS[channel]
        obj = bpy.data.objects[name]
        was = getattr(obj, path)[index]
        getattr(obj, path)[index] = was + 0.1
        bpy.context.view_layer.update()
        again = File(f"held_{name}_{channel.replace('.', '_')}")
        getattr(obj, path)[index] = was
        bpy.context.view_layer.update()
        if got is None:
            wrong.append((name, channel, None))
            continue
        attr, scale, offset = got
        value = float(again.values.get(again.node(name), attr))
        value = math.degrees(value) if attr.startswith("rotate") else value  # Maya keeps a turn in radians
        if not abs(value - ((was + 0.1) * scale + offset)) <= 1e-3:
            wrong.append((name, channel, got, value))
    check("a channel is held by the one attribute that moves with it, as far", not wrong, wrong)
    check(
        "a root's place is its translate in centimeters, along Maya's axes; a size its scale",
        (held[("top", "translate.z")], held[("kid", "scale.z")][:2]) == (("translateY", 100.0, 0.0), ("scaleZ", 1.0)),
        held,
    )
    check("a turn is counted in degrees", all(abs(abs(held[k][1]) - math.degrees(1.0)) < 1e-9 for k in (("top", "rotate.x"), ("kid", "rotate.y"))), held)

    # A node that turns about a point apart from its translate (a frozen control: its delta
    # location is its pivot) is held by its translate alone: a driver that read the slide of
    # a frozen control was refused on the way back, the pivot counted as part of the move.
    scene = empty()
    slide = add("slide", None, at=(0, 0, 0))
    slide.delta_location = (0.06, 0.03, 0.12)
    group = add("panel", at=(-0.04, -0.02, 0.05))
    group.rotation_euler = (0.0, 0.0, 0.5)
    knob = add("knob", None, group, (0, 0, 0))
    knob.delta_location = (0.03, -0.01, 0.02)
    first = File("held_pivot")
    wrong = []
    for obj, channel in ((slide, "translate.z"), (slide, "translate.x"), (knob, "translate.x"), (knob, "translate.y")):
        made = next(m for n, m in first.stating.made.items() if n.name == obj.name and not n.bone)
        got = first.stating.held(made, channel)
        index = MaStating.PATHS[channel][1]
        was = obj.location[index]
        obj.location[index] = was + 0.1
        bpy.context.view_layer.update()
        again = File(f"held_pivot_{obj.name}_{channel.replace('.', '_')}")
        obj.location[index] = was
        bpy.context.view_layer.update()
        if got is None:
            wrong.append((obj.name, channel, None))
            continue
        attr, scale, offset = got
        value = float(again.values.get(again.node(obj.name), attr))
        if not abs(value - ((was + 0.1) * scale + offset)) <= 1e-3 or not abs(offset) <= 1e-6:
            wrong.append((obj.name, channel, got, value))
    check("a node that turns about a point of its own is held by its translate, the point apart", not wrong, wrong)

    # A joint that sets its parent's size aside (Maya's segment scale compensation, a bone
    # that inherits no scale) is held as any other, under a parent sized unevenly.
    scene = empty()
    arm = add("legs", bpy.data.armatures.new("legs"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    hip = arm.data.edit_bones.new("hip")
    hip.head, hip.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    knee = arm.data.edit_bones.new("knee")
    knee.head, knee.tail, knee.parent, knee.inherit_scale = (0.0, 0.0, 1.0), (0.0, 0.0, 2.0), hip, "NONE"
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.pose.bones["hip"].scale = (1.5, 2.0, 1.5)
    bent = arm.pose.bones["knee"]
    bent.rotation_mode, bent.rotation_euler = "YXZ", (0.2, 0.1, -0.3)
    bpy.context.view_layer.update()
    first = File("held_apart")
    made = next(m for n, m in first.stating.made.items() if n.bone and n.name == "knee")
    # A factor measured through a rest the scene holds in single precision is a unit's where
    # it stands as near as that leaves it: one joint of a docked hose read its stretch
    # through a multiply by 0.99999899 its fourteen fellows did not have.
    units = [first.stating._unit(value) for value in (0.9999989867210388, -100.00008, 1.0001, 57.2957795 * 1.000004)]
    check("a factor a single-precision rest left of a unit is that unit", units[:2] == [1.0, -100.0] and units[2] == 1.0001 and units[3] == math.degrees(1.0), units)
    wrong = []
    for channel in ("rotate.x", "rotate.y", "rotate.z"):
        got = first.stating.held(made, channel)
        index = MaStating.PATHS[channel][1]
        was = bent.rotation_euler[index]
        bent.rotation_euler[index] = was + 0.1
        bpy.context.view_layer.update()
        again = File(f"held_apart_{channel.replace('.', '_')}")
        bent.rotation_euler[index] = was
        bpy.context.view_layer.update()
        if got is None:
            wrong.append((channel, None))
            continue
        attr, scale, offset = got
        value = math.degrees(float(again.values.get(again.node("knee"), attr)))
        if not abs(value - ((was + 0.1) * scale + offset)) <= 1e-3:
            wrong.append((channel, got, value))
    check("a joint that sets its parent's size aside is held by the one attribute that turns with it", not wrong, wrong)
    # What a long chain leaves of a turn in single precision (4e-5 degrees 25 joints down) is
    # none a size moves: the last two of 27 joints were held by no attribute, and their stretch lost.
    placed, held = first.stating._placed_by, []
    for noise in (4e-5, 4e-2):
        first.stating._placed_by = lambda node, path, index, by, basis=None, noise=noise, **how: placed(node, path, index, by, basis, **how) + np.array([0, 0, 0, noise * (by > 0.0), 0, 0, 0, 0, 0])
        held.append(first.stating.held(made, "scale.x"))
    first.stating._placed_by = placed
    check("a size is held by its scale through the noise of a turn, not through a turn", held[0] is not None and held[0][0].startswith("scale") and held[1] is None, held)

    # A bone at rest far from where its armature counts from has channels of 0, yet its place is held in single
    # precision all the same: moved by a step of its own channels' size alone, a limb of a scene in centimeters was
    # told by a factor of 0.9999885, and one drawn all but straight then reached 0.02 cm elsewhere.
    scene = empty()
    scene.unit_settings.scale_length = 0.01
    arm = add("limb", bpy.data.armatures.new("limb"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above, told = None, []
    for at in range(12):
        bone = arm.data.edit_bones.new(f"reach{at}")
        bone.head = above.tail if above else (0.0, 90.0, 0.0)
        bone.tail, bone.parent, bone.inherit_scale = bone.head + Vector((3.1, 19.370479, -4.7)), above, "NONE"
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    for at, bone in enumerate(arm.pose.bones):
        bone.rotation_mode, bone.rotation_euler = "XYZ", (0.3 * math.sin(at), 0.2, -0.1 * at)
    reach = arm.pose.bones["reach11"].constraints.new("IK")  # so its world tells where each stands
    reach.target, reach.chain_count = add("grip", at=(45.0, 150.0, 60.0)), 11
    bpy.context.view_layer.update()
    first = File("held_far")
    for made in (made for node, made in first.stating.made.items() if node.bone and node.name != "reach0"):
        told += [(made.name, channel, abs((first.stating.held(made, channel) or ("", 0.0))[1])) for channel in ("translate.x", "translate.y", "translate.z", "rotate.x", "scale.y")]
    wrong = [each for each in told if each[2] != (math.degrees(1.0) if each[1] == "rotate.x" else 1.0)]
    check("a bone at rest far off is held by the unit it is, as one that has moved is", len(told) == 55 and not wrong, wrong)

    # What a solver gives a bone, its own channels hold beneath: the file can state the
    # joint by those alone (``ptk.MaChannels.own_place``), as it does once the solver is off.
    scene = empty()
    arm = add("spine", bpy.data.armatures.new("spine"), at=(0, 0, 1))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at in range(3):
        bone = arm.data.edit_bones.new(f"s{at}")
        bone.head, bone.tail, bone.parent = (0.0, at * 0.5, 0.0), (0.0, at * 0.5 + 0.5, 0.0), above
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    goal = add("goal", at=(0.6, 0.9, 1.4))
    root, tip = arm.pose.bones["s0"], arm.pose.bones["s2"]
    root.location = (0.05, 0.0, 0.1)
    for bone, turn in ((root, (0.0, 0.0, 0.2)), (tip, (0.1, 0.0, 0.0))):
        bone.rotation_mode, bone.rotation_euler = "XYZ", turn
    reach = tip.constraints.new("IK")
    reach.target, reach.chain_count = goal, 3
    bpy.context.view_layer.update()
    first = File("own")
    owned = {m.name: first.stating.own_place(m) for n, m in first.stating.made.items() if n.bone}
    reach.mute = True
    bpy.context.view_layer.update()
    alone = File("own_alone")
    wrong = []
    for name, got in owned.items():
        node = alone.node(name)
        want = [[float(alone.values.get(node, what + axis)) for axis in "XYZ"] for what in ("translate", "rotate", "scale")]
        want[1] = [math.degrees(v) for v in want[1]]  # Maya keeps a turn in radians
        if got is None or any(not abs(a - b) <= 1e-3 for one, two in zip(got, want) for a, b in zip(one, two)):
            wrong.append((name, None if got is None else [list(map(float, part)) for part in got], want))
    solved = [float(first.values.get(first.node("s0"), "rotate" + axis)) for axis in "XYZ"]
    check(
        "a bone a solver poses is stated, where asked, by its own channels alone",
        not wrong and max(abs(math.degrees(a) - b) for a, b in zip(solved, owned["s0"][1])) > 1.0,
        wrong or (solved, owned),
    )
    check("an object's own place is not asked of the file", first.stating.own_place(next(m for n, m in first.stating.made.items() if n.name == "goal")) is None)

    # What stays put is judged at the largest size its parent takes, wherever the scene's
    # clock stands as the file is written: under a parent that grows, a small move is one.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 20
    grow = add("grow")
    key(grow, "scale", (1, (0.01, 0.01, 0.01)), (20, (1, 1, 1)))
    drift = add("drift", grid("drift"), grow)
    key(drift, "location", (1, (0, 0, 0)), (20, (0.0005, 0, 0)))
    scene.frame_set(1)
    grown = [n.name for n in File("grown", span=(1, 20)).of("animCurveTL")]
    check("a small move under a parent that grows is keyed", "drift_translateX" in grown, grown)

    # ---- shared meshes, and what they wear -----------------------------------------
    scene = empty()
    sheet = grid("sheet", 4)
    for name in ("red", "blue"):
        sheet.materials.append(bpy.data.materials.new(name))
    for face in (1, 3):
        sheet.polygons[face].material_index = 1
    one, two = add("one", sheet), add("two", sheet, at=(0, 3, 0))
    bare = add("bare", grid("bare"))
    said = File("shared")
    shape = said.node("sheet")
    check("a mesh two objects share is one shape under both", [said.scene.nodes[uid].name for uid in shape.parents] == ["one", "two"])
    # Added: 2026-12-18. Every shape went back as <node>Shape: a round trip renamed each
    # shape a person or Maya had named otherwise.
    check(
        "a shape is named as its data, where that is not its object's name (Blender's own)",
        [said.node(name).type for name in ("sheet", "bareShape")] == ["mesh", "mesh"],
    )
    groups = {}
    for node in said.of("shadingEngine"):
        surface = said.scene.nodes[node.sources["surfaceShader"][0]]
        groups[surface.name] = sum(plug.startswith("dagSetMembers") for plug in node.sources)
    check("each part of it is worn once by each", groups.get("red") == groups.get("blue") == 2, groups)
    listed = [ptk.MaMesh.group_faces(value[1]) for name, value in shape.values.items() if name.endswith("objectGrpCompList")]
    check("by the faces that name it", sorted(listed) == [[0, 2], [0, 2], [1, 3], [1, 3]], listed)
    default = said.node("initialShadingGroup")
    members = [said.scene.nodes[uid].name for plug, (uid, _out) in default.sources.items() if plug.startswith("dagSetMembers")]
    check("a bare one wears Maya's own", members == ["bareShape"], members)
    mesh = ptk.MaMesh.of(said.values, shape)
    check(
        "points, faces and UVs are the mesh's own",
        near(mesh.points, [v.co for v in sheet.vertices], 1e-6)
        and mesh.faces == [list(p.vertices) for p in sheet.polygons]
        and [name for name, *_rest in mesh.uv_sets] == ["map1"],
        mesh.faces,
    )

    # A material named as the shader every Maya scene has is that shader, worn through
    # the shading group every scene has, whose wire to it the file never states.
    # Regression (2026-12-18): the writer read that wire and stopped with a KeyError.
    empty()
    worn = grid("worn")
    worn.materials.append(bpy.data.materials.new("standardSurface1"))
    add("worn", worn)
    said = File("default_shader")
    default = said.node("initialShadingGroup")
    members = [said.scene.nodes[uid].name for plug, (uid, _out) in default.sources.items() if plug.startswith("dagSetMembers")]
    check("a material named as Maya's own shader is worn as it", members == ["wornShape"], members)
    # One a person changed is a material of its own: Maya's import leaves the shader every
    # scene has as it is, so a value said on it would never arrive (measured, 2026-12-19).
    tree = btk.MatUtils.get_node_tree(worn.materials[0], create=True)
    next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Roughness"].default_value = 0.93
    said = File("default_shader_changed", looks=True)
    own = [(n.name, round(said.values.number(n, "specularRoughness"), 4)) for n in said.of("standardSurface") if not n.default]
    default = said.node("initialShadingGroup")
    members = [said.scene.nodes[uid].name for plug, (uid, _out) in default.sources.items() if plug.startswith("dagSetMembers")]
    check("one a person changed is a material of its own, its values with it", own == [("standardSurface2", 0.93)] and not members, (own, members))

    # A map that reads another UV set than the mesh's first names it, and Maya's node for that
    # asks each mesh that wears the material.
    empty()
    glow = bpy.data.materials.new("glow")
    tree = btk.MatUtils.get_node_tree(glow, create=True)
    image = bpy.data.images.new("lit", 2, 2)
    image.filepath_raw, image.file_format = os.path.join(tmp, "lit.png"), "PNG"
    image.save()
    surface = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    for socket, layer in (("Base Color", "map1"), ("Emission Color", "baked")):
        texture, named = tree.nodes.new("ShaderNodeTexImage"), tree.nodes.new("ShaderNodeUVMap")
        texture.image, named.uv_map = image, layer
        tree.links.new(named.outputs["UV"], texture.inputs["Vector"])
        tree.links.new(texture.outputs["Color"], surface.inputs[socket])
    walls = [add(name, grid(name), at=(0, i, 0)) for i, name in enumerate(("wall", "floor"))]
    for wall in walls:
        wall.data.uv_layers.new(name="baked")
        wall.data.materials.append(glow)
    said = File("lit", looks=True)
    (chooser,) = said.of("uvChooser")
    asked = {said.scene.nodes[uid].name: out for plug, (uid, out) in chooser.sources.items() if plug.startswith("uvSets[")}
    check("a map on another UV set asks each mesh for it by name", asked == {f"{n}Shape": "uvSet[1].uvSetName" for n in ("wall", "floor")}, asked)
    (entry,) = said.reading.materials()[ptk.HandoffManifest.MATERIALS]
    sets = {stated["channel"]: (stated.get("uv") or {}).get("set") for stated in entry["maps"]}
    check("and the file reads back so", sets == {"baseColor": None, "emission": "baked"}, sets)

    # An image in the project of the file written is named as Maya names a file of its project:
    # by its path in the project, whether it is there or lost. One outside stays as it is.
    empty()
    project = os.path.join(tmp, "project")
    ptk.Workspace.create(project)
    paint = bpy.data.materials.new("paint")
    tree = btk.MatUtils.get_node_tree(paint, create=True)
    surface = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    for socket, where in (
        ("Base Color", os.path.join(project, "sourceimages", "gone.png")),
        ("Emission Color", os.path.join(tmp, "elsewhere", "far.png")),
    ):
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.new(os.path.basename(where), 2, 2)
        texture.image.filepath = where
        tree.links.new(texture.outputs["Color"], surface.inputs[socket])
    add("wall", grid("wall")).data.materials.append(paint)
    stating = MaStating(list(bpy.context.scene.objects))
    stating.said = SceneSaid(stating.sent, media=os.path.join(tmp, "paint.media"))
    written = stating.write(os.path.join(project, "scenes", "paint.ma"))
    named = sorted(str(node.values.get("fileTextureName")) for node in ptk.MaReading(written).text.nodes.values() if node.type == "file")
    far = os.path.join(tmp, "elsewhere", "far.png").replace("\\", "/")
    check("an image of the project is named by its path in it, one outside as it is", named == sorted(["sourceimages/gone.png", far]), named)

    # Maya reads no groups off a shape that is given its geometry: they are put in on the way.
    scene = empty()
    sheet = grid("sheet", 4)
    for name in ("red", "blue"):
        sheet.materials.append(bpy.data.materials.new(name))
    for face in (1, 3):
        sheet.polygons[face].material_index = 1
    bent = add("bent", sheet)
    bent.shape_key_add(name="rest")
    bent.shape_key_add(name="up").data[0].co.z = 1
    said = File("bent")
    shape, way, parts = said.node("sheet"), [], {}  # its data's name
    at, plug = shape.sources["inMesh"]
    while plug == "outputGeometry" and said.scene.nodes[at].type == "groupParts":
        part = said.scene.nodes[at]
        group, _out = part.sources["groupId"]
        worn = next(
            said.scene.nodes[said.scene.nodes[uid].sources["surfaceShader"][0]].name
            for uid, _into in said.scene.nodes[group].outs["message"]
        )
        parts[worn] = ptk.MaMesh.group_faces(said.values.stored(part, "inputComponents")[1])
        at, plug = part.sources["inputGeometry"]
    check("the faces of a mesh a deformer gives are said on the way to it", parts == {"red": [0, 2], "blue": [1, 3]}, parts)
    check("after what reshapes it", said.scene.nodes[at].type == "blendShape", said.scene.nodes[at].type)
    nodes = ptk.MaReading(said.path).nodes
    shape = nodes.scene.find("sheet")[0]
    made, faces = nodes.worn(shape, nodes.scene.chains(shape.id)[0])
    read = [made[faces[face]].name for face in sorted(faces)]
    check("and read back as they were", read == ["red", "blue", "red", "blue"], read)

    # ---- curves -----------------------------------------------------------------------
    scene = empty()

    def curve(name, kind, points, closed=False, **options):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        line = data.splines.new(kind)
        if kind == "BEZIER":
            line.bezier_points.add(len(points) - 1)
            for held, at in zip(line.bezier_points, points):
                held.co, held.handle_left_type, held.handle_right_type = at, "AUTO", "AUTO"
        else:
            line.points.add(len(points) - 1)
            for held, at in zip(line.points, points):
                held.co = (*at, 1.0)
        line.use_cyclic_u = closed
        for option, value in options.items():
            setattr(line, option, value)
        return add(name, data)

    bend = [(0, 0, 0), (1, 2, 0), (3, 1, 1), (4, 0, 0), (6, 1, 0)]
    made = [
        curve("bezier", "BEZIER", bend),
        curve("ring", "BEZIER", bend[:4], True),
        curve("poly", "POLY", bend),
        curve("nurbs", "NURBS", bend, order_u=4, use_endpoint_u=True),
        curve("loop", "NURBS", bend, True, order_u=4),
    ]
    made[0].data.bevel_depth = 0.0
    tube = curve("tube", "BEZIER", bend[:2])
    tube.data.bevel_depth = 0.1
    said = File("curves")
    off = {}
    for obj in made:
        held = ptk.MaCurveShape.of(said.values, said.node(f"{obj.name}Shape"))
        low, high = held.domain
        mine = np.array([held.at(low + (high - low) * at / 400) for at in range(401)])
        obj.data.resolution_u = 12
        theirs = np.array([v.co for v in obj.to_mesh().vertices])
        # Each point Blender draws lies on Maya's curve (a step of the walk, at most, apart).
        off[obj.name] = float(ptk.RigVerify.worst(np.linalg.norm(mine - at, axis=1).min() for at in theirs))
        obj.to_mesh_clear()
    check("a curve is a curve, where the scene draws it", ptk.RigVerify.worst(off.values()) < 0.03, off)
    check("one made into a surface goes as the mesh it makes", said.node("tubeShape").type == "mesh")
    loop = ptk.MaCurveShape.of(said.values, said.node("loopShape"))
    scene = empty()
    three = bpy.data.curves.new("curveShape2", "CURVE")
    for _ in range(3):
        line = three.splines.new("POLY")
        line.points.add(1)
    add("ctrl", three)
    said = File("named curves")
    shapes = sorted(node.name for node in said.of("nurbsCurve"))
    check(
        "each spline of a curve is a shape of its data's name, the next numbered as Maya numbers them",
        shapes == ["curveShape2", "curveShape3", "curveShape4"],
        shapes,
    )
    check("a periodic one's knots are counted as Maya counts them, from before its start", (loop.form, loop.knots[:3]) == (2, [-2, -1, 0]), (loop.form, loop.knots))

    # ---- what moves a mesh -------------------------------------------------------------
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    arm = add("rig", bpy.data.armatures.new("rig"), at=(0, 0, 1))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at in range(2):
        bone = arm.data.edit_bones.new(f"bone{at}")
        bone.head, bone.tail, bone.roll = (2 * at, 0.5, 0), (2 * at + 2, 0.5, 0), 0.3
        bone.parent, above = above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    skinned = add("skinned", grid("skinned", 4), arm, (0, 0, 0.2))
    for at in range(2):
        group = skinned.vertex_groups.new(name=f"bone{at}")
        for vert in skinned.data.vertices:
            share = min(max((vert.co.x - 1.0) / 2.0, 0.0), 1.0)
            group.add([vert.index], share if at else 1.0 - share, "REPLACE")
    skinned.modifiers.new("Armature", "ARMATURE").object = arm
    for frame, turn in ((1, 0.0), (10, 1.2)):
        pose = arm.pose.bones["bone1"]
        pose.rotation_mode, pose.rotation_euler = "XYZ", (0, 0, turn)
        pose.keyframe_insert("rotation_euler", frame=frame)
    shaped = add("shaped", grid("shaped", 2), at=(0, 5, 0))
    shaped.shape_key_add(name="Basis")
    lifted = shaped.shape_key_add(name="lift up")
    for at in (0, 1):
        lifted.data[at].co.z += 2.0
    for frame, value in ((1, 0.0), (10, 1.0)):
        lifted.value = value
        lifted.keyframe_insert("value", frame=frame)
    # A sound that plays twice is one track with two spans, which Blender has as a strip and its copy.
    import wave

    from blendertk.anim_utils.shots._shots import _BlenderShotTransfer as Sounds
    heard = os.path.join(tmp, "vo.wav")
    with wave.open(heard, "wb") as clip:
        clip.setnchannels(1), clip.setsampwidth(2), clip.setframerate(8000), clip.writeframes(b"\0\0" * 8000)
    twice = [{"name": "vo", "file": heard, "start": at, "end": at + 6.0, "offset": 0.0} for at in (1.0, 30.0)]
    Sounds.write_audio(twice), Sounds.write_audio(twice)
    check("a sound that plays twice is a strip and its copy, once", sorted(row["name"] for row in Sounds.audio()) == ["vo", "vo.001"], Sounds.audio())
    strips = scene.sequence_editor.strips
    strips["vo.001"].mute = True
    check("a muted strip is none of the scene's sounds", [row["name"] for row in Sounds.audio()] == ["vo"])
    for strip in list(strips):
        strips.remove(strip)
    # What moves by the frame alone is played at every frame: with no key there is nothing to
    # say where it stands still, and a swing may stand where it stood at each frame looked at.
    swung, blinked = add("swung"), add("blinked")
    for obj, text in ((swung, "sin(frame / 30 * 2 * pi)"), (blinked, "3.0 if 60 < now < 80 else 0.0")):
        driver = obj.driver_add("location", 0).driver
        driver.type, driver.expression = "SCRIPTED", text
        if "now" in text:
            read = driver.variables.new()
            read.name, read.targets[0].id_type = "now", "SCENE"
            read.targets[0].id, read.targets[0].data_path = scene, "frame_current"
    for obj, wanted in ((swung, {8: math.sin(8 / 30 * 2 * math.pi)}), (blinked, {70: 3.0, 100: 0.0})):
        alone = File("by_frame", [obj], span=(1, 241))
        found = {frame: round(float(alone.world(obj.name, frame)[0, 3]) / 100.0, 4) for frame in wanted}
        check(f"what moves by the frame alone plays: {obj.name}", all(abs(found[at] - x) < 1e-3 for at, x in wanted.items()), found)
    for obj in (swung, blinked):
        bpy.data.objects.remove(obj)
    said = File("moved", span=(1, 10))
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        said.values.go(frame)
        check(f"a skin follows its joints at {frame}", near(said.points("skinnedShape", "skinned"), drawn(skinned), 0.01))
        weight = said.values.number(said.of("blendShape")[0], "weight[0]")
        check(f"a shape key plays at {frame}", abs(weight - lifted.value) < 1e-4, (weight, lifted.value))
    joints = said.of("joint")
    check("each bone is a joint under the one above", [said.scene.path_to(said.scene.chains(j.id)[0]) for j in joints] == ["bone0", "bone1"])
    # Written locked, one its author left free came home locked: no pure mapping.
    check("a skinned mesh is locked as its object is", not any(flags.get("lock") for flags in said.node("skinned").flags.values()), said.node("skinned").flags)
    over = [said.scene.nodes[uid].name for uid in said.node("skinned").parents]
    check("a skinned mesh hangs under what it hangs under here", over == ["rig"], over)
    # Bug, fixed 2026-12-24: one whose rig stood still took what it hangs under there, so a hand
    # that moved the rig in Maya moved its mesh twice as far. It takes nothing of it, moved or not;
    # with something hung under it, it takes it all, its skin counts from it, and both go along.
    for follows in (False, True):
        eyes = add("eyes", grid("eyes"), skinned, at=(0, 0.3, 0)) if follows else None
        hand = File("by_hand", span=(1, 10))
        how = "with something under it" if follows else "alone"
        takes = hand.values.get(hand.node("skinned"), "inheritsTransform")
        check(f"a skinned mesh {how} takes {'what' if follows else 'nothing of what'} its still rig is", bool(takes) is follows, takes)
        stood_at = [np.array(hand.points("skinnedShape", "skinned")), hand.world("bone1")[:3, 3], hand.world("eyes")[:3, 3] if follows else None]
        rig_at = hand.values.three(hand.node("rig"), "translate")
        hand.scene.put(hand.node("rig"), "t", rig_at[0] + 100.0, *rig_at[1:], kind="double3")
        hand.values.forget()
        gone = [np.array(hand.points("skinnedShape", "skinned")), hand.world("bone1")[:3, 3], hand.world("eyes")[:3, 3] if follows else None]
        went = [np.round(np.atleast_2d(b - a).mean(axis=0), 3).tolist() for a, b in zip(stood_at, gone) if a is not None]
        check(f"a hand that moves its rig there moves it once, {how}, as its joints", all(near(move, (100, 0, 0), 0.01) for move in went), went)
        if follows:
            bpy.data.objects.remove(eyes)
    # Under an armature that moves it stays there, taking nothing of it (inheritsTransform
    # off): Maya's skin would move it twice. Its own channels place it there, as a root's do
    # (what its parent's inverse holds is no channel), and its skin is bound through the rest.
    arm.keyframe_insert("location", frame=1)
    arm.location.x += 1.0
    arm.keyframe_insert("location", frame=10)
    moved = File("moved_arm", span=(1, 10))
    over = [moved.scene.nodes[uid].name for uid in moved.node("skinned").parents]
    check("and under an armature that moves, taking nothing of it", over == ["rig"] and moved.values.get(moved.node("skinned"), "inheritsTransform") is False, over)
    check("its own channels place it there as a root's do", near(moved.values.three(moved.node("skinned"), "translate"), (0, 20, 0), 1e-4), moved.values.three(moved.node("skinned"), "translate"))
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        moved.values.go(frame)
        check(f"its joints alone move it under its armature, at {frame}", near(moved.points("skinnedShape", "skinned"), drawn(skinned), 0.01))
    arm.animation_data_clear()
    arm.location.x -= 1.0
    # A skin is named as the modifier that binds it; Blender's own name for one is Maya's.
    check("a skin Blender named itself is named as Maya names one", [n.name for n in said.of("skinCluster")] == ["skinCluster1"], [n.name for n in said.of("skinCluster")])
    skinned.modifiers[0].name = "legs_skin"
    renamed = File("moved_named")
    skinned.modifiers[0].name = "Armature"
    check("one a person named keeps the name", [n.name for n in renamed.of("skinCluster")] == ["legs_skin"], [n.name for n in renamed.of("skinCluster")])
    blend = said.of("blendShape")[0]
    check("a key's name is one Maya can hold", "lift_up" in str(blend.text), blend.name)
    # Under a moving node its armature hangs under too, it moves with its armature here; in
    # Maya it takes nothing of that node (inheritsTransform off), standing where it is bound.
    bay = add("bay")
    arm.parent = bay
    bound = skinned.matrix_world.copy()
    skinned.parent = bay
    skinned.matrix_world = bound
    for frame, rise in ((1, 0.0), (10, 2.0)):
        bay.location.z = rise
        bay.keyframe_insert("location", frame=frame)
    docked = File("docked", span=(1, 10))
    over = [docked.scene.nodes[uid].name for uid in docked.node("skinned").parents]
    check("a skinned mesh under a moving node its armature hangs under too stays under it", over == ["bay"], over)
    check("and takes nothing of it", docked.values.get(docked.node("skinned"), "inheritsTransform") is False)
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        docked.values.go(frame)
        check(f"its joints alone move it, at {frame}", near(docked.points("skinnedShape", "skinned"), drawn(skinned), 0.01))
    # Its bind pose says one frame with its skin: what its joints hang under stood, as
    # bound, where the joints' own binds were measured from. A reader that stands the
    # armature by one and its bones by the other has each bone resting a whole move off.
    scene.frame_set(10)
    binds, at = docked.reading.nodes.binds, {held.name: uid for uid, held in docked.reading.nodes.nodes.items()}
    for bone in arm.data.bones:
        rests = np.linalg.inv(docked.world("rig", 10)) @ UPRIGHT @ np.array(arm.matrix_world) @ np.array(bone.matrix_local)
        said = np.linalg.inv(binds[at["rig"]]) @ binds[at[bone.name]]
        check(f"{bone.name} was bound where it rests over its armature", near(said[:3, 3], rests[:3, 3], 1e-3), (said[:3, 3], rests[:3, 3]))
    check("and what its armature hangs under stood there too", near(np.linalg.inv(binds[at["bay"]]) @ binds[at["rig"]], np.linalg.inv(docked.world("bay", 10)) @ docked.world("rig", 10), 1e-3))
    # In a group of its own there, the group is what takes nothing of the bay, as a rig's
    # geometry group does in Maya: the group's channels place it as a root's, the mesh's
    # are its own under it.
    geo = add("geo", parent=bay, at=(0.5, 0, 0))
    scene.frame_set(1)
    bound = skinned.matrix_world.copy()
    skinned.parent = geo
    skinned.matrix_world = bound
    bpy.context.view_layer.update()
    here = np.array(skinned.matrix_basis)
    grouped = File("grouped", span=(1, 10))
    over = [grouped.scene.nodes[uid].name for uid in grouped.node("skinned").parents]
    check("a skinned mesh in a group under that node stays in its group", over == ["geo"], over)
    check(
        "the group takes nothing of the node, the mesh all of its group",
        grouped.values.get(grouped.node("geo"), "inheritsTransform") is False and grouped.values.get(grouped.node("skinned"), "inheritsTransform") is not False,
    )
    check("the group's channels place it as a root's do", near(grouped.values.three(grouped.node("geo"), "translate"), (50, 0, 0), 1e-4), grouped.values.three(grouped.node("geo"), "translate"))
    check(
        "and the mesh's its own in the group",
        near(grouped.values.three(grouped.node("skinned"), "translate"), here[:3, 3], 1e-4),
        (grouped.values.three(grouped.node("skinned"), "translate"), here[:3, 3].tolist()),
    )
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        grouped.values.go(frame)
        check(f"its joints alone move it in its group, at {frame}", near(grouped.points("skinnedShape", "skinned"), drawn(skinned), 0.01))
    # Under a root of a file, which holds its unit and stands up in its delta rotation, both count: they are no motion.
    for up in (0.0, math.pi / 2):
        bay.scale, bay.delta_rotation_euler = (0.01, 0.01, 0.01), (up, 0.0, 0.0)
        bpy.context.view_layer.update()
        rooted = File("grouped_root", span=(1, 10))
        said = {name: [round(v, 4) for v in rooted.values.three(rooted.node("geo"), name)] for name in ("translate", "scale")}
        check(f"under a file's root, turned by {up:.2f}, its channels are in that file's unit", said == {"translate": [0.5, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}, said)
        ways = rooted.world("geo", 1)[:3, :3]
        check(f"and stands as such a root does, turned by {up:.2f}", np.allclose(ways, np.eye(3) if up else UPRIGHT[:3, :3] * 0.01, atol=1e-4), ways.tolist())
    bay.scale, bay.delta_rotation_euler = (1.0, 1.0, 1.0), (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    # A group measured from the point it turns about (its delta location, Maya's pivot)
    # states what it holds from its own point: the mesh's channels are still its own.
    geo.delta_location = (0.0, 0.25, 0.0)
    bpy.context.view_layer.update()
    here = np.array(skinned.matrix_basis)
    pivoted = File("grouped_pivot", span=(1, 10))
    told = {short: [round(v, 4) for v in pivoted.values.three(pivoted.node("geo"), long)] for short, long in (("t", "translate"), ("rp", "rotatePivot"), ("sp", "scalePivot"))}
    check("a group that turns about a point of its own states it as its pivot", told == {"t": [50.0, 0.0, 0.0], "rp": [0.0, 25.0, 0.0], "sp": [0.0, 25.0, 0.0]}, told)
    # The point is told along the group's own axes, as Maya reads one; its place is Blender's 0.25 m along Y.
    place = [round(float(v), 4) for v in np.sum([pivoted.values.three(pivoted.node("geo"), name) for name in ("translate", "rotatePivot", "rotatePivotTranslate")], axis=0)]
    check("and it stands where the group turns about it", place == [50.0, 0.0, -25.0], place)
    check(
        "and the mesh in it keeps its own translate",
        near(pivoted.values.three(pivoted.node("skinned"), "translate"), here[:3, 3], 1e-4),
        (pivoted.values.three(pivoted.node("skinned"), "translate"), here[:3, 3].tolist()),
    )
    for frame in (1, 10):
        scene.frame_set(frame)
        pivoted.values.go(frame)
        check(f"its joints alone move it there, at {frame}", near(pivoted.points("skinnedShape", "skinned"), drawn(skinned), 0.01))
    geo.delta_location = (0.0, 0.0, 0.0)
    # A group that holds more than skinned meshes moves with the bay, as here: the mesh
    # alone takes nothing of what it hangs under.
    add("prop", grid("prop"), geo)
    mixed = File("grouped_mixed", span=(1, 10))
    check(
        "a group that holds more than skinned meshes takes all of its node, the mesh nothing",
        mixed.values.get(mixed.node("geo"), "inheritsTransform") is not False and mixed.values.get(mixed.node("skinned"), "inheritsTransform") is False,
    )
    for frame in (1, 10):
        scene.frame_set(frame)
        mixed.values.go(frame)
        check(f"its joints alone move it beside what its group holds, at {frame}", near(mixed.points("skinnedShape", "skinned"), drawn(skinned), 0.01))

    # ---- a chain that stretches --------------------------------------------------------------
    # Its bones set their parent's scale aside, as Maya's joints do, and each frame's sizes
    # are the frame's own: read off another, a joint is as far off as it grew.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 5
    arm = add("chain", bpy.data.armatures.new("chain"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at in range(3):
        bone = arm.data.edit_bones.new(f"link{at}")
        bone.head, bone.tail = (0.0, 0.0, 0.1 * at), (0.0, 0.0, 0.1 * (at + 1))
        bone.parent, bone.inherit_scale, above = above, "NONE", bone
    bpy.ops.object.mode_set(mode="OBJECT")
    for pose in arm.pose.bones:
        pose.rotation_mode = "XYZ"
        for frame, turn, size in ((1, 0.0, 1.0), (5, 0.7, 1.8)):
            pose.rotation_euler.x, pose.scale.y = turn, size
            pose.keyframe_insert("rotation_euler", frame=frame)
            pose.keyframe_insert("scale", frame=frame)
    said, off = File("chain", span=(1, 5)), 0.0
    for frame in range(1, 6):
        scene.frame_set(frame)
        for pose in arm.pose.bones:
            want = (UPRIGHT @ np.array(arm.matrix_world @ pose.matrix))[:3, 3]
            off = ptk.RigVerify.worst((off, float(np.abs(said.world(pose.name, frame)[:3, 3] - want).max())))
    check("a chain that stretches stands where it does here on every frame", off < 1e-3, off)

    # ---- what a conversion made for itself ---------------------------------------------------
    # The armature the making hangs a file's root joints under (``MaMaking.ROOT``) stands for
    # no node of the file: stated again, what hung under it stands at the file's root.
    def skeleton(name, mark):
        scene = empty()
        scene.frame_start, scene.frame_end = 1, 10
        arm = add(name, bpy.data.armatures.new(name), at=(0, 0, 1))
        if mark:
            arm[NodeUtils.MAYA_NODE_TYPE_PROP] = MaMaking.WORLD
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        above = None
        for at, bone_name in enumerate(("hip", "knee")):
            bone = arm.data.edit_bones.new(bone_name)
            bone.head, bone.tail = (0, 0, at), (0, 0, at + 1)
            bone.parent, above = above, bone
        bpy.ops.object.mode_set(mode="OBJECT")
        add("held", grid("held"), arm, (1, 0, 0))
        key(arm, "location", (1, (0, 0, 1)), (10, (2, 0, 1)))
        return arm

    arm = skeleton("Armature", True)
    said = File("root", span=(1, 10))
    check("the armature that stood for the scene's root is no node of the file", said.node("Armature") is None, [n.name for n in said.of("transform")])
    check("its joints stand at the file's root", said.node("hip") is not None and not said.node("hip").parents, said.node("hip") and said.node("hip").parents)
    check("and so does what hung under it", said.node("held") is not None and not said.node("held").parents)
    off = 0.0
    for frame in (1, 5, 10):
        bpy.context.scene.frame_set(frame)
        want = UPRIGHT @ np.array(arm.matrix_world @ arm.pose.bones["hip"].matrix)
        off = ptk.RigVerify.worst((off, float(np.abs(said.world("hip", frame)[:3, 3] - want[:3, 3]).max())))
        off = ptk.RigVerify.worst((off, float(np.abs(said.world("held", frame)[:3, 3] - stood(bpy.data.objects["held"])[:3, 3]).max())))
    check("each where it stood, on every frame", off < 1e-3, off)

    arm = skeleton("legs", False)
    said = File("own_armature", span=(1, 10))
    over = said.node("hip").parents
    check("an armature a person made is a node as any other", said.node("legs") is not None and [said.scene.nodes[i].name for i in over] == ["legs"], over)
    # A joint sets only a parent joint's size aside (Maya wires that size to it): one under
    # no joint has none to set aside, so its flag stays Maya's own and nothing is wired.
    flags = {name: (bool(said.values.get(said.node(name), "segmentScaleCompensate")), "inverseScale" in said.node(name).sources) for name in ("hip", "knee")}
    check("a joint under no joint keeps Maya's own flag, and no size is wired to it", flags["hip"] == (True, False), flags)
    check("one under a joint takes its parent's size, as its bone does", flags["knee"] == (False, True), flags)

    # What a rig's build made for itself (``RigGraphBuilder.is_helper``) is no node of the
    # file either, save one that something stated hangs under or is rigged by.
    def rigged():
        """Two nodes of the scene, a helper of a rig's build, and one that holds a node."""
        scene = empty()
        add("ctl")
        add("rod")
        add("helper")["rig_graph"] = "space"
        holder = add("holder")
        holder["rig_graph"] = "space"
        add("mine", grid("mine"), holder, (0, 0, 1))
        return scene

    scene = rigged()
    said = File("helpers", shown={"helper": 0})
    check("what a rig's build made for itself is left out, and nothing is missed of it", said.node("helper") is None and "helper" not in str(said.stating.notices), said.stating.notices)
    check("one that holds a node of the scene stays", said.node("holder") is not None and [said.scene.nodes[i].name for i in said.node("mine").parents] == ["holder"])
    check("and what hangs under it stands where it did", near(said.world("mine"), stood(bpy.data.objects["mine"])), said.world("mine").round(3).tolist())

    scene = rigged()
    bpy.data.objects["helper"].name = "ctl.up"
    record = {"id": "r", "shape": "transform", "op": "aim", "target": {"id": "/ctl_up"}, "sources": [{"id": "/ctl_up"}]}
    tried = []
    apply = lambda section, _builder, nodes, **_named: tried.append([node.name for node in nodes])
    with mock.patch.object(ptk.RigTransfer, "apply", apply):
        File("helped", rig={"graph": {"records": [record]}})
        check("a record only helpers are in rigs nothing the file states", not tried, tried)
        record = dict(record, target={"id": "/rod"}, sources=[{"id": "/ctl_up"}])
        said = File("needed", rig={"graph": {"records": [record]}})
        check("a helper something stated is rigged by is there for it", len(tried) == 1 and "ctl_up" in tried[0], tried)

    # A scene an older release remembered an arrival in is stated as any other: nothing reads
    # the record, and a stamp left on a node is an attribute of a person's own.
    scene = rigged()
    DataNodes.write(ptk.Scope.PRIVATE, "arrival", '{"arrivals": [{"native": {"nodes": {"ctl": "0"}}, "landed": {"ctl": ["object", "ctl"]}}]}')
    bpy.data.objects["ctl"]["arrival_name"] = "ctl"
    said = File("leftovers")
    check("a scene that remembers an arrival is stated as any other", said.node("ctl") is not None and said.node("rod") is not None, said.stating.notices)
    check("with nothing of it told beside the nodes", not ptk.HandoffManifest.read(said.reading.path), dict(ptk.HandoffManifest.read(said.reading.path)))

    scene = empty()
    scene.unit_settings.scale_length = 0.1
    obj = add("data_export", at=(0.001, 0, 0))
    obj["animation"], obj.rotation_euler = "{}", (1e-5, 0, 0)
    said = File("own_records")
    check("a node that holds records alone stands nowhere", near(said.world("data_export"), np.eye(4), 1e-12), said.world("data_export").tolist())

    # ---- a name, and what an Empty stands for ----------------------------------------------
    scene = empty()
    group = add("charA:rig")
    group[NodeUtils.MAYA_NODE_TYPE_PROP], group["note"] = "group", "kept"
    add("charA:hand.L", parent=group)
    said = File("names")
    names = sorted(n.name for n in said.of("transform"))
    check("a namespace is kept, each name in it as Maya can hold it", names == ["charA:hand_L", "charA:rig"], names)
    told = str(said.node(names[-1]).text)
    check("what an Empty stands for is the node it is, and no attribute a person gave it", "maya_node_type" not in told and "note" in told, told)

    # A bone's two words for its joint's axes are the transfer's own marks
    # (``NodeUtils.TRANSFER_PROPS``): the joint is stated with those axes, never with an
    # attribute of them, while what a person gave the same bone is stated. A return to Maya
    # once gained both words on every joint that said them.
    scene = empty()
    arm = add("marked", bpy.data.armatures.new("marked"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    spine = arm.data.edit_bones.new("spine")
    spine.head, spine.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    spine = arm.data.bones["spine"]
    spine[NodeUtils.PRIMARY_BONE_AXIS_PROP], spine[NodeUtils.SECONDARY_BONE_AXIS_PROP] = "Y", "Z"
    spine["grip"] = "kept"
    arm.pose.bones["spine"]["reach"] = 2.5
    said = File("marked")
    told = str(said.node("spine").text) if said.node("spine") else ""
    check(
        "a bone's words for its joint's axes are no attribute of the joint",
        told and NodeUtils.PRIMARY_BONE_AXIS_PROP not in told and NodeUtils.SECONDARY_BONE_AXIS_PROP not in told,
        told,
    )
    check("what a person gave the bone, and its pose, is", '"grip"' in told and '"reach"' in told, told)

    # ---- a rig's parts: a bone that stands for a transform returns as one, with its curves ---------
    rig_path = os.path.join(tmp, "rig parts source.ma")
    with open(rig_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode joint -n "tip" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "ctrl_GRP" -p "rig";
    setAttr ".t" -type "double3" 0 5 0 ;
createNode transform -n "ctrl" -p "ctrl_GRP";
    setAttr ".t" -type "double3" 2 0 0 ;
    setAttr ".r" -type "double3" 0 0 30 ;
createNode nurbsCurve -n "ctrlShape" -p "ctrl";
    setAttr ".cc" -type "nurbsCurve"
        1 1 0 no 3
        2 0 1
        2
        0 0 0
        10 0 0
        ;
createNode transform -n "spare_GRP" -p "rig";
connectAttr "ctrl.rz" "root.rz";
"""
        )
    scene = empty()
    source = ptk.MaReading(rig_path)
    MaMaking.land(source.nodes, rigged=source.rigs())
    said = File("rig parts")
    types = {name: (said.node(name).type if said.node(name) else None) for name in ("rig", "root", "tip", "ctrl_GRP", "ctrl", "spare_GRP")}
    check(
        "a bone that stands for a transform returns as one, the joints as joints",
        types == {"rig": "transform", "root": "joint", "tip": "joint", "ctrl_GRP": "transform", "ctrl": "transform", "spare_GRP": "transform"},
        types,
    )
    held = {name: [said.scene.nodes[uid].name for uid in said.node(name).parents] if said.node(name) else None for name in ("ctrl", "ctrl_GRP", "spare_GRP")}
    check("each under the node it hung under", held == {"ctrl": ["ctrl_GRP"], "ctrl_GRP": ["rig"], "spare_GRP": ["rig"]}, held)
    check("where the file had it", near(said.world("ctrl")[:3, 3], (2, 5, 0)), said.world("ctrl")[:3, 3].tolist())
    check("turned as the file had it", near(said.world("ctrl")[:3, 0], (0.8660254, 0.5, 0.0)), said.world("ctrl")[:3, 0].tolist())
    shapes = [node.name for node in said.of("nurbsCurve")]
    check("its curves return as its shapes, of their own name", shapes == ["ctrlShape"], shapes)
    if shapes:
        line = ptk.MaCurveShape.of(said.values, said.node("ctrlShape"))
        check("drawn where they were drawn", near(np.array(line.points)[:, :3], [(0, 0, 0), (10, 0, 0)]), np.array(line.points).tolist())
    spare = [name for name in ("WGT-ctrl", "WGT_ctrl", "WGTS_rig") if said.node(name)]
    check("the objects that hold a bone's shape are no node of the file", not spare, spare)

    # ---- what a transform's bone turns about -------------------------------------------------
    # A bone turns about its head, so a transform's bone rests at its node's pivot, and its
    # pose location is the node's translate. The file states it back so: the translate as
    # posed, the pivot where the bone rests from its parent's own point.
    pivot_path = os.path.join(tmp, "rig_pivots.ma")
    with open(pivot_path, "w", encoding="utf-8") as fh:
        fh.write(
            """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode joint -n "tip" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "ctrl_GRP" -p "rig";
    setAttr ".rp" -type "double3" 0 5 0 ;
    setAttr ".sp" -type "double3" 0 5 0 ;
createNode transform -n "ctrl" -p "ctrl_GRP";
    setAttr ".t" -type "double3" 2 0 0 ;
    setAttr ".r" -type "double3" 0 0 30 ;
    setAttr ".rp" -type "double3" 1 5 0 ;
    setAttr ".sp" -type "double3" 1 5 0 ;
createNode nurbsCurve -n "ctrlShape" -p "ctrl";
    setAttr ".cc" -type "nurbsCurve"
        1 1 0 no 3
        2 0 1
        2
        0 0 0
        10 0 0
        ;
connectAttr "ctrl.rz" "root.rz";
"""
        )
    scene = empty()
    source = ptk.MaReading(pivot_path)
    MaMaking.land(source.nodes, rigged=source.rigs())
    said = File("rig pivots")
    told = {
        name: {short: [round(v, 4) for v in said.values.three(said.node(name), long)] for short, long in (("t", "translate"), ("r", "rotate"), ("rp", "rotatePivot"), ("sp", "scalePivot"), ("rpt", "rotatePivotTranslate"))}
        for name in ("ctrl_GRP", "ctrl")
        if said.node(name) is not None
    }
    none = [0.0, 0.0, 0.0]
    check("a transform's bone that rests apart from its parent states that as its pivot, its translate as it was", told.get("ctrl_GRP") == {"t": none, "r": none, "rp": [0.0, 5.0, 0.0], "sp": [0.0, 5.0, 0.0], "rpt": none}, told.get("ctrl_GRP"))
    check("one under it, from its parent's own point", told.get("ctrl") == {"t": [2.0, 0.0, 0.0], "r": [0.0, 0.0, round(math.radians(30.0), 4)], "rp": [1.0, 5.0, 0.0], "sp": [1.0, 5.0, 0.0], "rpt": none}, told.get("ctrl"))
    want = np.array(ptk.MaEval(source.text).world(source.text.find("ctrl")[0])).reshape(4, 4).T
    check("standing where the file had it", near(said.world("ctrl"), want), said.world("ctrl").tolist())
    if said.node("ctrlShape") is not None:
        line = ptk.MaCurveShape.of(said.values, said.node("ctrlShape"))
        check("and its curves drawn where they were drawn", near(np.array(line.points)[:, :3], [(0, 0, 0), (10, 0, 0)]), np.array(line.points).tolist())

    # ---- two of one name ---------------------------------------------------------------------
    # Maya keeps one name for two nodes under two parents, and Blender numbers the second:
    # the file states the bare name wherever its parent holds no other of it.
    scene = empty()
    first, second = add("first"), add("second")
    add("twin", parent=first)
    worn = add("twin.001", grid("twin"), parent=second)
    worn.data.materials.append(bpy.data.materials.new("paint"))
    add("near", parent=first)
    add("near.001", parent=first)
    add("lone.001", parent=second)
    said = File("twins", looks=True)
    paths = sorted(said.reading.scene.path(n) for n in said.of("transform"))
    want = ["|first", "|first|near", "|first|near_001", "|first|twin", "|second", "|second|lone", "|second|twin"]
    check("a name Blender numbered is the bare name where its parent holds no other of it", paths == want, paths)
    told = [said.stating.told(name) for name in ("twin", "twin.001", "near.001", "lone.001", "first", "gone.001")]
    check(
        "the file is asked what it holds each by: a path where two share a name",
        told == ["first|twin", "second|twin", "near_001", "lone", "first", "gone.001"],
        told,
    )
    wearers = [e["objects"] for e in said.reading.manifest().get("materials") or ()]
    check("a material's wearers are read of the file, each by its path there", wearers == [["second|twin"]], wearers)
    # A write that renamed an object first says what a person knows it by.
    scene = empty()
    add("twin", parent=add("first"))
    add("twin_001", parent=add("second"))
    said = File("known", options={"known": {"twin_001": "twin.001"}})
    paths = sorted(said.reading.scene.path(n) for n in said.of("transform"))
    check("and by the name a person knows it by, where the write renamed it", paths == ["|first", "|first|twin", "|second", "|second|twin"], paths)
    check("asked by the name it is written under", said.stating.told("twin_001") == "second|twin", said.stating.told("twin_001"))
    # A bone keeps the number it has: a rig made here numbers its bones itself (``Bone``,
    # ``Bone.001`` down one chain), and Maya's own tools give no two joints one name.
    scene = empty()
    arm = add("rig", bpy.data.armatures.new("rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, above, x in (("arm_L", None, 1), ("arm_R", None, -1), ("hand", "arm_L", 2), ("hand.001", "arm_R", -2)):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (x, 0, 0), (x, 0, 1)
        bone.parent = arm.data.edit_bones[above] if above else None
    bpy.ops.object.mode_set(mode="OBJECT")
    said = File("bones")
    paths = sorted(said.reading.scene.path(n) for n in said.of("joint"))
    check("a numbered bone is a joint of that number", paths == ["|rig|arm_L", "|rig|arm_L|hand", "|rig|arm_R", "|rig|arm_R|hand_001"], paths)

    # A bone and an object that hangs beside it under their armature, of one name: the file
    # holds one name once there, numbers the other, and is asked which is which. So is an
    # object named as a node every Maya scene has.
    scene = empty()
    arm = add("rig", bpy.data.armatures.new("rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    bone = arm.data.edit_bones.new("Head")
    bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    add("Head", grid("Head"), parent=arm)
    add("time1", grid("time1"))
    said = File("beside")
    held = {name: [n.type for n in said.scene.find(said.stating.told(name)) if not n.default] for name in ("Head", "time1")}
    check("an object beside a bone of its name is told apart from it", held == {"Head": ["transform"], "time1": ["transform"]}, (held, said.stating.told("Head"), said.stating.told("time1")))

    # ---- a light's node ----------------------------------------------------------------------
    # A light's node is sized as any other is (a Maya light at a size of one lands at a
    # hundredth here, and home at one), so what hangs under it is as well.
    scene = empty()
    sun = add("sun", bpy.data.lights.new("sun", "SUN"), at=(0, 0, 3))
    rider = add("rider", grid("rider"), parent=sun, at=(1, 0, 0))
    said = File("lit_node")
    check("a light's node stands as any other does", near(said.world("sun"), stood(sun)), said.world("sun").tolist())
    check("and what hangs under it stands where it did", near(said.world("rider"), stood(rider)), said.world("rider").tolist())

    # ---- a turn in its own order --------------------------------------------------------------
    # Each node turns in the order its object does, so a keyed angle is the file's angle. A
    # root's up axis change is its node's rotate axis, in every order: each of its angles is
    # then its object's own, about the axis Maya has where Blender has that one.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    base = add("base", at=(0, 0, 1))
    kid = add("kid", grid("kid"), base, (1, 0, 0))
    kid.rotation_mode = "YXZ"
    kid.rotation_euler = (0.0, 0.3, 0.0)
    key(kid, "rotation_euler", (1, (0.0, 0.3, 0.0)), (10, (0.5, 0.3, 0.8)))
    spun = add("spun", grid("spun"), at=(2, 0, 0))
    spun.rotation_mode = "ZXY"
    spun.rotation_euler = (0.2, 0.4, 0.6)
    flat = add("flat", grid("flat"), at=(4, 0, 0))
    flat.rotation_euler = (0.2, 0.4, 0.6)
    said = File("orders", span=(1, 10))
    ro = {name: said.values.number(said.node(name), "rotateOrder") for name in ("kid", "spun", "flat")}
    check("each node turns in its object's order", ro == {"kid": 4, "spun": 4, "flat": 3}, ro)
    said.values.go(10)
    angles = [round(said.values.number(said.node("kid"), f"rotate{a}"), 5) for a in "XYZ"]
    check("so a keyed angle is the file's angle", angles == [0.5, 0.3, 0.8], angles)
    axis = [round(said.values.number(said.node(name), "rotateAxisX"), 5) for name in ("spun", "flat")]
    check("a root has the up axis as its rotate axis, in every order", axis == [round(-math.pi / 2, 5)] * 2, axis)
    angles = {name: [round(said.values.number(said.node(name), f"rotate{a}"), 5) for a in "XYZ"] for name in ("spun", "flat")}
    check("so each of its angles is its object's own: Blender's Z is Maya's Y, its Y Maya's -Z", angles == {"spun": [0.2, 0.6, -0.4], "flat": [0.2, 0.6, -0.4]}, angles)
    off = ptk.RigVerify.worst(float(np.abs(said.world(name, frame) - stood(obj, frame)).max()) for name, obj in (("kid", kid), ("spun", spun), ("flat", flat)) for frame in (1, 5, 10))
    check("and every node stands as its object does", off < 1e-4, off)

    # A root a rig stood up (the up axis change in its delta rotation, as a top-level
    # object whose turn a driver writes lands) turns on Maya's own axes: its order is its
    # mode as it is, each angle its own, and a turn about one axis keys that axis alone.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    hinge = add("hinge", grid("hinge"), at=(0, 0, 1))
    hinge.delta_rotation_euler = (math.pi / 2, 0.0, 0.0)
    # Up to a hair's breadth of a right angle on Y: what single precision leaves there spreads
    # the two outer angles far apart, though the turn they make together stands.
    swing = (0.0, 30.0, 60.0, 85.0, 89.5, 89.95, 89.995, 89.9, 70.0, 20.0)
    key(hinge, "rotation_euler", *((frame, (0.0, math.radians(angle), 0.0)) for frame, angle in enumerate(swing, 1)))
    said = File("stood_up", span=(1, 10))
    ro = said.values.number(said.node("hinge"), "rotateOrder")
    keyed = sorted(curve.name for curve in said.of("animCurveTA"))
    check("a root a rig stood up keeps its own order, and keys the one axis it turns", (ro, keyed) == (0, ["hinge_rotateY"]), (ro, keyed))
    said.values.go(4)
    angles = [round(math.degrees(said.values.number(said.node("hinge"), f"rotate{a}")), 3) for a in "XYZ"]
    off = ptk.RigVerify.worst(float(np.abs(said.world("hinge", frame) - stood(hinge, frame)).max()) for frame in range(1, 11))
    check("each of its angles its own, and it stands as its object does", (angles, off < 1e-4) == ([0.0, 85.0, 0.0], True), (angles, off))

    # What a root's delta rotation stands up, it stands up for all it places. The armature
    # that stands for Maya's world is no node, so a skinned mesh hung on it is a root of the
    # file: it turns on Maya's own axes where that armature stands up, as one of a Maya file
    # lands, and has the up axis as its rotate axis where it does not.
    scene = empty()

    def worn(name, up):
        arm = add(f"{name}_world", bpy.data.armatures.new(f"{name}_world"))
        arm[NodeUtils.MAYA_NODE_TYPE_PROP] = MaMaking.WORLD
        if up:
            arm.delta_rotation_euler, arm.scale = (math.pi / 2, 0.0, 0.0), (0.01, 0.01, 0.01)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        bone = arm.data.edit_bones.new(f"{name}_bone")
        bone.head, bone.tail = (0, 0, 0), (0, 1, 0)
        bpy.ops.object.mode_set(mode="OBJECT")
        skin = add(name, grid(name), arm)
        skin.vertex_groups.new(name=f"{name}_bone").add([vert.index for vert in skin.data.vertices], 1.0, "REPLACE")
        skin.modifiers.new("Armature", "ARMATURE").object = arm
        return skin

    held = {"landed": worn("landed", True), "flat": worn("flat", False)}
    said = File("worn")
    told = {name: sorted(short for short in ("r", "ro", "ra") if f'".{short}"' in str(said.node(name).text)) for name in held}
    check("a skinned mesh turns on Maya's own axes where the world it hangs on stands up, and has the up axis as its rotate axis where it does not", told == {"landed": [], "flat": ["ra", "ro"]}, told)
    off = ptk.RigVerify.worst(float(np.abs(said.world(name) - stood(obj)).max()) for name, obj in held.items())
    check("and each stands as its object does", off < 1e-4, off)

    # ---- what an object turns about ----------------------------------------------------------
    # Blender turns and sizes an object about its origin, and its delta location stands the
    # origin apart from its location; Maya turns a node about its pivot, apart from its
    # translate. So a delta location is stated as the node's pivot: the translate is the
    # location, each key on it as it was set, and what the node draws and holds is measured
    # back from the pivot. Points two objects draw are measured from the first's: the
    # other's pivot is moved from there to its own (Maya's rotate pivot translate).
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    post = add("post", grid("post"), at=(1, 2, 0))
    post.delta_rotation_euler, post.scale = (math.pi / 2, 0, 0), (0.01, 0.01, 0.01)  # as one of a Maya file lands
    post.delta_location = (0.0, 0.0, 0.125)
    held = Matrix.Translation((0, -12.5, 0))  # what hangs under an origin moved to a pivot is held from there, as it lands
    door = add("door", grid("door"), post, (1, 2, 3))
    door.matrix_parent_inverse, door.delta_location = held, (5.0, 0.0, 0.0)
    key(door, "rotation_euler", (1, (0.0, 0.0, 0.0)), (10, (0.0, 1.2, 0.0)))
    knob = add("knob", grid("knob"), door, (4, 1, 0))
    knob.matrix_parent_inverse = Matrix.Translation((-5, 0, 0))
    twin = add("twin", door.data, post, (0, 0, 7))
    twin.matrix_parent_inverse, twin.delta_location = held, (5.0, 1.0, 0.0)
    # A parent's inverse that is a move (past what holds the parent's own point) is how far
    # the node's channels are measured from its parent: Maya's rotate pivot translate. The
    # translate is then the location as it was set, with a pivot or with none.
    slid = add("slid", grid("slid"), post, (1, 0, 0))
    slid.matrix_parent_inverse, slid.delta_location = held @ Matrix.Translation((0, 2, 0)), (3.0, 0.0, 0.0)
    kept = add("kept", grid("kept"), door, (2, 0, 0))
    kept.matrix_parent_inverse = Matrix.Translation((-5, 0, 0)) @ Matrix.Translation((-1, 0, 4))
    said = File("pivots", span=(1, 10))
    told = {
        name: {short: [round(v, 4) for v in said.values.three(said.node(name), long)] for short, long in (("t", "translate"), ("rp", "rotatePivot"), ("sp", "scalePivot"), ("rpt", "rotatePivotTranslate"))}
        for name in ("post", "door", "knob", "twin", "slid", "kept")
    }
    check("a parent's inverse that is a move is the rotate pivot translate, the location the translate", told["slid"] == {"t": [1.0, 0.0, 0.0], "rp": [3.0, 0.0, 0.0], "sp": [3.0, 0.0, 0.0], "rpt": [0.0, 2.0, 0.0]}, told["slid"])
    check("with no pivot too", told["kept"] == {"t": [2.0, 0.0, 0.0], "rp": [0.0, 0.0, 0.0], "sp": [0.0, 0.0, 0.0], "rpt": [-1.0, 0.0, 4.0]}, told["kept"])
    check("a root's delta location is its pivot, its location its translate, in Maya's axes and units", told["post"] == {"t": [100.0, 0.0, -200.0], "rp": [0.0, 12.5, 0.0], "sp": [0.0, 12.5, 0.0], "rpt": [0.0, 0.0, 0.0]}, told["post"])
    check("a child's, in its parent's own", told["door"] == {"t": [1.0, 2.0, 3.0], "rp": [5.0, 0.0, 0.0], "sp": [5.0, 0.0, 0.0], "rpt": [0.0, 0.0, 0.0]}, told["door"])
    check("what hangs under it keeps its translate, and has no pivot", told["knob"] == {"t": [4.0, 1.0, 0.0], "rp": [0.0, 0.0, 0.0], "sp": [0.0, 0.0, 0.0], "rpt": [0.0, 0.0, 0.0]}, told["knob"])
    check("one that draws another's points is moved from that one's pivot to its own", told["twin"] == {"t": [0.0, 0.0, 7.0], "rp": [5.0, 0.0, 0.0], "sp": [5.0, 0.0, 0.0], "rpt": [0.0, 1.0, 0.0]}, told["twin"])
    keyed = sorted(curve.name for curve in (*said.of("animCurveTA"), *said.of("animCurveTL")))
    check("a turn about the pivot keys the turn alone", keyed == ["door_rotateY"], keyed)
    off, drawn_off = 0.0, 0.0
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        said.values.go(frame)
        for obj in (post, door, knob, twin, slid, kept):
            shape = "doorShape" if obj is twin else f"{obj.name}Shape"
            drawn_off = ptk.RigVerify.worst((drawn_off, float(np.abs(np.array(said.points(shape, obj.name)) - np.array(drawn(obj))).max())))
    check("and each draws where its object does, at every frame", drawn_off < 1e-3, drawn_off)

    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    # What a constraint taken in part moves a node by is no pivot of what hangs under it: the node is
    # stated by its own channels, and its child measured from there, whichever frame the scene stands at.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    goal, led = add("goal", None), add("led", grid("led"))
    key(goal, "location", (1, (0.0, 0.0, 0.0)), (10, (0.0, 0.0, 4.0)))
    half = led.constraints.new("COPY_LOCATION")
    half.target, half.influence = goal, 0.5
    worn = add("worn", grid("worn"), led, (2, 0, 0))
    key(worn, "rotation_euler", (1, (0.0, 0.0, 0.0)), (10, (1.0, 0.0, 0.0)))
    scene.frame_set(10)
    said = File("led", span=(1, 10), rig=RigGraphExtractor().section([1.0, 5.0, 10.0]))
    stands = [np.abs(said.values.three(said.node("worn"), name)).max().round(4) for name in ("rotatePivot", "rotatePivotTranslate", "scalePivot", "scalePivotTranslate")]
    check("a child of what a constraint moves keeps its translate, and has no pivot", (near(said.values.three(said.node("worn"), "translate"), (2, 0, 0), 1e-4), stands) == (True, [0.0] * 4), (said.values.three(said.node("worn"), "translate"), stands))

    # A bone that stands for a transform rests at the point its node turns about, and its
    # pose is the node's channels: so its rest's place over its parent's own point is the
    # pivot and its location the translate, a skeleton under it or none. An armature that
    # stands for one has its origin there as any object does: its delta location the pivot,
    # its bones measured from it, each joint's translate from the node's own point.
    def boned(name, mark, delta, group_at):
        """An armature as one of a Maya file lands, a joint chain in it, under a bone that
        stands for a group at *group_at* where one is given; and a mesh its chain skins."""
        arm = add(name, bpy.data.armatures.new(name))
        if mark:
            arm[NodeUtils.MAYA_NODE_TYPE_PROP] = MaMaking.WORLD
        arm.delta_rotation_euler, arm.scale, arm.delta_location = (math.pi / 2, 0.0, 0.0), (0.01, 0.01, 0.01), delta
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        above, shift = None, -np.array(delta) * 100.0
        if group_at is not None:
            above = arm.data.edit_bones.new(f"{name}_GRP")
            above.head, above.tail = group_at, (group_at[0], group_at[1] + 1.0, group_at[2])
        for at, bone_name in enumerate((f"{name}_root", f"{name}_tip")):
            bone = arm.data.edit_bones.new(bone_name)
            bone.head, bone.tail = (shift[0] + 10.0 * at, shift[1], shift[2]), (shift[0] + 10.0 * at + 10.0, shift[1], shift[2])
            bone.parent, above = above, bone
        bpy.ops.object.mode_set(mode="OBJECT")
        if group_at is not None:
            arm.data.bones[f"{name}_GRP"][NodeUtils.MAYA_NODE_TYPE_PROP] = "transform"
        skin = add(f"{name}_hide", grid(f"{name}_hide"), arm)
        skin.vertex_groups.new(name=f"{name}_root").add([vert.index for vert in skin.data.vertices], 1.0, "REPLACE")
        skin.modifiers.new("Armature", "ARMATURE").object = arm
        return arm

    scene = empty()
    lifted = boned("up", True, (0.0, 0.0, 0.0), (3.0, 0.0, 0.0))
    lifted.pose.bones["up_GRP"].location = (0.0, 5.0, 0.0)
    own = boned("own", False, (0.03, 0.0, 0.0), None)
    own.location = (0.0, 0.0, 0.05)
    said = File("group_pivots")
    told = {
        name: {short: [round(v, 4) for v in said.values.three(said.node(name), long)] for short, long in (("t", "translate"), ("rp", "rotatePivot"), ("sp", "scalePivot"), ("rpt", "rotatePivotTranslate"))} if said.node(name) else None
        for name in ("up_GRP", "up_root", "own", "own_root")
    }
    check("a group's bone over a skeleton states its rest's place as its pivot, its pose as its translate", told["up_GRP"] == {"t": [0.0, 5.0, 0.0], "rp": [3.0, 0.0, 0.0], "sp": [3.0, 0.0, 0.0], "rpt": [0.0, 0.0, 0.0]}, told["up_GRP"])
    check("each joint under it is measured from the group's own point", told["up_root"] and told["up_root"]["t"] == [0.0, 0.0, 0.0], told["up_root"])
    check("an armature's delta location is its group's pivot, its location the translate", told["own"] == {"t": [0.0, 5.0, 0.0], "rp": [3.0, 0.0, 0.0], "sp": [3.0, 0.0, 0.0], "rpt": [0.0, 0.0, 0.0]}, told["own"])
    check("its joints measured from the group's own point too", told["own_root"] and told["own_root"]["t"] == [0.0, 0.0, 0.0], told["own_root"])
    off = ptk.RigVerify.worst(float(np.abs(np.array(said.points(f"{name}_hideShape", f"{name}_hide")) - np.array(drawn(bpy.data.objects[f"{name}_hide"]))).max()) for name in ("up", "own"))
    check("and each skin draws where its mesh does", off < 1e-3, off)

    # ---- a mirrored node ---------------------------------------------------------------------
    # A matrix says a node is mirrored, never along which of its axes: three sizes below zero
    # and one below zero with a half turn are the same place. The node's own channels say
    # which, so its size and its turn are stated as they are set.
    scene = empty()
    turned = tuple(math.radians(v) for v in (20.0, 45.0, -10.0))
    landed = add("landed", grid("landed"), at=(0.05, 0.03, 0.02))
    landed.delta_rotation_euler, landed.scale, landed.rotation_euler = (math.pi / 2, 0, 0), (-0.01, 0.01, 0.01), turned
    under = add("under", grid("under"), landed, (1, 2, 3))
    under.scale, under.rotation_euler = (1.0, -2.0, 1.0), turned
    made = add("made", grid("made"), at=(1, 0, 0))
    made.scale, made.rotation_euler = (1.0, 1.0, -1.0), turned
    said = File("mirrored")
    told = {name: ([round(v, 3) for v in said.values.three(said.node(name), "scale")], [round(math.degrees(v), 2) for v in said.values.three(said.node(name), "rotate")]) for name in ("landed", "under", "made")}
    check("a mirrored node's size is below zero along the axis its own is", [told[name][0] for name in ("landed", "under", "made")] == [[-1.0, 1.0, 1.0], [1.0, -2.0, 1.0], [100.0, 100.0, -100.0]], told)
    check("and its turn is the one it is set to", all(told[name][1] == [20.0, 45.0, -10.0] for name in ("landed", "under")), told)
    off = ptk.RigVerify.worst(float(np.abs(said.world(obj.name) - stood(obj)).max()) for obj in (landed, under, made))
    check("each standing where its object does", off < 1e-3, off)
    # How one of its channels is held (``MaStating.held``) is measured by the math that
    # states its place, so it is told mirrored along its own axis as well: measured as
    # three sizes below zero and a half turn, a rig that drives its turn or its size moved
    # the attribute the other way, or half a turn off.
    wrong = []
    for obj, channel in ((under, "rotate.x"), (under, "scale.y"), (made, "rotate.z"), (made, "scale.x")):
        held = said.stating.held(next(m for n, m in said.stating.made.items() if n.name == obj.name), channel)
        path, index = MaStating.PATHS[channel]
        was = getattr(obj, path)[index]
        getattr(obj, path)[index] = was + 0.1
        bpy.context.view_layer.update()
        again = File(f"mirrored_{obj.name}_{channel.replace('.', '_')}")
        getattr(obj, path)[index] = was
        bpy.context.view_layer.update()
        if held is None:
            wrong.append((obj.name, channel, None))
            continue
        attr, scale, offset = held
        value = float(again.values.get(again.node(obj.name), attr))
        value = math.degrees(value) if attr.startswith("rotate") else value  # Maya keeps a turn in radians
        if not abs(value - ((was + 0.1) * scale + offset)) <= 1e-3:
            wrong.append((obj.name, channel, held, round(value, 4)))
    check("a mirrored node's channel is held as its place is stated", not wrong, wrong)

    # ---- a parent scaled to nothing ---------------------------------------------------------
    # A node popped in by its size (scaled up from nothing) is common: on the frame its
    # parent has no size what hangs under it has no place of its own to read, so it holds
    # the one it has on the nearest frame its parent has a size, and the file is written.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    pop = add("pop", at=(0, 0, 1))
    key(pop, "scale", (1, (0.0, 0.0, 0.0)), (10, (1.0, 1.0, 1.0)))
    inside = add("inside", grid("inside"), pop, (1, 0, 0))
    key(inside, "location", (1, (1.0, 0.0, 0.0)), (10, (2.0, 0.0, 0.0)))
    try:
        said = File("popped", span=(1, 10))
    except Exception as error:  # noqa: BLE001 -- the check says what stopped it
        said = None
        check("a parent with no size on a frame stops nothing", False, repr(error))
    if said is not None:
        off = ptk.RigVerify.worst(float(np.abs(said.world("inside", frame) - stood(inside, frame)).max()) for frame in (5, 10))
        check("what hangs under it stands as it does wherever its parent has a size", off < 1e-4, off)
        values = [said.values.number(said.node(n), "scaleX") for n in ("pop",)]
        check("and the parent's own size is its own", all(math.isfinite(v) for v in values), values)

    # A skinned mesh takes nothing of what its rig hangs under, so it says that one's size itself: never one of
    # nothing, and never one that is uneven, whatever unit the file's root holds.
    for unit in (1.0, 0.01):
        for size in ((0.0, 0.0, 0.0), (0.0, 1.0, 1.0)):
            scene = empty()
            scene.frame_start, scene.frame_end = 1, 10
            root, long = add("unit"), 1.0 / unit
            root.scale = (unit,) * 3
            pop = add("pop", parent=root)
            key(pop, "scale", (1, size), (10, (1.0, 1.0, 1.0)))
            arm = add("rig", bpy.data.armatures.new("rig"), pop)
            bpy.context.view_layer.objects.active = arm
            scene.frame_set(10)
            bpy.ops.object.mode_set(mode="EDIT")
            for i in range(2):
                bone = arm.data.edit_bones.new(f"bone{i}")
                bone.head, bone.tail, bone.parent = (0, 0, i * long), (0, 0, (i + 1) * long), arm.data.edit_bones.get("bone0") if i else None
            bpy.ops.object.mode_set(mode="OBJECT")
            sheet = grid("skinned")
            for point in sheet.vertices:
                point.co = point.co * long
            skinned = add("skinned", sheet, arm)
            for i in range(2):
                skinned.vertex_groups.new(name=f"bone{i}").add([2 * i, 2 * i + 1], 1.0, "REPLACE")
            skinned.modifiers.new("Armature", "ARMATURE").object = arm
            key(arm, "location", (1, (0, 0, 0)), (10, (long, 0, 0)))
            scene.frame_set(1)
            said = File("popped_skin", span=(1, 10))
            off = 0.0
            for frame in (5, 10):
                scene.frame_set(frame)
                said.values.go(frame)
                off = max(off, float(np.abs(np.array(said.points("skinnedShape", "skinned")) - drawn(skinned)).max()))
            check(f"a skin under a node popped in from {size} stands as drawn, its root sized {unit}", off < 1e-4, off)
            sizes = said.values.three(said.node("skinned"), "scale")
            check("its mesh has one size, and has one", min(sizes) > 1e-6 and np.ptp(sizes) <= 1e-4 * max(sizes), sizes)

    # ---- a bone's rest and its pose ---------------------------------------------------------
    # A joint rests at its orient and turns from there, as a bone rests and is posed. A joint's
    # frame is its app's convention, turned at each crossing as the up axis is: a bone's Y is
    # its joint's X (Maya's down the chain), its X the joint's Y and its Z the joint's minus Z
    # (``_NodeLanding.JOINT_TURN``, arrival's for a chain whose X runs down it): a turn keyed
    # about a bone's Z is keyed about its joint's, the other way, in the order the axes say.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    arm = add("rig", bpy.data.armatures.new("rig"), at=(0.5, 0, 0))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for name, head, tail in (("root", (0, 0, 0), (0, 0, 1)), ("bent", (0, 0, 1), (1, 0.5, 1.5))):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent, above = head, tail, above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    for pose in arm.pose.bones:
        pose.rotation_mode = "XYZ"
    for frame, turn in ((1, 0.0), (10, 0.8)):
        arm.pose.bones["bent"].rotation_euler.z = turn
        arm.pose.bones["bent"].keyframe_insert("rotation_euler", index=2, frame=frame)
    said, off = File("orient", span=(1, 10)), 0.0
    turned = sorted(n.name for n in said.of("animCurveTA"))
    check("a turn keyed about one axis of a bone plays on that one of its joint", turned == ["bent_rotateZ"], turned)
    said.values.go(10)
    angle = said.values.number(said.node("bent"), "rotateZ")
    check("by the angle it was keyed at, the other way", abs(angle + 0.8) < 1e-5, angle)  # a file's angle is read in radians
    order = int(said.values.number(said.node("bent"), "rotateOrder"))
    check("in the order its bone's mode turns in, through its axes (XYZ is yxz)", order == ptk.MaMatrix.ORDERS.index("yxz"), order)
    arm.pose.bones["root"].rotation_mode = "QUATERNION"
    said = File("orient_quaternion", span=(1, 10))
    order = int(said.values.number(said.node("root"), "rotateOrder"))
    check("and one that turns by a quaternion, which has no order, in Maya's own", order == 0, order)
    joint = np.array(((0, 1, 0, 0), (1, 0, 0, 0), (0, 0, -1, 0), (0, 0, 0, 1)), dtype=float)
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        for pose in arm.pose.bones:
            want = UPRIGHT @ np.array(arm.matrix_world @ pose.matrix) @ joint
            off = ptk.RigVerify.worst((off, float(np.abs(said.world(pose.name, frame) - want).max())))
    check("and each joint stands as its bone does on every frame, its X down the bone", off < 1e-3, off)
    # A curve a skin moves over bones (``RigGraphExtractor.curve_skin``) is bound by each
    # bone's joint, turned as the joint is: where the bones rest it stands as drawn.
    scene = empty()
    arm = add("curve_rig", bpy.data.armatures.new("curve_rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail in (("ca", (0, 0, 0), (0, 1, 0)), ("cb", (0, 2, 0), (0, 3, 0))):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
    bpy.ops.object.mode_set(mode="OBJECT")
    c_line = bpy.data.curves.new("wire", "CURVE")
    c_line.dimensions = "3D"
    c_spline = c_line.splines.new("NURBS")
    c_spline.points.add(3)
    c_cvs = [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 2.0, 0.0), (0.0, 3.0, 0.0)]
    for point, co in zip(c_spline.points, c_cvs):
        point.co = (*co, 1.0)
    c_wire = add("wire", c_line)
    c_bound = [[list(row) for row in arm.matrix_world @ arm.data.bones[name].matrix_local] for name in ("ca", "cb")]
    c_skin = {
        "degree": 3, "knots": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0], "points": c_cvs, "influences": [(arm, "ca"), (arm, "cb")],
        "bind": c_bound, "weights": [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0]], "method": "", "clusters": [],
        "spans": 1, "form": 0, "own": 4, "pulls": None,
    }  # fmt: skip
    with mock.patch.object(MaStating, "_skin_of", lambda self, obj: c_skin if obj is c_wire else None):
        said = File("curve_skin")
    c_shape = next(node for node in said.of("nurbsCurve") if not node.values.get("intermediateObject"))
    from pythontk.file_utils.ma_file.ma_shapes import MaCurveShape

    c_drawn = MaCurveShape.of(said.values, c_shape, "worldSpace")
    c_end = c_drawn.at(c_drawn.domain[1]) if c_drawn else None
    check("a curve skinned to bones stands as drawn where they rest", c_end is not None and near(c_end, (UPRIGHT @ (0, 3, 0, 1))[:3], 1e-3), c_end)
    check("a curve's skin no one named is Maya's own", [n.name for n in said.of("skinCluster")] == ["skinCluster1"], [n.name for n in said.of("skinCluster")])
    c_skin["name"] = "wire_skinCluster"
    with mock.patch.object(MaStating, "_skin_of", lambda self, obj: c_skin if obj is c_wire else None):
        said = File("curve_skin_named")
    check("a curve's named skin keeps its name", [n.name for n in said.of("skinCluster")] == ["wire_skinCluster"], [n.name for n in said.of("skinCluster")])
    # A curve its hooks hold whole stands by them alone, whatever its object hangs under: in
    # Maya its node takes nothing of that node (inheritsTransform off) and stands where it
    # stands here, so one held still under what moves is keyed by nothing.
    scene.frame_start, scene.frame_end = 1, 10
    dock = add("dock")
    c_wire.parent = dock
    for frame, rise in ((1, 0.0), (10, 2.0)):
        dock.location.z, c_wire.location.z = rise, -rise
        dock.keyframe_insert("location", frame=frame)
        c_wire.keyframe_insert("location", frame=frame)
    for owner in (dock, c_wire):
        for fcurve in btk.AnimUtils.get_fcurves(owner):
            for point in fcurve.keyframe_points:
                point.interpolation = "LINEAR"
    with mock.patch.object(MaStating, "_skin_of", lambda self, obj: c_skin if obj is c_wire else None):
        said = File("curve_skin_docked", span=(1, 10))
    c_node = said.node("wire")
    check("a skinned curve under a node stays under it", [said.scene.nodes[uid].name for uid in c_node.parents] == ["dock"], c_node.parents)
    check("and takes nothing of it", said.values.get(c_node, "inheritsTransform") is False)
    c_keyed = [n.name for n in said.scene.nodes.values() if n.type.startswith("animCurve") and n.name.startswith("wire")]
    check("held still here, nothing keys it", not c_keyed, c_keyed)
    c_off = ptk.RigVerify.worst(float(np.abs(said.world("wire", frame) - stood(c_wire, frame)).max()) for frame in (1, 5, 10))
    check("and it stands where it stands here on every frame", c_off < 1e-3, c_off)
    c_shape = next(node for node in said.of("nurbsCurve") if not node.values.get("intermediateObject"))
    said.values.go(10)
    c_drawn = MaCurveShape.of(said.values, c_shape, "worldSpace")
    c_end = c_drawn.at(c_drawn.domain[1]) if c_drawn else None
    check("its points where its joints put them", c_end is not None and near(c_end, (UPRIGHT @ (0, 3, 0, 1))[:3], 1e-3), c_end)

    # A Spline IK is a handle in Maya, a node this scene has no object for: the file hangs
    # it under the lowest node that holds its chain and its curve (the world's, where the
    # curve is the world's; the armature's node, where the curve hangs under the armature),
    # and the first joint the solver stands on the curve is keyed by nothing (Root on curve).
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    h_arm = add("spine_rig", bpy.data.armatures.new("spine_rig"), at=(1, 0, 2))
    bpy.context.view_layer.update()
    h_names = btk.RigUtils.add_bone_chain(h_arm, [(1, y, 2) for y in range(5)], prefix="s")
    h_line = bpy.data.curves.new("lead", "CURVE")
    h_line.dimensions = "3D"
    h_spline = h_line.splines.new("NURBS")
    h_spline.points.add(3)
    h_spline.use_endpoint_u = True
    for point, co in zip(h_spline.points, [(1, 0, 2), (1, 1.5, 2), (1, 3, 2), (1, 4, 2)]):
        point.co = (*co, 1.0)
    h_lead = add("lead", h_line)
    btk.RigUtils.add_spline_ik(h_arm, h_names[-1], h_lead, chain_count=len(h_names))
    key(h_lead, "location", (1, (0, 0, 0)), (10, (0, 0, 1)))
    said = File("handle_home", span=(1, 10), rig=RigGraphExtractor().section([1.0, 5.0, 10.0]))
    h_handles = said.of("ikHandle")
    h_over = [[said.scene.nodes[uid].name for uid in node.parents] for node in h_handles]
    check("a Spline IK is one handle, in the world where its curve is the world's", h_over == [[]], f"{h_over} {said.stating.notices}")
    h_first = said.node(h_names[0])
    h_keyed = sorted(plug for plug in (h_first.sources if h_first else ()) if plug.startswith("translate"))
    check("the joint its solver stands on the curve is keyed by nothing", h_first is not None and not h_keyed, h_keyed)
    h_off = ptk.RigVerify.worst(float(np.abs(said.world(h_names[0], frame)[:3, 3] - stood(h_arm, frame)[:3, :] @ (*h_arm.pose.bones[h_names[0]].head, 1.0)).max()) for frame in (1, 10))
    check("and it stands on the curve as it does here", h_off < 1e-2, h_off)
    h_lead.parent, h_lead.matrix_parent_inverse = h_arm, h_arm.matrix_world.inverted()
    bpy.context.view_layer.update()
    said = File("handle_under", span=(1, 10), rig=RigGraphExtractor().section([1.0, 5.0, 10.0]))
    h_over = [[said.scene.nodes[uid].name for uid in node.parents] for node in said.of("ikHandle")]
    check("and under its armature's node where its curve hangs under the armature", h_over == [["spine_rig"]], f"{h_over} {said.stating.notices}")

    # ---- a control that is an object ---------------------------------------------------------
    # 2026-12-19: Maya tags a control, and a rig keeps one as an object as often as a bone: an
    # object that draws its wire alone is a control where a rig reads it, or hangs under it.
    # One no rig reads is a curve, and so is one a rig reads for its shape (a path).
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    empty()

    def c_wire(name, parent=None, at=(0, 0, 0)):
        line = bpy.data.curves.new(name, "CURVE")
        line.dimensions = "3D"
        line.splines.new("POLY").points.add(2)
        for point, co in zip(line.splines[0].points, [(0, 0, 0), (1, 0, 0), (1, 1, 0)]):
            point.co = (*co, 1.0)
        return add(name, line, parent, at)

    c_all = c_wire("all_CTRL")
    c_lead = c_wire("lead_CTRL", c_all, at=(0, 2, 0))
    c_box = add("box", grid("box", 1), c_all)
    c_copy = c_box.constraints.new("COPY_LOCATION")
    c_copy.target = c_lead
    c_wire("guide", at=(5, 0, 0))
    c_path = c_wire("rail", at=(0, 0, 3))
    c_bead = add("bead", grid("bead", 1))
    c_follow = c_bead.constraints.new("FOLLOW_PATH")
    c_follow.target = c_path
    key(c_lead, "location", (1, (0, 2, 0)), (10, (0, 2, 1)))
    c_section = RigGraphExtractor().section([1.0, 5.0, 10.0])
    said = File("object_controls", span=(1, 10), rig=c_section)
    c_tags = {node.name: said.scene.nodes[node.sources["controllerObject"][0]].name for node in said.of("controller")}
    check(
        "an object that draws its wire alone is a control where a rig reads it or hangs under it",
        c_tags == {"lead_CTRL_tag": "lead_CTRL", "all_CTRL_tag": "all_CTRL"},
        f"{c_tags} {[r.get('op') for r in c_section['graph']['records']]}",
    )
    said = File("object_controls_bare", span=(1, 10))
    check("and none where no rig is sent", not said.of("controller"), [node.name for node in said.of("controller")])

    # ---- a skew ------------------------------------------------------------------------------
    # Under a size that is not even, a turned node stands skewed. The file holds what its own
    # channels cannot as its offset parent matrix, and a skin bound under one follows its joints there as it does here.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 10
    wide = add("wide", at=(1, 0, 0))
    wide.scale = (3, 1, 1)
    key(wide, "rotation_euler", (1, (0.2, 0.4, 0.6)), (10, (0.5, 0.1, 0.9)))
    box = add("box", grid("box", 1), wide, (0, 1, 0))
    box.matrix_parent_inverse = Matrix.Diagonal((2, 1, 1, 1))
    box.rotation_euler = (0.3, 0, 0.6)
    flipped = add("flipped", grid("flipped", 1), wide, (0, 3, 0))
    flipped.matrix_parent_inverse = Matrix.Diagonal((-2, 1, 1, 1))
    flipped.rotation_euler = (0.3, 0, 0.6)
    arm = add("rig", bpy.data.armatures.new("rig"), wide, (0, 0, 1))
    arm.rotation_euler = (0, 0.5, 0.3)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at in range(2):
        bone = arm.data.edit_bones.new(f"bone{at}")
        bone.head, bone.tail, bone.roll = (2 * at, 0.5, 0), (2 * at + 2, 0.5, 0), 0.3
        bone.parent, above = above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    skinned = add("skinned", grid("skinned", 4), arm, (0, 0, 0.2))
    for at in range(2):
        group = skinned.vertex_groups.new(name=f"bone{at}")
        for vert in skinned.data.vertices:
            share = min(max((vert.co.x - 1.0) / 2.0, 0.0), 1.0)
            group.add([vert.index], share if at else 1.0 - share, "REPLACE")
    skinned.modifiers.new("Armature", "ARMATURE").object = arm
    for frame, turn in ((1, 0.0), (10, 1.2)):
        pose = arm.pose.bones["bone1"]
        pose.rotation_mode, pose.rotation_euler = "XYZ", (0, 0, turn)
        pose.keyframe_insert("rotation_euler", frame=frame)
    said, off, skin_off = File("skew", span=(1, 10)), 0.0, 0.0
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        said.values.go(frame)
        for obj in (box, flipped):
            off = ptk.RigVerify.worst((off, float(np.abs(said.world(obj.name) - UPRIGHT @ np.array(obj.matrix_world)).max())))
        skin_off = ptk.RigVerify.worst((skin_off, float(np.abs(np.array(said.points("skinnedShape", "skinned")) - np.array(drawn(skinned))).max())))
    check("a skewed place stands as it does here, a mirrored one too", off < 1e-2, off)
    held = said.node("box")
    check("held by the node's offset parent matrix, its own channels as they are here", ".opm" in "".join(held.text) and near(said.values.three(held, "shear"), (0, 0, 0), 1e-6) and near(said.values.three(held, "rotate"), (0.3, 0, 0.6), 1e-6), held.text)
    check("and a skin bound under a skew follows its joints", skin_off < 1e-2, skin_off)
    worlds = np.random.default_rng(7).normal(size=(6, 3, 3))
    turn, shear, size = MaStating._parted(worlds)
    alike = True
    for at, world in enumerate(worlds):
        sizes, shears, turns, _move = ptk.MaMatrix.parts([*world[:, 0], 0.0, *world[:, 1], 0.0, *world[:, 2], 0.0, 0.0, 0.0, 0.0, 1.0])
        alike = alike and near(size[at], sizes, 1e-9) and near(shear[at], shears, 1e-9) and near(turn[at].T.ravel(), [v for row in (turns[0:3], turns[4:7], turns[8:11]) for v in row], 1e-9)
    check("many places part as the file model parts one", alike)
    turned = []
    for order in ptk.MaMatrix.ORDERS:
        angles = MaStating._eulers(turn, order)
        for at in range(len(turn)):
            built = ptk.MaMatrix.rotation(angles[at].tolist(), ptk.MaMatrix.ORDERS.index(order))
            turned.append(near(turn[at].T.ravel(), [v for row in (built[0:3], built[4:7], built[8:11]) for v in row], 1e-9))
    check("and many turns read in each order as the file model turns one", all(turned), turned.count(False))

    # What is stated lands again as it stood: a skin bound under a size that is not even
    # reads as bound there, its bones at rest as they were.
    def bound_points():
        rows = []
        for frame in (1, 5, 10):
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            rig, skin = (bpy.data.objects[name].evaluated_get(graph) for name in ("rig", "skinned"))
            rows += [np.array(rig.matrix_world @ rig.pose.bones[name].matrix)[:3, 3] for name in ("bone0", "bone1")]
            rows += [np.array(skin.matrix_world @ point.co) for point in skin.data.vertices]
        return np.array(rows)

    before = bound_points()
    scene = empty()
    MaMaking.land(ptk.MaReading(said.path).nodes)
    again = float(np.abs(bound_points() - before).max())
    check("and it lands again as it stood, the skin bound under a skew too", again < 1e-4, again)

    # ---- a joint's own axes -------------------------------------------------------------------
    # A bone pointed at its children says which of its joint's axes it runs along
    # (``NodeUtils.joint_turn``): stated back, each joint has the axes, the orient and the
    # channels it had, a mirrored one and one under a group too.
    AXES = """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode joint -n "a0";
createNode joint -n "a1" -p "a0";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode joint -n "b0";
    setAttr ".t" -type "double3" 0 0 20 ;
    setAttr ".jo" -type "double3" 0 30 0 ;
createNode joint -n "b1" -p "b0";
    setAttr ".t" -type "double3" 0 10 0 ;
    setAttr ".r" -type "double3" 0 0 25 ;
createNode joint -n "c0";
    setAttr ".t" -type "double3" 0 0 40 ;
    setAttr ".jo" -type "double3" 10 20 30 ;
createNode joint -n "c1" -p "c0";
    setAttr ".t" -type "double3" -10 0 0 ;
createNode transform -n "grp";
    setAttr ".t" -type "double3" 0 0 60 ;
    setAttr ".r" -type "double3" 0 0 90 ;
createNode joint -n "d0" -p "grp";
    setAttr ".t" -type "double3" 1 2 3 ;
    setAttr ".jo" -type "double3" 0 0 45 ;
createNode joint -n "d1" -p "d0";
    setAttr ".t" -type "double3" 0 0 5 ;
"""
    sent_path = os.path.join(tmp, "axes_sent.ma")
    with open(sent_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(AXES)
    sent = ptk.MaReading(sent_path)
    scene = empty()
    MaMaking.land(sent.nodes, align_bones=True)
    back = File("axes_back")
    sent_values = ptk.MaEval(sent.text)
    wrong = {}
    for name in ("a0", "a1", "b0", "b1", "c0", "c1", "d0", "d1"):
        was, now = sent.text.find(name)[0], back.node(name)
        for attr in ("translate", "rotate", "jointOrient"):
            had, has = ([float(v) for v in values.get(node, attr)] for values, node in ((sent_values, was), (back.values, now)))
            turned = [ptk.MaMatrix.rotation(v, 0) for v in (had, has)] if attr != "translate" else None
            same = near(had, has, 1e-3) if turned is None else near(turned[0], turned[1], 1e-5)
            if not same:
                wrong[f"{name}.{attr}"] = (had, [round(v, 3) for v in has])
        if not near(np.array(sent_values.world(was)), np.array(back.values.world(now)), 1e-3):
            wrong[f"{name}.world"] = True
    check("each joint returns with the axes, the orient and the channels it had", not wrong, wrong)

    # ---- angles as they were set -------------------------------------------------------------
    # One turn has many spellings (x + 180, 180 - y, z + 180 is the same turn, and so is a
    # whole turn more), and a matrix holds none of them. A node that turns in an order keeps
    # its angles in its channels, so they are stated from there: as they were set.
    SPELLED = """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "far";
    setAttr ".r" -type "double3" -166.027 -35.294 156.7 ;
createNode transform -n "flipped" -p "far";
    setAttr ".t" -type "double3" 1 2 3 ;
    setAttr ".r" -type "double3" 180 37.622 161.165 ;
createNode transform -n "wound" -p "flipped";
    setAttr ".r" -type "double3" 10 20 400 ;
createNode transform -n "ordered" -p "far";
    setAttr ".ro" 3;
    setAttr ".r" -type "double3" -170 215 30 ;
createNode joint -n "s0";
createNode joint -n "s1" -p "s0";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".ro" 2;
    setAttr ".r" -type "double3" -170 30 200 ;
createNode joint -n "s2" -p "s1";
    setAttr ".t" -type "double3" 0 0 10 ;
    setAttr ".ro" 5;
    setAttr ".r" -type "double3" 20 -400 135 ;
createNode joint -n "s3" -p "s2";
    setAttr ".t" -type "double3" 0 0 10 ;
"""
    sent_path = os.path.join(tmp, "spelled_sent.ma")
    with open(sent_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(SPELLED)
    sent = ptk.MaReading(sent_path)
    sent_values = ptk.MaEval(sent.text)
    for label, pointed in (("as filed", False), ("pointed", True)):
        scene = empty()
        MaMaking.land(sent.nodes, align_bones=pointed)
        back = File(f"spelled_back_{pointed}")
        wrong = {}
        for name in ("far", "flipped", "wound", "ordered", "s1", "s2"):
            was, now = sent.text.find(name)[0], back.node(name)
            had, has = ([round(float(v), 3) for v in values.get(node, "rotate")] for values, node in ((sent_values, was), (back.values, now)))
            orders = [int(values.number(node, "rotateOrder")) for values, node in ((sent_values, was), (back.values, now))]
            if not near(had, has, 2e-3) or orders[0] != orders[1]:
                wrong[name] = (had, has, orders)
            if not near(np.array(sent_values.world(was)), np.array(back.values.world(now)), 1e-3):
                wrong[f"{name}.world"] = True
        check(f"each node's angles return as they were set, however the turn is spelled ({label})", not wrong, wrong)

    # A bone a person gave its joint's axes by hand (the two words), each of its three axes
    # another of its joint's: its order and its angles are told about the joint's axes.
    scene = empty()
    arm = add("cycle", bpy.data.armatures.new("cycle"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail in (("c0", (0, 0, 0), (0, 1, 0)), ("c1", (0, 1, 0), (0, 2, 0.5))):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
        bone.parent = arm.data.edit_bones.get("c0") if name == "c1" else None
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in ("c0", "c1"):
        arm.data.bones[name][NodeUtils.PRIMARY_BONE_AXIS_PROP] = "Z"
        arm.data.bones[name][NodeUtils.SECONDARY_BONE_AXIS_PROP] = "Y"
        arm.pose.bones[name].rotation_mode = "XZY"
    arm.pose.bones["c0"].rotation_euler = (0.3, 0.5, 0.7)
    arm.pose.bones["c1"].rotation_euler = (-0.4, 2.9, 0.2)
    said = File("cycle")
    bpy.context.view_layer.update()
    off, told = 0.0, {}
    for name in ("c0", "c1"):
        turn = np.array(NodeUtils.joint_turn(arm.data.bones[name])).T
        want = UPRIGHT @ np.array(arm.matrix_world) @ np.array(arm.pose.bones[name].matrix) @ turn
        off = ptk.RigVerify.worst((off, float(np.abs(said.world(name) - want).max())))
        told[name] = (int(said.values.number(said.node(name), "rotateOrder")), sorted(round(abs(said.values.number(said.node(name), f"rotate{a}")), 4) for a in "XYZ"))
    check("a bone whose three axes are each another of its joint's stands as its joint does", off < 1e-4, off)
    check("its angles the bone's own, about the joint's axes", told["c0"][1] == [0.3, 0.5, 0.7] and told["c1"][1] == [0.2, 0.4, 2.9], told)

    # A joint in Maya's own order lands as a bone's quaternion where that gives its angles
    # back; one set past what a quaternion gives back (a turn past a whole one, or the other
    # spelling of its turn) turns in that order instead, so it returns with them as set.
    UNKEYED = """//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode joint -n "q0";
    setAttr ".r" -type "double3" 10 20 30 ;
createNode joint -n "q1" -p "q0";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".r" -type "double3" 0 100 0 ;
createNode joint -n "q2" -p "q1";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".r" -type "double3" 370 0 0 ;
createNode joint -n "q3" -p "q2";
    setAttr ".t" -type "double3" 10 0 0 ;
"""
    sent_path = os.path.join(tmp, "unkeyed_sent.ma")
    with open(sent_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(UNKEYED)
    sent = ptk.MaReading(sent_path)
    sent_values = ptk.MaEval(sent.text)
    for label, pointed in (("as filed", False), ("pointed", True)):
        scene = empty()
        MaMaking.land(sent.nodes, align_bones=pointed)
        modes = {b.name: b.rotation_mode for arm in scene.objects if arm.type == "ARMATURE" for b in arm.pose.bones}
        back = File(f"unkeyed_back_{pointed}")
        wrong = {}
        for name in ("q0", "q1", "q2", "q3"):
            was, now = sent.text.find(name)[0], back.node(name)
            had, has = ([round(float(v), 3) for v in values.get(node, "rotate")] for values, node in ((sent_values, was), (back.values, now)))
            if not near(had, has, 2e-3):
                wrong[name] = (had, has, modes.get(name))
            if not near(np.array(sent_values.world(was)), np.array(back.values.world(now)), 1e-3):
                wrong[f"{name}.world"] = True
        check(f"an unkeyed joint in Maya's own order returns with its angles as set ({label})", not wrong, wrong)
        check(f"and one a quaternion gives back is a quaternion's ({label})", modes.get("q0") == modes.get("q3") == "QUATERNION", modes)

    # A skinned mesh at the scene's root, its armature a group's, turned past a half turn and
    # bound there: its own channels stand it where it was bound, so they are its channels,
    # and it returns with the rotate it was set to.
    bound = " ".join(repr(round(float(v), 12)) for v in ptk.FbxNodes.turned((0, 200, 0))[0].T.ravel())
    ROOTED = f"""//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode joint -n "tip" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "hide";
    setAttr ".r" -type "double3" 0 200 0 ;
createNode mesh -n "hideShape" -p "hide";
    setAttr -k off ".v";
    setAttr ".io" yes;
    setAttr -s 3 ".vt[0:2]"  0 0 0 10 0 0 20 0 5;
    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
    setAttr ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
createNode mesh -n "hideShapeDeformed" -p "hide";
    setAttr -k off ".v";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[0]"  1;
    setAttr ".wl[1].w[1]"  1;
    setAttr ".wl[2].w[1]"  1;
    setAttr -s 2 ".pm";
    setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
    setAttr ".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1;
    setAttr ".gm" -type "matrix" {bound};
connectAttr "root.wm" "skin.ma[0]";
connectAttr "tip.wm" "skin.ma[1]";
connectAttr "hideShape.w" "skin.ip[0].ig";
connectAttr "hideShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "hideShapeDeformed.i";
"""
    sent_path = os.path.join(tmp, "rooted_skin_sent.ma")
    with open(sent_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ROOTED)
    sent = ptk.MaReading(sent_path)
    sent_values = ptk.MaEval(sent.text)
    scene = empty()
    MaMaking.land(sent.nodes)
    hide = bpy.data.objects["hide"]
    back = File("rooted_skin_back")
    was, now = sent.text.find("hide")[0], back.node("hide")
    had, has = ([round(float(v), 3) for v in values.get(node, "rotate")] for values, node in ((sent_values, was), (back.values, now)))
    check(
        "a skinned mesh at the root returns with the rotate it was set to, past a half turn",
        hide.parent is None and near(had, has, 2e-3) and near(np.array(sent_values.world(was)), np.array(back.values.world(now)), 1e-3),
        (hide.parent, had, has),
    )
    want = [ptk.MaMatrix.point(p, sent_values.world(was)) for p in ((0, 0, 0), (10, 0, 0), (20, 0, 5))]
    check("and stands where it was bound", near(drawn(hide), want, 1e-3), (np.round(drawn(hide), 3).tolist(), np.round(want, 3).tolist()))

    # ---- what single precision leaves --------------------------------------------------------
    # A node that stands at rest in the file's axes and units (as one that came from Maya
    # does: stood up in its delta rotation, a hundredth the size here) states no turn, order,
    # rotate axis, size or shear.
    scene = empty()
    plain = add("plain", grid("plain", 1), at=(0, 0, 2))
    plain.delta_rotation_euler, plain.scale = (math.pi / 2, 0, 0), (0.01, 0.01, 0.01)
    told = str(File("rest").node("plain").text)
    check("a node at rest states its place alone", '".t"' in told and not any(f'".{short}"' in told for short in ("r", "ro", "ra", "s", "sh")), told)

    # ---- twins ---------------------------------------------------------------------------
    # Bug/Fixed 2026-12-19: of two meshes of one name under groups of one name (Blender numbers
    # the second, its data too), the second's shape was named as its data, ``hose``.
    scene = empty()
    for at, group in enumerate(("bay_a", "bay_b")):
        hoses = add("hoses", None, add(group))
        add("hose", grid("hose", 1), hoses, at=(0, at, 0))
    said = File("twin_meshes")
    shapes = sorted(said.reading.scene.path(node) for node in said.of("mesh"))
    check("twin meshes each wear their own Maya shape name", shapes == ["|bay_a|hoses|hose|hoseShape", "|bay_b|hoses|hose|hoseShape"], shapes)

    # ---- a mesh's shapes are one blend shape, named as its block is ---------------------------
    # 2026-12-19: Maya's blend shape keeps the name of the block Blender keeps a mesh's shape
    # keys under; Blender's own name for one (``Key``) is Maya's (``blendShape1``). Landed,
    # the block is named as the blend shape where a person named it.
    empty()
    shaped = add("shaped", grid("shaped", 2))
    shaped.shape_key_add(name="Basis")
    shaped.shape_key_add(name="lift").data[0].co.z = 1.0
    said = File("shapes_default")
    check("shape keys Blender named are Maya's own blend shape", [n.name for n in said.of("blendShape")] == ["blendShape1"], [n.name for n in said.of("blendShape")])
    shaped.data.shape_keys.name = "face_BS"
    said = File("shapes_named")
    check("ones a person named keep the name", [n.name for n in said.of("blendShape")] == ["face_BS"], [n.name for n in said.of("blendShape")])
    empty()
    MaMaking.land(ptk.MaReading(said.path).nodes)
    keys = {o.name: o.data.shape_keys.name for o in bpy.data.objects if o.type == "MESH" and o.data.shape_keys}
    check("landed, the block is named as the blend shape", keys == {"shaped": "face_BS"}, keys)

    # ---- groupings ------------------------------------------------------------------------
    # 2026-12-19: a bone collection and a collection are Maya's sets of what they hold, and a
    # bone drawn by a shape (a control) is tagged as Maya tags a control; Blender's own
    # default names are no set. Landed again, each set is the grouping it was.
    scene = empty()
    rig = add("rig", bpy.data.armatures.new("rig"))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("root", "ctl_a", "ctl_b", "mch", "ctl_c")):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent = (0, at, 0), (0, at + 1, 0), above
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    ring = bpy.data.curves.new("ring", "CURVE")
    ring.splines.new("POLY").points.add(2)
    shape = add("WGT-ring", ring)
    for name in ("ctl_a", "ctl_b", "ctl_c"):
        rig.pose.bones[name].custom_shape = shape
    every = rig.data.collections.new("Bones")
    controls = rig.data.collections.new("controls_SET")
    for bone in rig.data.bones:
        every.assign(bone)
        if bone.name.startswith("ctl"):
            controls.assign(bone)
    props, default = bpy.data.collections.new("props"), bpy.data.collections.new("Collection")
    for group in (props, default):
        scene.collection.children.link(group)
    small = bpy.data.collections.new("small")
    props.children.link(small)
    props.objects.link(add("box", grid("box", 1)))
    small.objects.link(add("bead", grid("bead", 1)))
    default.objects.link(add("cone", grid("cone", 1)))
    nest = rig.data.collections.new("mechanism", parent=controls)
    nest.assign(rig.data.bones["mch"])
    shape.hide_viewport = True
    said = File("groupings", objects=[o for o in scene.objects if o is not shape])
    members = {
        node.name: sorted(said.scene.nodes[uid].name for plug, (uid, _out) in node.sources.items() if plug.startswith("dagSetMembers"))
        for node in said.of("objectSet")
    }
    check("a bone collection and a collection are sets, Blender's own default none", members == {"controls_SET": ["ctl_a", "ctl_b", "ctl_c"], "props": ["box"], "small": ["bead"], "mechanism": ["mch"]}, members)
    nested = {node.name: sorted(said.scene.nodes[uid].name for plug, (uid, _out) in node.sources.items() if plug.startswith("dnSetMembers")) for node in said.of("objectSet")}
    check("a grouping inside one is a set inside its set", nested == {"controls_SET": ["mechanism"], "props": ["small"], "small": [], "mechanism": []}, nested)
    tags = {node.name: said.scene.nodes[node.sources["controllerObject"][0]].name for node in said.of("controller")}
    check("each control is tagged", tags == {"ctl_a_tag": "ctl_a", "ctl_b_tag": "ctl_b", "ctl_c_tag": "ctl_c"}, tags)
    walk = {node.name: said.scene.nodes[node.outs["parent"][0][0]].name for node in said.of("controller") if node.outs.get("parent")}
    check("a tag says no pick-walk parent: Blender holds no walk but its hierarchy's, which is Maya's with none said", walk == {}, walk)
    empty()
    MaMaking.land(ptk.MaReading(said.path).nodes)
    landed = {arm.name: {c.name: sorted(b.name for b in c.bones) for c in arm.data.collections_all} for arm in bpy.data.objects if arm.type == "ARMATURE"}
    check("landed again, the bones' set is their collection", any(held.get("controls_SET") == ["ctl_a", "ctl_b", "ctl_c"] and held.get("mechanism") == ["mch"] for held in landed.values()), landed)
    tree = {c.name: c.parent.name if c.parent else None for arm in bpy.data.objects if arm.type == "ARMATURE" for c in arm.data.collections_all}
    check("each inside the one it was in", tree.get("mechanism") == "controls_SET" and tree.get("controls_SET") is None, tree)
    grouped = {c.name: (sorted(o.name for o in c.objects), sorted(k.name for k in c.children)) for c in bpy.data.collections}
    check("and the objects' set is a collection, a set in it one inside it", grouped.get("props") == (["box"], ["small"]) and grouped.get("small") == (["bead"], []) and "Collection" not in grouped, grouped)
    homes = {o.name: sorted(c.name for c in o.users_collection) for o in bpy.data.objects if o.name in ("box", "bead")}
    check("an object grouped is in its grouping alone", homes == {"box": ["props"], "bead": ["small"]}, homes)
    top = sorted(c.name for c in bpy.context.scene.collection.children)
    check("a grouping inside another is not at the top too", "small" not in top and "props" in top, top)

    # ---- a node's links to others ---------------------------------------------------------
    # 2026-12-20: a custom property that points at a data-block, or names a part of one by
    # its path (``NodeUtils.link_to``), is Maya's link: an attribute of the kind ``message``
    # the other node's ``message`` is wired into; a group of them is one that takes many.
    scene = empty()
    rig = add("rig", bpy.data.armatures.new("rig"))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("hip", "knee")):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent = (0, at, 0), (0, at + 1, 0), above
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.data.collections.new("bones_SET").assign(rig.data.bones["knee"])
    props = bpy.data.collections.new("props_SET")
    scene.collection.children.link(props)
    goal, holder, aside = add("goal"), add("holder"), add("aside")
    props.objects.link(goal)
    knee = {"id": rig, "data_path": 'pose.bones["knee"]'}
    holder["rigEnd"] = goal
    holder["rigJoint"] = {"id": rig, "data_path": 'pose.bones["hip"]'}
    holder["rigParts"] = {"0": goal, "2": knee, "4": props, "5": {"id": rig.data, "data_path": 'collections_all["bones_SET"]'}, "7": aside, "8": bpy.data.materials.new("paint")}
    holder["rigNone"] = {}
    holder["rigGone"] = aside
    holder["widgets"] = {"LEG": goal, "HEAD": rig}
    holder["grip"] = 0.5
    rig.pose.bones["hip"]["hipEnd"] = goal
    said = File("links", objects=[o for o in scene.objects if o is not aside])

    def links(name):
        nodes = said.reading.nodes
        uid = next(uid for uid, held in nodes.nodes.items() if held.name == name)
        return {attr: (many, {at: node.name for at, node in to.items()}) for attr, (many, to) in nodes.links(uid).items()}

    held = links("holder")
    check("a pointer to an object is a link to its node", held.get("rigEnd") == (False, {0: "goal"}), held)
    check("one that names a bone by its path, a link to the bone's node", held.get("rigJoint") == (False, {0: "hip"}), held)
    check(
        "a group of them is a link that takes many, each at its place: a grouping is its set, what the file does not state is left out",
        held.get("rigParts") == (True, {0: "goal", 2: "knee", 4: "props_SET", 5: "bones_SET"}),
        held,
    )
    check("an empty group is one that takes many and links nothing", held.get("rigNone") == (True, {}), held)
    check("a pointer to what the file does not state is no link", "rigGone" not in held, held)
    check("a group keyed by words is linked in its order", held.get("widgets") == (True, {0: "goal", 1: "rig"}), held)
    check("a link is no note of the node's, and a note no link", said.reading.nodes.notes(next(u for u, n in said.reading.nodes.nodes.items() if n.name == "holder")) == {"grip": 0.5} and "grip" not in held, held)
    check("a bone's link is its node's", links("hip") == {"hipEnd": (False, {0: "goal"})}, links("hip"))
    empty()
    MaMaking.land(ptk.MaReading(said.path).nodes)
    back = bpy.data.objects["holder"]
    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    found = {name: NodeUtils.linked(back[name]) for name in ("rigEnd", "rigJoint", "rigParts", "rigNone", "widgets") if name in back}
    check(
        "landed again, each link points at what it pointed at",
        found
        == {
            "rigEnd": (False, {"0": bpy.data.objects["goal"]}),
            "rigJoint": (False, {"0": arm.pose.bones["hip"]}),
            "rigParts": (True, {"0": bpy.data.objects["goal"], "2": arm.pose.bones["knee"], "4": bpy.data.collections["props_SET"], "5": arm.data.collections_all["bones_SET"]}),
            "rigNone": (True, {}),
            "widgets": (True, {"0": bpy.data.objects["goal"], "1": arm}),
        },
        found,
    )

    # ---- a shape's own properties ------------------------------------------------------------
    # What a person gave an object's data (a mesh, a camera, a curve) is the shape's: the
    # shape the data is named for, where a curve draws several.
    scene = empty()
    crate = add("crate", bpy.data.meshes.new("crate"))
    crate.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    crate.data["glaze"], crate["word"] = "blue", "left"
    lens = add("lens", bpy.data.cameras.new("lens"))
    lens.data["stop"] = 2.8
    loop = add("loop", bpy.data.curves.new("loop", "CURVE"))
    loop.data.dimensions = "3D"
    for at in (0.0, 1.0):
        line = loop.data.splines.new("POLY")
        line.points.add(1)
        line.points[1].co = (1.0, at, 0.0, 1.0)
    loop.data["gauge"] = 3
    said = File("shapes", objects=list(scene.objects))
    nodes = said.reading.nodes
    of = {held.name: uid for uid, held in nodes.nodes.items()}
    given = {name: (nodes.notes(of[name]), nodes.notes(of[name], drawn=True)) for name in ("crate", "lens", "loop")}
    check(
        "a data-block's own properties are its shape's, an object's its node's",
        given["crate"] == ({"word": "left"}, {"glaze": "blue"}) and given["lens"][1] == {"stop": 2.8, "sensorFit": "AUTO"},
        given,
    )
    check("a curve's are the first of its shapes'", given["loop"] == ({}, {"gauge": 3}), given["loop"])
    empty()
    back = MaMaking.land(ptk.MaReading(said.path).nodes)
    landed = {o.name: (dict(o.items()), dict(o.data.items())) for o in back if o.name in ("crate", "lens", "loop")}
    check(
        "and return as they were",
        landed == {"crate": ({"word": "left"}, {"glaze": "blue"}), "lens": ({}, {"stop": 2.8}), "loop": ({}, {"gauge": 3})},
        landed,
    )
    empty()

    # ---- a link follows what its target became ------------------------------------------------
    # 2026-12-20: a link to a constraint, a driver (told by what it drives), a material or a
    # node of one is stated as a link to the Maya node made of it, and landed again points
    # at what that node became: the same thing.
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    scene = empty()
    for stale in list(bpy.data.materials):
        bpy.data.materials.remove(stale)
    lead, tail, ctl, holder = add("lead", at=(1, 2, 3)), add("tail"), add("ctl"), add("holder")
    follow = tail.constraints.new("COPY_LOCATION")
    follow.name, follow.target = "tail_follow", lead
    ctl["spin"] = 1.0
    gear = add("gear", grid("gear"))
    turn = gear.driver_add("rotation_euler", 2)
    turn.driver.type = "SCRIPTED"
    read = turn.driver.variables.new()
    read.name, read.type = "a", "SINGLE_PROP"
    read.targets[0].id, read.targets[0].data_path = ctl, '["spin"]'
    turn.driver.expression = "a * -2.5"
    paint = bpy.data.materials.new("paint")
    btk.MatUtils.get_node_tree(paint, create=True)
    p_shader = next(node for node in paint.node_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    p_out = next(node for node in paint.node_tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
    p_image = bpy.data.images.new("crate_BaseColor", 4, 4)
    p_image.filepath_raw, p_image.file_format = os.path.join(tmp, "crate_BaseColor.png"), "PNG"
    p_image.save()
    p_tex = paint.node_tree.nodes.new("ShaderNodeTexImage")
    p_tex.name = p_tex.label = "crate_tex"
    p_tex.image = p_image
    paint.node_tree.links.new(p_tex.outputs["Color"], p_shader.inputs["Base Color"])
    gear.data.materials.append(paint)
    # An IK is a handle in Maya, a node that is no object here: a link to it follows the
    # constraint, as a link to any node a record took in does.
    k_arm = add("leg_rig", bpy.data.armatures.new("leg_rig"), at=(4, 0, 0))
    bpy.context.view_layer.update()
    k_names = btk.RigUtils.add_bone_chain(k_arm, [(4, 0, 2), (4, 0.2, 1), (4, 0, 0)], prefix="k")
    k_goal = add("goal", at=(4, 0.3, 0.2))
    k_ik = k_arm.pose.bones[k_names[-1]].constraints.new("IK")
    k_ik.name, k_ik.target, k_ik.chain_count = "leg_ik", k_goal, len(k_names)
    check(
        "a link to a driver is told by what it drives, and one to a material's node by its material",
        (dict(NodeUtils.link_to(turn)), dict(NodeUtils.link_to(p_tex))) == ({"id": gear, "data_path": "rotation_euler[2]"}, {"id": paint, "data_path": 'node_tree.nodes["crate_tex"]'}),
        (NodeUtils.link_to(turn), NodeUtils.link_to(p_tex)),
    )
    holder["rigCon"] = NodeUtils.link_to(follow)
    holder["rigMath"] = NodeUtils.link_to(turn)
    holder["rigLook"] = paint
    holder["rigIdle"] = {"id": gear, "data_path": "rotation_euler[0]"}
    holder["rigIk"] = NodeUtils.link_to(k_ik)
    holder["rigImage"] = p_image
    # A light lands as an Empty first and is made a light later: what it links to a
    # later step's thing is pointed from the light.
    lamp = add("lamp", bpy.data.lights.new("lamp", "POINT"), at=(0, 3, 2))
    lamp["rigCon"] = NodeUtils.link_to(follow)
    holder["rigParts"] = {
        "0": NodeUtils.link_to(follow),
        "1": NodeUtils.link_to(turn),
        "2": paint,
        "3": NodeUtils.link_to(p_tex),
        "4": NodeUtils.link_to(p_out),
    }
    check(
        "read back, each is the thing itself; a number nothing drives links nothing",
        [NodeUtils.linked(holder[name]) for name in ("rigCon", "rigMath", "rigIdle")] == [(False, {"0": follow}), (False, {"0": turn}), (False, {})]
        and NodeUtils.linked(holder["rigParts"]) == (True, {"0": follow, "1": turn, "2": paint, "3": p_tex, "4": p_out}),
        [NodeUtils.linked(holder[name]) for name in ("rigCon", "rigMath", "rigIdle", "rigParts")],
    )
    bpy.context.view_layer.update()
    said = File(
        "follows",
        looks=True,
        rig=RigGraphExtractor().section([1.0]),
        lights=SceneSaid([lamp]).lights(),
    )
    held = links("holder")
    kinds = {attr: {at: getattr(said.node(name), "type", None) for at, name in to.items()} for attr, (_many, to) in held.items()}
    check("a link to a constraint is a link to the constraint made of it", kinds.get("rigCon") == {0: "pointConstraint"}, (held, said.stating.notices))
    check("a link to an IK is a link to the handle made of it", kinds.get("rigIk") == {0: "ikHandle"}, (held, said.stating.notices))
    math_kinds = set(ptk.MaReading.MATH) | {"expression", "unitConversion"}
    check("a link to a driver is a link to the math made of it", set(kinds.get("rigMath", {None: None}).values()) <= math_kinds, held)
    check("a link to a material is a link to its shader", held.get("rigLook") == (False, {0: "paint"}), held)
    check("a link to nothing is not stated", "rigIdle" not in held, held)
    check(
        "a link to what the file states by no node is left out, and said so",
        "rigImage" not in held and any("rigImage" in notice for notice in said.stating.notices),
        (held, said.stating.notices),
    )
    parts = held.get("rigParts", (True, {}))[1]
    check(
        "each of a group follows its own: the constraint, the math, the shader, the image's node, what binds the material",
        kinds.get("rigParts", {}).get(0) == "pointConstraint"
        and kinds.get("rigParts", {}).get(1) in math_kinds
        and (parts.get(2), parts.get(3)) == ("paint", "crate_tex")
        and kinds.get("rigParts", {}).get(4) == "shadingEngine",
        (held, kinds),
    )
    empty()
    for stale in list(bpy.data.materials):
        bpy.data.materials.remove(stale)
    from blendertk import MayaSceneImport

    MayaSceneImport().import_scene(said.path, rig_mode="rig", use_cache=False, scene_settings=False)
    back, b_tail, b_gear, b_paint = *(bpy.data.objects.get(name) for name in ("holder", "tail", "gear")), bpy.data.materials.get("paint")
    b_turn = b_gear.animation_data.drivers.find("rotation_euler", index=2) if b_gear is not None and b_gear.animation_data else None
    b_follow = b_tail.constraints[0] if b_tail is not None and len(b_tail.constraints) else None
    b_nodes = b_paint.node_tree.nodes if b_paint is not None else {}
    b_leg = bpy.data.objects.get("leg_rig")
    b_ik = next((c for bone in (b_leg.pose.bones if b_leg is not None and b_leg.pose else ()) for c in bone.constraints if c.type == "IK"), None)
    found = {name: NodeUtils.linked(back[name]) for name in ("rigCon", "rigMath", "rigLook", "rigIk", "rigParts") if back is not None and name in back}
    b_lamp = bpy.data.objects.get("lamp")
    check(
        "a light's link to what a later step makes points from the light",
        b_lamp is not None and b_lamp.type == "LIGHT" and "rigCon" in b_lamp and NodeUtils.linked(b_lamp["rigCon"]) == (False, {"0": b_follow}),
        b_lamp and (b_lamp.type, dict(b_lamp.items())),
    )
    check(
        "imported again, each link points at what it pointed at",
        b_follow is not None
        and b_turn is not None
        and b_ik is not None
        and found
        == {
            "rigIk": (False, {"0": b_ik}),
            "rigCon": (False, {"0": b_follow}),
            "rigMath": (False, {"0": b_turn}),
            "rigLook": (False, {"0": b_paint}),
            "rigParts": (True, {"0": b_follow, "1": b_turn, "2": b_paint, "3": b_nodes.get("crate_tex"), "4": next((n for n in b_nodes if n.bl_idname == "ShaderNodeOutputMaterial"), None)}),
        },
        found,
    )

    # ---- a map's gain a control drives -------------------------------------------------------
    empty()
    from blendertk.mat_utils.mat_manifest import MatManifest
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    f_mat = bpy.data.materials.new("fade_mat")
    btk.MatUtils.get_node_tree(f_mat, create=True)
    f_tree = f_mat.node_tree
    f_shader = next(node for node in f_tree.nodes if node.bl_idname == "ShaderNodeBsdfPrincipled")
    f_image = bpy.data.images.new("fade_Opacity", 4, 4, alpha=True)
    f_image.filepath_raw, f_image.file_format = os.path.join(tmp, "fade_Opacity.png"), "PNG"
    f_image.save()
    f_tex = f_tree.nodes.new("ShaderNodeTexImage")
    f_tex.image = f_image
    f_tree.links.new(f_tex.outputs["Alpha"], f_shader.inputs["Alpha"])
    f_plane = add("fade_plane", grid("fade_plane"))
    f_plane.data.materials.append(f_mat)
    f_ctrl = add("fade_ctrl")
    f_ctrl["fade"] = 0.5
    ((f_path, f_index),) = MatManifest.gain(f_mat, "opacity", make=True)
    f_curve = f_tree.driver_add(f_path) if f_index < 0 else f_tree.driver_add(f_path, f_index)
    f_curve.driver.type = "SCRIPTED"
    f_read = f_curve.driver.variables.new()
    f_read.name, f_read.type = "a", "SINGLE_PROP"
    f_read.targets[0].id, f_read.targets[0].data_path = f_ctrl, '["fade"]'
    f_curve.driver.expression = "a * 0.5"
    bpy.context.view_layer.update()
    f_section = RigGraphExtractor().section([1.0])
    f_sent = [record for record in f_section["graph"]["records"] if str(record.get("target", "")).endswith(".opacity.gain")]
    check("a driver on a map's gain is read as one record on the material's plug", len(f_sent) == 1, f_section["graph"]["records"])
    said = File("fade", looks=True, rig=f_section)
    f_graph = said.reading.graph()
    f_back = [record for record in f_graph["records"] if str(record.get("target", "")).endswith(".opacity.gain")]
    check("stated, the file holds that record, on its shader's gain", len(f_back) == 1, f"{f_graph['records']} {said.stating.notices}")
    f_reads = [source["plug"] for record in f_back for source in record["sources"]]
    check("which reads the control's own number", len(f_reads) == 1 and f_reads[0].endswith("fade_ctrl.fade"), f_reads)
    f_nodes = [node for node in f_graph["nodes"] if node.get("kind") == ptk.RigNode.MATERIAL]
    check("its node the file's shader, which stands nowhere", [node["path"] for node in f_nodes] == ["fade_mat"], f_nodes)
    f_gains = ptk.MaMaterials(said.reading.scene).gains(said.node("fade_mat"))
    f_over = said.node(f_gains["opacity"][0]) if f_gains.get("opacity") else None
    f_wired = sorted(plug for plug in (f_over.sources if f_over else ()) if plug.startswith(f_gains["opacity"][1])) if f_over else []
    check("each part of the gain wired alike, none keyed", len(f_wired) == 3 and len({f_over.sources[plug] for plug in f_wired}) == 1, f_wired)
    check("and nothing of the rig is left unsaid", not [notice for notice in said.stating.notices if "fade" in notice], said.stating.notices)
    f_expr = f_sent[0]["params"].get("expr") if f_sent else None
    empty()
    for stale in list(bpy.data.materials):
        bpy.data.materials.remove(stale)
    from blendertk import MayaSceneImport

    MayaSceneImport().import_scene(said.path, rig_mode="rig", use_cache=False, scene_settings=False)
    b_mat = bpy.data.materials.get("fade_mat")
    b_places = (MatManifest.gain(b_mat, "opacity") or []) if b_mat else []
    b_tree = b_mat.node_tree if b_mat else None
    b_driven = [fc.data_path for fc in b_tree.animation_data.drivers] if b_tree is not None and b_tree.animation_data else []
    check("imported again, the fade is a driver on the gain of the material that arrived", bool(b_places) and b_driven == [b_places[0][0]], f"{b_driven} at {b_places}")
    bpy.context.view_layer.update()
    b_value = b_tree.path_resolve(b_places[0][0]) if b_places else None
    check("which gives the number it gave here", b_value is not None and abs(b_value - 0.25) < 1e-6, b_value)
    b_again = [record for record in RigGraphExtractor().section([1.0])["graph"]["records"] if str(record.get("target", "")).endswith(".opacity.gain")]
    check("and reads back as the record that was sent", len(b_again) == 1 and b_again[0]["params"].get("expr") == f_expr, f"{[r.get('params') for r in b_again]} != {f_expr}")

    def sent_file(name, body):
        """*body*, a ``.ma`` below the file's header, written and read."""
        path = os.path.join(tmp, f"{name}.ma")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n' + body)
        return ptk.MaReading(path)

    def influences(said):
        """The joints of the file's one skin, by their number in it."""
        skin = ptk.MaSkin(said.values, said.of("skinCluster")[0])
        return [skin.joints[at].name for at in sorted(skin.joints)]

    # ---- a skin's influences are the deforming bones a group of the mesh names ---------------
    # Bug/Fixed 2026-12-20: every bone of the armature was an influence, so a skin returned to
    # Maya with more than were sent (4 sent, 5 back: a group among joints; a tube rig 23 sent,
    # 53 back). A Maya influence is a vertex group named for a bone of the armature its
    # modifier names that deforms; an empty group is one bound with no weight.
    scene = empty()
    arm = add("inf_rig", bpy.data.armatures.new("inf_rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("hip", "knee", "ankle", "toe", "ctrl")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (at, 0, 0), (at + 1, 0, 0)
        bone.parent, above = above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.data.bones["ctrl"].use_deform = False
    legs = add("legs", grid("legs", 4), arm)
    legs.vertex_groups.new(name="knee").add([vert.index for vert in legs.data.vertices], 1.0, "REPLACE")
    legs.vertex_groups.new(name="hip")  # bound, weighing nothing
    legs.vertex_groups.new(name="ctrl").add([0], 1.0, "REPLACE")  # a bone that deforms nothing
    legs.modifiers.new("Armature", "ARMATURE").object = arm
    said = File("influences")
    bound = influences(said)
    check("a skin's influences are the deforming bones the mesh has a group of, in the groups' order", bound == ["knee", "hip"], bound)
    check("and it draws where its mesh does", near(said.points("legsShape", "legs"), drawn(legs), 0.01))

    # ---- one bind pose to each skeleton, as Maya keeps ------------------------------------------
    # Maya's skins share the bind pose of their skeleton, one to each (measured in Maya 2025). One
    # armature of two skeletons said one for both: a trip from Maya came back with fewer.
    # Fixed: 2026-12-21.
    scene = empty()
    arm = add("pose_rig", bpy.data.armatures.new("pose_rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for tree in ("a", "b"):
        above = None
        for at in range(2):
            bone = arm.data.edit_bones.new(f"{tree}{at}")
            bone.head, bone.tail = (at, 4 if tree == "b" else 0, 0), (at + 1, 4 if tree == "b" else 0, 0)
            bone.parent, above = above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, tree in (("pose_a1", "a"), ("pose_a2", "a"), ("pose_b", "b")):
        mesh = add(name, grid(name, 2), arm)
        mesh.vertex_groups.new(name=f"{tree}0").add([vert.index for vert in mesh.data.vertices], 1.0, "REPLACE")
        mesh.modifiers.new("Armature", "ARMATURE").object = arm
    said = File("bind_poses")
    poses = {node.name: sorted({said.scene.nodes[uid].name for uid, _plug in node.sources.values() if said.scene.nodes[uid].type == "joint"}) for node in said.of("dagPose")}
    check("one bind pose to each skeleton, shared by every skin of it", sorted(poses.values()) == [["a0", "a1"], ["b0", "b1"]], poses)
    # A mesh bound to both joins them: Maya adds the second to the pose of the first (measured),
    # whichever was bound first. Two poses came back for its one. Fixed: 2026-12-21.
    mesh = add("pose_ab", grid("pose_ab", 2), arm)
    for tree in ("a", "b"):
        mesh.vertex_groups.new(name=f"{tree}0").add([vert.index for vert in mesh.data.vertices], 0.5, "REPLACE")
    mesh.modifiers.new("Armature", "ARMATURE").object = arm
    said = File("bind_pose_shared")
    poses = [len({uid for uid, _plug in node.sources.values() if said.scene.nodes[uid].type == "joint"}) for node in said.of("dagPose")]
    check("skeletons one skin binds share a pose, as Maya's do", poses == [4], poses)

    # One bound with Blender's automatic weights is bound to every bone that deforms, as before.
    scene = empty()
    arm = add("auto_rig", bpy.data.armatures.new("auto_rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("hip", "knee", "ankle")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (at * 4 / 3, 0.5, 0), ((at + 1) * 4 / 3, 0.5, 0)
        bone.parent, above = above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    legs = add("auto_legs", grid("auto_legs", 4))
    for obj in scene.objects:
        obj.select_set(obj in (legs, arm))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    said = File("influences_auto")
    bound = influences(said)
    check(
        "a mesh bound with automatic weights is bound to every bone, in the armature's order",
        bound == [bone.name for bone in arm.data.bones] == [group.name for group in legs.vertex_groups],
        (bound, [group.name for group in legs.vertex_groups]),
    )

    # Maya's skin there and back: a group among its joints (a bone of the armature here) is
    # no influence, one that weighs nothing still is, and each keeps its number.
    sent = sent_file("influences_sent", """createNode transform -n "rig";
createNode joint -n "root" -p "rig";
createNode transform -n "holder" -p "root";
createNode joint -n "upper" -p "holder";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode joint -n "lower" -p "upper";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode joint -n "spare" -p "root";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode transform -n "limb";
createNode mesh -n "limbShape" -p "limb";
    setAttr -k off ".v";
    setAttr ".io" yes;
    setAttr -s 3 ".vt[0:2]"  0 0 0 10 0 0 20 0 5;
    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
    setAttr ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
createNode mesh -n "limbShapeDeformed" -p "limb";
    setAttr -k off ".v";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[1]"  1;
    setAttr ".wl[1].w[2]"  1;
    setAttr ".wl[2].w[0]"  1;
    setAttr -s 4 ".pm";
    setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -20 0 0 1;
    setAttr ".pm[1]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
    setAttr ".pm[2]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 -10 0 0 1;
    setAttr ".pm[3]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 -10 0 1;
connectAttr "lower.wm" "skin.ma[0]";
connectAttr "root.wm" "skin.ma[1]";
connectAttr "upper.wm" "skin.ma[2]";
connectAttr "spare.wm" "skin.ma[3]";
connectAttr "limbShape.w" "skin.ip[0].ig";
connectAttr "limbShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "limbShapeDeformed.i";
""")
    empty()
    MaMaking.land(sent.nodes)
    back = File("influences_back")
    bound = influences(back)
    check("a Maya skin returns with the influences it was sent, in their order", bound == ["lower", "root", "upper", "spare"], bound)

    # A joint's rotate axis turns its whole axes, so a skin binds it by them. Bug: a returned
    # skin bound each such joint without it, and its mesh stood off (1.9 cm on a 12 cm limb).
    # Fixed: 2026-12-21
    turned = ptk.MaMatrix.mul(ptk.MaMatrix.rotation([math.radians(v) for v in (10, 20, 30)]), [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, 0, 0, 1])
    unbound = " ".join(f"{v:.17g}" for v in ptk.MaMatrix.inverse(turned))
    sent = sent_file("bound_axis_sent", f"""createNode joint -n "root";
createNode joint -n "arm" -p "root";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".ra" -type "double3" 10 20 30 ;
createNode transform -n "limb";
createNode mesh -n "limbShape" -p "limb";
    setAttr -k off ".v";
    setAttr ".io" yes;
    setAttr -s 3 ".vt[0:2]"  0 0 0 10 0 0 20 0 5;
    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
    setAttr ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
createNode mesh -n "limbShapeDeformed" -p "limb";
    setAttr -k off ".v";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[0]"  1;
    setAttr ".wl[1].w[1]"  1;
    setAttr ".wl[2].w[1]"  1;
    setAttr -s 2 ".pm";
    setAttr ".pm[0]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
    setAttr ".pm[1]" -type "matrix" {unbound};
connectAttr "root.wm" "skin.ma[0]";
connectAttr "arm.wm" "skin.ma[1]";
connectAttr "limbShape.w" "skin.ip[0].ig";
connectAttr "limbShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "limbShapeDeformed.i";
""")
    empty()
    MaMaking.land(sent.nodes)
    back = File("bound_axis_back")
    (skin,) = [node for node in back.scene.nodes.values() if node.type == "skinCluster"]
    held = [float(v) for v in ptk.MaEval(back.scene).get(skin, "bindPreMatrix[1]")]
    off = ptk.RigVerify.worst(abs(a - b) for a, b in zip(held, ptk.MaMatrix.inverse(turned)))
    check("a joint with a rotate axis returns bound by its whole axes", off < 1e-5, (round(off, 4), held))

    # A mesh sent without the armature that bends it stands still there, and the line says why.
    alone = File("skin_alone", [bpy.data.objects["limb"]])
    check(
        "a mesh sent without its armature is stated with no skin, and the armature left behind is named",
        not alone.of("skinCluster") and any(notice.startswith("limb: its armature ") for notice in alone.stating.notices),
        (len(alone.of("skinCluster")), alone.stating.notices),
    )

    # An Armature modifier that binds its mesh by no group (none made yet, or bone envelopes
    # alone, which Maya has no like of) is no skin: the mesh is stated without one, and named.
    for group in list(bpy.data.objects["limb"].vertex_groups):
        bpy.data.objects["limb"].vertex_groups.remove(group)
    loose = File("influences_none")
    check(
        "a mesh its Armature modifier binds by no group is stated with no skin, and named",
        not loose.of("skinCluster") and any(notice.startswith("limb:") for notice in loose.stating.notices),
        (len(loose.of("skinCluster")), loose.stating.notices),
    )

    # A bone that bends along its length and stands skewed under a size that is not even bends in
    # Maya near to how it does here: said, and of one that stands as it is turned and sized, nothing.
    for wide, count in ((1.0, 0), (1.7, 1)):
        empty()
        bendy = add("Bendy", bpy.data.armatures.new("Bendy"))
        bpy.context.view_layer.objects.active = bendy
        bpy.ops.object.mode_set(mode="EDIT")
        for name, low, high in (("low", (0, 0, 0), (0, 0, 1)), ("high", (0, 0, 1), (0.3, 0, 2))):
            bone = bendy.data.edit_bones.new(name)
            bone.head, bone.tail, bone.bbone_segments, bone.parent = low, high, 3, bendy.data.edit_bones.get("low") if name == "high" else None
        bpy.ops.object.mode_set(mode="OBJECT")
        bendy.pose.bones["low"].scale, bendy.pose.bones["high"].rotation_mode, bendy.pose.bones["high"].rotation_euler = (1, wide, 1), "XYZ", (0.8, 0.2, 0)
        skinned = add("skinned", bpy.data.meshes.new("skinned"))
        skinned.data.from_pydata([(0, 0, 0), (1, 0, 0.5), (0, 0, 1), (1, 0, 1.5), (0, 0, 2)], [], [(0, 1, 2), (2, 3, 4)])
        for name in ("low", "high"):
            skinned.vertex_groups.new(name=name).add(range(5), 0.5, "REPLACE")
        skinned.modifiers.new("Armature", "ARMATURE").object = bendy
        sent = File("bendy")
        said = [notice for notice in sent.stating.notices if "bend" in notice.lower()]
        check(f"the bones that bend near as here alone are named, {wide} wide", len(said) == count and all("Bendy.high" in notice for notice in said), sent.stating.notices)
        bent = [node.name for node in ptk.MaText.load(sent.path).nodes.values() if ptk.MaBendyBone.MARK in node.added]
        check(f"and all bend, {wide} wide", len(bent) == 8, bent)

    # Bug/Fixed 2026-12-24: the points no face has were stated with the mesh, which Maya opens as
    # a file it lost some of. Left out, what counts the points counts those it has.
    empty()
    stray = bpy.data.meshes.new("stray")
    stray.from_pydata([(9, 9, 9), (0, 0, 0), (1, 0, 0), (8, 8, 8), (1, 1, 0), (0, 1, 0)], [(0, 3)], [(1, 2, 4, 5)])
    stray_obj = add("stray", stray)
    stray_obj.vertex_groups.new(name="half").add([4], 0.5, "REPLACE")
    stray_obj.shape_key_add(name="Basis")
    raised = stray_obj.shape_key_add(name="raised")
    raised.data[4].co.z, raised.data[0].co.z, raised.value, raised.vertex_group = 3.0, 0.0, 1.0, "half"
    want = [point for i, point in enumerate(drawn(stray_obj)) if i not in (0, 3)]
    sent = File("stray")
    (blend,) = sent.of("blendShape")
    named = sent.reading.nodes
    uid = next(uid for uid, held in named.nodes.items() if held.name == "stray")
    (_id, _name, _weight, stages), (_group, shares) = named.shapes(uid)[0], named.shape_weights(uid, named.shapes(uid)[0][0])
    check("a mesh is stated less the points no face has", len(ptk.MaMesh.of(sent.values, sent.of("mesh")[0]).points) == 4, [len(ptk.MaMesh.of(sent.values, held).points) for held in sent.of("mesh")])
    check("and its shape keys count those it has", sorted(stages[-1][1]) == [2] and set(shares) == {0, 1, 2, 3} and abs(shares[2] - 0.5) < 1e-6, (stages, shares))
    check("what it leaves is named", any("stray" in notice and "edges" in notice for notice in sent.stating.notices), sent.stating.notices)

    # ---- an image and the UV map its mesh is drawn by ---------------------------------------------
    # Bug, fixed 2026-12-25: an image that names no UV map was read by a mesh's first, though
    # Blender draws the mesh by the one marked for rendering.
    empty()
    bpy.ops.mesh.primitive_plane_add()
    plane = bpy.context.object
    plane.data.uv_layers.new(name="Second").active_render = True
    plane.data.uv_layers.active_index = 1
    shown = bpy.data.images.new("shown", 4, 4)
    shown.filepath_raw, shown.file_format = os.path.join(tmp, "shown.png"), "PNG"
    shown.save()
    look = bpy.data.materials.new("look")
    tree = btk.MatUtils.get_node_tree(look, create=True)
    read = tree.nodes.new("ShaderNodeTexImage")
    read.image = shown
    tree.links.new(read.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    plane.data.materials.append(look)
    by_second = File("drawn_by_second", looks=True)
    choosers = [sorted(name for _uid, name in node.sources.values()) for node in by_second.of("uvChooser")]
    check("an image that names no UV map reads the one its mesh is drawn by", choosers == [["uvSet[1].uvSetName"]], choosers)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from blendertk import MayaSceneImport

    MayaSceneImport().import_scene(by_second.path)
    (home,) = [mesh for mesh in bpy.data.meshes if len(mesh.uv_layers) == 2]
    maps = [node.uv_map for held in bpy.data.materials if held.node_tree for node in held.node_tree.nodes if node.type == "UVMAP"]
    check("home, it reads that map, and the map that was edited is", maps == ["Second"] and home.uv_layers.active.name == "Second", (maps, home.uv_layers.active.name))

    # ---- two materials of one name ----------------------------------------------------------------
    # Bug/Fixed 2026-12-20: a local material and a library's of the same name, each worn by one
    # plane, were both written as the first's shader, and both entries handed on named the
    # second's. What wears a material asks for its statement, so no name is looked up.
    library = os.path.join(tmp, "shared_library.blend")
    empty()
    for name, color in (("shared", (0.0, 0.0, 1.0, 1.0)),):
        held = bpy.data.materials.new(name)
        btk.MatUtils.get_node_tree(held, create=True)
        held.use_fake_user = True
        held.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = color
    bpy.ops.wm.save_as_mainfile(filepath=library)
    empty()
    red = bpy.data.materials.new("shared")
    btk.MatUtils.get_node_tree(red, create=True)
    red.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (1.0, 0.0, 0.0, 1.0)
    with bpy.data.libraries.load(library, link=True) as (_src, dst):
        dst.materials = ["shared"]
    blue = dst.materials[0]
    for name, material, x in (("red_plane", red, 0.0), ("blue_plane", blue, 2.0)):
        plane = grid(name)
        plane.materials.append(material)
        add(name, plane, at=(x, 0, 0))
    said = File("same_name", looks=True)
    worn = {}
    for placed in said.reading.nodes.nodes.values():
        if placed.name in ("red_plane", "blue_plane") and placed.material_ids:
            shader = said.scene.nodes[placed.material_ids[0]]
            worn[placed.name] = (shader.name, [round(v, 3) for v in said.values.three(shader, "baseColor")])
    check(
        "two materials of one name are each their own shader",
        worn.get("red_plane", (0, 0))[1] == [1.0, 0.0, 0.0] and worn.get("blue_plane", (0, 0))[1] == [0.0, 0.0, 1.0] and worn["red_plane"][0] != worn["blue_plane"][0],
        worn,
    )
    told = {entry["name"]: entry.get("objects") for entry in said.reading.manifest().get(ptk.HandoffManifest.MATERIALS) or ()}
    check(
        "and each is read with its own wearer",
        told == {worn["red_plane"][0]: ["red_plane"], worn["blue_plane"][0]: ["blue_plane"]},
        told,
    )
    check("numbered as Maya numbers a taken name, its own namespace's one", sorted(told) == ["shared1", "shared2"], sorted(told))

    # ---- edited now ------------------------------------------------------------------------------
    # Bug/Fixed 2026-12-24: sent from Edit Mode, a mesh and an armature went as they were before
    # the person entered it.
    empty()
    edited, bent = add("edited", grid("edited")), add("bent", bpy.data.armatures.new("bent"))
    layer = bpy.context.view_layer
    layer.objects.active = bent
    bpy.ops.object.mode_set(mode="EDIT")
    bent.data.edit_bones.new("late").tail = 0, 0, 1
    path = os.path.join(tmp, "edited_bones.ma")
    MaStating.save(path)
    bones = [node.name for node in ptk.MaReading(path).text.nodes.values() if node.type == "joint"]
    check("a bone added in Edit Mode is a joint, and the person is left there", (bones, bent.mode) == (["late"], "EDIT"), (bones, bent.mode))
    bpy.ops.object.mode_set(mode="OBJECT")
    layer.objects.active = edited
    bpy.ops.object.mode_set(mode="EDIT")
    import bmesh

    shape = bmesh.from_edit_mesh(edited.data)
    shape.verts.ensure_lookup_table()
    shape.verts[0].co.z = -5.0
    path = os.path.join(tmp, "edited_mesh.ma")
    MaStating.save(path)
    read = ptk.MaEval(ptk.MaReading(path).text)
    lowest = min(at for point in ptk.MaMesh.of(read, read.scene.find("editedShape")[0]).points for at in point)
    check("a point moved in Edit Mode is where it was moved, and the person is left there", (round(lowest, 3), edited.mode) == (-5.0, "EDIT"), (lowest, edited.mode))
    # Bug, fixed 2026-12-30: Blender gives a mesh that is edited no UVs, no colors and no creases of its own,
    # so sent from Edit Mode it arrived without, unsaid.
    said = [(name, len(held), [len(corners or ()) for corners in faces]) for name, held, faces in ptk.MaMesh.of(read, read.scene.find("editedShape")[0]).uv_sets]
    check("and its UVs with it", said == [("map1", 4, [4])], said)
    bpy.ops.object.mode_set(mode="OBJECT")
    # Bugs, fixed 2026-12-30: Edit Mode was left by the active object alone, so of another that was edited the edit was
    # lost, its UVs too; and entered again by all that was selected: a save took one in, or left one out.
    for way, editing, chosen, active, hidden in (
        ("one edited while another is active", "a", "c", "c", ""),
        ("one edited while none is", "a", "", "", ""),
        ("two edited, a third selected beside them", "ab", "abc", "a", ""),
        ("two edited, one of them not selected", "ab", "a", "a", ""),
        ("a mesh and a curve edited", "ak", "k", "k", ""),
        ("one edited that is hidden since", "ab", "b", "b", "a"),
    ):
        empty()
        held = {name: add(name, grid(name)) for name in "abc"}
        line = bpy.data.curves.new("k", "CURVE")
        line.splines.new("BEZIER").bezier_points.add(1)
        held["k"] = add("k", line)
        layer = bpy.context.view_layer
        for name in editing:
            layer.objects.active = held[name]
            bpy.ops.object.mode_set(mode="EDIT")
            if name == "k":
                line.splines[0].bezier_points[0].co.z = -5.0
                continue
            shape = bmesh.from_edit_mesh(held[name].data)
            shape.verts.ensure_lookup_table()
            shape.verts[0].co.z = -5.0
        for name, obj in held.items():
            obj.select_set(name in chosen)
            obj.hide_viewport = name in hidden
        layer.objects.active = held.get(active)

        def seen():
            return {name: (obj.mode, obj.select_get(), obj.hide_viewport) for name, obj in held.items()}, getattr(layer.objects.active, "name", "")

        was, state = seen(), MaStating.state
        for raises in (True, False):
            if raises:

                def state_broken(*_args, **_known):
                    raise MemoryError("a save that does not come to its end")

                MaStating.state = state_broken
            path = os.path.join(tmp, "edited_so.ma")
            try:
                MaStating.save(path)
            except MemoryError:
                pass
            MaStating.state = state
            check(f"{way}: each is as it was after a save{' that raises' * raises}", seen() == was, (was, seen()))
        read = ptk.MaEval(ptk.MaReading(path).text)
        found = {}
        for name in editing:
            shape = next(read.scene.nodes[uid] for uid in read.scene.find(name)[0].children)
            if name == "k":
                found[name] = round(min(at for point in ptk.MaCurveShape.of(read, shape).points for at in point[:3])), 1
                continue
            mesh = ptk.MaMesh.of(read, shape)
            found[name] = round(min(at for point in mesh.points for at in point)), len(mesh.uv_sets)
        check(f"{way}: what is edited is in the file, whole", found == dict.fromkeys(editing, (-5, 1)), found)
        for name in editing:
            layer.objects.active = held[name]
            if held[name].mode == "EDIT":
                bpy.ops.object.mode_set(mode="OBJECT")

    # ---- what plays beyond the scene's range -------------------------------------------------------
    # Bug, fixed 2026-12-26: a person narrows the range to work on a part, and what is keyed outside
    # it was written flat, at the values of the frame the scene stood at.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 24
    top = add("top")
    kid, clipped, copied = add("kid", parent=top, at=(1, 0, 0)), add("clipped"), add("copied")
    key(top, "location", (-40, (0, 0, 0)), (200, (2, 1, 0)), (300, (5, 1, 3)), (350, (2, 4, 0)))
    key(top, "rotation_euler", (200, (0, 0, 0)), (300, (0, 0, 1)))
    key(clipped, "location", (1, (0, 0, 0)), (11, (4, 0, 0)))
    strips = clipped.animation_data.nla_tracks.new().strips
    strips.new("late", 100, clipped.animation_data.action)
    clipped.animation_data.action = None
    copied.constraints.new("COPY_LOCATION").target = kid
    scene.frame_set(400)
    path = os.path.join(tmp, "beyond.ma")
    stated = MaStating.save(path)
    read = ptk.MaEval(ptk.MaReading(path).text)
    off = {}
    for frame in (-40, -20, 1, 12, 100, 105, 111, 200, 260, 300, 330, 350, 400):
        read.go(frame)
        for obj in (top, kid, clipped, copied):
            gap = np.abs(np.array(read.world(read.scene.find(obj.name)[0])).reshape(4, 4).T[:3, 3] - stood(obj, frame)[:3, 3]).max()
            if gap > 1e-3:
                off[obj.name, frame] = round(float(gap), 4)
    check("what is keyed beyond the scene's range plays there in the file", not off, off)
    held = ptk.MaTextScene(read.scene, read).playback()
    check("whose range is the scene's own", (held["ast"], held["aet"]) == (1.0, 24.0), held)
    checked = stated.said.rig_frames(True)
    check("and a rig is checked where it plays, and closely in its range", {-40.0, 1.0, 12.0, 24.0, 350.0} <= set(checked), checked)
    # Bug, fixed 2026-12-27: keys far outside the range were met at one end alone.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 24
    key(add("far"), "location", (4758, (0, 0, 0)), (4768, (1, 0, 0)))
    checked = stated.said.rig_frames(True)
    check("all along where its keys are", checked == [1.0, 7.0, 12.0, 18.0, 24.0, 4758.0, 4760.0, 4763.0, 4766.0, 4768.0], checked)

    # ---- a hidden bone ------------------------------------------------------------------------------
    # Bug/Fixed 2026-12-20: a joint the file hides lands as a hidden bone, and was written back
    # shown. A joint's bone says its switch; a group's bone is hidden by rule (it holds joints,
    # and Maya draws nothing for a group) and says nothing.
    sent = sent_file("hidden_joint_sent", """createNode transform -n "rig";
createNode joint -n "seen" -p "rig";
createNode joint -n "unseen" -p "seen";
    setAttr ".v" no;
    setAttr ".t" -type "double3" 10 0 0 ;
createNode transform -n "holder" -p "seen";
createNode joint -n "held" -p "holder";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode joint -n "loose";
    setAttr ".v" no;
    setAttr ".t" -type "double3" 0 0 10 ;
""")
    empty()
    MaMaking.land(sent.nodes)
    hides = {bone.name: bool(bone.hide if hasattr(bone, "hide") else bone.bone.hide) for arm in ("rig", "Armature") for bone in bpy.data.objects[arm].pose.bones}
    check("landed, a hidden joint's bone is hidden, a group's by rule", hides == {"seen": False, "unseen": True, "holder": True, "held": False, "loose": True}, hides)
    back = File("hidden_joint_back")
    shows = {name: back.values.get(back.node(name), "visibility") for name in ("seen", "unseen", "holder", "held", "loose")}
    check(
        "written back, each hidden joint is hidden, one at the file's root too, and the rest show",
        shows["unseen"] is False and shows["loose"] is False and all(shows[n] is not False for n in ("seen", "holder", "held")) and not back.stating.notices,
        (shows, back.stating.notices),
    )
    # Maya hides a joint with all it holds: a bone hidden over one that shows is said shown,
    # as it was, for the one that shows; a hidden bone with nothing shown under it is hidden.
    scene = empty()
    arm = add("hide_rig", bpy.data.armatures.new("hide_rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for at, name in enumerate(("base", "reach", "grip")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (0, 0, at), (0, 0, at + 1)
        bone.parent, above = above, bone
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in ("base", "grip"):
        pose = arm.pose.bones[name]
        (pose if hasattr(pose, "hide") else pose.bone).hide = True
    said = File("hidden_over_shown")
    shows = {name: said.values.get(said.node(name), "visibility") for name in ("base", "reach", "grip")}
    check("a hidden bone over one that shows is said shown; one that holds nothing shown is hidden", shows["grip"] is False and shows["base"] is not False and shows["reach"] is not False, shows)

    # ---- a half turn returns with the sign it was set with --------------------------------------------
    # Bug/Fixed 2026-12-20: a joint turned +180 or -180 on one axis landed as a quaternion, and
    # the writer spelled its turn +180 or -180 by the sign of single precision's noise. A turn
    # with no angles of its own is spelled from above a negative half turn, so -180 is no
    # spelling a quaternion is read back as, and lands as its angles.
    halves, body = [], ['createNode transform -n "rig";']
    for axis in range(3):
        for sign in (1, -1):
            angles = [0.0, 0.0, 0.0]
            angles[axis] = 180.0 * sign
            tag, x = f"{'xyz'[axis]}{'p' if sign > 0 else 'n'}", axis * 10 + 5 * (sign > 0)
            body += [f'createNode joint -n "j_{tag}" -p "rig";', f'    setAttr ".t" -type "double3" {x} 0 0 ;', f'    setAttr ".r" -type "double3" {angles[0]} {angles[1]} {angles[2]} ;']
            body += [f'createNode joint -n "j_{tag}_end" -p "j_{tag}";', '    setAttr ".t" -type "double3" 3 0 0 ;']
            body += [f'createNode transform -n "t_{tag}";', f'    setAttr ".t" -type "double3" {x} 20 0 ;', f'    setAttr ".r" -type "double3" {angles[0]} {angles[1]} {angles[2]} ;']
            halves += [(f"j_{tag}", angles), (f"t_{tag}", angles)]
    sent = sent_file("half_turns_sent", "\n".join(body) + "\n")
    for pointed in (False, True):
        empty()
        MaMaking.land(sent.nodes, align_bones=pointed)
        back = File(f"half_turns_back_{pointed}")
        wrong = {}
        for name, angles in halves:
            got = [round(math.degrees(v), 3) for v in back.values.three(back.node(name), "rotate")]
            if not near(got, angles, 1e-3):
                wrong[name] = got
        check(f"a joint or a transform turned a half turn either way on one axis returns so ({'pointed' if pointed else 'as filed'})", not wrong, wrong)
    # A bone that holds a quaternion's half turn returns a quaternion's, as it was.
    scene = empty()
    arm = add("quat_rig", bpy.data.armatures.new("quat_rig"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for at, name in enumerate(("qx", "qy", "qz")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (at, 0, 0), (at, 1, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    for at, name in enumerate(("qx", "qy", "qz")):
        axis = [0.0, 0.0, 0.0]
        axis[at] = 1.0
        arm.pose.bones[name].rotation_quaternion = (0.0, *axis)
    said = File("half_quaternions")
    empty()
    MaMaking.land(ptk.MaReading(said.path).nodes)
    modes = {bone.name: bone.rotation_mode for bone in bpy.data.objects["quat_rig"].pose.bones}
    check("a bone's quaternion at a half turn returns a quaternion", set(modes.values()) == {"QUATERNION"}, modes)

    # ---- a joint oriented a half turn is spelled one way ----------------------------------------------
    # Bug/Fixed 2026-12-20: a bone's rest holds no angles, so a joint's orient is spelled from its
    # matrix, and a half turn took its sign from what single precision left of it: 180 one run,
    # -180 the next. A writer spells a half turn positive (``_Turns.half_up``), a joint's orient too.
    sent = sent_file("half_orient_sent", """createNode transform -n "half_rig";
createNode joint -n "up_x" -p "half_rig";
    setAttr ".jo" -type "double3" 180 0 0 ;
createNode joint -n "down_x" -p "half_rig";
    setAttr ".t" -type "double3" 10 0 0 ;
    setAttr ".jo" -type "double3" -180 0 0 ;
createNode joint -n "down_y" -p "half_rig";
    setAttr ".t" -type "double3" 20 0 0 ;
    setAttr ".jo" -type "double3" 0 -180 0 ;
createNode joint -n "down_z" -p "half_rig";
    setAttr ".t" -type "double3" 30 0 0 ;
    setAttr ".jo" -type "double3" 30 0 -180 ;
""")
    empty()
    MaMaking.land(sent.nodes)
    back = File("half_orient_back")
    orients = {name: [round(math.degrees(v), 3) + 0.0 for v in back.values.three(back.node(name), "jointOrient")] for name in ("up_x", "down_x", "down_y", "down_z")}
    check(
        "a joint's orient at a half turn is spelled positive, whichever way it was set",
        orients == {"up_x": [180.0, 0.0, 0.0], "down_x": [180.0, 0.0, 0.0], "down_y": [0.0, 180.0, 0.0], "down_z": [30.0, 0.0, 180.0]},
        orients,
    )

    # ---- an Empty's size is its locator's -----------------------------------------------------------
    # 2026-12-20: Maya draws a locator's arms its localScale long each way, in its node's own
    # units (measured in Maya 2025: 1 spans -1 to 1 cm, 5 spans -5 to 5), as Blender draws a
    # Plain Axes Empty's its display size long in its object's. Each node's frame carries its
    # scene's unit, so one number is the other, and each default (1) the other's.
    sent = sent_file("sized_sent", """createNode transform -n "plain_loc";
createNode locator -n "plain_locShape" -p "plain_loc";
    setAttr -k off ".v";
createNode transform -n "big_loc";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode locator -n "big_locShape" -p "big_loc";
    setAttr -k off ".v";
    setAttr ".los" -type "double3" 5 5 5 ;
createNode transform -n "flat_loc";
    setAttr ".t" -type "double3" 20 0 0 ;
createNode locator -n "flat_locShape" -p "flat_loc";
    setAttr -k off ".v";
    setAttr ".los" -type "double3" 5 5 2 ;
    setAttr ".lp" -type "double3" 0 3 0 ;
""")
    empty()
    MaMaking.land(sent.nodes)
    sizes = {name: round(bpy.data.objects[name].empty_display_size, 6) for name in ("plain_loc", "big_loc", "flat_loc")}
    check("a locator lands as an Empty of its size; one of uneven sizes at Blender's own", sizes == {"plain_loc": 1.0, "big_loc": 5.0, "flat_loc": 1.0}, sizes)
    tiny = add("tiny", None, at=(0, 3, 0))
    tiny.empty_display_size = 0.25
    back = File("sized_back")
    scales = {name: [round(v, 6) for v in back.values.three(back.node(f"{name}Shape"), "localScale")] for name in ("plain_loc", "big_loc", "flat_loc", "tiny")}
    check(
        "written back, each Empty that is a locator is as large as it is",
        scales == {"plain_loc": [1.0] * 3, "big_loc": [5.0] * 3, "flat_loc": [5.0, 5.0, 2.0], "tiny": [0.25] * 3},
        scales,
    )
    stands = [round(v, 6) for v in back.values.three(back.node("flat_locShape"), "localPosition")]
    check("and one that Blender has no word for is as Maya had it", stands == [0.0, 3.0, 0.0] and not back.node("flat_loc").added, (stands, back.node("flat_loc").added))
    # 2026-12-23: Maya draws a locator its size times the unit the scene is worked in.
    bpy.context.scene.unit_settings.system, bpy.context.scene.unit_settings.length_unit = "IMPERIAL", "INCHES"
    inches = File("sized_inches", scene=btk.EnvUtils.scene_settings())
    bpy.context.scene.unit_settings.system = "METRIC"
    said = {name: [round(v * 2.54, 6) for v in inches.values.three(inches.node(f"{name}Shape"), "localScale")] for name in scales}
    check("in a scene worked in inches as well", said == scales and inches.reading.clock()["linear_unit"] == "in", (said, inches.scene.worked))
    empty()
    MaMaking.land(inches.reading.nodes)
    lengths = {name: round(bpy.data.objects[name].empty_display_size, 6) for name in (*sizes, "tiny")}
    check("and lands at the size again", lengths == {**sizes, "tiny": 0.25}, lengths)

    # ---- an Empty's look, where Maya's node does not tell it -----------------------------------------
    # 2026-12-21: every Empty came back as Plain Axes, and one that holds something at no size: Maya
    # draws a group not at all. What a reader would draw otherwise is said by Blender's own words
    # (``ptk.MaNodes.LOOK``), and a node Maya made says none.
    empty()
    looks = {}
    for x, (name, kind, size) in enumerate((("axes", "PLAIN_AXES", 1.0), ("arrows", "ARROWS", 0.4), ("holds", "PLAIN_AXES", 1.0), ("ring", "CIRCLE", 2.0), ("quiet", "PLAIN_AXES", 0.0001))):
        made = add(name, None, at=(x, 0, 0))
        made.empty_display_type, made.empty_display_size = kind, size
        looks[name] = (kind, round(size, 6), [])
    for name in ("holds", "quiet"):
        add(f"{name}_kid", grid(f"{name}_kid"), bpy.data.objects[name])
    for lap in (1, 2):
        sent = File(f"looks_{lap}")
        given = {name: sorted(set(ptk.MaNodes.LOOK) & set(sent.node(name).added)) for name in looks}
        kind, size = ptk.MaNodes.LOOK
        check(
            f"lap {lap}: a look is said only where a reader would draw another",
            given == {"axes": [], "arrows": [kind], "holds": [size], "ring": [kind], "quiet": []},
            given,
        )
        empty()
        MaMaking.land(ptk.MaReading(sent.path).nodes)
        now = {name: (o.empty_display_type, round(o.empty_display_size, 6), sorted(o.keys())) for name in looks for o in (bpy.data.objects[name],)}
        check(f"lap {lap}: each Empty looks as it did, and is given nothing", now == looks, now)
    check("one at the default says nothing of it", "los" not in str(back.node("plain_locShape").text), str(back.node("plain_locShape").text))

    # ---- a bone that points all but straight down returns as set, lap after lap ---------------------
    # 2026-12-20: Blender rebuilds a bone's rest (matrix_local) from its parent's axis, and one
    # within 0.014 degrees of the armature's -Y (a world-aligned leg, HumanIK's) loses its tilt
    # there: what hangs under it rests off by the parent's length times that tilt. What a bone is
    # set to (its head, tail and roll) holds the rest exactly, so a return states that, and
    # a second lap states what the first did.
    LEG = """createNode joint -n "hips";
    setAttr ".t" -type "double3" 0 100 0 ;
createNode joint -n "spine" -p "hips";
    setAttr ".t" -type "double3" 0 10 0 ;
createNode joint -n "rthigh" -p "hips";
    setAttr ".t" -type "double3" -8.91 -6.27 0 ;
createNode joint -n "rknee" -p "rthigh";
    setAttr ".t" -type "double3" 0 -44.87857 0 ;
createNode joint -n "thigh" -p "hips";
    setAttr ".t" -type "double3" 8.91 -6.27 0 ;
    setAttr ".jo" -type "double3" -0.01146 0 0 ;
createNode joint -n "knee" -p "thigh";
    setAttr ".t" -type "double3" 0 -44.87857 -0.00048 ;
createNode joint -n "ankle" -p "knee";
    setAttr ".t" -type "double3" 0 -40.70095 -0.00014 ;
createNode joint -n "toe" -p "ankle";
    setAttr ".t" -type "double3" 0 -8.15 13.0 ;
"""
    laps, files = {}, [sent_file("leg_sent", LEG)]
    for lap in (1, 2):
        empty()
        MaMaking.land(files[-1].nodes if hasattr(files[-1], "nodes") else files[-1].reading.nodes, align_bones=True)
        files.append(File(f"leg_back{lap}"))
        laps[lap] = {name: np.array(files[-1].values.world(files[-1].node(name))) for name in ("thigh", "knee", "ankle", "toe")}
        laps[lap]["thigh.jo"] = np.array([float(v) for v in files[-1].values.get(files[-1].node("thigh"), "jointOrient")])
    sent_values = ptk.MaEval(files[0].text)
    stated = {name: np.array(sent_values.world(files[0].text.find(name)[0])) for name in ("thigh", "knee", "ankle", "toe")}
    stated["thigh.jo"] = np.radians([-0.01146, 0.0, 0.0])
    off = {lap: {name: float(np.abs(laps[lap][name] - stated[name]).max()) for name in stated} for lap in laps}
    check("a leg that points all but straight down returns where it was set, lap after lap", all(v <= 1e-5 for lap in off.values() for v in lap.values()), off)

    # ---- a slight orient returns, and what single precision leaves of none is none ----------------------
    # 2026-12-22: HumanIK's skeleton rests eight joints 0.002 to 0.005 degrees off its parents,
    # and each came home with no orient, what it holds off by that turn.
    SLIGHT = '''createNode joint -n "hips";
    setAttr ".t" -type "double3" 3 100 1 ;
    setAttr ".jo" -type "double3" 12 -40 71 ;
createNode joint -n "arm" -p "hips";
    setAttr ".t" -type "double3" 25 0.4 -1 ;
    setAttr ".jo" -type "double3" 0 0 0.00232 ;
createNode joint -n "hand" -p "arm";
    setAttr ".t" -type "double3" 27 -2 0.3 ;
createNode joint -n "ring" -p "hand";
    setAttr ".t" -type "double3" 4 0.1 0 ;
    setAttr ".jo" -type "double3" 0 0.00356 0 ;
createNode joint -n "tip" -p "ring";
    setAttr ".t" -type "double3" 3 0 0.02 ;
'''
    empty()
    MaMaking.land(sent_file("slight_sent", SLIGHT).nodes)
    back = File("slight_back")
    slight = {name: [math.degrees(v) for v in back.values.three(back.node(name), "jointOrient")] for name in ("arm", "hand", "ring", "tip")}
    set_to = {"arm": [0.0, 0.0, 0.00232], "hand": [0.0] * 3, "ring": [0.0, 0.00356, 0.0], "tip": [0.0] * 3}
    check("a slight orient returns as it was set", all(near(slight[name], set_to[name], 5e-4) for name in slight), slight)
    check("a joint with none states none, no part of one either", all(got == 0.0 for name in slight for got, was in zip(slight[name], set_to[name]) if not was), slight)

    # ---- a skeleton under a group sized since its skin was bound -------------------------------------
    # 2026-12-22: a bone takes all of its parent's size or none, and a joint sets its parent
    # joint's own aside and takes what reaches that from above. Bugs: under a root joint with a
    # size of its own every joint landed at another size and place; with no bind pose in the
    # file, so did each joint the skin does not bind; and each came home with the switch off.
    def under_size(own=(1, 1, 1), posed=True, keys=""):
        """A chain of four, *own* its root's size, its first two bound to a skin at the size
        their group had then, which is twice that now; with the bind pose Maya makes, or none."""
        size = lambda by, at=0: f"{by[0]} 0 0 0 0 {by[1]} 0 0 0 0 {by[2]} 0 0 {at} 0 1"  # noqa: E731
        back = lambda by, at=0: f"{1 / by[0]!r} 0 0 0 0 {1 / by[1]!r} 0 0 0 0 {1 / by[2]!r} 0 0 {-at / by[1]!r} 0 1"  # noqa: E731
        up = 4 * own[1]
        text = f'''createNode transform -n "char";
    setAttr ".s" -type "double3" 2 2 2 ;
createNode joint -n "u0" -p "char";
    setAttr ".s" -type "double3" {own[0]} {own[1]} {own[2]} ;
createNode joint -n "u1" -p "u0";
    setAttr ".t" -type "double3" 0 4 0 ;
    setAttr ".r" -type "double3" 0 0 20 ;
createNode joint -n "u2" -p "u1";
    setAttr ".t" -type "double3" 0 4 0 ;
createNode joint -n "u3" -p "u2";
    setAttr ".t" -type "double3" 0 4 0 ;
    setAttr ".ssc" no;
connectAttr "u0.s" "u1.is";
connectAttr "u1.s" "u2.is";
connectAttr "u2.s" "u3.is";
createNode transform -n "limb";
createNode mesh -n "limbShape" -p "limb";
    setAttr -k off ".v";
    setAttr ".io" yes;
    setAttr -s 3 ".vt[0:2]"  0 0 0 0 4 0 5 8 0;
    setAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
    setAttr ".fc[0]" -type "polyFaces" f 3 0 1 2 ;
createNode mesh -n "limbShapeDeformed" -p "limb";
    setAttr -k off ".v";
createNode skinCluster -n "skin";
    setAttr -s 3 ".wl";
    setAttr ".wl[0].w[0]"  1;
    setAttr ".wl[1].w[1]"  1;
    setAttr ".wl[2].w[1]"  1;
    setAttr -s 2 ".pm";
    setAttr ".pm[0]" -type "matrix" {back(own)};
    setAttr ".pm[1]" -type "matrix" {back((1, 1, 1), up)};
connectAttr "u0.wm" "skin.ma[0]";
connectAttr "u1.wm" "skin.ma[1]";
connectAttr "limbShape.w" "skin.ip[0].ig";
connectAttr "limbShape.o" "skin.orggeom[0]";
connectAttr "skin.og[0]" "limbShapeDeformed.i";
'''
        if posed:
            text += f'''createNode dagPose -n "bindPose1";
    setAttr -s 3 ".wm";
    setAttr ".wm[0]" -type "matrix" {size((1, 1, 1))};
    setAttr ".wm[1]" -type "matrix" {size(own)};
    setAttr ".wm[2]" -type "matrix" {size((1, 1, 1), up)};
    setAttr ".bp" yes;
connectAttr "char.msg" "bindPose1.m[0]";
connectAttr "u0.msg" "bindPose1.m[1]";
connectAttr "u1.msg" "bindPose1.m[2]";
connectAttr "bindPose1.w" "bindPose1.p[0]";
connectAttr "bindPose1.m[0]" "bindPose1.p[1]";
connectAttr "bindPose1.m[1]" "bindPose1.p[2]";
connectAttr "bindPose1.msg" "skin.bp";
'''
        return text + keys

    CHAIN = ("u0", "u1", "u2", "u3")
    #: Each case: its root joint's own size, whether the file has a bind pose, and what is keyed.
    GROUP_KEYED = 'createNode animCurveTU -n "char_s";\n    setAttr -s 2 ".ktv[0:1]"  1 2 11 3;\n' + "".join(f'connectAttr "char_s.o" "char.s{axis}";\n' for axis in "xyz")
    ROOT_KEYED = 'createNode animCurveTU -n "u0_s";\n    setAttr -s 2 ".ktv[0:1]"  1 1.5 11 3;\n' + "".join(f'connectAttr "u0_s.o" "u0.s{axis}";\n' for axis in "xyz")
    cases = {
        "plain": ((1, 1, 1), True, ""),
        "plain, no bind pose": ((1, 1, 1), False, ""),
        "its root sized": ((1.5, 1.5, 1.5), True, ""),
        "its root sized, no bind pose": ((1.5, 1.5, 1.5), False, ""),
        "its root sized unevenly": ((1.5, 1.2, 1), True, ""),
        "the group's size keyed": ((1.5, 1.5, 1.5), True, GROUP_KEYED),
        "its root's size keyed": ((1.5, 1.5, 1.5), True, ROOT_KEYED),
    }
    stood_off, flipped, second, set_apart = {}, {}, {}, {}
    for case, (own, posed, keys) in cases.items():
        sent = sent_file("under_size_sent", under_size(own, posed, keys))
        for lap in (1, 2):
            empty()
            MaMaking.land(sent.nodes if lap == 1 else back.reading.nodes)
            arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
            values = ptk.MaEval(sent.text)
            back = File("under_size_back", span=(1, 11))
            for frame in (1, 6, 11):
                bpy.context.scene.frame_set(frame)
                values.go(frame)
                for name in CHAIN:
                    want = np.array(values.world(sent.text.find(name)[0]), "f8").reshape(4, 4).T
                    got = UPRIGHT @ np.array(arm.matrix_world @ arm.pose.bones[name].matrix)
                    size = lambda place: np.linalg.norm(place[:3, :3], axis=0)  # noqa: E731
                    # A bone's rest holds no size: one bound at a size is drawn at what it is of that.
                    drawn_at = size(want) / (own if name == "u0" else 1)
                    fits = near(np.sort(size(got)), np.sort(drawn_at), 2e-3) and near(got[:3, 3], want[:3, 3], 2e-3)
                    home = back.world(name, frame)
                    if not fits:
                        stood_off.setdefault(case, {})[f"{name} lap {lap} at {frame}"] = (size(got).round(3).tolist(), size(want).round(3).tolist(), got[:3, 3].round(3).tolist(), want[:3, 3].round(3).tolist())
                    if not near(home, want, 2e-3):
                        second.setdefault(case, {})[f"{name} lap {lap} at {frame}"] = (home.round(3).tolist(), want.round(3).tolist())
                for name in CHAIN:
                    for attr in ("translate", "rotate", "scale"):
                        had, has = values.three(sent.text.find(name)[0], attr), back.values.three(back.node(name), attr)
                        if not near(had, has, 1e-4):
                            set_apart.setdefault(case, {})[f"{name}.{attr} lap {lap} at {frame}"] = (np.round(has, 4).tolist(), np.round(had, 4).tolist())
            switches = [bool(back.values.get(back.node(name), "segmentScaleCompensate")) for name in CHAIN[1:]]
            if switches != [True, True, False]:
                flipped[f"{case}, lap {lap}"] = switches
    check("a skeleton under a group sized since stands at Maya's size and place, joint by joint", not stood_off, {case: next(iter(rows.items())) for case, rows in stood_off.items()})
    check("and comes home so, lap after lap", not second, {case: next(iter(rows.items())) for case, rows in second.items()})
    check("each joint set to what it was", not set_apart, {case: next(iter(rows.items())) for case, rows in set_apart.items()})
    check("each joint with its switch of its parent joint's size", not flipped, flipped)

    # ---- a locator or group that holds a skeleton returns as it ----------------------------------------
    # 2026-12-20: HumanIK's reference is a locator its skeleton hangs under; it lands as the
    # armature its joints are bones of, and returns as the locator it was (a group as a group).
    sent = sent_file("holder_sent", """createNode transform -n "ref_loc";
createNode locator -n "ref_locShape" -p "ref_loc";
    setAttr -k off ".v";
createNode joint -n "hips_jnt" -p "ref_loc";
createNode transform -n "rig_grp";
    setAttr ".t" -type "double3" 10 0 0 ;
createNode joint -n "root_jnt" -p "rig_grp";
""")
    empty()
    MaMaking.land(sent.nodes)
    kinds = {name: (bpy.data.objects[name].type, bpy.data.objects[name].get(NodeUtils.MAYA_NODE_TYPE_PROP)) for name in ("ref_loc", "rig_grp")}
    check("a locator that holds joints lands as their armature, marked a locator; a group, unmarked", kinds == {"ref_loc": ("ARMATURE", "locator"), "rig_grp": ("ARMATURE", None)}, kinds)
    back = File("holder_back")
    shapes = {name: [back.scene.nodes[uid].type for uid in back.node(name).children] for name in ("ref_loc", "rig_grp")}
    check(
        "written back, the locator holds its locator shape and its joint, the group its joint alone",
        shapes == {"ref_loc": ["locator", "joint"], "rig_grp": ["joint"]} or shapes == {"ref_loc": ["joint", "locator"], "rig_grp": ["joint"]},
        shapes,
    )

    # ---- a bone's length and width, where a joint draws them otherwise -------------------------------
    # 2026-12-21: a .ma has no bone length: Maya draws a joint toward its children, one that
    # ends its chain as long as its parent, one over no joint as wide as its radius. A bone
    # drawn otherwise carries its length (``ptk.MaNodes.BONE_LENGTH``); its width rides the
    # joint's radius both ways. One that only stands at its parent's tail, joined by nothing,
    # says so too (``ptk.MaNodes.BONE_JOINED``), or a landing would join the two.
    empty()
    limb = add("limb", bpy.data.armatures.new("limb"))
    bpy.context.view_layer.objects.active = limb
    bpy.ops.object.mode_set(mode="EDIT")
    bones = limb.data.edit_bones
    for name, head, tail, radii, parent in (
        ("upper", (0, 0, 0), (0, 0, 1), (0.1, 0.05), None),
        ("hand", (0, 0, 1), (0, 0, 1.4), (0.05, 0.05), "upper"),
        ("lone", (2, 0, 0), (2, 0, 0.5), (0.25, 0.125), None),
    ):
        bone = bones.new(name)
        bone.head, bone.tail, (bone.head_radius, bone.tail_radius) = head, tail, radii
        bone.parent = bones.get(parent) if parent else None
    bpy.ops.object.mode_set(mode="OBJECT")
    sent = File("leaf_sent")
    marks = {name: [said for said in ptk.MaNodes.BONE_SHAPE if said in sent.node(name).added] for name in ("upper", "hand", "lone")}
    check(
        "only a bone drawn otherwise than its joint carries its length or its tail's width, or that it is joined to none",
        marks == {"upper": [], "hand": [ptk.MaNodes.BONE_LENGTH, ptk.MaNodes.BONE_TAIL, ptk.MaNodes.BONE_JOINED], "lone": []},
        marks,
    )
    empty()
    MaMaking.land(ptk.MaReading(sent.path).nodes)
    landed = {}
    for arm in (o for o in bpy.data.objects if o.type == "ARMATURE"):
        size = float(np.cbrt(abs(np.linalg.det(np.array(arm.matrix_world)[:3, :3]))))
        landed.update({b.name: tuple(round(v * size, 5) for v in (b.length, b.head_radius, b.tail_radius)) for b in arm.data.bones})
    wanted = {"upper": (1.0, 0.1, 0.05), "hand": (0.4, 0.05, 0.05), "lone": (0.5, 0.25, 0.125)}
    check("each bone lands as long and as wide as it was sent", all(landed.get(n) == w for n, w in wanted.items()), landed)

    # ---- a bone that runs elsewhere than at its children ---------------------------------------------
    # 2026-12-22: a landing points a bone at its joint's children, so a bone whose children
    # stand off to its side (a pelvis over two thighs) came back lying along them. Its joint
    # says which way it runs (``ptk.MaNodes.BONE_AXES``) where the landing would not.
    empty()
    limb = add("limb", bpy.data.armatures.new("limb"))
    bpy.context.view_layer.objects.active = limb
    bpy.ops.object.mode_set(mode="EDIT")
    bones = limb.data.edit_bones
    for name, head, tail, roll, parent in (
        ("pelvis", (0, 0, 0), (0, 0, 1), 0.3, None),
        ("thigh_l", (1, 0, 0.1), (1, 0.2, -1), 0.7, "pelvis"),
        ("thigh_r", (-1, 0, 0.1), (-1, 0.2, -1), -0.2, "pelvis"),
        ("shin_l", (1, 0.2, -1), (1, 0.1, -2), 0.1, "thigh_l"),
        ("worded", (3, 0, 0), (3, 0, 1), 0.0, None),
        ("beside", (4, 0, 0.1), (4, 0, 1), 0.0, "worded"),
    ):
        bone = bones.new(name)
        bone.head, bone.tail, bone.roll = head, tail, roll
        bone.parent = bones.get(parent) if parent else None
    bpy.ops.object.mode_set(mode="OBJECT")
    worded = limb.data.bones["worded"]
    worded["primary_bone_axis"], worded["secondary_bone_axis"] = "Z", "X"

    def rests():
        out = {}
        for arm in (o for o in bpy.data.objects if o.type == "ARMATURE"):
            for bone in arm.data.bones:
                turn = (arm.matrix_world @ bone.matrix_local).to_3x3().normalized()
                out[bone.name] = [round(v, 4) + 0.0 for row in turn for v in row], NodeUtils.joint_axes(bone)
        return out

    stood = rests()
    sent = File("axes_sent")
    marked = {name for name in stood if ptk.MaNodes.BONE_AXES in sent.node(name).added}
    check("only a joint a landing would point otherwise says how its bone runs", marked == {"pelvis", "worded", "beside"}, marked)
    empty()
    MaMaking.land(ptk.MaReading(sent.path).nodes, align_bones=True)
    landed = rests()
    check("each bone lands turned as it was sent, by the words it had", landed == stood, {n: (stood[n], landed.get(n)) for n in stood if landed.get(n) != stood[n]})

    # ---- a name the other app folds, both ways -------------------------------------------------------
    # 2026-12-21: a name Maya cannot hold came back folded (``1st cube`` as ``_1st_cube``), and a
    # Maya name Blender numbered came back numbered. Each side carries the other's name where it
    # folds it (``ptk.MaNodes.GIVEN_NAME``; ``NodeUtils.MAYA_NAME_PROP``), read while the node's own
    # name is still the fold of it: a rename wins.
    empty()
    folded = ("1st cube", "Cube.001", "a-b", "a b")
    for x, name in enumerate((*folded, "plain")):
        add(name, at=(x, 0, 0))
    sent = File("names_sent")
    given = sorted(sent.values.get(n, ptk.MaNodes.GIVEN_NAME) for n in sent.of("transform") if ptk.MaNodes.GIVEN_NAME in n.added)
    check("only a name Maya folds is given, as its author gave it", given == sorted(folded), given)
    empty()
    MaMaking.land(ptk.MaReading(sent.path).nodes)
    names = sorted(o.name for o in bpy.data.objects)
    check("each lands under the name it was given", names == sorted((*folded, "plain")), names)
    twins = ptk.MaText.new()
    for parent in ("first", "second"):
        twins.make("transform", "twin", twins.make("transform", parent))
    twins_path = os.path.join(tmp, "twins.ma")
    twins.write(twins_path)
    empty()
    MaMaking.land(ptk.MaReading(twins_path).nodes)
    marks = sorted((o.name, o.get(NodeUtils.MAYA_NAME_PROP)) for o in bpy.data.objects if o.name.startswith("twin"))
    check("a Maya name Blender numbers carries the Maya name", marks == [("twin", None), ("twin.001", "twin")], marks)
    back = File("twins_back")
    leaves = sorted((n.name, ptk.MaNodes.GIVEN_NAME in n.added) for n in back.of("transform") if n.name.startswith("twin"))
    check("written back, both are twin again, neither given a name", leaves == [("twin", False), ("twin", False)], leaves)
    bpy.data.objects["twin.001"].name = "door"
    renamed = sorted(n.name for n in File("twins_renamed").of("transform"))
    check("a rename made in Blender since wins over the Maya name", "door" in renamed and renamed.count("twin") == 1, renamed)

    # ---- what hides a node, each app's switches carried by name ---------------------------------------
    # 2026-12-21: Blender's eye, monitor and camera came back as the pair Maya's visibility stands
    # for, and Maya's drawing override as the node's own visibility. Each is carried by name where
    # the other app has no word for it (``ptk.MaNodes.SWITCHES``, ``ptk.MaNodes.HIDES``).
    empty()
    layer = bpy.context.view_layer
    hid = {}
    for x, name in enumerate(("by_eye", "by_monitor", "by_render", "both", "by_override")):
        hid[name] = add(name, grid(name), at=(x * 2, 0, 0))
    hid["by_eye"].hide_set(True, view_layer=layer)
    hid["by_monitor"].hide_viewport = True
    hid["by_render"].hide_render = True
    hid["both"].hide_viewport = hid["both"].hide_render = True
    hid["by_override"].hide_viewport = hid["by_override"].hide_render = True
    hid["by_override"]["overrideEnabled"], hid["by_override"]["overrideVisibility"] = 1, 0
    sent = File("hides_sent", shown={"by_eye": 0, "by_monitor": 0, "both": 0, "by_override": 0})
    given = {name: [s for s in ptk.MaNodes.SWITCHES if s in sent.node(name).added] for name in hid}
    check(
        "only switches other than the pair visibility stands for are given",
        given == {"by_eye": ["hideInViewport"], "by_monitor": ["disableInViewports"], "by_render": ["disableInRenders"], "both": [], "by_override": []},
        given,
    )
    seen = {name: (bool(sent.values.get(sent.node(name), "visibility")), bool(sent.values.get(sent.node(name), "overrideVisibility"))) for name in hid}
    check(
        "a hide Maya has a switch for is that switch; Maya's override is stated, its object's visibility left on",
        seen == {"by_eye": (False, True), "by_monitor": (False, True), "by_render": (True, True), "both": (False, True), "by_override": (True, False)},
        seen,
    )
    shape = sent.scene.nodes[sent.node("by_render").children[0]]
    check("hidden in renders alone, what it draws is not rendered", not sent.values.get(shape, "primaryVisibility"), shape.name)
    empty()
    MaMaking.land(ptk.MaReading(sent.path).nodes)
    layer = bpy.context.view_layer
    back = {
        name: (o.hide_get(view_layer=layer), o.hide_viewport, o.hide_render, o.get("overrideVisibility"))
        for name in hid
        for o in (bpy.data.objects[name],)
    }
    check(
        "each lands hidden by the switches it left with",
        back == {
            "by_eye": (True, False, False, None),
            "by_monitor": (False, True, False, None),
            "by_render": (False, False, True, None),
            "both": (False, True, True, None),
            "by_override": (False, True, True, 0),
        },
        back,
    )

    # Maya hides a node with all it holds, so one off under one that is off is said once: that it
    # was off by itself too rides it, a bone's its bone. One shown here since is shown.
    path = os.path.join(tmp, "off_twice.ma")
    text = ptk.MaText.new()
    top = text.make("transform", "hidden", None, 'setAttr ".v" no')
    over = text.make("transform", "over", None, 'setAttr ".v" no')
    for name, above, said in (("off_too", top, ('setAttr ".v" no',)), ("held", top, ()), ("since_shown", over, ('setAttr ".v" no',))):
        text.make("locator", f"{name}Shape", text.make("transform", name, above, *said))
    hip = text.make("joint", "hip", text.make("transform", "rig", None, 'setAttr ".v" no'), 'setAttr ".ssc" no', 'setAttr ".ove" yes', 'setAttr ".ovc" 18')
    text.make("joint", "knee", hip, 'setAttr ".v" no', 'setAttr ".t" -type "double3" 3 0 0')
    text.write(path)
    empty()
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    MayaSceneImport().import_scene(path)
    bpy.data.objects["since_shown"].hide_viewport = bpy.data.objects["since_shown"].hide_render = False
    home = os.path.join(tmp, "off_twice_home.ma")
    MayaBridge().write_transfer(home)
    values = ptk.MaEval(ptk.MaText.load(home))
    own = {node.name: bool(values.get(node, "visibility")) for node in values.scene.nodes.values() if node.name in ("hidden", "off_too", "held", "since_shown", "rig", "hip", "knee")}
    check(
        "a node off by itself under one that is off returns off by itself, a joint too",
        own == {"hidden": False, "off_too": False, "held": True, "since_shown": True, "rig": False, "hip": True, "knee": False},
        own,
    )
    # 2026-12-22: both came home at Maya's defaults, the color drawn no longer.
    hip = next(node for node in values.scene.nodes.values() if node.name == "hip")
    said = {name: values.get(hip, name) for name in ("segmentScaleCompensate", "overrideEnabled", "overrideColor")}
    check("a joint under none keeps its switch of its parent's size, and that of its color", said == {"segmentScaleCompensate": 0, "overrideEnabled": 1, "overrideColor": 18}, said)

    # A bind pose is what a joint's turn is counted from: a group's bone stands where it stands.
    empty()
    posed = add("posed_rig", bpy.data.armatures.new("posed_rig"))
    bpy.context.view_layer.objects.active = posed
    bpy.ops.object.mode_set(mode="EDIT")
    for x, (bone_name, above) in enumerate((("grp", None), ("root_jnt", None), ("tip_jnt", "root_jnt"))):
        bone = posed.data.edit_bones.new(bone_name)
        bone.head, bone.tail = (x, 0, 0), (x + 1, 0, 0)
        bone.parent = posed.data.edit_bones[above] if above else None
    bpy.ops.object.mode_set(mode="OBJECT")
    posed.data.bones["grp"][NodeUtils.MAYA_NODE_TYPE_PROP] = "transform"
    posed.pose.bones["grp"].location = (0.0, 2.0, 1.0)
    counts = {}
    for moved in (0.0, 0.5):
        posed.pose.bones["tip_jnt"].location = (moved, 0.0, 0.0)
        bpy.context.view_layer.update()
        home = os.path.join(tmp, "posed_home.ma")
        MayaBridge().write_transfer(home)
        counts[moved] = sum(node.type == "dagPose" for node in ptk.MaText.load(home).nodes.values())
    check("a child at a joint's own place points its bone nowhere, whatever it is off by", NodeUtils.turn_toward([(0.0, 3e-8, -1e-9)]) == NodeUtils.turn_toward([]) == NodeUtils.JOINT_TURN)
    check("a skeleton no skin binds has a bind pose where a joint stands off its rest, not where a group does", counts == {0.0: 0, 0.5: 1}, counts)

    # ---- a display layer, and a grouping that hides ---------------------------------------------------
    # 2026-12-21: a display layer was lost, its members each hidden by their own switch; a hidden or
    # left out collection came back with each object hidden instead. A layer is a collection marked a
    # layer (``MaMaking.LAYER``); a set carries its collection's switches (``ptk.MaNodes.SET_SWITCHES``)
    # and what Maya hides for it is the collection's again.
    empty()
    scene = bpy.context.scene
    layer_group = bpy.data.collections.new("odd_layer")
    scene.collection.children.link(layer_group)
    layer_group[NodeUtils.MAYA_NODE_TYPE_PROP] = MaMaking.LAYER
    layer_group["displayType"], layer_group["color"], layer_group["displayOrder"] = 2, 13, 1
    layer_group.hide_viewport = layer_group.hide_render = True
    for x, name in enumerate(("a", "b")):
        layer_group.objects.link(add(name, grid(name), at=(x * 2, 0, 0)))
        scene.collection.objects.unlink(bpy.data.objects[name])
    groups = {}
    for name in ("off", "left_out"):
        groups[name] = bpy.data.collections.new(name)
        scene.collection.children.link(groups[name])
    for name, group in (("in_off", "off"), ("own_too", "off"), ("in_left_out", "left_out")):
        groups[group].objects.link(add(name, grid(name), at=(6, 0, 0)))
        scene.collection.objects.unlink(bpy.data.objects[name])
    groups["off"].hide_viewport = True
    bpy.data.objects["own_too"].hide_viewport = bpy.data.objects["own_too"].hide_render = True
    kept = bpy.data.collections.new("kept_in")  # one shown though what it lies in is left out (2026-12-24: a save left it out as well)
    groups["left_out"].children.link(kept)
    out = bpy.context.view_layer.layer_collection.children["left_out"]
    out.exclude, out.children["kept_in"].exclude = True, False
    sent = File("layers_sent", shown={"a": 0, "b": 0, "in_off": 0, "own_too": 0, "in_left_out": 0})
    left = (out.exclude, out.children["kept_in"].exclude)
    check("a file leaves each collection in or out of the view as it was", left == (True, False), left)
    layer = sent.node("odd_layer")
    draws = sorted(sent.scene.nodes[uid].name for uid, plug in layer.outs.get("drawInfo", ()) if sent.scene.nodes[uid].type == "transform") if layer else None
    said = [bool(sent.values.get(layer, "visibility")), int(sent.values.get(layer, "displayType")), int(sent.values.get(layer, "color"))] if layer else None
    check("a collection marked a layer is that display layer, hidden, a reference, drawing its objects", layer is not None and layer.type == "displayLayer" and said == [False, 2, 13] and draws == ["a", "b"], (said, draws))
    own = {name: bool(sent.values.get(sent.node(name), "visibility")) for name in ("a", "b", "in_off", "own_too")}
    check("what the layer hides keeps its own switch on; a set's members are hidden as Maya can", own == {"a": True, "b": True, "in_off": False, "own_too": False}, own)
    by_given = {ptk.MaText.given(node): node for node in sent.of("objectSet")}
    marks = {name: [s for s in ptk.MaNodes.SET_SWITCHES if s in by_given[name].added] for name in ("off", "left_out") if name in by_given}
    check("each set carries its collection's switches", marks == {"off": ["disableInViewports"], "left_out": ["excludeFromViewLayer"]}, marks)
    check("a name Maya keeps for itself is numbered as Maya numbers it, and given", by_given.get("off") is not None and by_given["off"].name == "off1", sorted(by_given))
    empty()
    MaMaking.land(ptk.MaReading(sent.path).nodes)
    lay = bpy.data.collections.get("odd_layer")
    back = (lay.get(NodeUtils.MAYA_NODE_TYPE_PROP), lay.hide_viewport, lay.get("displayType"), lay.get("color"), sorted(o.name for o in lay.objects)) if lay else None
    check("the layer lands as its marked collection, hidden, its objects in it", back == (MaMaking.LAYER, True, 2, 13, ["a", "b"]), back)
    shown = {name: bpy.data.objects[name].hide_viewport for name in ("a", "b", "in_off", "own_too")}
    check("what a grouping hides is shown itself; what hid itself stays hidden", shown == {"a": False, "b": False, "in_off": False, "own_too": True}, shown)
    found = bpy.context.view_layer.layer_collection.children
    switched = (bpy.data.collections["off"].hide_viewport, found["left_out"].exclude if "left_out" in found else None)
    check("each collection lands switched as it left", switched == (True, True), switched)
    # 2026-12-21: a hidden layer's members stayed in the scene's own collection too, which showed them;
    # what a collection left out or hidden held landed at the origin (never evaluated before it was).
    homes = {name: sorted(c.name for c in bpy.data.objects[name].users_collection) for name in ("a", "b")}
    check("a layer is its members' one home, so its switch hides them", homes == {"a": ["odd_layer"], "b": ["odd_layer"]}, homes)
    seen = {name: bpy.data.objects[name].visible_get() for name in ("a", "b")}
    check("a hidden layer's members do not show", seen == {"a": False, "b": False}, seen)
    placed = {name: tuple(round(v, 4) for v in bpy.data.objects[name].matrix_world.translation) for name in ("in_off", "in_left_out")}
    check("what a hidden or left out collection holds lands where it stands", all(p[0] == 6.0 for p in placed.values()), placed)

    # ---- a node that takes nothing of its parent --------------------------------------------------------
    # 2026-12-21: Blender has no such switch; a landing stands the node at the root with its parent named
    # (``NodeUtils.MAYA_PARENT_PROP``), which a write hangs it under again, taking nothing of it.
    empty()
    bay = add("bay", at=(0, 0, 1))
    stays = add("stays", grid("stays"), at=(2, 0, 0))
    stays[NodeUtils.MAYA_PARENT_PROP] = bay
    held = add("held", parent=stays, at=(0, 1, 0))
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    tip = rig.data.edit_bones.new("tip")
    tip.head, tip.tail = (0, 0, 0), (0, 1, 0)
    bpy.ops.object.mode_set(mode="OBJECT")
    loose = add("loose", at=(0, 0, 3))
    loose[NodeUtils.MAYA_PARENT_PROP], loose[NodeUtils.MAYA_PARENT_BONE_PROP] = rig, "tip"
    looped = add("looped", at=(4, 0, 0))
    looped[NodeUtils.MAYA_PARENT_PROP] = add("kid", parent=looped)  # a parent under itself: read as none
    sent = File("inherits_sent")
    hung = {name: (sent.path_of(name), bool(sent.values.get(sent.node(name), "inheritsTransform"))) for name in ("stays", "held", "loose", "looped")}
    check(
        "a node at the root with its parent named hangs under it again, taking nothing of it; what it holds as it was",
        hung["stays"] == ("|bay|stays", False) and hung["held"] == ("|bay|stays|held", True) and hung["loose"][0].endswith("|tip|loose") and not hung["loose"][1] and hung["looped"] == ("|looped", True),
        hung,
    )
    moved = [float(v) for v in sent.values.get(sent.node("stays"), "translate")]
    check("its channels are where it stands in the world", near(moved, (200, 0, 0)), moved)
    empty()
    MaMaking.land(ptk.MaReading(sent.path).nodes)
    back = bpy.data.objects.get("stays")
    check("read back, it stands at the root again, its parent named", back is not None and back.parent is None and back.get(NodeUtils.MAYA_PARENT_PROP) == bpy.data.objects.get("bay"), back and (back.parent, back.get(NodeUtils.MAYA_PARENT_PROP)))

    # ---- a shear an object carries --------------------------------------------------------------------
    # 2026-12-21: Maya's shear rides an object by name, a modifier showing it (``Carried``): a write
    # states it as the node's shear, keys too, and reads what it draws without it.
    from blendertk.rig_utils._carried import Carried

    empty()
    bent = add("bent", grid("bent"), at=(1, 0, 0))
    bent.scale = (2, 1, 1)
    Carried.apply(bent, {"shearXY": 0.5, "shearXZ": 0.0, "shearYZ": 0.0})
    bent.keyframe_insert('["shearYZ"]', frame=1)
    bent["shearYZ"] = 1.0
    bent.keyframe_insert('["shearYZ"]', frame=11)
    rider = add("rider", parent=bent, at=(0, 1, 0))
    rider.matrix_parent_inverse = __import__("mathutils").Matrix(Carried.beneath(Carried.values(bent))[0].tolist())
    sent = File("shear_sent", span=(1, 11))
    node = sent.node("bent")
    shear = [round(float(v), 4) for v in sent.values.get(node, "shear")] if node else None
    check("its shear is the node's", shear == [0.5, 0.0, 0.0], shear)
    check("keyed as it was", sent.values.keyed(node, "shearYZ") is not None, [n.name for n in sent.of("animCurveTU")])
    check("what it draws is read without it, no deformer of its own", not sent.of("blendShape") and not sent.of("nonLinear"), [n.type for n in sent.of("blendShape")])
    graph = bpy.context.evaluated_depsgraph_get()
    for frame in (1, 11):
        bpy.context.scene.frame_set(frame)
        shown = bent.evaluated_get(bpy.context.evaluated_depsgraph_get())
        here = np.array([(UPRIGHT @ np.array([*(shown.matrix_world @ v.co), 1.0]))[:3] for v in shown.data.vertices])
        sent.values.go(float(frame))
        there = np.array(sent.points("bentShape", "bent"))
        check(f"it stands in Maya as it shows here at frame {frame}", near(here, there), (np.round(there, 3).tolist(), np.round(here, 3).tolist()))
    kid = [round(float(v), 4) for v in sent.values.get(sent.node("rider"), "translate")]
    check("what it holds is placed beneath its shear, its channels its own", near(kid, (0, 1, 0)), kid)

    # ---- a node's own channels under a constraint that replaces them ----------------------------------
    # 2026-12-21: Maya keeps no value of a channel a constraint drives; the node's own lives in the
    # constraint's rest (``restTranslate``), which a replacing constraint's owner states and reads.
    empty()
    lead = add("lead", at=(5, 0, 0))
    rider = add("rider", at=(0, 2, 0))
    rider.constraints.new("COPY_LOCATION").target = lead
    sent = File("rest_sent", rig=RigGraphExtractor().section([1.0]))
    held = sent.of("pointConstraint")
    rest = [float(v) for v in sent.values.get(held[0], "restTranslate")] if held else None
    check("a replaced location is stated as its constraint's rest", rest is not None and near(rest, (0, 0, -200)), rest)
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    empty()
    MayaSceneImport().import_scene(sent.path, rig_mode="rig", use_cache=False, reduce_keys=False)
    back = bpy.data.objects.get("rider")
    bpy.context.view_layer.update()
    check(
        "read back, the node holds its own location beneath the constraint, which still places it",
        back is not None and near(back.location, (0, 2, 0)) and near(back.matrix_world.translation, (5, 0, 0)),
        back and (tuple(back.location), tuple(back.matrix_world.translation)),
    )

    # ---- what no node of Maya's draws is said ----------------------------------------------------
    empty()
    add("plain")
    add("voice", bpy.data.speakers.new("voice"))
    add("mist", bpy.data.volumes.new("mist"))
    picture = add("picture")
    picture.empty_display_type = "IMAGE"
    picture.data = bpy.data.images.new("picture", 4, 4)
    text = add("words", bpy.data.curves.new("words", "FONT"))
    text.data.body = "Hi"
    thick = add("thick", grid("thick"))
    thick.modifiers.new("Solidify", "SOLIDIFY")
    thick.data.attributes.new("mine", "FLOAT", "POINT")
    said = File("drawn_by_none")
    as_mesh = [notice for notice in said.stating.notices if "applied" in notice]
    check("what becomes a mesh for good is said, with what made it", len(as_mesh) == 1 and all(word in as_mesh[0] for word in ("words", "font", "thick", "Solidify")), said.stating.notices)
    kept = [notice for notice in said.stating.notices if "behind" in notice]
    check("and the data of its points no file of Maya's holds", len(kept) == 1 and "(mine)" in kept[0] and "thick" in kept[0], said.stating.notices)
    left = [notice for notice in said.stating.notices if "left out" in notice]
    check("what an object draws that no node of Maya's does is said, and its place crosses", len(left) == 1 and all(name in left[0] and said.node(name) is not None for name in ("voice", "mist", "picture")) and "plain" not in left[0], said.stating.notices)

    # ------------------------------------------------------------------ what the file says by itself is not played
    # Bug, fixed 2026-12-27: where a bone's own channels stand it was told without its rotate axis, so
    # muted keys, and a stashed clip, of a joint that has one went home turned by it.
    empty()
    bent = btk.RigUtils.create_armature("bent")
    first = btk.RigUtils.add_bone_chain(bent, [(0, 0, 0), (0, 2, 1), (0, 4, 0)], prefix="bent")[0]
    bent.pose.bones[first][ptk.MaNodes.AXIS] = (0.0, 0.0, 90.0)
    bent.pose.bones[first].rotation_mode, bent.pose.bones[first].rotation_euler = "XYZ", (0.3, 0.2, 0.1)
    said = File("own_axis")
    node = next(node for node in said.stating.nodes.values() if node.name == first)
    told, stands = said.stating.stood_by(node, [np.array(node.owner.matrix_basis)])[0], np.hstack([rows[0] for rows in node.place[:3]])
    check("a joint that has a rotate axis is told by its own channels as it stands", near(told, stands), (told.tolist(), stands.tolist()))

    def measured(lead, midway=False):
        """A gauge as long as two of a rig's own helpers are apart: one on *lead*, and one that takes
        half of it, by a constraint in part, or *midway* by two."""
        ahead, behind, still, gauge = add("ahead"), add("behind"), add("still"), add("gauge")
        for helper, takes in ((ahead, ((lead, 1.0),)), (behind, ((ahead, 1.0), (still, 0.5)) if midway else ((ahead, 0.5),)), (still, ())):
            helper["rig_graph"] = "helper"
            for one, part in takes:
                follow = helper.constraints.new("COPY_LOCATION")
                follow.target, follow.influence = one, part
        curve = gauge.driver_add("location", 0)
        curve.driver.type, read = "SUM", curve.driver.variables.new()
        read.type, read.targets[0].id, read.targets[1].id = "LOC_DIFF", behind, ahead

    # Bug, fixed 2026-12-27: the record that holds one of a rig's own helpers in part by another of them alone
    # is none of the rig stated, yet the helper was read by it: its constraint was taken out of where it
    # stands, so it stood still, and what is measured to it was refused, and baked.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 40
    lead = add("lead")
    key(lead, "location", (1, (0, 0, 0)), (40, (3, 1, 0)))
    scene.frame_set(1)
    measured(lead)
    MaStating.save(os.path.join(tmp, "helped.ma"), rig=True)
    text = ptk.MaText.load(os.path.join(tmp, "helped.ma"))
    keys = {name: [text.nodes[source[0]].is_time_curve for source in text.find(name)[0].sources.values()] for name in ("behind", "gauge") if text.find(name)}
    check("a helper held in part by another stands where it plays, and what is measured to it is the rig's", any(keys.get("behind", ())) and keys["gauge"] and not any(keys["gauge"]), keys)

    def rigged(late=False):
        """A lead its own keys move, what a constraint and what a driver move by it, and, *late*, what no record takes in."""
        scene = empty()
        scene.frame_start, scene.frame_end = 1, 40
        lead, held, under, plain = add("lead"), add("held", at=(1, 2, 3)), add("under"), add("plain")
        under.parent = held
        key(lead, "location", (1, (0, 0, 0)), (40, (3, 1, 0)))
        key(under, "rotation_euler", (5, (0, 0, 0)), (30, (0.5, 0, 1)))
        follow = held.constraints.new("COPY_LOCATION")
        follow.target = lead
        curve = plain.driver_add("location", 0)
        curve.driver.type, curve.driver.expression = "SCRIPTED", "x * 2"
        read = curve.driver.variables.new()
        read.name, read.type = "x", "TRANSFORMS"
        read.targets[0].id, read.targets[0].transform_type, read.targets[0].transform_space = lead, "LOC_X", "LOCAL_SPACE"
        turned = add("turned", at=(1, 2, 3))  # its up is another axis of the file's
        key(turned, "location", (1, (1, 2, 3)), (40, (1, 6, 3)))
        curve = turned.driver_add("location", 2)
        curve.driver.type = "SUM"
        read = curve.driver.variables.new()
        read.type = "TRANSFORMS"
        read.targets[0].id, read.targets[0].transform_type, read.targets[0].transform_space = lead, "LOC_X", "LOCAL_SPACE"
        if late:
            slope = add("slope", grid("slope", 12), lead, (-6, -2, 0))
            slope.rotation_euler, slope.scale = (0, 0.5, 0), (1, 4, 1)
            cast = add("shaken", at=(0, 0, -9)).constraints.new("SHRINKWRAP")
            cast.target, cast.shrinkwrap_type, cast.project_axis = slope, "PROJECT", "POS_Z"
        scene.frame_set(1)
        return scene

    def saved(name, rig=True):
        """``(the text written, the frames played for it, each keyed plug: the times of its keys)``"""
        played, path = set(), os.path.join(tmp, f"{name}.ma")
        made = btk.CoreUtils._player  # what takes a scene to a frame, for one or for a run of them

        def player(*args):
            go = made(*args)
            return lambda frame, *rest, **more: (played.add(frame), go(frame, *rest, **more))[1]

        with mock.patch.object(btk.CoreUtils, "_player", player):
            MaStating.save(path, rig=rig)
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        keyed = {}
        for name in ("lead", "held", "under", "plain", "turned", "shaken", "ended", "behind", "gauge"):
            for node in text.find(name):
                for plug, source in node.sources.items():
                    if plug[:-1] in ("translate", "rotate", "scale") and text.nodes[source[0]].is_time_curve:
                        curve = text.nodes[source[0]]
                        keyed[f"{name}.{plug}"] = [pair[0] for _i, pair in sorted(values.run(curve, "keyTimeValue", 2).items())]
        return text, played, keyed

    rigged()
    _text, played, keyed = saved("standing_rig")
    check("what a rig plays and what its own keys play is not played frame by frame", len(played) < 15, sorted(played))
    check("no part of the rig is keyed", not [plug for plug in keyed if plug.startswith(("held.", "plain.")) or plug == "turned.translateY"], keyed)
    check("each keeps its own keys, one on a channel at rest beside a driven one too", keyed == {**{f"turned.translate{axis}": [1.0, 40.0] for axis in "XZ"}, **{f"lead.translate{axis}": [1.0, 40.0] for axis in "XYZ"}, **{f"under.rotate{axis}": [5.0, 30.0] for axis in "XYZ"}}, keyed)
    # Bug, found 2026-12-27 before release: told by the frame its world now gives, a node was off by what single
    # precision leaves of that, so one led straight through a line was beside it, and what aims along it was refused.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 40
    ahead = add("lead", at=(0.05, 0, 0))
    ahead.scale, ahead.delta_rotation_euler = [0.01] * 3, (math.pi / 2, 0, 0)
    key(ahead, "location", *((frame, (0.05 * math.cos(math.radians(15 * (frame - 1))), 0, 0)) for frame in range(1, 14)))
    scene.frame_set(1)
    text, played, _keyed = saved("through_nothing")
    values, sources = ptk.MaEval(text), text.find("lead")[0].sources
    at = {plug: dict(values.run(text.nodes[source[0]], "keyTimeValue", 2).values()).get(7.0) for plug, source in sources.items() if plug[:-1] == "translate"}
    check("a node its own keys lead through nothing is told there, to the last figure", len(played) < 15 and at and max(map(abs, at.values())) < 1e-12, (sorted(played), at))
    rigged()
    with mock.patch.object(ptk.RigTransfer, "apply", staticmethod(lambda *args, **kwargs: None)):
        _text, played, keyed = saved("refused_rig")
    check("what a rig that is not built was to play is keyed at every frame", [len(keyed.get(plug, ())) for plug in ("held.translateX", "plain.translateX")] == [40, 40], keyed)
    rigged(late=True)
    _text, played, keyed = saved("shaken_rig")
    check("what no record says is played, and keyed at every frame", len(played) >= 40 and len(keyed.get("shaken.translateY", ())) == 40, keyed)
    check("and no part of the rig with it", not [plug for plug in keyed if plug.startswith(("held.", "plain."))], keyed)
    rigged(late=True)
    cast = bpy.data.objects["shaken"].constraints[0]
    for frame, off in ((1, True), (12, False), (14, True)):
        cast.mute = off
        cast.keyframe_insert("mute", frame=frame)
    bpy.context.scene.frame_set(1)
    _text, played, keyed = saved("flicked_rig")
    check("so is what no record says that is off now and on for two frames", {12, 13} <= played and {12.0, 13.0} <= set(keyed.get("shaken.translateY", ())), (sorted(played), keyed))
    lead = rigged().objects["lead"]
    measured(lead, midway=True)
    with mock.patch.object(MaStating, "_state", autospec=True, side_effect=MaStating._state) as passes:
        text, played, keyed = saved("measured_rig")
    check("a helper no record of the rig stated moves is played, at once", len(keyed.get("behind.translateX", ())) == 40 and passes.call_count == 1, (keyed, passes.call_count))
    check("and what is measured to it is the rig's", not [plug for plug in keyed if plug.startswith("gauge.")] and text.find("gauge")[0].sources, keyed)
    from blendertk.rig_utils._node_tail import NodeTail

    for way in ("still", "slid", "sized"):  # an object that ends past its own channels, as Maya's rotate axis and pivots end it
        rigged()
        ended = add("ended", at=(2, 0, 1))
        NodeTail.set_turn(ended, Matrix.Rotation(0.5, 3, "X"))
        NodeTail.set_pivot(ended, (0, 0, 2))
        key(ended, "rotation_euler", (1, (0, 0, 0)), (30, (0.4, 0, 1)))
        if way == "slid":
            key(NodeTail.of(ended)[-1], "offset", (1, (0, 0, 2)), (30, (1, 0, 2)))
        elif way == "sized":
            key(ended, "scale", (1, (1, 1, 1)), (30, (2, 1, 1)))
        text, played, keyed = saved(f"ended_{way}")
        values, off = ptk.MaEval(text), []
        for frame in (1, 11, 30):
            values.go(frame)
            bpy.context.scene.frame_set(frame)
            want = UPRIGHT @ np.array(ended.matrix_world)
            off.append(float(np.abs(np.array(values.world(text.find("ended")[0])).reshape(4, 4).T - want).max()))
        check(f"{way}: a node stands by all of its own, what ends it too", max(off) < 1e-3, off)
        check(f"{way}: played frame by frame only where its pivots play", (len(played) < 15) == (way != "slid"), sorted(played))
    from blendertk.env_utils.ma_file._told_motion import ToldMotion

    rigged(late=True)
    with mock.patch.object(ToldMotion, "_tells", lambda self, node: node.id not in self.missed):
        _text, played, keyed = saved("strayed_rig")
    check("what stands elsewhere than the file was thought to say is found out, and played", len(keyed.get("shaken.translateY", ())) == 40, keyed)

    # It was looked at among all the frames read, most of them another's. Added: 2026-12-27.
    empty()
    busy, late, cast = add("busy"), add("late"), add("cast")
    key(busy, "location", (1, (0, 0, 0)), (100, (1, 0, 0)))
    key(cast, "location", (200, (0, 0, 0)), (250, (3, 0, 0)), (300, (0, 0, 0)))
    late.constraints.new("COPY_LOCATION").target = cast
    with mock.patch.object(ToldMotion, "_tells", lambda self, node: node.id not in self.missed and node.obj is not busy):
        text = ptk.MaText.load(MaStating(list(bpy.context.scene.objects), (1, 300)).write(os.path.join(tmp, "strayed_late.ma"), {}))
    values = ptk.MaEval(text)
    values.go(250.0)
    stood = values.number(text.find("late")[0], "translateX")
    check("and where another node plays at most of the frames read", abs(stood - 300.0) < 1e-2, stood)

    # A chain a spline's IK solves holds no constraint, but at its end; a record of a bone's size says
    # nothing of what turns it; and what hangs from a path runs along it. Added: 2026-12-27.
    for kind in ("SPLINE_IK", "IK"):
        empty()
        arm = add("arm", bpy.data.armatures.new("arm"))
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        above = None
        for at in range(4):
            bone = arm.data.edit_bones.new(f"b{at}")
            bone.head, bone.tail, bone.parent = (at, 0, 0), (at + 1, 0, 0), above
            above = bone
        bpy.ops.object.mode_set(mode="OBJECT")
        way = add("way", bpy.data.curves.new("way", "CURVE"))
        way.data.splines.new("POLY").points.add(3)
        con = arm.pose.bones["b3"].constraints.new(kind)
        con.target, con.chain_count = way, 3
        stating = MaStating([arm, way], (1, 20))
        stating.find()
        told = ToldMotion(stating)
        nodes = {name: stating.nodes[arm, name] for name in ("b0", "b1", "b2")}
        for node in nodes.values():
            told._said[node.id] = {"rec_size": [node.id]}
        said = {name: told.tells(node) for name, node in nodes.items()}
        check(f"{kind}: each bone of the chain is played where no record says the solve, and none other", said == {"b0": True, "b1": False, "b2": False}, said)
    way.data.use_path = True
    rides = add("rides", None, way)
    stating = MaStating([way, rides], (1, 20))
    stating.find()
    check("so is what runs along a path it hangs from", not ToldMotion(stating).tells(stating.nodes[rides]))

    # The limits of a node's own channels, and the shear an object carries, are said on the node itself: one keyed by
    # hand under either had the scene played at every frame, the shear's twice. Fixed 2026-12-28.
    for what in ("limits", "shear"):
        scene = empty()
        scene.frame_start, scene.frame_end = 1, 40
        lead, held = add("lead"), add("held", grid("held"), at=(1, 2, 3))
        for obj in (lead, held):
            key(obj, "location", (1, (0, 0, 0)), (40, (3, 1, 0)))
            key(obj, "rotation_euler", (1, (0, 0, 0)), (40, (0.2, 0.3, 1)))
            if what == "limits":
                btk.RigUtils.limit(obj, "location", {0: (0.5, 2.0)})
                btk.RigUtils.limit(obj, "rotation_euler", {2: (0.0, 0.6)})
            else:
                obj.scale = (1, 2, 0.5)
                Carried.apply(obj, {"shearXY": 0.3, "shearXZ": 0.1, "shearYZ": -0.2})
        if what == "shear":  # one that plays, too
            for frame, held["shearXY"] in ((1, 0.3), (20, -0.4), (40, 0.1)):
                held.keyframe_insert('["shearXY"]', frame=frame)
            under = add("under", parent=held, at=(0.5, 0, 1))
            key(under, "rotation_euler", (1, (0, 0, 0)), (40, (0, 0.5, 0)))
        scene.frame_set(1)
        if what == "shear":
            Carried.hang(held)
        text, played, keyed = saved(f"own_{what}")
        values, off = ptk.MaEval(text), []
        for frame in (1, 13, 26, 40):
            values.go(float(frame))
            scene.frame_set(frame)
            off += [float(np.abs(UPRIGHT @ np.array(Carried.world(obj), "f8") - np.array(values.world(text.find(obj.name)[0])).reshape(4, 4).T).max()) for obj in (lead, held)]
        check(f"what is keyed under its own {what} is told, not played frame by frame", len(played) < 15, sorted(played))
        check(f"and stands with its {what} as it did", max(off) < 1e-3, off)
        if what == "shear":
            curve = text.nodes[text.find("held")[0].sources["shearXY"][0]]
            keys = np.array([pair for _at, pair in sorted(values.run(curve, "keyTimeValue", 2).items())])
            check("a shear a person keyed keeps its keys", near(keys, ((1, 0.3), (20, -0.4), (40, 0.1)), 1e-6), keys.tolist())
            scene.frame_set(20)
            again = saved("own_shear_later")[2]
            check("what hangs through a shear that plays is keyed by its own keys at whatever frame it is saved", keyed.get("under.rotateY") == [1, 40] and again == keyed, (keyed, again))

    # Maya's spline solver stands its handle at its chain's end, whatever else a person holds it by: eight chains
    # with a handle each were played at every frame for one that a constraint held. Fixed 2026-12-28.
    path = os.path.join(tmp, "held_handles_in.ma")
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_held_handles.ma.gz"), "rb") as packed, open(path, "wb") as plainly:
        shutil.copyfileobj(packed, plainly)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    text, played, _keyed = saved("held_handles")
    handles = [node for node in text.nodes.values() if node.type == "ikHandle"]
    check("a spline's handle is played by its solve, whatever else holds it", len(handles) == 8 and len(played) < 15, (len(handles), sorted(played)))

    def keys_beneath(text):
        """The keys that place each handle, by its plug: each at its frame, as it is set."""
        values, out = ptk.MaEval(text), {}
        for node in (node for node in text.nodes.values() if node.type == "ikHandle"):
            curves = {plug: values.curve(values.keyed(node, plug)) for plug in node.sources if plug[:-1] in ("translate", "rotate") and values.keyed(node, plug) is not None}
            out.update({f"{node.name}.{plug}": [(round(float(x), 3), round(float(y), 3)) for x, y in zip(curve.xs, curve.ys)] for plug, curve in curves.items()})
        return out

    # Bug, fixed 2026-12-29: the keys a person set on such a handle, which the solve overrules, were deleted as it landed.
    set_, keyed = keys_beneath(ptk.MaText.load(path)), keys_beneath(text)
    check("and is keyed at no place, but for the keys a person set beneath the solve", sorted(set_) == ["keyed_ik.rotateY", "keyed_ik.translateX"] and keyed == set_, (keyed, set_))

    # A keyed bone that takes nothing of the keyed size it hangs under: its place, worked out of its own
    # curves at the frame the scene stands at, holds that size once in what it is divided by and once put back.
    empty()
    arm = add("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    low, high = arm.data.edit_bones.new("low"), arm.data.edit_bones.new("high")
    low.head, low.tail, high.head, high.tail, high.parent = (0, 0, 0), (0, 0, 1), (0, 0, 1), (0, 0, 2), low
    high.inherit_scale = "NONE"
    bpy.ops.object.mode_set(mode="OBJECT")
    for name, path, rows in (("low", "scale", ((1, (1, 1, 1)), (20, (2, 1, 3)))), ("high", "rotation_quaternion", ((1, (1, 0, 0, 0)), (20, (0.9, 0.3, 0.2, 0.1))))):
        for frame, value in rows:
            setattr(arm.pose.bones[name], path, value)
            arm.pose.bones[name].keyframe_insert(path, frame=frame)
    bpy.context.scene.frame_set(14)
    with mock.patch.object(ToldMotion, "strays", lambda self: set()):
        text = ptk.MaText.load(MaStating([arm], (1, 20)).write(os.path.join(tmp, "aside_keyed.ma"), {}))
    values, stood = ptk.MaEval(text), []
    for frame in (1, 8, 20):
        values.go(float(frame))
        bpy.context.scene.frame_set(frame)
        stood.append((UPRIGHT @ np.array(arm.matrix_world @ arm.pose.bones["high"].matrix, "f8"), np.array(values.world(text.find("high")[0])).reshape(4, 4).T))
    off = [float(np.abs(want @ np.linalg.inv(stood[0][0]) - held @ np.linalg.inv(stood[0][1])).max()) for want, held in stood[1:]]  # how each moved
    check("a keyed bone that sets its parent's keyed size aside stands, turned and sized, as it did, by its own curves", max(off) < 1e-3 and np.ptp([want[0, 0] for want, _held in stood]) > 1.0, off)

    # What Maya does not play as it plays here is stated again as keys. Bug, fixed 2026-12-29: the pass that found it
    # was thrown away with what it had to say, so a constraint went to keys and nobody was told.
    empty()
    goal, taken, free = add("goal"), add("taken"), add("free")
    for obj, turns in ((goal, (0, 1)), (taken, (0.5, -0.5)), (free, (0.2, 0.4))):
        for frame, turn in zip((1, 12), turns):
            obj.rotation_euler[0] = turn
            obj.keyframe_insert("rotation_euler", index=0, frame=frame)
    for obj in (taken, free):
        half = obj.constraints.new("COPY_ROTATION")
        half.target, half.influence = goal, 0.5
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 12
    applied, passes = ptk.RigTransfer.apply, []

    def refused(*args, **kwargs):
        """What the landing gives, as if *taken* had played apart."""
        result = applied(*args, **kwargs)
        passes.append(sorted(result["built"]))
        return dict(result, baked=sorted({*result["baked"], "/taken"})) if len(passes) == 1 else result

    told = mock.Mock()
    with mock.patch.object(ptk.RigTransfer, "apply", refused):
        stating = MaStating.save(os.path.join(tmp, "played_apart.ma"), logger=told)
    said = [call.args[0] for call in told.warning.call_args_list if "taken" in call.args[0]]
    check("a rig that would play apart in Maya is stated again without that part", [len(built) for built in passes] == [2, 1], passes)
    check("and what goes to keys for it is told by name, once", len(said) == 1 and "keys" in said[0] and "free" not in said[0], (said, stating.notices))

    # ---- what hangs under a node sized to nothing --------------------------------------
    # Bug, fixed 2026-12-30: told by the inverse of that one's frame, an object a constraint holds there went over
    # with a scale and a shear of 5e15.
    scene = empty()
    goal = add("goal", at=(1, 2, 3))
    goal.rotation_euler, goal.scale = (0.3, 0.4, 0.6), (1.2, 0.8, 1.1)
    for name, size, kind in (("beside", (1, 1, 0), "COPY_ROTATION"), ("within", (0, 1, 1), "COPY_SCALE")):
        flat = add(f"{name}Flat", at=(2, 0, 0))
        flat.rotation_euler, flat.scale = (0.5, -0.3, 0.9), size
        kid = add(name, grid(name, 2), flat, (3, 1, 2))
        kid.rotation_euler, kid.scale = (0.4, 0.7, 1.1), (1.5, 0.75, 1.25)
        kid.constraints.new(kind).target = goal
    file = File("held_in_nothing", span=(1, 12))
    for name in ("beside", "within"):
        check(f"{name} the plane of a parent sized to nothing, it plays as it does here", near(file.points(f"{name}Shape", name), drawn(bpy.data.objects[name]), 0.01))
        numbers = [abs(float(v)) for channel in ("scale", "shear") for v in file.values.get(file.node(name), channel)]
        check(f"told by numbers a person can read ({name})", max(numbers) < 1000.0, numbers)
    takes = [bool(file.values.get(file.node(name), "inheritsTransform")) for name in ("beside", "within")]
    said = [notice for notice in file.stating.notices if "free of its parent" in notice]
    check("one held off that plane takes nothing of what it hangs under, and that is said once", takes == [False, True] and len(said) == 1 and "beside" in said[0], (takes, said))

    # Blender has nothing to set aside of a size of 0; Maya, which makes a matrix of 1e-12 of it, does.
    scene = empty()
    arm = add("arm", bpy.data.armatures.new("arm"))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail, over in (("low", (0, 0, 0), (0, 2, 0.5), None), ("mid", (0, 2.5, 0.5), (1, 4, 1), "low")):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail, bone.parent = head, tail, over and arm.data.edit_bones[over]
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.data.bones["mid"].inherit_scale = "NONE"
    for frame, size in ((1, 1), (5, 0), (8, 0), (12, 1)):
        arm.pose.bones["low"].scale = (size,) * 3
        arm.pose.bones["low"].keyframe_insert("scale", frame=frame)
    kid = add("kid", grid("kid"), arm, (1, 0, 0))
    kid.parent_type, kid.parent_bone = "BONE", "mid"
    file, apart, sizes = File("nothing_to_set_aside", span=(1, 12)), {}, {}
    for frame in (1, 3, 5, 7, 8, 10, 12):
        scene.frame_set(frame)
        file.values.go(frame)
        apart[frame] = float(np.abs(np.subtract(file.points("kidShape", "kid"), drawn(kid))).max())
        sizes[frame] = [round(float(v), 4) for v in file.values.get(file.node("mid"), "scale")]
    check("a bone that sets its parent's size aside shows nothing in the file where it shows nothing here", max(apart.values()) < 0.01, apart)
    check("by a size of its own, for Maya's joint sets a size of 0 aside too", all(size == [0.0 if frame in (5, 7, 8) else 1.0] * 3 for frame, size in sizes.items()), sizes)

    # Bug, fixed 2026-12-30: the axes of what has no size at the frame a rig is judged from were nothing, so its turn was held
    # to its source's at no frame: a constraint that turned it wrong passed, unsaid. A turn put in on purpose shows.
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    scene = empty()
    scene.render.fps, scene.frame_start, scene.frame_end = 24, 1, 24
    goal = add("goal", at=(5, 0, 0))
    key(goal, "rotation_euler", (1, (0.0, 0.3, 0.0)), (24, (1.2, 0.3, 0.6)))
    turned = [f"{name}{of}" for name in ("early", "late") for of in ("Own", "Under")]  # none has a size at one frame with all the others
    for name, sizes in (("early", ((1, 1), (10, 1), (11, 0), (24, 0))), ("late", ((1, 0), (10, 0), (11, 1), (24, 1)))):
        top, own = add(f"{name}Top", at=(0, 0, 2)), add(f"{name}Own", grid(f"{name}Own"), at=(3, 0, 2))
        under = add(f"{name}Under", grid(f"{name}Under"), top, (1, 0, 0))
        top.rotation_euler, own.rotation_euler, under.rotation_euler = (0.2, 0.4, 0.1), (0.2, 0.4, 0.1), (0.3, 0.2, 0.1)
        for obj in (top, own):
            key(obj, "scale", *((frame, (size,) * 3) for frame, size in sizes))
        for obj in (own, under):
            con = obj.constraints.new("COPY_ROTATION")
            con.target, con.mix_mode = goal, "BEFORE"

    @contextlib.contextmanager
    def turned_wrong(builder, degrees):
        """Each of *turned* that *builder* built stands turned so much more than its source at every frame; yields what a check took back."""
        more, landing, built, back = np.array(Matrix.Rotation(math.radians(degrees), 3, "Y")), ptk.RigLanding, [], []
        before, axes, apply = landing.axes_before, builder.sample_axes, ptk.RigTransfer.apply.__func__

        def stood_before(self, *args, **options):
            built.clear()
            found = before(self, *args, **options)
            built.append(True)
            return found

        def sampled(self, node, frame):
            found = axes(self, node, frame)
            return (more @ np.array(found)).tolist() if found and built and node.endswith(tuple(turned)) else found

        def applied(cls, *args, **options):
            told = apply(cls, *args, **options)
            back.extend(node.rsplit("/", 1)[-1] for entry in ptk.RigVerify.demoted(told) if entry["kind"] == "diverged" for node in entry["nodes"])
            return told

        with mock.patch.object(landing, "axes_before", stood_before), mock.patch.object(builder, "sample_axes", sampled), mock.patch.object(ptk.RigTransfer, "apply", classmethod(applied)):
            yield back

    path, found = os.path.join(tmp, "popped.ma"), {}
    for degrees in (20.0, 0.0):
        with turned_wrong(ptk.MaRigBuilder, degrees) as back:
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        found["Maya", degrees] = sorted({*back})
    for degrees in (0.0, 20.0):
        empty()
        with turned_wrong(RigGraphBuilder, degrees) as back:
            MayaSceneImport().import_scene(path)
        found["Blender", degrees] = sorted({*back})
    check("what pops in is held to the turn its source has, by whichever app builds it", found == {(app, degrees): sorted(turned) if degrees else [] for app in ("Maya", "Blender") for degrees in (0.0, 20.0)}, found)

    # Bug, fixed 2026-12-31: a bind pose said what holds a skeleton stood where it does at the frame the
    # scene is measured at, which is a later one where anything in it has no size at its first.
    def bound(text):
        """``{joint: where each bind pose of the file at *text* has it in what it hangs under}``."""
        text = ptk.MaText.load(text)
        values, found = ptk.MaEval(text), {}
        for pose in (node for node in text.nodes.values() if node.type == "dagPose"):
            for at in values.indices(pose, "members"):
                member = values.source(pose, f"members[{at}]")
                if member is not None:
                    found.setdefault(member[0].name, []).append(np.array(values.matrix(pose, f"xformMatrix[{at}]")))
        return found

    first, sent, back = (os.path.join(tmp, name) for name in ("hung.ma", "hung_1.ma", "hung_2.ma"))
    with gzip.open(os.path.join(MONO, "pythontk", "tests", "fixtures", "ma_hung_follicles.ma.gz")) as packed, open(first, "wb") as out:
        out.write(packed.read())
    measured, was, off = ptk.MaEval.measured_at, bound(first), {}
    for path, at in ((sent, 0), (back, 1)):
        with mock.patch.object(ptk.MaEval, "measured_at", classmethod(lambda cls, span, *rest: measured((span[at], span[1]), *rest))):
            empty()
            MayaSceneImport().import_scene(first)
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        now = bound(path)
        off.update({(at, name): now.get(name) for name, places in was.items() if not any(near(one, other) for one in places for other in now.get(name, ()))})
    check("a joint is bound where its rig begins, whatever frame the scene is measured at", was and not off, off)

    # What has no size as the scene begins has it measured where it first has one. Bugs, fixed 2026-12-31: of a size a driver
    # plays, the whole scene was played for that; and one that goes on past its keys to nothing was judged by its keys.
    scene = empty()
    scene.frame_start, scene.frame_end = 1, 300
    lead, driven, keyed = add("lead"), add("driven"), add("keyed")
    key(lead, "location", (1, (0.0, 0.0, 0.0)), (5, (1.0, 0.0, 0.0)), (300, (1.0, 0.0, 0.0)))
    for axis in range(3):
        reads = driven.driver_add("scale", axis).driver
        reads.type, var = "AVERAGE", reads.variables.new()
        var.targets[0].id, var.targets[0].data_path = lead, "location.x"
    gone, player, found = [], btk.CoreUtils.frame_player, {}

    def counted(of):
        go = player(of)
        return lambda frame, *part: (gone.append(frame), go(frame, *part))[1]

    for name in ("driven", "keyed"):
        scene.frame_set(1)
        del gone[:]
        with mock.patch.object(btk.CoreUtils, "frame_player", staticmethod(counted)), MaStating([driven] if name == "driven" else [keyed], (1, 300))._standing():
            found[name] = scene.frame_current, len(gone) <= ptk.MaEval.LOOKS + 3
        if name == "driven":
            key(keyed, "scale", (11, (1.0,) * 3), (20, (1.9,) * 3))
            for curve in btk.AnimUtils.get_fcurves(keyed):
                curve.extrapolation = "LINEAR"
                for point in curve.keyframe_points:
                    point.interpolation = "LINEAR"
    check("a scene is measured where what had no size first has one, and played no further than that", found == {"driven": (2, True), "keyed": (31, True)}, (found, len(gone)))  # a tenth of the 29.9 it goes on to

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
