"""blendertk scene census test: what the open scene holds, counted with Blender's own data, and
a scene of every common kind held to itself after a trip to Maya and back.

Run: blender --background --factory-startup --python blendertk/tests/test_scene_census.py

Added: 2026-12-21.
"""

import math
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bpy  # noqa: E402
import pythontk as ptk  # noqa: E402 -- after the sibling paths above

from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge  # noqa: E402
from blendertk.env_utils.scene_census import SceneCensus  # noqa: E402
from blendertk.mat_utils._mat_utils import MatUtils  # noqa: E402

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail and not cond else ''}")


def link(name, data, to=None, at=(0, 0, 0)):
    obj = bpy.data.objects.new(name, data)
    (to or bpy.context.scene.collection).objects.link(obj)
    obj.location = at
    return obj


def scene():
    """One of each common kind: grouped, shaded, keyed, lit, rigged, its bones drawn by shapes."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    here = bpy.context.scene
    here.frame_start, here.frame_end = 1, 24
    props, small, kept = (bpy.data.collections.new(name) for name in ("props", "small", "widgets"))
    here.collection.children.link(props)
    props.children.link(small)
    here.collection.children.link(kept)
    props.color_tag = "COLOR_03"

    steel = bpy.data.materials.new("steel")
    MatUtils.get_node_tree(steel, create=True)
    inputs = steel.node_tree.nodes["Principled BSDF"].inputs
    inputs["Metallic"].default_value, inputs["Roughness"].default_value, inputs["Base Color"].default_value = 1, 0.3, (0.5, 0.4, 0.3, 1)
    mesh = bpy.data.meshes.new("cube")
    corners = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    mesh.from_pydata(corners, [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    mesh.materials.append(steel)
    cube = link("cube", mesh, props)
    cube["count"], cube.lock_location[0], cube.show_wire, cube.color = 3, True, True, (1, 0, 0, 1)
    spot = link("spot", None, small, (1, 2, 3))
    spot.empty_display_type, spot.empty_display_size = "ARROWS", 0.3
    cube.parent = spot
    cube.keyframe_insert("rotation_euler", frame=1)
    cube.rotation_euler = (0, 0, 1)
    cube.keyframe_insert("rotation_euler", frame=24)

    lamp = bpy.data.lights.new("lamp", "AREA")
    lamp.energy, lamp.shape, lamp.size = 50, "DISK", 0.5
    link("lamp", lamp, small, (0, 0, 3))
    lens = bpy.data.cameras.new("cam")
    lens.lens, lens.dof.use_dof = 35, True
    here.camera = link("cam", lens, None, (0, -5, 1))
    here.camera.rotation_euler = (math.pi / 2, 0, 0)
    here.world = bpy.data.worlds.new("sky")
    MatUtils.get_node_tree(here.world, create=True)
    back = here.world.node_tree.nodes["Background"]
    back.inputs[0].default_value, back.inputs[1].default_value = (0.1, 0.2, 0.5, 1), 0.7

    path = bpy.data.curves.new("path", "CURVE")
    path.dimensions = "3D"
    line = path.splines.new("BEZIER")
    line.bezier_points.add(2)
    for i, point in enumerate(line.bezier_points):
        point.co, point.handle_left_type, point.handle_right_type = (i, i % 2, 0), "AUTO", "AUTO"
    link("path", path)

    ring = bpy.data.curves.new("WGT-ring", "CURVE")
    ring.dimensions = "3D"
    line = ring.splines.new("NURBS")
    line.points.add(7)
    for i, point in enumerate(line.points):
        point.co = (math.cos(i * math.pi / 4), 0, math.sin(i * math.pi / 4), 1)
    line.use_cyclic_u, line.order_u = True, 4
    box = bpy.data.meshes.new("WGT-box")
    box.from_pydata([(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)], [(0, 1), (1, 2), (2, 3), (3, 0)], [])
    ring, box = link("WGT-ring", ring, kept), link("WGT-box", box, kept)
    kept.hide_viewport = True

    rig = link("rig", bpy.data.armatures.new("rig"), None, (3, 0, 0))
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for i in range(3):
        bone = rig.data.edit_bones.new(f"b{i}")
        bone.head, bone.tail, bone.parent, bone.use_connect = (0, 0, i), (0, 0, i + 1), above, bool(above)
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    bones = rig.pose.bones
    bones["b0"].custom_shape = ring
    bones["b1"].custom_shape, bones["b1"].use_custom_shape_bone_size, bones["b1"].custom_shape_scale_xyz = ring, False, (2, 2, 2)
    bones["b2"].custom_shape, bones["b2"].custom_shape_transform = box, bones["b1"]
    bones["b2"].constraints.new("COPY_ROTATION").target = spot
    bpy.context.view_layer.update()
    return cube, spot, rig


try:
    cube, spot, rig = scene()
    was = SceneCensus.of_scene()
    nodes = was.nodes
    check("an object is counted under what holds it, a bone under its armature and the bones above it", {"spot|cube", "rig|b0|b1|b2"} <= set(nodes), sorted(nodes))
    check("a constraint is counted under its owner, with what it reads", nodes["rig|b0|b1|b2|Copy Rotation"]["links"] == ["target>spot"], nodes.get("rig|b0|b1|b2|Copy Rotation"))
    check("a collection by what it holds", "collection props|small" in nodes and nodes["collection props"]["links"] == ["holds>spot|cube"], [k for k in nodes if k.startswith("coll")])
    check("a material and the World by name, with what their nodes are set to", nodes["material steel"]["channels"].get("ShaderNodeBsdfPrincipled.Metallic") == 1.0 and "world sky" in nodes, nodes["material steel"])
    check("a key counts on what it moves", sorted(nodes["spot|cube"]["keyed"]) == [f"rotation_euler[{i}]" for i in range(3)], nodes["spot|cube"].get("keyed"))
    held = nodes["spot|cube"]["channels"]
    check("a setting counts where it is other than Blender makes one with, and only there", held.get("show_wire") == 1 and "show_name" not in held, held)
    check("a scene is the same as itself, written and read", SceneCensus.from_dict(was.to_dict()).differences(was) == [])
    check("a part of it is what hangs under its roots", sorted(k for k in SceneCensus.of_scene(["spot"]).nodes if not k.startswith(("material", "collection"))) == ["spot", "spot|cube"], list(SceneCensus.of_scene(["spot"]).nodes))

    # each kind of change is told
    changes = {
        "a moved object": (lambda: setattr(spot, "location", (1, 2, 4)), lambda: setattr(spot, "location", (1, 2, 3)), ("channel", "spot")),
        "a bone's setting": (lambda: setattr(rig.pose.bones["b1"], "custom_shape_wire_width", 4), lambda: setattr(rig.pose.bones["b1"], "custom_shape_wire_width", 1), ("channel", "rig|b0|b1")),
        "a property": (lambda: cube.__setitem__("mine", 1), lambda: cube.__delitem__("mine"), ("attribute", "spot|cube")),
        "a mesh's points": (lambda: cube.data.vertices.add(1), None, ("channel", "spot|cube")),
    }
    for name, (change, undo, (kind, node)) in changes.items():
        change()
        bpy.context.view_layer.update()
        found = SceneCensus.of_scene().differences(was)
        # where a thing stands in the world is told of all it holds
        own = [(d.kind, d.node) for d in found if not d.detail.startswith("matrix_world")]
        check(f"{name} that changed is told, and nothing else", own == [(kind, node)], found)
        if undo:
            undo()

    # Bug: counting set the frame, which played the keys over what was set by hand.
    here = bpy.context.scene
    here.frame_set(3, subframe=0.5)
    cube.rotation_euler = (1.0, 2.0, 3.0)
    SceneCensus.of_scene()
    left = (here.frame_current, here.frame_subframe, tuple(cube.rotation_euler))
    check("counting leaves the frame, and what a person set and did not key", left == (3, 0.5, (1.0, 2.0, 3.0)), left)

    # a trip through the file the send writes, and through Maya where it is installed
    scene()
    was = SceneCensus.of_scene()
    left = MayaBridge().check_trip()
    check("the scene is back from Maya as it was", left == [], ptk.SceneCensus.report(left))
    check("and the open one was left alone", SceneCensus.of_scene().differences(was) == [])
except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(line.startswith('OK') for line in lines)}/{len(lines)})")
sys.exit(0 if ok else 1)
