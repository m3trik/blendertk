# coding=utf-8
"""The size a constraint hands on, there and back twice: in a scene where nothing is scaled at
the time, what a target is scaled to later still reaches what is constrained to it, in Maya's file
and back in Blender. A Copy Transforms is a parent and a scale constraint of one weight, a whole
Child Of a matrix on the offset parent matrix, one that takes no size a parent constraint; each
comes home as it was set, and no object beside it.

Run: blender -b --factory-startup --python blendertk/tests/test_size_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_size_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    COPY, CHILD = "COPY_TRANSFORMS", "CHILD_OF"
    STILL = {f"use_scale_{axis}": False for axis in "xyz"}
    PAIR, MATRIX, OWN, PARENT = {"parentConstraint", "scaleConstraint"}, {"matrix"}, {"expression"}, {"parentConstraint"}
    #: ``{what it is on: ([(its type, its settings, what it is off)], the parent, what it is in Maya)}``.
    HELD = {
        "o_all": ([(COPY, {}, "lead")], None, PAIR),
        "u_all": ([(COPY, {}, "lead")], "over", PAIR),
        "o_child": ([(CHILD, {}, "lead")], None, MATRIX),
        "k_child": ([(CHILD, {}, "lead")], None, MATRIX),
        "u_child": ([(CHILD, {}, "lead")], "over", OWN),
        "p_child": ([(CHILD, {}, "bone:ik")], None, MATRIX),
        "o_still": ([(CHILD, STILL, "lead")], None, PARENT),
        "p_still": ([(CHILD, STILL, "bone:ik")], None, PARENT),
        "o_axis": ([(CHILD, {"use_scale_y": False}, "lead")], None, OWN),
        "bone:one": ([(COPY, {}, "bone:fk")], None, PAIR),
        "bone:tip": ([(COPY, {}, "bone:fk_tip")], None, PAIR),
        "bone:two": ([(COPY, {}, "bone:fk"), (COPY, {}, "bone:ik")], None, PAIR),
        "bone:apart": ([(COPY, {}, "lead")], None, OWN),
        "o_over": ([(COPY, {}, "lead")], None, PAIR),
        "bone:over": ([(COPY, {}, "bone:fk"), (COPY, {}, "bone:ik")], None, PAIR),
        "o_grown": ([(COPY, {}, "lead")], None, OWN),
        "bone:kid": ([(CHILD, {}, "bone:ik")], None, OWN),
    }
    #: What is scaled once the trip is over: ``{a target: its size}``, and the switch's turn.
    LATER = {
        "even": ({"lead": (2.0, 2.0, 2.0), "bone:fk": (1.5, 1.5, 1.5), "bone:ik": (0.5, 0.5, 0.5)}, 0.0),
        "uneven": ({"lead": (2.0, 1.5, 3.0), "bone:ik": (0.5, 1.2, 0.7), "bone:fk_tip": (1.3, 0.8, 1.1)}, 1.0),
    }

    def empty(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.parent = parent and bpy.data.objects[parent]
        return obj

    def make():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        lead = empty("lead")
        lead.location, lead.rotation_euler = (2.0, 1.0, 2.0), (0.1, 0.2, 0.7)
        over = empty("over")
        over.location, over.rotation_euler = (0.5, -1.0, 0.0), (0.4, 0.0, 0.3)
        data = bpy.data.armatures.new("rig")
        rig = bpy.data.objects.new("rig", data)
        scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for at, name in enumerate(["fk", "ik", *(name[5:] for name in HELD if name.startswith("bone:") and name != "bone:tip")]):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail, bone.roll = (at, 0, 0), (at + 0.3, 0.2, 1.0), 0.3 * at
        for name, above in (("fk_tip", "fk"), ("tip", "one")):
            bone, root = data.edit_bones.new(name), data.edit_bones[above]
            bone.parent, bone.head, bone.tail = root, root.tail, root.tail + Vector((0.1, 0.4, 0.8))
        bpy.ops.object.mode_set(mode="OBJECT")
        rig["ikfk"] = 0.0
        for name, turn in (("fk", (0.3, 0.1, 0.0)), ("ik", (0.0, 0.5, 0.2)), ("fk_tip", (0.2, 0.2, 0.6))):
            rig.pose.bones[name].rotation_mode = "XYZ"
            rig.pose.bones[name].rotation_euler = turn
        for at, (name, (made, parent, _node)) in enumerate(HELD.items()):
            if name.startswith("bone:"):
                owner = rig.pose.bones[name[5:]]
            else:
                owner = empty(name, parent)
                owner.location = (at * 0.3, 0.2, 0.5)
            if name in ("o_over", "bone:over", "o_grown"):  # a motion of its own beneath, which plays nothing
                path = "scale" if name == "o_grown" else "location"
                for frame, value in ((1, (1.0, 1.0, 1.5)), (24, (1.2, 0.5, 1.0))):
                    setattr(owner, path, value)
                    owner.keyframe_insert(path, frame=frame)
            if name == "k_child":
                for frame, value in ((1, (0.0, 0.0, 0.5)), (12, (1.0, 1.0, 1.4)), (24, (0.2, 0.5, 0.0))):
                    owner.location = value
                    owner.keyframe_insert("location", frame=frame)
            for kind, settings, off in made:
                con = owner.constraints.new(kind)
                con.target, sub = (rig, off[5:]) if off.startswith("bone:") else (bpy.data.objects[off], "")
                con.subtarget = sub
                for word, value in settings.items():
                    setattr(con, word, value)
            if len(made) > 1:
                fc = con.driver_add("influence")
                read = fc.driver.variables.new()
                read.name, read.targets[0].id, read.targets[0].data_path = "s", rig, '["ikfk"]'
                fc.driver.expression = "s"

    def thing(name):
        if name.startswith("bone:"):
            return next(obj for obj in bpy.data.objects if obj.type == "ARMATURE").pose.bones[name[5:]]
        return bpy.data.objects[name]

    def sized(sizes, turned):
        """Scale what *sizes* names, and set the switch, as a hand does."""
        rig = thing("bone:fk").id_data
        for name, size in sizes.items():
            thing(name).scale = size
        rig["ikfk"] = turned
        rig.update_tag()
        bpy.context.view_layer.update()

    def stands(frame=12):
        bpy.context.scene.frame_set(frame)
        bpy.context.view_layer.update()
        out = {}
        for name in HELD:
            owner = thing(name)
            out[name] = owner.matrix_world.copy() if owner == owner.id_data else owner.id_data.matrix_world @ owner.matrix
        return out

    def later():
        out = {}
        for case, (sizes, turned) in LATER.items():
            sized(sizes, turned)
            out[case] = stands()
            sized({name: (1.0, 1.0, 1.0) for name in sizes}, 0.0)
        return out

    def filed(path):
        """Where the file's own nodes stand each, its targets sized the same, and what moves it."""
        up, out, moved = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0))), {}, {}
        for case, (sizes, turned) in LATER.items():
            text = ptk.MaText.load(path)
            nodes = {node.name: node for node in text.nodes.values()}
            for name, size in sizes.items():
                # a joint's X is its bone's Y, its Y the bone's X (``NodeUtils.JOINT_AXES``); a root object holds the file's unit
                node, size = nodes[name.split(":")[-1]], (size[1], size[0], size[2]) if name.startswith("bone:") else size
                text.put(node, "s", *(a * b for a, b in zip(size, ptk.MaEval(text).three(node, "scale"))))
            text.put(nodes["rig"], "ikfk", turned)
            values = ptk.MaEval(text)
            values.go(12.0)
            out[case] = {}
            for name in HELD:
                node = nodes[name.split(":")[-1]]
                held = values.world(node)
                out[case][name] = up @ Vector(held[12:15]) * 0.01, sorted(Vector(held[at : at + 3]).length * 0.01 for at in (0, 4, 8))
                under = {text.nodes[uid].type for uid in node.children if text.nodes[uid].type.endswith("Constraint")}
                fed = values.source(node, "offsetParentMatrix")
                moved[name] = under | (set() if fed is None else OWN if fed[0].name.startswith(f"{node.name}_constraints") else MATRIX)
        return out, moved

    def said():
        out = {}
        for name in HELD:
            owner = thing(name)
            root = "" if owner == owner.id_data else f"{owner.path_from_id()}."
            keyed = {(fc.data_path[len(root) :], fc.array_index): len(fc.keyframe_points) for fc in AnimUtils.get_fcurves([owner.id_data]) if fc.data_path in (f"{root}location", f"{root}scale")}
            held = [(con.type, con.name, con.target.name, con.subtarget, [getattr(con, f"use_scale_{axis}", None) for axis in "xyz"]) for con in owner.constraints]
            out[name] = held, keyed if name in ("o_over", "bone:over", "o_grown", "k_child") else {}
        return out

    make()
    bpy.context.scene.frame_set(1)  # a Child Of sets its own inverse the first time it is solved
    made = os.path.join(tmp, "made.blend")
    bpy.ops.wm.save_as_mainfile(filepath=made)
    bpy.ops.wm.open_mainfile(filepath=made)
    truth, sizes, was, objects = stands(), later(), said(), sorted(obj.name for obj in bpy.data.objects)
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        places, moved = filed(path)
        for case, held in places.items():
            off = {}
            for name, (point, lengths) in held.items():
                if STILL in (settings for _kind, settings, _off in HELD[name][0]):
                    continue  # Maya sizes what a parent constraint is off by, Blender does not: a known issue
                want = sizes[case][name]
                far = (point - want.translation).length
                far = ptk.RigVerify.worst((far, *(abs(a - b) for a, b in zip(lengths, sorted(want.col[at].to_3d().length for at in range(3))))))
                if far > 2e-3:
                    off[name] = round(far, 4)
            check(f"{trip} trip: sized {case} in the file, each stands as in Blender", off == {}, off)
        wrong = {name: moved[name] for name, held in HELD.items() if moved[name] != held[2]}
        check(f"{trip} trip: each is what Maya has for it", wrong == {}, wrong)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        for case, want in {"unsized": truth, **sizes}.items():
            here = stands() if case == "unsized" else later()[case]
            off = {name: round(ptk.RigVerify.worst((here[name].col[at] - want[name].col[at]).length for at in range(4)), 4) for name in HELD}
            off = {name: far for name, far in off.items() if far > 2e-3}
            check(f"{trip} trip: {case} back in Blender, each stands as it did", off == {}, off)
        now = said()
        check(f"{trip} trip: each constraint is as it was set", now == was, {name: (was[name], now[name]) for name in HELD if was[name] != now[name]})
        beside = set(obj.name for obj in bpy.data.objects) ^ set(objects)
        check(f"{trip} trip: and no object is there beside them", not beside, beside)

    # Bugs, fixed 2026-12-23: a size below zero mirrors what it is on and all under it, and a turn
    # given to such a bone or object was up to 180 degrees off, and came baked.
    MIRRORS = {"mx": (-1.0, 1.0, 1.0), "my": (1.5, -1.5, 1.5), "mz": (1.0, 1.0, -1.0), "mall": (-1.0, -1.0, -1.0)}
    baked, inner = [], ptk.RigTransfer.apply.__func__

    def told(cls, *args, **kwargs):
        done = inner(cls, *args, **kwargs)
        baked.extend((done or {}).get("baked") or [])
        return done

    def halves():
        """An armature mirrored by its object, one by its root bone, and objects mirrored, each
        with what hangs in it, what it holds and what turns it."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        lead = empty("lead")
        for frame, turn in ((1, (0.1, 0.2, 0.0)), (24, (0.6, -0.3, 0.9))):
            lead.rotation_euler = turn
            lead.keyframe_insert("rotation_euler", frame=frame)
        for at, (name, size) in enumerate(MIRRORS.items()):
            for by in ("object", "bone"):
                data = bpy.data.armatures.new(f"{name}_{by}")
                rig = bpy.data.objects.new(data.name, data)
                scene.collection.objects.link(rig)
                rig.location, rig.rotation_euler = (4 * at, 3 * (by == "bone"), 0), (0.2, 0.3, 0.1)
                bpy.context.view_layer.objects.active = rig
                bpy.ops.object.mode_set(mode="EDIT")
                above = None
                for part, head in zip("abcde", ((0, 0, 0), (1, 0, 0.2), (2, 0, 0), (3, 0, 0), (4, 0, 0))):
                    bone = data.edit_bones.new(f"{rig.name}_{part}")
                    bone.head, bone.tail, bone.parent = head, (head[0] + 0.9, 0, 0.1), above if part not in "de" else None
                    above = bone
                bpy.ops.object.mode_set(mode="OBJECT")
                (rig if by == "object" else rig.pose.bones[f"{rig.name}_a"]).scale = size
                for part, turn in (("a", (0.3, 0.5, 0.2)), ("b", (0.6, 0.0, 0.4))):
                    bone = rig.pose.bones[f"{rig.name}_{part}"]
                    bone.rotation_mode = "XYZ"
                    for frame, share in ((1, 0.1), (24, 1.0)):
                        bone.rotation_euler = [share * v for v in turn]
                        bone.keyframe_insert("rotation_euler", frame=frame)
                for part in "cd":  # a root bone's, whose armature Blender takes for no space, and one under others
                    con = rig.pose.bones[f"{rig.name}_{part}"].constraints.new("COPY_ROTATION")
                    con.target = lead
                con = rig.pose.bones[f"{rig.name}_e"].constraints.new("COPY_ROTATION")  # one that reads no world
                con.target, con.subtarget, con.owner_space, con.target_space = rig, f"{rig.name}_b", "LOCAL", "LOCAL"
                held = empty(f"{rig.name}_held")
                held.location = (4 * at, 3, 1)
                con = held.constraints.new("CHILD_OF")
                con.target, con.subtarget = rig, f"{rig.name}_b"
            box, kid = empty(name), empty(f"{name}_kid", name)
            box.location, box.scale, kid.location, kid.rotation_euler = (4 * at, -3, 0), size, (0, 1, 0.5), (0.1, 0.5, 0.0)
            con = box.constraints.new("COPY_ROTATION")
            con.target = lead
        bpy.context.view_layer.update()

    def placed():
        """``{frame: {each object and bone that is one of the scene's: its world}}``."""
        out = {}
        for frame in (1, 9, 24):
            bpy.context.scene.frame_set(frame)
            bpy.context.view_layer.update()
            rigs = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
            out[frame] = {obj.name: obj.matrix_world.copy() for obj in bpy.data.objects if obj.type == "EMPTY"}
            out[frame].update({bone.name: rig.matrix_world @ bone.matrix for rig in rigs for bone in rig.pose.bones})
        return out

    def filed_as(path, wanted):
        """How far each stands in the file from where *wanted* has it, its axes with it: a joint's
        X is its bone's Y, its Y the bone's X, its Z turned over (``NodeUtils.JOINT_AXES``)."""
        up, joint = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1))), Matrix(((0, 1, 0, 0), (1, 0, 0, 0), (0, 0, -1, 0), (0, 0, 0, 1)))
        text = ptk.MaText.load(path)
        values, nodes, off = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}, {}
        for frame, held in wanted.items():
            values.go(float(frame))
            for name, want in held.items():
                rows, node = values.world(nodes[name]), nodes[name]
                here = up @ Matrix([rows[at : at + 4] for at in range(0, 16, 4)]).transposed()
                here.translation *= 0.01
                want = want @ joint if node.type == "joint" else want
                by = max((here.col[at].to_3d() * 0.01 - want.col[at].to_3d()).length for at in range(3))
                far = max(by, (here.translation - want.translation).length)
                if far > 2e-3:
                    off[name] = max(round(far, 4), off.get(name, 0.0))
        return off

    halves()
    ptk.RigTransfer.apply = classmethod(told)
    truth, was = placed(), {held.name: held.scale.copy() for held in bpy.data.objects}
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"mirrored_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        off = filed_as(path, truth)
        check(f"{trip} trip: what is mirrored stands in the file as in Blender, all under it too", off == {}, off)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        here = placed()
        off = {name: far for name in truth[1] for far in [round(max((here[frame][name].col[at] - truth[frame][name].col[at]).length for frame in truth for at in range(4)), 4)] if far > 2e-3}
        check(f"{trip} trip: and back in Blender", off == {}, off)
        sizes = {name: tuple(round(v, 4) for v in bpy.data.objects[name].scale) for name in MIRRORS}
        check(f"{trip} trip: each at its own size", sizes == MIRRORS, sizes)
        check(f"{trip} trip: and nothing was baked", not baked, baked)
        baked.clear()
except Exception:
    lines.append("FAIL error\n" + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True) if not os.environ.get("BTK_KEEP") else shutil.copytree(tmp, os.environ["BTK_KEEP"], dirs_exist_ok=True)

failed = [line for line in lines if line.startswith("FAIL")]
print("\n".join(lines))
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - len(failed)}/{len(lines)})")
sys.exit(1 if failed else 0)
