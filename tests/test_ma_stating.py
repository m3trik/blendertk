"""blendertk ``MaStating`` test: the open scene stated as the text of a ``.ma``, read back
with no Maya (``ptk.MaText``, ``ptk.MaEval``) and held against Blender's own scene.

Run: blender --background --factory-startup --python blendertk/tests/test_ma_stating.py

Added: 2026-12-16. What Maya makes of such a file is the transfer matrix's
(``m3trik/tests/rig_transfer``).
"""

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
from mathutils import Matrix  # noqa: E402

from blendertk.env_utils.ma_file.ma_making import MaMaking  # noqa: E402
from blendertk.env_utils.ma_file.ma_stating import MaStating  # noqa: E402
from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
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

    def __init__(self, name, objects=None, span=None, options=None, **sections):
        bpy.context.view_layer.update()
        self.stating = MaStating(list(objects or bpy.context.scene.objects), span, **(options or {}))
        self.path = self.stating.write(os.path.join(tmp, f"{name}.ma"), sections)
        self.reading = ptk.MaReading(self.path)
        self.scene = self.reading.text
        self.values = ptk.MaEval(self.scene)
        self.values.saved_frame = math.nan

    def node(self, name):
        found = self.scene.find(name)
        return found[0] if found else None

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
    shape = said.node("oneShape")
    check("a mesh two objects share is one shape under both", [said.scene.nodes[uid].name for uid in shape.parents] == ["one", "two"])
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
    said = File("lit", materials=[MayaBridge._material_entry(glow, ["wall", "floor"])])
    (chooser,) = said.of("uvChooser")
    asked = {said.scene.nodes[uid].name: out for plug, (uid, out) in chooser.sources.items() if plug.startswith("uvSets[")}
    check("a map on another UV set asks each mesh for it by name", asked == {f"{n}Shape": "uvSet[1].uvSetName" for n in ("wall", "floor")}, asked)
    (entry,) = said.reading.materials()[ptk.HandoffManifest.MATERIALS]
    sets = {stated["channel"]: (stated.get("uv") or {}).get("set") for stated in entry["maps"]}
    check("and the file reads back so", sets == {"baseColor": None, "emission": "baked"}, sets)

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
    shape, way, parts = said.node("bentShape"), [], {}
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
    shape = nodes.scene.find("bentShape")[0]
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
        off[obj.name] = float(max(np.linalg.norm(mine - at, axis=1).min() for at in theirs))
        obj.to_mesh_clear()
    check("a curve is a curve, where the scene draws it", max(off.values()) < 0.03, off)
    check("one made into a surface goes as the mesh it makes", said.node("tubeShape").type == "mesh")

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
    said = File("moved", span=(1, 10))
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        said.values.go(frame)
        check(f"a skin follows its joints at {frame}", near(said.points("skinnedShape", "skinned"), drawn(skinned), 0.01))
        weight = said.values.number(said.of("blendShape")[0], "weight[0]")
        check(f"a shape key plays at {frame}", abs(weight - lifted.value) < 1e-4, (weight, lifted.value))
    joints = said.of("joint")
    check("each bone is a joint under the one above", [said.scene.path_to(said.scene.chains(j.id)[0]) for j in joints] == ["bone0", "bone1"])
    check("a skinned mesh is moved by its joints alone", said.node("skinned").flags["translateX"].get("lock") is True)
    blend = said.of("blendShape")[0]
    check("a key's name is one Maya can hold", "lift_up" in str(blend.text), blend.name)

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
            off = max(off, float(np.abs(said.world(pose.name, frame)[:3, 3] - want).max()))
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
        off = max(off, float(np.abs(said.world("hip", frame)[:3, 3] - want[:3, 3]).max()))
        off = max(off, float(np.abs(said.world("held", frame)[:3, 3] - stood(bpy.data.objects["held"])[:3, 3]).max()))
    check("each where it stood, on every frame", off < 1e-3, off)

    arm = skeleton("legs", False)
    said = File("own_armature", span=(1, 10))
    over = said.node("hip").parents
    check("an armature a person made is a node as any other", said.node("legs") is not None and [said.scene.nodes[i].name for i in over] == ["legs"], over)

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
    said = File("helpers", visibility={"helper": 0})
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
    check("with nothing of it told to the receiver", "native" not in said.stating.left, sorted(said.stating.left))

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
    entry = MayaBridge._material_entry(worn.data.materials[0], ["twin.001"])
    said = File("twins", materials=[entry])
    paths = sorted(said.reading.scene.path(n) for n in said.of("transform"))
    want = ["|first", "|first|near", "|first|near_001", "|first|twin", "|second", "|second|lone", "|second|twin"]
    check("a name Blender numbered is the bare name where its parent holds no other of it", paths == want, paths)
    told = [said.stating.told(name) for name in ("twin", "twin.001", "near.001", "lone.001", "first", "gone.001")]
    check(
        "the file is asked what it holds each by: a path where two share a name",
        told == ["first|twin", "second|twin", "near_001", "lone", "first", "gone.001"],
        told,
    )
    wearers = [e["objects"] for e in said.stating.left.get("materials") or ()]
    check("what is left names a material's wearers as the file does", wearers == [["second|twin"]], wearers)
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
    # A light's size is its statement's, never its node's (a Maya light at a size of one
    # lands at one here, ``_LightLanding._unscale``): its node stands at the size it has
    # here whatever the file's unit, and what hangs under it stands where it did.
    scene = empty()
    sun = add("sun", bpy.data.lights.new("sun", "SUN"), at=(0, 0, 3))
    rider = add("rider", grid("rider"), parent=sun, at=(1, 0, 0))
    said = File("lit_node")
    size = np.linalg.norm(said.world("sun")[:3, :3], axis=0)
    check("a light's node stands at the size it has here, whatever the file's unit", near(size, (1, 1, 1), 1e-6), size.tolist())
    check("at its own place", near(said.world("sun")[:3, 3], stood(sun)[:3, 3]), said.world("sun")[:3, 3].tolist())
    check("and what hangs under it stands where it did", near(said.world("rider"), stood(rider)), said.world("rider").tolist())

    # ---- a turn in its own order --------------------------------------------------------------
    # Each node turns in the order its object does, so a keyed angle is the file's angle. A
    # root's up axis change folds into its first turn where that turn is about X; in any
    # other order it is the node's rotate axis.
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
    check("a root turned first about another axis than X has the up axis as its rotate axis", axis == [round(-math.pi / 2, 5), 0.0], axis)
    off = max(float(np.abs(said.world(name, frame) - stood(obj, frame)).max()) for name, obj in (("kid", kid), ("spun", spun), ("flat", flat)) for frame in (1, 5, 10))
    check("and every node stands as its object does", off < 1e-4, off)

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
        off = max(float(np.abs(said.world("inside", frame) - stood(inside, frame)).max()) for frame in (5, 10))
        check("what hangs under it stands as it does wherever its parent has a size", off < 1e-4, off)
        values = [said.values.number(said.node(n), "scaleX") for n in ("pop",)]
        check("and the parent's own size is its own", all(math.isfinite(v) for v in values), values)

    # ---- a bone's rest and its pose ---------------------------------------------------------
    # A joint rests at its orient and turns from there, as a bone rests and is posed: a turn
    # keyed about one axis of a bone is keyed about that one of its joint.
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
    check("by the angle it was keyed at", abs(angle - 0.8) < 1e-5, angle)  # a file's angle is read in radians
    for frame in (1, 5, 10):
        scene.frame_set(frame)
        for pose in arm.pose.bones:
            want = UPRIGHT @ np.array(arm.matrix_world @ pose.matrix)
            off = max(off, float(np.abs(said.world(pose.name, frame) - want).max()))
    check("and each joint stands as its bone does on every frame", off < 1e-3, off)

    # ---- a skew ------------------------------------------------------------------------------
    # Under a size that is not even, a turned node stands skewed. The file holds that as its
    # shear, and a skin bound under one follows its joints there as it does here.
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
            off = max(off, float(np.abs(said.world(obj.name) - UPRIGHT @ np.array(obj.matrix_world)).max()))
        skin_off = max(skin_off, float(np.abs(np.array(said.points("skinnedShape", "skinned")) - np.array(drawn(skinned))).max()))
    check("a skewed place stands as it does here, a mirrored one too", off < 1e-2, off)
    check("held as the node's shear", any(abs(v) > 1e-3 for v in said.values.three(said.node("box"), "shear")), str(said.node("box").text))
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

    # ---- what single precision leaves --------------------------------------------------------
    # A node that stands at rest in the file's axes and units (as one that came from Maya
    # does: turned a quarter and a hundredth the size here) states no turn, size or shear.
    scene = empty()
    plain = add("plain", grid("plain", 1), at=(0, 0, 2))
    plain.rotation_euler, plain.scale = (math.pi / 2, 0, 0), (0.01, 0.01, 0.01)
    told = str(File("rest").node("plain").text)
    check("a node at rest states its place alone", '".t"' in told and not any(f'".{short}"' in told for short in ("r", "s", "sh")), told)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
