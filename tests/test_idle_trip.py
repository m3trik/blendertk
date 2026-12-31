# coding=utf-8
"""Constraints that move nothing, there and back twice: switched off, or given nothing to act
by. Each is Blender's own again after, at its place among those that act, by the same settings
and targets, how strongly it would act keyed or driven as it was; and in the file nothing
moves by it.

Run: blender -b --factory-startup --python blendertk/tests/test_idle_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_idle_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_graph_stacks import StackProgram

    FRAMES = (1, 7, 12, 18, 24)
    #: Each constraint made: ``{what it is on: [(its type, whether it is off, what it reads, its settings), ...]}``.
    HELD = {
        "still": [("COPY_LOCATION", True, {"target": "lead"}, {"use_z": False, "name": "hold [still]"})],
        "between": [("COPY_ROTATION", False, {"target": "lead"}, {}), ("LIMIT_LOCATION", True, {}, {"use_min_x": True, "min_x": 3.0}), ("LIMIT_DISTANCE", False, {"target": "lead"}, {"distance": 1.5})],
        "waiting": [("COPY_LOCATION", False, {}, {"use_offset": True})],
        "grouped": [("COPY_TRANSFORMS", True, {"target": "block", "subtarget": "tip"}, {})],
        "driven": [("CHILD_OF", True, {"target": "lead"}, {})],
        "spaced": [("COPY_ROTATION", True, {"target": "rig", "subtarget": "root", "space_object": "lead"}, {"owner_space": "CUSTOM"})],
        "bone:hand": [("IK", True, {"target": "lead", "pole_target": "still"}, {"chain_count": 2, "pole_angle": 0.5}), ("COPY_LOCATION", False, {"target": "lead"}, {"influence": 0.5})],
        "bone:loose": [("ARMATURE", True, {}, {})],
    }

    def keyed(owner, name, *values):
        for frame, value in zip((1, 12, 24), values):
            setattr(owner, name, value)
            owner.keyframe_insert(name, frame=frame)

    def linked(name, data=None):
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def make():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        lead = linked("lead")
        keyed(lead, "location", (2.0, 1.0, 2.0), (-1.0, 2.5, 0.5), (1.0, -2.0, 1.5))
        keyed(lead, "rotation_euler", (0.1, 0.2, 0.0), (0.9, 0.3, 0.5), (0.4, 0.9, 1.0))
        shape = bpy.data.meshes.new("block")
        shape.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        linked("block", shape).vertex_groups.new(name="tip").add([1], 1.0, "REPLACE")
        data = bpy.data.armatures.new("rig")
        rig = linked("rig", data)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        above = None
        for at, name in enumerate(("root", "arm", "hand", "loose")):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail = (at, 0.1 * (at % 2), 0), (at + 1, 0.1 * ((at + 1) % 2), 0)
            bone.parent, above = above if name != "loose" else None, bone
        bpy.ops.object.mode_set(mode="OBJECT")
        owners = {name: rig.pose.bones[name[5:]] if name.startswith("bone:") else linked(name) for name in HELD}
        for at, (name, cons) in enumerate(HELD.items()):
            owner = owners[name]
            owner.rotation_mode = "XYZ"
            keyed(owner, "location", (at * 0.3, 0.0, 0.5), (at * 0.3 + 1.0, 1.0, 1.4), (at * 0.3, 0.5, 0.0))
            for kind, off, reads, settings in cons:
                con = owner.constraints.new(kind)
                for word, value in reads.items():
                    setattr(con, word, bpy.data.objects[value] if word in ("target", "pole_target", "space_object") else value)
                for word, value in settings.items():
                    setattr(con, word, value)
                if kind == "ARMATURE":
                    for bone, weight in (("arm", 0.4), ("hand", 0.8)):
                        held = con.targets.new()
                        held.target, held.subtarget, held.weight = rig, bone, weight
                con.mute = off
        keyed(owners["still"].constraints[0], "influence", 0.0, 1.0, 0.5)
        lead["reach"] = 0.5
        var = (driver := owners["driven"].constraints[0].driver_add("influence").driver).variables.new()
        driver.type, var.targets[0].id, var.targets[0].data_path = "AVERAGE", lead, '["reach"]'

    def owner_of(name):
        if name.startswith("bone:"):
            return next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name[5:] in obj.pose.bones).pose.bones[name[5:]]
        return bpy.data.objects[name]

    def stands():
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            bpy.context.view_layer.update()
            for name in HELD:
                owner = owner_of(name)
                out[name, frame] = (owner.matrix_world if owner == owner.id_data else owner.id_data.matrix_world @ owner.matrix).copy()
        return out

    def said():
        """``{owner: [what each constraint is, and what it reads]}`` as it stands."""
        plain = lambda value: [round(v, 4) for v in value] if isinstance(value, list) else round(value, 4) if isinstance(value, float) else value
        out = {}
        for name in HELD:
            owner = owner_of(name)
            out[name] = []
            for con in owner.constraints:
                path, anim = con.path_from_id("influence"), owner.id_data.animation_data
                keys = [round(key.co[1], 4) for fc in AnimUtils.get_fcurves([owner.id_data]) if fc.data_path == path for key in fc.keyframe_points]
                drivers = [(var.targets[0].id.name, var.targets[0].data_path) for fc in (anim.drivers if anim else ()) if fc.data_path == path for var in fc.driver.variables]
                reads = {word: getattr(getattr(con, word), "name", None) for word in ("target", "pole_target", "space_object") if hasattr(con, word)}
                reads.update({word: getattr(con, word) for word in ("subtarget", "pole_subtarget", "space_subtarget") if hasattr(con, word)})
                if con.type == "ARMATURE":
                    reads["targets"] = [(held.target.name, held.subtarget, round(held.weight, 4)) for held in con.targets]
                share = None if keys or drivers else round(con.influence, 4)
                out[name].append((con.type, con.name, con.mute, share, keys, drivers, {word: plain(value) for word, value in StackProgram.settings(con).items()}, reads))
        return out

    make()
    bpy.context.scene.frame_set(1)
    made = os.path.join(tmp, "made.blend")
    bpy.ops.wm.save_as_mainfile(filepath=made)
    bpy.ops.wm.open_mainfile(filepath=made)
    truth, was, objects = stands(), said(), sorted(obj.name for obj in bpy.data.objects)
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(path)
        values, nodes, up = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}, Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))
        off = {}
        for frame in FRAMES:
            values.go(float(frame))
            for name in HELD:
                far = (up @ Vector(values.world(nodes[name.split(":")[-1]])[12:15]) * 0.01 - truth[name, frame].translation).length
                if not far <= 2e-3:
                    off[name] = round(far, 4), frame
        check(f"{trip} trip: the file's nodes stand where Blender's do", off == {}, off)
        moved = {node.name for node in text.nodes.values() if node.type == "network"}
        check(f"{trip} trip: what holds them there moves nothing: one node for each owner", len(moved) == len(HELD), sorted(moved))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = {}
        for (name, frame), here in stands().items():
            far = ptk.RigVerify.worst((here.col[at].to_3d() - truth[name, frame].col[at].to_3d()).length for at in range(4))
            if far > 2e-3 and far > off.get(name, (0.0,))[0]:
                off[name] = round(far, 4), frame
        check(f"{trip} trip: and stand so back in Blender", off == {}, off)
        now = said()
        for name in HELD:
            check(f"{trip} trip: {name}: each constraint as it was, in its place", now[name] == was[name], (was[name], now[name]))
        now = sorted(obj.name for obj in bpy.data.objects)
        check(f"{trip} trip: and no object is there beside them", now == objects, set(now) ^ set(objects))

    # The whole rig of a scene is one record that touches no node there is. Bug, fixed 2026-12-29: none was
    # stated, so the constraint was gone and the material's number went as keys, neither named.
    def held():
        drivers = {mat.name: [d.driver.expression for d in mat.node_tree.animation_data.drivers] for mat in bpy.data.materials if mat.node_tree and mat.node_tree.animation_data}
        return {obj.name: [(con.type, con.name, con.mute) for con in obj.constraints] for obj in bpy.data.objects if obj.constraints}, drivers

    def off():
        con = linked("alone").constraints.new("COPY_LOCATION")
        con.target, con.mute = linked("lead"), True

    def aimless():
        linked("alone").constraints.new("TRACK_TO")

    def painted():
        shape, mat = bpy.data.meshes.new("block"), bpy.data.materials.new("paint")
        shape.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        shape.materials.append(mat)
        linked("block", shape)
        mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].driver_add("default_value").driver.expression = "frame * 0.025"

    for name, build in (("a constraint switched off", off), ("a constraint given nothing", aimless), ("a material's number by the frame", painted)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        build()
        bpy.context.view_layer.update()
        was = held()
        for trip in ("first", "second"):
            path = os.path.join(tmp, f"alone_{trip}.ma")
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MayaSceneImport().import_scene(path)
            now = held()
            check(f"{trip} trip: {name}, all the rig there is, is as it was", now == was and any(was), (was, now))
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'PASS' if not failed else 'FAIL'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
