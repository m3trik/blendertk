# coding=utf-8
"""Constraints Maya has none of, there and back twice: each of Blender's own types on an object
or a bone, live in the file (an expression of what they compute, the node's own keys beneath)
and Blender's own again after, by the same settings.

What the file's nodes work out is held against Blender's own solve, at every frame.

Run: blender -b --factory-startup --python blendertk/tests/test_stack_trip.py
"""

import os
import shutil
import sys
import tempfile
import traceback
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_stack_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_graph_stacks import StackProgram

    FRAMES = (1, 7, 12, 18, 24)
    #: A constraint between two bones of the rig, each by its own channels.
    OF_BONES = {"target": "rig", "subtarget": "follow", "owner_space": "LOCAL", "target_space": "LOCAL"}
    #: Each constraint made: ``{what it is on: [(its type, its settings), ...]}``.
    HELD = {
        "stretched": [("STRETCH_TO", {"rest_length": 2.0, "bulge": 0.7})],
        "leashed": [("LIMIT_DISTANCE", {"distance": 1.5, "limit_mode": "LIMITDIST_INSIDE"})],
        "mapped": [("TRANSFORM", {"map_from": "ROTATION", "from_max_x_rot": 1.0, "from_max_y_rot": 0.8, "map_to": "LOCATION", "to_max_x": 2.0, "to_max_z": -1.0, "mix_mode": "ADD"})],
        "floored": [("FLOOR", {"offset": 0.5, "floor_location": "FLOOR_Z"})],
        "pivoted": [("PIVOT", {"offset": (0.5, 0.2, 0.0), "rotation_range": "ALWAYS_ACTIVE"})],
        "copied": [("COPY_TRANSFORMS", {"mix_mode": "BEFORE_FULL"})],
        "added": [("COPY_ROTATION", {"mix_mode": "ADD", "invert_x": True})],
        "boxed": [("LIMIT_LOCATION", {"use_max_z": True, "max_z": 1.0, "use_min_x": True, "min_x": -0.5})],
        "voluminous": [("MAINTAIN_VOLUME", {"volume": 1.5, "mode": "SINGLE_AXIS"})],
        "several": [("DAMPED_TRACK", {"influence": 0.6}), ("LIMIT_DISTANCE", {"distance": 2.0}), ("LIMIT_LOCATION", {"use_max_z": True, "max_z": 0.8, "owner_space": "LOCAL"})],
        "part": [("CHILD_OF", {"use_rotation_x": False, "use_scale_y": False})],
        "spaced": [("COPY_LOCATION", {"owner_space": "CUSTOM", "space_object": "over", "use_z": False})],
        # Bugs, fixed 2026-12-23: two everyday constraints of one channel were two records, each
        # built and measured without the other: both baked, and all that read what they read.
        "turned_aimed": [("COPY_ROTATION", {}), ("TRACK_TO", {"target": "over"})],
        "set_aimed": [("COPY_TRANSFORMS", {}), ("DAMPED_TRACK", {"target": "over"})],
        "set_sized": [("COPY_TRANSFORMS", {}), ("COPY_SCALE", {"target": "over", "use_x": False})],
        # Bug, fixed 2026-12-26: a place added over one another constraint gives was read as an offset
        # to hold from it: baked, with all that reads its owner.
        "nudged": [("COPY_LOCATION", {}), ("TRACK_TO", {"target": "over"}), ("COPY_LOCATION", {"target": "over", "use_offset": True})],
        "bone:tweak": [("COPY_TRANSFORMS", {"influence": 0.7}), ("COPY_TRANSFORMS", {"target": "over", "influence": 0.4}), ("DAMPED_TRACK", {"track_axis": "TRACK_Y"})],
        "bone:stretch": [("STRETCH_TO", {"rest_length": 1.0})],
        "bone:follow": [("TRANSFORM", {"owner_space": "LOCAL", "target_space": "LOCAL", "to_max_x": 1.0, "from_max_x": 1.0})],
        "bone:mixed": [("ARMATURE", {}), ("LIMIT_SCALE", {"use_max_x": True, "max_x": 0.9})],  # one alone is a sum of matrices (test_armature_trip)
        # Bugs, fixed 2026-12-23: a bone that takes only part of what its parent does was read in
        # no space of its own, and a turn mixed by its old offset was none a program said: each
        # was baked, with all the rig that hangs on it.
        "bone:palm": [("COPY_TRANSFORMS", {**OF_BONES, "influence": 0.4}), ("COPY_SCALE", {"target": "over", "influence": 0.5}), ("COPY_ROTATION", {**OF_BONES, "subtarget": "mixed", "mix_mode": "ADD"})],
        "bone:lip": [("COPY_LOCATION", {**OF_BONES, "use_offset": True, "influence": 0.25}), ("COPY_ROTATION", {**OF_BONES, "mix_mode": "OFFSET", "influence": 0.5}), ("COPY_SCALE", OF_BONES)],
        # Bug, fixed 2026-12-23: a space only a bone has was set before the constraint had one to
        # read, and raised as the constraint came home.
        "bone:heel": [("COPY_ROTATION", {**OF_BONES, "owner_space": "POSE", "target_space": "POSE", "invert_y": True}), ("LIMIT_ROTATION", {"owner_space": "LOCAL", "use_limit_x": True, "max_x": 0.2})],
        "bone:joined": [("COPY_TRANSFORMS", {"influence": 0.6}), ("DAMPED_TRACK", {"target": "over", "influence": 0.5})],
    }
    #: Those with no keys of their own, under nothing.
    BARE = {"nudged"}
    #: What a bone takes of its parent where that is not all of it.
    TAKES = {"palm": {"inherit_scale": "NONE"}, "heel": {"use_local_location": False}, "joined": {"use_connect": True}}

    def keyed(owner, name, *values):
        for frame, value in zip((1, 12, 24), values):
            setattr(owner, name, value)
            owner.keyframe_insert(name, frame=frame)

    def empty(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = parent
        return obj

    def make():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        lead = empty("lead")
        keyed(lead, "location", (2.0, 1.0, 2.0), (-1.0, 2.5, 0.5), (1.0, -2.0, 1.5))
        keyed(lead, "rotation_euler", (0.1, 0.2, 0.0), (0.9, 0.3, 0.5), (0.4, 0.9, 1.0))
        lead.scale = (1.2, 0.9, 1.1)
        over = empty("over")
        keyed(over, "location", (0.0, 0.0, 0.0), (0.5, 0.5, 0.5), (0.0, 1.0, 0.0))
        over.rotation_euler, over.scale = (0.2, 0.4, 0.3), (1.5, 1.5, 1.5)
        data = bpy.data.armatures.new("rig")
        rig = bpy.data.objects.new("rig", data)
        scene.collection.objects.link(rig)
        rig.location = (0.5, 0.0, 0.0)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for at, name in enumerate(("root", "stretch", "follow", "mixed", "tweak", "wide", "palm", "lip", "heel", "joined")):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail, bone.roll = (at, 0, 0), (at + 0.3, 0.2, 1.0), 0.3 * at
            if at:
                bone.parent = data.edit_bones["wide" if name == "palm" else "root"]
            for word, value in TAKES.get(name, {}).items():
                setattr(bone, word, value)
        bpy.ops.object.mode_set(mode="OBJECT")
        for at, pose in enumerate(rig.pose.bones):
            pose.rotation_mode = "XYZ"
            keyed(pose, "rotation_euler", (0.0, 0.1 * at, 0.0), (0.4, 0.1, 0.2), (0.1, 0.0, 0.5))
        rig.pose.bones["wide"].scale = (1.3, 0.8, 1.1)
        for at, (name, cons) in enumerate(HELD.items()):
            if name.startswith("bone:"):
                owner = rig.pose.bones[name[5:]]
            else:
                owner = empty(name, over if at % 2 and name not in BARE else None)
                if name not in BARE:
                    keyed(owner, "location", (at * 0.3, 0.0, 0.5), (at * 0.3 + 1.0, 1.0, 1.4), (at * 0.3, 0.5, 0.0))
                    keyed(owner, "rotation_euler", (0.0, 0.0, 0.0), (0.3, 0.6, 0.2), (0.8, 0.1, 0.4))
            for kind, settings in cons:
                con = owner.constraints.new(kind)
                if kind == "ARMATURE":
                    for bone, weight in (("root", 0.4), ("follow", 0.8)):
                        held = con.targets.new()
                        held.target, held.subtarget, held.weight = rig, bone, weight
                elif hasattr(con, "target"):
                    con.target = lead
                for word, value in settings.items():
                    setattr(con, word, bpy.data.objects[value] if word in ("space_object", "target") else value)
        keyed(bpy.data.objects["leashed"].constraints[0], "influence", 0.0, 1.0, 0.5)
        lead["reach"] = 0.0
        for frame, value in ((1, 0.2), (24, 1.0)):
            lead["reach"] = value
            lead.keyframe_insert('["reach"]', frame=frame)
        var = (driver := bpy.data.objects["floored"].constraints[0].driver_add("influence").driver).variables.new()
        driver.type, var.targets[0].id, var.targets[0].data_path = "AVERAGE", lead, '["reach"]'
        # one a person worked out, its strength a sum over the same property
        var = (driver := bpy.data.objects["boxed"].constraints[0].driver_add("influence").driver).variables.new()
        driver.expression, var.name, var.targets[0].id, var.targets[0].data_path = "1 - reach / 2", "reach", lead, '["reach"]'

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
                out[name, frame] = owner.matrix_world.copy() if owner == owner.id_data else owner.id_data.matrix_world @ owner.matrix
        return out

    def filed(path):
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}
        out, up = {}, Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))
        for frame in FRAMES:
            values.go(float(frame))
            for name in HELD:
                held = values.world(nodes[name.split(":")[-1]])
                out[name, frame] = up @ Vector(held[12:15]) * 0.01, [up @ Vector(held[at : at + 3]) for at in (0, 4, 8)]
        return out, text

    def said():
        """``{owner: [(a constraint's type, name, settings, influence's keys)]}`` as it stands."""
        out = {}
        for name in HELD:
            owner = owner_of(name)
            out[name] = []
            for con in owner.constraints:
                path = con.path_from_id("influence")
                keys = [round(key.co[1], 4) for fc in AnimUtils.get_fcurves([owner.id_data]) if fc.data_path == path for key in fc.keyframe_points]
                settings = {word: [round(v, 4) for v in value] if isinstance(value, list) else round(value, 4) if isinstance(value, float) else value for word, value in StackProgram.settings(con).items()}
                target = getattr(con, "target", None)
                space = getattr(con, "space_object", None)
                out[name].append((con.type, con.name, settings, keys, (target.name, con.subtarget) if target else None, space.name if space else None))
        return out

    def keys():
        """``{owner: how many keys each of its own channels has}``."""
        out = {}
        for name in HELD:
            owner = owner_of(name)
            root = "" if owner == owner.id_data else owner.path_from_id() + "."
            curves = [fc for fc in AnimUtils.get_fcurves([owner.id_data]) if fc.data_path in (f"{root}location", f"{root}rotation_euler") and not fc.mute]
            out[name] = {(fc.data_path[len(root) :], fc.array_index): len(fc.keyframe_points) for fc in curves}
        return out

    make()
    bpy.context.scene.frame_set(1)  # a Child Of sets its own inverse the first time it is solved
    made = os.path.join(tmp, "made.blend")  # and a driver made in this run plays once its scene is read
    bpy.ops.wm.save_as_mainfile(filepath=made)
    bpy.ops.wm.open_mainfile(filepath=made)
    truth, was, had, objects = stands(), said(), keys(), sorted(obj.name for obj in bpy.data.objects)
    sized = {name: max((truth[name, 1].col[0].to_3d().length, 1e-6)) for name in HELD}
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        places, text = filed(path)
        off = {}
        for (name, frame), (point, axes) in places.items():
            want = truth[name, frame]
            far = (point - want.translation).length
            if not name.startswith("bone:"):  # a joint's axes are its own
                far = ptk.RigVerify.worst((far, *((a * 0.01 - want.col[at].to_3d()).length for at, a in enumerate(axes))))
            if far > 2e-3 and far > off.get(name, (0.0,))[0]:
                off[name] = round(far, 4), frame
        check(f"{trip} trip: the file's nodes stand each where Blender's constraints do, at every frame", off == {}, off)
        stacks = {node.name for node in text.nodes.values() if ptk.MaEval.STACK in node.added}
        check(f"{trip} trip: every one is live in the file", len(stacks) == len(HELD), (len(stacks), sorted(stacks)))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        report = MayaSceneImport().import_scene(path)
        off = {}
        for (name, frame), here in stands().items():
            want = truth[name, frame]
            far = ptk.RigVerify.worst((here.col[at].to_3d() - want.col[at].to_3d()).length for at in range(4))
            if far > 2e-3 and far > off.get(name, (0.0,))[0]:
                off[name] = round(far, 4), frame
        check(f"{trip} trip: and stand so back in Blender", off == {}, off)
        now = said()
        told = {name: (was[name], now[name]) for name in HELD if was[name] != now[name]}
        check(f"{trip} trip: each constraint is Blender's own again, set as it was", told == {}, told)
        have = keys()
        check(f"{trip} trip: each owner's own keys are its own still", have == had, {name: (had[name], have[name]) for name in HELD if had[name] != have[name]})
        now = sorted(obj.name for obj in bpy.data.objects)
        check(f"{trip} trip: and no object is there beside them", now == objects, set(now) ^ set(objects))

    # Bug, fixed 2026-12-23: what Maya is not given was stated as if it were, a bone with a
    # constraint in part by its own channels alone: what follows a bone under it missed by the
    # motion that left out, and was baked.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24
    way = bpy.data.objects.new("way", bpy.data.curves.new("way", "CURVE"))
    bpy.context.scene.collection.objects.link(way)
    way.data.splines.new("BEZIER").bezier_points.add(1)
    way.data.splines[0].bezier_points[1].co = (4, 0, 0)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for at, name in enumerate(("held", "mid", "under", "after")):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail = (at, 0, 0), (at, 0, 1)
    bone.parent, rig.data.edit_bones["under"].parent = None, rig.data.edit_bones["mid"]
    bpy.ops.object.mode_set(mode="OBJECT")
    pose = rig.pose.bones
    for name in ("held", "mid"):
        keyed(pose[name], "location", (0.0, 0.0, 0.0), (0.0, 3.0, 0.0), (5.0, 0.0, 0.0))
    pose["held"].constraints.new("CLAMP_TO").target = way  # none a program says
    for name, kind, target in (("mid", "COPY_TRANSFORMS", "held"), ("after", "COPY_LOCATION", "under")):
        copy = pose[name].constraints.new(kind)
        copy.target, copy.subtarget, copy.influence = rig, target, 0.5
    path = os.path.join(tmp, "left.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    kinds = Counter(node.type for node in ptk.MaText.load(path).nodes.values())
    check("what follows a bone under one whose constraint is baked is live still", kinds["pointConstraint"] == 1, kinds["pointConstraint"])

    # Bug, fixed 2026-12-25: a constraint a person gave a bone in its own space, or its
    # armature's, was baked at home where the joints stand at the root of the Maya scene: the
    # armature that holds those is no node of the file, and it was read as one.
    HELD, FRAMES = dict.fromkeys(("bone:a_mid", "bone:a_tip")), (1, 7, 12, 24)
    path = os.path.join(tmp, "rooted.ma")
    joints = [("a_top", None, (3.0, 5.0, 1.0)), ("a_mid", "a_top", (4.0, 0.0, 0.0)), ("a_tip", "a_mid", (3.0, 1.0, 0.0))]
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
        for name, above, at in joints:
            under = f' -p "{above}"' if above else ""
            file.write(f'createNode joint -n "{name}"{under};\n\tsetAttr ".t" -type "double3" {at[0]} {at[1]} {at[2]} ;\n')
        for name, _above, _at in joints:
            file.write(f'createNode animCurveTA -n "{name}_rz";\n\tsetAttr ".tan" 18;\n\tsetAttr -s 3 ".ktv[0:2]"  1 0 12 40 24 -20;\nconnectAttr "{name}_rz.o" "{name}.rz";\n')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    rig = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
    for name, space in (("a_mid", "LOCAL"), ("a_tip", "POSE")):
        copy = rig.pose.bones[name].constraints.new("COPY_ROTATION")
        copy.target, copy.subtarget, copy.owner_space, copy.target_space, copy.mix_mode = rig, "a_top", space, space, "ADD"
    truth, was = stands(), said()
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"rooted_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        places, text = filed(path)
        off = {at: round((point - truth[at].translation).length, 4) for at, (point, _axes) in places.items() if (point - truth[at].translation).length > 1e-5}
        stacks = sorted(node.name for node in text.nodes.values() if ptk.MaEval.STACK in node.added)
        check(f"{trip} trip: a bone's own space under joints at the scene's root is live at home", stacks == ["a_mid_constraints1", "a_tip_constraints1"], stacks)
        check(f"{trip} trip: and plays there as in Blender", off == {}, off)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        check(f"{trip} trip: and is Blender's own again", said() == was, (was, said()))
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'PASS' if not failed else 'FAIL'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
