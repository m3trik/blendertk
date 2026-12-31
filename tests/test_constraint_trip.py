# coding=utf-8
"""The constraints a person adds in Blender every day, there and back twice, on objects and on
bones: over keys of the owner's own, under a parent that turns, and over nothing. Each is the
constraint Maya has for it where one plays alike, else its own math; each comes home as it was
set, its owner's keys and its bone's rest with it, and no object beside it.

Run: blender -b --factory-startup --python blendertk/tests/test_constraint_trip.py
"""

import math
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


tmp = tempfile.mkdtemp(prefix="btk_constraint_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_graph_stacks import StackProgram

    FRAMES = (1, 7, 12, 18, 24)
    STACK, PAIR = "expression", {"parentConstraint", "scaleConstraint"}
    LOCAL = {"owner_space": "LOCAL", "target_space": "LOCAL"}
    #: What Maya has for each on an object that has keys of its own and a parent that turns.
    KINDS = {
        "loc": ("COPY_LOCATION", {}, "pointConstraint"),
        "rot": ("COPY_ROTATION", {}, "orientConstraint"),
        "size": ("COPY_SCALE", {}, "scaleConstraint"),
        "all": ("COPY_TRANSFORMS", {}, PAIR),
        "child": ("CHILD_OF", {}, STACK),
        "track": ("TRACK_TO", {}, "aimConstraint"),
        "damp": ("DAMPED_TRACK", {}, STACK),
        "lock": ("LOCKED_TRACK", {}, STACK),
        "part": ("COPY_ROTATION", {"influence": 0.4}, "orientConstraint"),
        "local": ("COPY_ROTATION", LOCAL, STACK),
        "one": ("COPY_LOCATION", {"use_y": False, "use_z": False}, "pointConstraint"),
        "arm": ("ARMATURE", {}, "matrix"),
    }
    #: ``{what it is on: (its type, its settings, the Maya node it is, what it is off, has keys, its parent)}``.
    HELD = {f"o_{name}": (kind, said, node, "lead", True, None if name == "one" else "over") for name, (kind, said, node) in KINDS.items()}
    HELD["still_child"] = ("CHILD_OF", {}, "matrix", "even", False, None)
    HELD["still_place"] = ("CHILD_OF", {f"use_scale_{axis}": False for axis in "xyz"}, "parentConstraint", "even", False, None)
    HELD["still_damp"] = ("DAMPED_TRACK", {}, "aimConstraint", "lead", False, "over")
    HELD["still_track"] = ("TRACK_TO", {}, "aimConstraint", "lead", False, None)
    HELD["ridden_child"] = ("CHILD_OF", {}, STACK, "even", False, "over")
    # Bugs, fixed 2026-12-23: an up its target's own Z tells was played as the world's; axes copied by
    # an order of their own as if by the owner's.
    HELD["o_target_up"] = ("TRACK_TO", {"use_target_z": True}, "aimConstraint", "lead", False, None)
    HELD["o_bone_up"] = ("TRACK_TO", {"use_target_z": True}, "aimConstraint", "bone:b_loc", False, None)
    HELD["o_ordered"] = ("COPY_ROTATION", {"euler_order": "ZXY", "use_x": False}, STACK, "lead", True, "over")
    BONES = {name: KINDS[name] for name in ("loc", "rot", "size", "all", "child", "track", "damp", "lock", "arm")}
    BONES["size"] = ("COPY_SCALE", {}, STACK)  # a joint's axes are not its bone's
    BONES["all"] = ("COPY_TRANSFORMS", {}, STACK)
    HELD.update({f"bone:b_{name}": (kind, said, node, "lead", True, None) for name, (kind, said, node) in BONES.items()})
    HELD["bone:follow"] = ("COPY_ROTATION", {}, "orientConstraint", "bone:b_loc", True, None)
    HELD["bone:follow_local"] = ("COPY_ROTATION", LOCAL, None, "bone:b_loc", True, None)
    # Bug, fixed 2026-12-23: a bone joined to its parent keeps its place whatever is copied onto
    # it, and was sent to where it copied from.
    JOINED, TURN_PAIR = ("bone:joined", "bone:joined_two", "bone:joined_child"), {"orientConstraint", "scaleConstraint"}
    HELD.update({name: ("COPY_TRANSFORMS", {}, TURN_PAIR, "bone:b_loc", True, None) for name in JOINED[:2]})
    HELD["bone:joined_child"] = ("CHILD_OF", {}, STACK, "lead", True, None)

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
        for name, size in (("lead", (1.2, 0.9, 1.1)), ("even", (1.0, 1.0, 1.0))):
            lead = empty(name)
            keyed(lead, "location", (2.0, 1.0, 2.0), (-1.0, 2.5, 0.5), (1.0, -2.0, 1.5))
            keyed(lead, "rotation_euler", (0.1, 0.2, 0.0), (0.9, 0.3, 0.5), (0.4, 0.9, 1.0))
            lead.scale = size
        over = empty("over")
        keyed(over, "location", (0.0, 0.0, 0.0), (0.5, 0.5, 0.5), (0.0, 1.0, 0.0))
        keyed(over, "rotation_euler", (0.2, 0.4, 0.3), (0.8, 0.1, 0.3), (0.2, 0.9, 1.0))
        over.scale = (1.5, 1.5, 1.5)
        data = bpy.data.armatures.new("rig")
        rig = bpy.data.objects.new("rig", data)
        scene.collection.objects.link(rig)
        rig.location = (0.5, 0.0, 0.0)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for at, name in enumerate(["root", *(name[5:] for name in HELD if name.startswith("bone:"))]):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail, bone.roll = (at, 0, 0), (at + 0.3, 0.2, 1.0), 0.3 * at
            if at:
                bone.parent, bone.use_connect = data.edit_bones["root"], f"bone:{name}" in JOINED
        # Bug, fixed 2026-12-23: one that only stands at its parent's tail came home joined to it, and
        # a hand could move it no more.
        touching = data.edit_bones.new("touching")
        touching.parent, touching.head, touching.tail = data.edit_bones["root"], data.edit_bones["root"].tail, (0.4, 0.2, 1.7)
        bpy.ops.object.mode_set(mode="OBJECT")
        for at, pose in enumerate(rig.pose.bones):
            pose.rotation_mode = "XYZ"
            keyed(pose, "rotation_euler", (0.0, 0.03 * at, 0.0), (0.4, 0.1, 0.2), (0.1, 0.0, 0.5))
        for at, (name, (kind, settings, _node, off, has, parent)) in enumerate(HELD.items()):
            if name.startswith("bone:"):
                owner = rig.pose.bones[name[5:]]
            else:
                owner = empty(name, over if parent else None)
                owner.location = (at * 0.3, 0.2, 0.5)
                if has:
                    keyed(owner, "location", (at * 0.3, 0.0, 0.5), (at * 0.3 + 1.0, 1.0, 1.4), (at * 0.3, 0.5, 0.0))
                    keyed(owner, "rotation_euler", (0.0, 0.0, 0.0), (0.3, 0.6, 0.2), (0.8, 0.1, 0.4))
            con = owner.constraints.new(kind)
            if kind == "ARMATURE":
                held = con.targets.new()
                held.target, held.subtarget, held.weight = rig, "root", 1.0
            elif off.startswith("bone:"):
                con.target, con.subtarget = rig, off[5:]
            else:
                con.target = bpy.data.objects[off]
            for word, value in settings.items():
                setattr(con, word, value)
        con = rig.pose.bones["joined_two"].constraints.new("COPY_TRANSFORMS")  # a switch halfway between two chains
        con.target, con.subtarget, con.influence = rig, "follow", 0.4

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
        """Where the file's own nodes stand each, and the kinds that move it."""
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}
        out, up = {}, Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))
        for frame in FRAMES:
            values.go(float(frame))
            for name in HELD:
                held = values.world(nodes[name.split(":")[-1]])
                out[name, frame] = up @ Vector(held[12:15]) * 0.01, [up @ Vector(held[at : at + 3]) for at in (0, 4, 8)]
        moved = {}
        for name in HELD:
            node = nodes[name.split(":")[-1]]
            under = {text.nodes[uid].type for uid in node.children if text.nodes[uid].type.endswith("Constraint")}
            fed = values.source(node, "offsetParentMatrix")
            moved[name] = under | (set() if fed is None else {STACK} if fed[0].name.startswith(f"{node.name}_constraints") else {"matrix"})
        return out, moved

    def said():
        """``{owner: [(a constraint's type, name, settings, target)]}`` as it stands."""
        out = {}
        for name in HELD:
            out[name] = []
            for con in owner_of(name).constraints:
                settings = {
                    word: [round(v, 4) + 0.0 for v in value] if isinstance(value, list) else round(value, 4) if isinstance(value, float) else value
                    for word, value in StackProgram.settings(con).items()
                }
                target = getattr(con, "target", None)
                out[name].append((con.type, con.name, settings, round(con.influence, 5), target and target.name, getattr(con, "subtarget", "")))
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

    def rests():
        rig = owner_of("bone:b_loc").id_data
        return {bone.name: [bone.use_connect, *(round(v, 3) + 0.0 for row in rig.matrix_world @ bone.matrix_local for v in row)] for bone in rig.data.bones}

    def differ(was, now):
        return {name: (was[name], now.get(name)) for name in was if was[name] != now.get(name)}

    make()
    bpy.context.scene.frame_set(1)  # a Child Of sets its own inverse the first time it is solved
    made = os.path.join(tmp, "made.blend")
    bpy.ops.wm.save_as_mainfile(filepath=made)
    bpy.ops.wm.open_mainfile(filepath=made)
    truth, was, had, rested, objects = stands(), said(), keys(), rests(), sorted(obj.name for obj in bpy.data.objects)
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        places, moved = filed(path)
        off = {}
        for (name, frame), (point, axes) in places.items():
            want = truth[name, frame]
            far = (point - want.translation).length
            if not name.startswith("bone:"):  # a joint's axes are its own
                far = ptk.RigVerify.worst((far, *((a * 0.01 - want.col[at].to_3d()).length for at, a in enumerate(axes))))
            if far > 2e-3:
                off[name] = max(off.get(name, 0.0), round(far, 4))
        check(f"{trip} trip: the file's nodes stand each where Blender's constraints do, at every frame", off == {}, off)
        wrong = {name: moved[name] for name, held in HELD.items() if held[2] and moved[name] != (held[2] if isinstance(held[2], set) else {held[2]})}
        check(f"{trip} trip: each is the constraint Maya has for it, or its own math", wrong == {}, wrong)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = {}
        for (name, frame), here in stands().items():
            far = ptk.RigVerify.worst((here.col[at].to_3d() - truth[name, frame].col[at].to_3d()).length for at in range(4))
            if far > 2e-3:
                off[name] = max(off.get(name, 0.0), round(far, 4))
        check(f"{trip} trip: and stand so back in Blender", off == {}, off)
        check(f"{trip} trip: each constraint is as it was set", said() == was, differ(was, said()))
        # Bug/Fixed 2026-12-22: under a constraint they came home a key a frame.
        check(f"{trip} trip: each owner's own keys are its own still", keys() == had, differ(had, keys()))
        # Bug/Fixed 2026-12-22: a joint no skin binds said no rest, and its bone took where it stood.
        check(f"{trip} trip: each bone rests where it did", rests() == rested, differ(rested, rests()))
        now = sorted(obj.name for obj in bpy.data.objects)
        check(f"{trip} trip: and no object is there beside them", now == objects, set(now) ^ set(objects))

    # A constraint's rest: where Maya stands its node with its weights off. Blender holds it as
    # the node's own channels, but where those are a hand's, added to where the constraint puts
    # it: there it rides by Maya's name.
    # Bug/Fixed 2026-12-22: one of those came home as where its node played (0.001 to 0.003 cm
    # and 0.01 degrees off down a hose's tweak groups; anywhere, where it was made elsewhere).
    text = ptk.MaText.new()
    lead = text.make("transform", "lead", None, 'setAttr ".t" -type "double3" 3 1 2', 'setAttr ".r" -type "double3" 10 20 30')
    group = text.make("transform", "group", None, 'setAttr ".t" -type "double3" 0 5 0', 'setAttr ".r" -type "double3" 0 40 0')
    held = {name: text.make("transform", name, above, 'setAttr ".t" -type "double3" 1 2 3') for name, above in (("top", None), ("low", group), ("placed", group), ("still", group), ("sized", group))}
    # Bug/Fixed 2026-12-26: an aim with an offset or an up object said where it aimed as its rest.
    aims = {name: text.make("transform", name, group, 'setAttr ".t" -type "double3" 4 -2 1') for name in ("aims", "turns", "goes", "ups")}
    channels = {"placed": ["translate"], "sized": ["scale"]}
    ids = {name: f"/group/{name}" if name != "top" else "/top" for name in held}
    builder = ptk.MaRigBuilder(text)
    built = builder.build(
        {
            "version": 1, "source": {"host": "maya", "up_axis": "y", "linear_unit": "cm", "angular_unit": "deg", "fps": 24},
            "nodes": [{"id": i} for i in ("/lead", "/group", *ids.values())],
            "records": [
                {"id": f"r_{name}", "shape": "transform", "op": "blend", "target": {"id": ids[name], "channels": channels.get(name, ["translate", "rotate"])},
                 "sources": [{"id": "/lead", "role": "space", "weight": 1.0}], "params": {"maintain_offset": True}}
                for name in held
            ]
            + [
                {"id": f"r_{name}", "shape": "transform", "op": "aim", "target": {"id": f"/group/{name}", "channels": ["rotate"]},
                 "sources": [{"id": "/lead", "role": "target", "weight": 1.0 if name != "goes" else {"keys": {"times": [1.0, 10.0], "values": [1.0, 0.0], "in": [[-3.0, 0.0], [-3.0, 0.0]], "out": [[3.0, 0.0], [3.0, 0.0]], "interpolation": ["linear", "linear"]}}}, *([{"id": "/top", "role": "up"}] if name == "ups" else [])],
                 "params": {"aim_axis": [0.0, 0.0, 1.0], "up_axis": [0.0, 1.0, 0.0], "up_ref": {"kind": "object", "role": "up"} if name == "ups" else {"kind": "axis", "vector": [0.0, 1.0, 0.0]}, **({} if name == "aims" else {"offset": {"rotate": [10.0, 25.0, -5.0]}})}}
                for name in aims
            ],
        },
        list(text.nodes.values()),
        landing=ptk.RigLanding(None, landed={f"/group/{name}": {} for name in aims}),  # stood where they aim by the file alone
    )["built"]  # fmt: skip
    for node in [n for n in text.nodes.values() if n.type.endswith("Constraint") and not n.name.startswith("still")]:
        if node.type == "scaleConstraint":
            text.put(node, "restScale", 2.0, 3.0, 4.0, kind="double3")
            continue
        if node.type != "aimConstraint":
            text.put(node, "rst", 7.0, 8.0, 9.0, kind="double3")
        if node.type != "pointConstraint":
            text.put(node, "rsrr", 15.0, 25.0, 35.0, kind="double3")

    def rest_of(path):
        values = ptk.MaEval(ptk.MaText.load(path))
        found = {n.name.partition("_")[0]: n for n in values.scene.nodes.values() if n.type.endswith("Constraint")}
        given = sorted(name for n in values.scene.nodes.values() if n.type == "transform" for name in n.added if name.startswith("rest"))
        return {
            name: tuple(round(v, 3) + 0.0 for v in values.three(n, "restScale")) if n.type == "scaleConstraint" else tuple(round(v, 3) + 0.0 for v in (*(values.three(n, "restTranslate") if n.type != "aimConstraint" else ()), *(map(math.degrees, values.three(n, "restRotate")) if n.type != "pointConstraint" else ())))
            for name, n in found.items()
        }, given

    path = os.path.join(tmp, "rests.ma")
    text.write(path)
    want, _given = rest_of(path)
    check("the rests are the ones set", len(built) == 9 and {want[name] for name in aims} == {(15.0, 25.0, 35.0)} and want["sized"] == (2.0, 3.0, 4.0) and want["low"] == want["top"] == (7.0, 8.0, 9.0, 15.0, 25.0, 35.0) and want["placed"] == (7.0, 8.0, 9.0), (built, want))
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        marked = sorted(obj.name for obj in bpy.data.objects if any(name in obj.keys() for name in ptk.MaNodes.RESTED))
        path = os.path.join(tmp, f"rests_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        now, given = rest_of(path)
        check(f"{trip} trip: each constraint's rest is as it was, none said on a node", now == want and given == [], (differ(want, now), given))
        check(f"{trip} trip: only one its node's own channels cannot hold rides by name", marked == ["low", "placed"], marked)
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
