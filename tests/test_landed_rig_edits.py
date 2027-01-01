# coding=utf-8
"""What a person does to a rig that landed, and the rig still a rig: its bones and objects renamed,
all of it put under a group that is turned, sized, or hidden at no size and brought back, its main
control sized, a control moved, the whole linked and overridden, and each taken back. A rig built
right at the frame, the size and the names it landed with, and there alone, passes every trip.

``ma_landed_edits`` was written by real Maya (``pythontk/tests/fixtures``), and its truth is where
real Maya stands every node after the same edit. ``humanik_walk`` is held to where it landed, moved
as the edit moves it: Maya moves a character so (measured). A scene is those, and a row of
:data:`SCENES`.

Run: blender -b --factory-startup --python blendertk/tests/test_landed_rig_edits.py [-- <scene> ...]
"""

import contextlib
import ctypes
import gzip
import json
import math
import os
import re
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))
FIXTURES = os.path.join(ROOT, "pythontk", "tests", "fixtures")

#: The edits of a control's own size, by the control: alone, and with it turned.
SIZED_BY_HAND = {"control sized": "main_ctl", "control sized and turned": "main_ctl"}
#: Each scene, and the edits its truth holds what real Maya makes of, beside those of all of it, each
#: by the node a person edits, or by how many times its size each bone is given by hand.
SCENES = {
    # A limb of three bones on a goal under a control, and a group that goes from a
    # joint of it to a node of the scene's, each held off by what it was.
    "ma_landed_edits": {"control sized": "main_ctl", "goal's control moved": "foot_ctl_zero", "hip moved": "hip"},
    # A character: its skeleton solved from its control rig, and the controls drawn on it.
    "humanik_walk": None,
    # A limb of joints under a control, turned by keys: each sets the size of the joint it hangs
    # from aside, and takes the control's all the same.
    "ma_limb_keyed": SIZED_BY_HAND,
    # One that stretches to its goal, and one whose knee has a size of its own.
    "ma_limb_stretched": SIZED_BY_HAND,
    # Chains with sizes of their own and joints that take them (the switch off): one whose size
    # comes from a joint of its own solve, and one from a joint of the chain before it.
    "ma_limb_chains": SIZED_BY_HAND,
    # Limbs of two and three bones nothing sizes, one held within limits (solved on a twin).
    "ma_limb_by_hand": {
        "control sized": "main_ctl",
        "bones sized": {"arm0": 1.4, "arm1": 0.75, "held0": 1.3, "held1": 0.8, "leg0": 1.25, "leg1": 1.25, "leg2": 1.25},
        # Longer than the one before it by more than the goal is near: that one leans back from the goal.
        "forearms sized": {"arm0": 0.45, "arm1": 1.7},
        # Bug, fixed 2026-12-31: what holds a limb's plane looked at its goal in the world, which a mirror turns over.
        "control mirrored": "main_ctl",
        "control sized unevenly": "main_ctl",
    },
}
#: The scenes whose constraints mix turns no stack of copies does: each group of theirs turned by
#: hand, and all of it under one that is, held to what Maya's own evaluator (``ptk.MaEval``)
#: makes of the file with the same turn.
MEANS = ("ma_many_turns", "ma_turns", "ma_angles", "ma_leaning")
#: What stands elsewhere there, by design: between two turns the file never has more than half a
#: turn apart, two plain copies go the short way, by hand past that too.
SHORT_WAY = {("ma_turns", "up0_1"): {"held_1"}}
#: Those with a driver that reads a bone's own channel by its path, which Blender leaves with the old
#: name (:func:`dead`): it holds what it read last, so neither is held to being renamed.
READ_BY_NAME = ("ma_limb_keyed", "ma_limb_stretched", "ma_limb_chains")
#: The bones an IK holds, itself or as their twins: a limb that landed as keys passes each edit of what it hangs from too.
SOLVED = {"ma_limb_stretched": ("knee",), "ma_limb_chains": ("c", "x1", "y2"), "ma_limb_by_hand": ("arm1", "leg2", "held1", "curl2")}
lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_landed_edits_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Euler, Matrix, Vector

    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils
    from blendertk.rig_utils._rig_root import RigRoot
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    #: The group a person puts the whole under: Maya's, as Blender holds it.
    UP = Matrix.Rotation(1.5707963267948966, 4, "X") @ Matrix.Scale(0.01, 4)
    TURNED = UP @ Matrix.Translation((30.0, 12.0, -8.0)) @ Euler([a * 0.017453292519943295 for a in (25.0, 40.0, -15.0)]).to_matrix().to_4x4() @ UP.inverted()
    SIZED = Matrix.Scale(2.0, 4)

    @contextlib.contextmanager
    def console_lines():
        """What Blender itself tells the console meanwhile, line by line, filled in once it is over."""
        out, flushed = [], (ctypes.cdll.ucrtbase if os.name == "nt" else ctypes.CDLL(None)).fflush
        sys.stdout.flush()
        flushed(None)
        console = os.dup(1)
        with tempfile.TemporaryFile() as held:
            os.dup2(held.fileno(), 1)
            try:
                yield out
            finally:
                sys.stdout.flush()
                flushed(None)
                os.dup2(console, 1)
                os.close(console)
                held.seek(0)
                out += held.read().decode("utf-8", "replace").splitlines()

    def persons(objects=None):
        return [obj for obj in (bpy.data.objects if objects is None else objects) if not obj.get("rig_graph")]

    def stands(frames, objects=None):
        """``{(frame, node): its world matrix}`` of each object and bone, by the name it landed with."""
        out = {}
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in persons(objects):
                live = obj.evaluated_get(graph)
                if "landed" in obj:
                    out[frame, obj["landed"]] = live.matrix_world.copy()
                for bone in live.pose.bones if obj.type == "ARMATURE" else ():
                    if "landed" in obj.pose.bones[bone.name]:
                        out[frame, obj.pose.bones[bone.name]["landed"]] = live.matrix_world @ bone.matrix
                        if bone.custom_shape_transform is not None:
                            out[frame, f"{obj.pose.bones[bone.name]['landed']} drawn"] = live.matrix_world @ bone.custom_shape_transform.matrix
        return out

    def dead():
        """The drivers Blender plays no more, but those of a bone's own channels: a driver reads one
        before its bone is solved by its path alone, and that Blender leaves with the old name."""
        own = re.compile(r'^pose\.bones\["[^"]*"\]\.(location|rotation_euler|scale)\[\d\]$')
        lost = [(data, fc) for data in bpy.data.objects if data.animation_data for fc in data.animation_data.drivers if not fc.driver.is_valid]
        return [f"{data.name}.{fc.data_path}" for data, fc in lost if not all(own.match(var.targets[0].data_path) for var in fc.driver.variables)]

    def off(got, meant):
        """What does not stand where *meant* has it: a place by a share of the scene's reach, and the axes by theirs."""
        reach = max(matrix.translation.length for matrix in meant.values()) or 1.0
        out = {}
        for (frame, node), want in meant.items():
            now = got.get((frame, node))
            if now is None:
                out[node] = "gone"
                continue
            apart = max((now.translation - want.translation).length / reach, *((now.col[i].xyz - want.col[i].xyz).length / max(want.col[i].xyz.length, 1e-9) for i in range(3)))
            if apart > 2e-3:
                out[node] = max(out.get(node, 0.0), round(apart, 4))
        return out

    def grouped(objects, matrix):
        """What a person does with Empty and Ctrl+P, all of *objects* that hangs under nothing under it."""
        group = bpy.data.objects.new("persons_group", None)
        bpy.context.scene.collection.objects.link(group)
        for obj in objects:
            if obj.parent is None:
                obj.parent, obj.matrix_parent_inverse = group, Matrix.Identity(4)
        group.matrix_world = matrix
        return group

    def renamed():
        for obj in list(bpy.data.objects):
            for bone in list(obj.data.bones) if obj.type == "ARMATURE" else ():
                bone.name = f"hero_{bone.name}"
            obj.name = f"hero_{obj.name}"

    def told():
        """The rig as the way home reads it, the names a person gave taken off."""
        graph = json.loads(json.dumps(RigGraphExtractor().extract()).replace("hero_", ""))
        return sorted(json.dumps([record.get("target"), record.get("op"), record.get("sources")], sort_keys=True) for record in graph["records"])

    def unpacked(scene):
        path = os.path.join(tmp, f"{scene}.ma")
        with gzip.open(os.path.join(FIXTURES, f"{scene}.ma.gz"), "rb") as packed, open(path, "wb") as plainly:
            shutil.copyfileobj(packed, plainly)
        return path

    def land(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        for obj in persons():
            # The root stands for the file's world, and is no node of it; a bone's shape stands nowhere
            # (it is kept out of the view layer), and is held where the bone draws it.
            if RigRoot.is_root(obj) or obj.name not in bpy.context.view_layer.objects:
                continue
            obj["landed"] = obj.name
            for bone in obj.pose.bones if obj.type == "ARMATURE" else ():
                bone["landed"] = bone.name

    def in_maya(path, frames, turned=None, by=(0.0, 0.0, 0.0)):
        """``{(frame, node): its world matrix}`` as Maya's evaluator has it of the file *path*, its
        group *turned* given the turn *by*, or all of it put under one of that turn."""
        text = ptk.MaText.load(path)
        if turned is not None:
            tops = [text.nodes[uid] for uid in text.roots if text.nodes[uid].type in ("transform", "joint") and not text.nodes[uid].shared]
            group = next((node for node in tops if node.name == turned), None)
            if group is None:
                group = text.make("transform", turned)
                for node in tops:
                    text.restore(node, [group.id])
            text.put(group, "r", *by, kind="double3")
        scene, out = ptk.MaEval(text), {}
        for frame in frames:
            scene.go(frame)
            for node in text.nodes.values():
                if node.type in ("transform", "joint") and not node.shared:
                    out[frame, node.name] = UP @ Matrix([scene.world(node)[at : at + 4] for at in range(0, 16, 4)]).transposed()
        return out

    asked = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [*SCENES, *MEANS]
    for scene in [scene for scene in asked if scene in MEANS]:
        path, frames = unpacked(scene), (1, 5, 10)
        land(path)
        landed = os.path.join(tmp, f"{scene}.blend")
        bpy.ops.wm.save_as_mainfile(filepath=landed)
        base, stood = stands(frames), in_maya(path, frames)
        axes = {node: stood[frame, node].inverted_safe() @ base[frame, node] for frame, node in base if frame == frames[0] and (frame, node) in stood}

        def meant(*turned):
            return {key: held @ axes[key[1]] for key, held in in_maya(path, frames, *turned).items() if key[1] in axes}

        wrong = off(base, meant())
        check(f"{scene}: stands where Maya has it", axes and not wrong, wrong)
        groups = [obj.name for obj in persons() if RigRoot.above(obj) is None and "landed" in obj and obj.type == "EMPTY" and any(child.get("landed") for child in obj.children) and not (obj.animation_data or len(obj.constraints))]
        # Bug, fixed 2026-12-25: a mean of three turns, or of two far ones, was worked out in the world,
        # by where the group its node hangs in stood as the scene landed.
        for name, by in [(name, (30.0, 40.0, 20.0)) for name in groups] + [("persons_group", (30.0, 40.0, 20.0)), ("persons_group", (0.0, 180.0, 0.0))]:
            bpy.ops.wm.open_mainfile(filepath=landed)
            wanted = meant(name, by)
            if name in groups:
                bpy.data.objects[name].matrix_world = wanted[frames[0], name]
            else:
                grouped(persons(), UP @ Euler([math.radians(a) for a in by]).to_matrix().to_4x4() @ UP.inverted())
            short = SHORT_WAY.get((scene, name), ())
            wrong = {node: by_much for node, by_much in off(stands(frames), wanted).items() if node not in short}
            check(f"{scene}: {name} turned by {by}, it stands as Maya's does", not wrong, wrong)

    for scene in [scene for scene in asked if scene not in MEANS]:
        land(unpacked(scene))
        landed, frames = os.path.join(tmp, f"{scene}.blend"), (1, 8, 16, 24)
        bpy.ops.wm.save_as_mainfile(filepath=landed)

        def again():
            bpy.ops.wm.open_mainfile(filepath=landed)

        # Bug, fixed 2026-12-30: what bent a stretched limb read the size of a bone it turned, 11 loops on five bones.
        with console_lines() as out:
            again()
            base = stands(frames)
        loops = [line for line in out if "ependency cycle" in line]
        check(f"{scene}: nothing of it waits on itself", not loops, loops)
        if SCENES.get(scene):
            with gzip.open(os.path.join(FIXTURES, f"{scene}.json.gz"), "rt", encoding="utf-8") as packed:
                truth = json.load(packed)
            #: A bone's axes are its joint's, but where the import points it another way: held as they landed.
            axes = {node: (UP @ Matrix([m[at : at + 4] for at in range(0, 16, 4)]).transposed()).inverted() @ base[int(frame), node] for frame, row in list(truth["landed"].items())[:1] for node, m in row.items()}

            def meant(edit, _matrix=None):
                return {(int(frame), node): UP @ Matrix([m[at : at + 4] for at in range(0, 16, 4)]).transposed() @ axes[node] for frame, row in truth[edit].items() for node, m in row.items()}
        else:

            def meant(_edit, matrix=Matrix.Identity(4)):
                return {key: matrix @ held for key, held in base.items()}

        wrong = off(base, meant("landed"))
        check(f"{scene}: stands where Maya has it", base and not wrong, wrong)
        keyed = set(SOLVED.get(scene, ())) - {b.name.removesuffix(".ik") for o in persons() if o.type == "ARMATURE" for b in o.pose.bones if any(c.type == "IK" for c in b.constraints)}
        check(f"{scene}: its limbs are solved, not keyed", not keyed, keyed)

        again()
        grouped(persons(), TURNED)
        wrong = off(stands(frames), meant("turned", TURNED))
        # Bug, fixed 2026-12-24: a character's controls were drawn carried twice by a group, off their joints.
        check(f"{scene}: put under a group that is turned, it stands as Maya's does", not wrong, wrong)

        # Bugs, fixed 2026-12-24: how far a chain folds was held to its length at the size it landed at,
        # and a character's limbs reached for effectors told in the world.
        again()
        group = grouped(persons(), SIZED)
        wrong = off(stands(frames), meant("sized", SIZED))
        check(f"{scene}: at twice the size, it stands as Maya's does", not wrong, wrong)
        group.scale = (0.0, 0.0, 0.0)
        stands(frames)
        group.scale = (1.0, 1.0, 1.0)
        wrong = off(stands(frames), base)
        check(f"{scene}: hidden at no size and brought back, it stands where it did", not wrong and not dead(), (wrong, dead()[:4]))

        again()
        bpy.context.preferences.edit.use_global_undo = True
        bpy.ops.ed.undo_push(message="as it landed")
        renamed()
        grouped(persons(), SIZED)
        bpy.ops.ed.undo_push(message="edited")
        stands(frames)
        bpy.ops.ed.undo()
        wrong = off(stands(frames), base)
        check(f"{scene}: undone, it stands where it did", not wrong and not dead(), (wrong, dead()[:4]))

        # Bug, fixed 2026-12-25: no helper could be picked, so a copy of all that is seen read the first's.
        again()
        first = set(bpy.data.objects)
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.duplicate()
        copy = [obj for obj in bpy.data.objects if obj not in first]
        grouped(copy, TURNED)
        wrong = off(stands(frames, copy), {key: TURNED @ held for key, held in base.items()})
        check(f"{scene}: Select All, Shift+D: the copy moves by itself", not wrong, wrong)
        wrong = off(stands(frames, first), base)
        check(f"{scene}: and the first stands where it did", not wrong, wrong)

        again()
        for obj in persons():
            if obj.type == "ARMATURE":
                bpy.ops.object.select_all(action="DESELECT")
                obj.hide_select = obj.hide_viewport = False
                obj.select_set(True)
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.mode_set(mode="POSE")
                bpy.ops.nla.bake(frame_start=1, frame_end=24, only_selected=False, visual_keying=True, clear_constraints=True, use_current_action=True, bake_types={"POSE"})
                bpy.ops.object.mode_set(mode="OBJECT")
        wrong = off(stands(frames), base)
        check(f"{scene}: its bones baked by Blender's own Bake Action, it stands where it did", not wrong, wrong)

        if SCENES.get(scene):
            # Bug, fixed 2026-12-25: a joint took none of the control's size but the first of its limb.
            for edit, node in SCENES[scene].items():
                again()
                bpy.context.scene.frame_set(1)
                if isinstance(node, dict):  # in Pose Mode, S
                    # Bug, fixed 2026-12-30: a limb nothing sized bent by the length its bones landed with,
                    # and one a person sized by hand stood its wrist up to 14 cm off its goal.
                    rig = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
                    for name, size in node.items():
                        rig.pose.bones[name].scale *= size
                    wrong = off(stands(frames), meant(edit))
                    check(f"{scene}: {edit}, it stands as Maya's does", not wrong, wrong)
                    continue
                owner = bpy.data.objects.get(node) or next(bone for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones if bone.name == node)
                stood = meant(edit)[1, node]
                if owner == owner.id_data:
                    owner.matrix_world = stood
                else:
                    owner.matrix = owner.id_data.matrix_world.inverted() @ stood
                wrong = off(stands(frames), meant(edit))
                check(f"{scene}: {edit}, it stands as Maya's does", not wrong, wrong)

        if scene == "humanik_walk":
            # Bugs, fixed 2026-12-26: a character whose reference a person sized kept every joint its size, up
            # to 1 m off, and one whose reference was moved at all had its controls drawn carried by it twice.
            # Maya solves it whole in the reference's frame, at its size, and leaves what holds the skeleton (measured).
            again()
            reference = bpy.data.objects["c_Ctrl_Reference"]
            reference.matrix_world = TURNED @ SIZED @ reference.matrix_world
            solved = {key: TURNED @ SIZED @ held for key, held in base.items() if key[1] not in ("humanik_walk", "body", "c_Reference")}
            for key in [key for key in solved if key[1] == "c_HipsTranslation"]:  # which never turns
                solved[key] = Matrix.Translation(solved[key].translation) @ Matrix.LocRotScale(None, *base[key].decompose()[1:]) @ SIZED
            wrong = off(stands(frames), solved)
            check(f"{scene}: its reference sized and turned, it stands as Maya's does", not wrong, wrong)
            # The one other control Maya lets a person size: what stands where the hips do is sized, and what
            # sits on it stands as far off (Maya 2025, at frame 10, in cm).
            again()
            skeleton, controls = (next(o for o in bpy.data.objects if o.type == "ARMATURE" and name in o.pose.bones) for name in ("c_Hips", "c_Ctrl_Hips"))
            controls.pose.bones["c_Ctrl_Hips"].scale *= 2.0
            bpy.context.scene.frame_set(10)
            wrong = {}
            for name, at, size in (
                ("c_HipsTranslation", (4.564, 98.967, 0.0), 2.0), ("c_Hips", (4.564, 98.967, 0.0), 2.0), ("c_Spine", (4.564, 112.967, 0.0), 1.0),
                ("c_Head", (4.564, 170.967, 0.0), 1.0), ("c_LeftUpLeg", (22.384, 86.427, 0.0), 1.0), ("c_LeftLeg", (15.245, 44.954, 15.591), 1.0),
                ("c_RightLeg", (-11.183, 62.099, 37.655), 1.0), ("c_LeftFoot", (8.867, 7.902, 0.0), 1.0), ("c_RightFoot", (-8.909, 26.387, 18.264), 1.0),
            ):  # fmt: skip
                now = UP.inverted() @ skeleton.matrix_world @ skeleton.pose.bones[name].matrix
                if (now.translation - Vector(at)).length > 0.06 or abs(now.col[0].length - size) > 1e-3:
                    wrong[name] = tuple(round(v, 3) for v in (*now.translation, now.col[0].length))
            check(f"{scene}: its hips' control sized, it stands as Maya's does", not wrong, wrong)

        if scene in READ_BY_NAME:
            continue
        again()
        # Bug, fixed 2026-12-24: a matrix tree read a bone by its name in twelve drivers' paths, which
        # Blender leaves with the old name (a person's prefix, a mirror's side): the rig went on by none.
        was = told()
        renamed()
        wrong = off(stands(frames), base)
        check(f"{scene}: with all renamed, it stands where it did", not wrong and not dead(), (wrong, dead()[:4]))
        now = told()
        check(f"{scene}: and goes home as it did", now == was, [line[:300] for line in {*now} ^ {*was}][:4])

    # Bugs, fixed 2026-12-24: a custom property names a bone by a word, which Blender leaves as it was
    # when the bone is renamed: a link to one was lost, and with it a character, which went home as its
    # parts; so was the joint a node hangs under in Maya.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name in "ab":
        rig.data.edit_bones.new(name).tail = (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    a, b = rig.pose.bones
    rig["to_a"], rig["to_b"] = NodeUtils.link_to(a), NodeUtils.link_to(b.constraints.new("LIMIT_SCALE"))
    held = bpy.data.objects.new("held", None)
    NodeUtils.hang_in_maya(held, rig, "a")
    a.bone.name = "was a"
    b.bone.name = "a"
    a, b = rig.pose.bones
    links = [NodeUtils.linked(rig[name])[1].get("0") for name in ("to_a", "to_b")]
    check("a link to a bone outlives its name, another bone given it too", links == [a, b.constraints[0]] and NodeUtils.maya_parent(held) == (rig, "was a"), (links, NodeUtils.maya_parent(held)))
    del b[NodeUtils.BONE_WORD_PROP]  # now of the name the other is linked by
    rig["to_b"] = NodeUtils.link_to(b)
    check("each bone is linked by a word of its own", [NodeUtils.linked(rig[name])[1].get("0") for name in ("to_a", "to_b")] == [a, b] and not NodeUtils.given_properties([*a.keys(), *b.keys()]), [dict(a), dict(b)])
    # Bug, fixed 2026-12-24: what reads one number of a bone's own (an IK's twin of a joint that is sized)
    # played 0 once the bone was renamed, since Blender keeps the old name in such a path: the limb fell in.
    # Blender 5.3 renames the path too, and the number plays on.
    b.scale[1] = 1.5
    for axis, path in enumerate(("scale[1]", "matrix[1][2]")):
        RigUtils.add_prop_var(held.driver_add("location", axis), "v", rig, f'pose.bones["a"].{path}')
        held.animation_data.drivers[axis].driver.expression = "v"
    bpy.context.scene.collection.objects.link(held)
    seen = []
    for name in ("a", "hero_a", "a"):
        b.bone.name = name
        b.scale[1] += 0.5
        bpy.context.scene.frame_set(bpy.context.scene.frame_current + 1)
        seen.append(tuple(round(value, 4) for value in held.location[:2]))
    check("a number read off a bone holds while the bone has another name, and plays again under its own", seen[0][0] == 2.0 and seen[1][0] in (1.5, 2.5) and seen[2][0] == 3.0 and seen[1][1], seen)
    # Bug, fixed 2026-12-29: an angle an aim leaves its node, which a wire sets, was read on the node
    # itself: Blender works that out before the wire's driver, so it turned as the hand before had it.
    path = os.path.join(tmp, "ma_rides_driven.ma")
    with gzip.open(os.path.join(FIXTURES, "ma_rides_driven.ma.gz"), "rb") as packed, open(path, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    bpy.context.scene.frame_set(8)
    for lead, driven in (("dial", "aims"), ("ctl", "wired")):
        held = [bpy.data.objects[driven].matrix_world.to_quaternion()]
        bpy.data.objects[lead].rotation_euler[0] += math.radians(30.0)
        for _again in range(2):
            bpy.data.objects[lead].update_tag()
            bpy.context.view_layer.update()
            held.append(bpy.data.objects[driven].matrix_world.to_quaternion())
        was, once, twice = held
        turned, late = (math.degrees(one.rotation_difference(once).angle) for one in (was, twice))
        check(f"{driven}: an angle of its own that is driven lands the moment a hand moves what drives it", abs(turned - 30.0) < 0.05 and late < 0.05, (turned, late))
except Exception as e:
    traceback.print_exc()
    check("test raised", False, repr(e))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

passed = sum(1 for line in lines if line.startswith("OK"))
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if lines and passed == len(lines) else 'FAIL'}=== ({passed}/{len(lines)})")
