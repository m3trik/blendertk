# coding=utf-8
"""Blender's Armature constraint, the parent switch of its rigs, there and back twice: a bone and
an object that ride one parent or another as a number says, some of each, or none, over keys of
their own. Maya holds each as the weighted sum of its parents' matrices on its offset parent
matrix, live, with nothing beside it in the outliner; it comes home as the constraint, each
target's weight driven or keyed as it was. A sum a person made in Maya comes as the constraint
too, and one Maya has no nodes for says what of it that is.

Run: blender -b --factory-startup --python blendertk/tests/test_armature_trip.py
"""

import logging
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


tmp = tempfile.mkdtemp(prefix="btk_armature_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix, Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 6, 8, 12, 15, 18, 24)
    TO, SOME, MORE = 'pose.bones["root"]["to"]', 'pose.bones["root"]["some"]', 'pose.bones["root"]["more"]'
    SWITCH = [("rig", name, ("n == %d" % at, {"n": TO})) for at, name in enumerate("abc", 1)]
    MANY = [[f'pose.bones["root"]["m{at}{k}"]' for k in range(9)] for at in range(3)]
    #: ``{owner: (its parent, its targets)}``: each target ``(rig, bone, its weight)``, a number,
    #: ``{frame: weight}`` keys, or ``(what drives it, {variable: property})``.
    HELD = {
        "bone:pick": (None, SWITCH),  # one of three, or none, as Rigify's
        "bone:fade": ("root", [("rig", "a", ("1 - t", {"t": SOME})), ("rig", "b", ("t", {"t": SOME}))]),
        "bone:part": (None, [("rig", "a", 0.3), ("rig", "b", 0.6)]),  # no sum of one: its mean
        "bone:any": ("root", [("rig", "a", ("p", {"p": SOME})), ("rig", "c", ("q", {"q": MORE}))]),  # none at first, then more than one
        "bone:one": (None, [("rig", "c", 1.0)]),
        "bone:none": (None, [("rig", "c", 0.0)]),
        "bone:afar": (None, [("rig", "a", 0.5), ("other", "x", 0.5)]),
        "bone:keyed": (None, [("rig", "a", {1: 1.0, 8: 1.0, 15: 0.0}), ("rig", "b", {1: 0.0, 8: 0.0, 15: 1.0})]),
        # Weights Blender keeps from none to all by itself, and ones that read more than an alphabet.
        "bone:past": (None, [("rig", "a", ("t * 2.0", {"t": SOME})), ("rig", "b", ("1.0 - t", {"t": SOME}))]),
        "bone:apart": (None, [("rig", "a", ("t * 3.0 - 1.0", {"t": SOME})), ("rig", "b", ("2.0 - t * 3.0", {"t": SOME}))]),
        "bone:many": (None, [("rig", name, ("(%s) / 9.0" % " + ".join(f"p{k}" for k in range(9)), {f"p{k}": path for k, path in enumerate(MANY[at])})) for at, name in enumerate("abc")]),
        "o_switch": (None, SWITCH),
        "o_under": ("over", SWITCH),
    }

    def keyed(owner, name, *values):
        for frame, value in zip((1, 12, 24), values):
            setattr(owner, name, value)
            owner.keyframe_insert(name, frame=frame)

    def rigged(name, bones, **placed):
        data = bpy.data.armatures.new(name)
        rig = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(rig)
        for word, value in placed.items():
            setattr(rig, word, value)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for at, (bone, above) in enumerate(bones.items()):
            made = data.edit_bones.new(bone)
            made.head, made.tail, made.roll = (at * 0.4, 0.1 * at, 0), (at * 0.4 + 0.3, 0.2, 1.0), 0.3 * at
            made.parent = data.edit_bones[above] if above else None
        bpy.ops.object.mode_set(mode="OBJECT")
        for at, pose in enumerate(rig.pose.bones):
            pose.rotation_mode = "XYZ"
            keyed(pose, "rotation_euler", (0.0, 0.03 * at, 0.0), (0.4, 0.1 * at, 0.2), (0.1, 0.0, 0.5))
            if above is None:
                keyed(pose, "location", (0.0, 0.0, 0.1 * at), (0.3, 0.2, 0.0), (0.0, 0.5, 0.2))
        return rig

    def weigh(con, at, weight):
        path = f"{con.path_from_id()}.targets[{at}].weight"
        if isinstance(weight, dict):
            for frame, value in weight.items():
                con.targets[at].weight = value
                con.id_data.keyframe_insert(path, frame=frame)
        elif isinstance(weight, tuple):
            driver = con.targets[at].driver_add("weight").driver
            for name, prop in weight[1].items():
                var = driver.variables.new()
                var.name, var.targets[0].id, var.targets[0].data_path = name, bpy.data.objects["rig"], prop
            driver.type, driver.expression = "SCRIPTED", weight[0]
        else:
            con.targets[at].weight = weight

    def constrain(owner, targets, **settings):
        con = owner.constraints.new("ARMATURE")
        con.name = "parents"
        for rig, bone, _weight in targets:
            held = con.targets.new()
            held.target, held.subtarget = bpy.data.objects[rig], bone
        for at, (_rig, _bone, weight) in enumerate(targets):
            weigh(con, at, weight)
        for word, value in settings.items():
            setattr(con, word, value)

    def make(held, **settings):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        bones = {name[5:]: above for name, (above, _targets) in held.items() if name.startswith("bone:")}
        rig = rigged("rig", {"root": None, "a": "root", "b": None, "c": "b", **bones, **({"below": "pick"} if "pick" in bones else {})}, location=(0.5, 0.2, 0.0), rotation_euler=(0.0, 0.0, 0.4), scale=(1.3, 1.3, 1.3))
        rigged("other", {"x": None}, location=(-1.0, 0.0, 0.3))
        rig.pose.bones["b"].scale = (1.2, 0.8, 1.1)
        root = rig.pose.bones["root"]
        for name, values in (("to", ((1, 0), (7, 1), (10, 2), (14, 3))), ("some", ((1, 0.0), (8, 0.0), (15, 1.0), (24, 0.4))), ("more", ((1, 0.0), (8, 0.0), (15, 0.5), (24, 0.8)))):
            for frame, value in values:
                root[name] = value
                root.keyframe_insert(f'["{name}"]', frame=frame)
        for at, name in enumerate(name for row in MANY for name in row):
            root[name.split('"')[-2]] = 0.1 + 0.03 * at
        for fc in AnimUtils.get_fcurves([rig]):
            if fc.data_path == TO:
                for key in fc.keyframe_points:
                    key.interpolation = "CONSTANT"
        over = None
        for name, (above, targets) in held.items():
            if name.startswith("bone:"):
                constrain(rig.pose.bones[name[5:]], targets, **settings)
                continue
            if above and over is None:
                over = bpy.data.objects.new("over", None)
                scene.collection.objects.link(over)
                keyed(over, "location", (0.0, 0.0, 0.0), (0.5, 0.5, 0.5), (0.0, 1.0, 0.0))
                keyed(over, "rotation_euler", (0.2, 0.4, 0.3), (0.8, 0.1, 0.3), (0.2, 0.9, 1.0))
            owner = bpy.data.objects.new(name, None)
            scene.collection.objects.link(owner)
            owner.parent = over if above else None
            keyed(owner, "location", (0.3, 0.0, 0.5), (1.3, 1.0, 1.4), (0.3, 0.5, 0.0))
            keyed(owner, "rotation_euler", (0.0, 0.0, 0.0), (0.3, 0.6, 0.2), (0.8, 0.1, 0.4))
            constrain(owner, targets, **settings)

    def owner_of(name):
        if name.startswith("bone:"):
            return next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name[5:] in obj.pose.bones).pose.bones[name[5:]]
        return bpy.data.objects[name]

    def stands(names):
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            bpy.context.view_layer.update()
            for name in names:
                owner = owner_of(name)
                out[name, frame] = owner.matrix_world.copy() if owner == owner.id_data else owner.id_data.matrix_world @ owner.matrix
        return out

    def filed(path, names):
        """``({(owner, frame): its place in the file, in Blender's world}, {owner: the kinds of
        node its offset parent matrix is worked out by}, the kinds of node in the outliner)``."""
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}
        out, up = {}, Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))
        for frame in FRAMES:
            values.go(float(frame))
            for name in names:
                out[name, frame] = up @ Vector(values.world(nodes[name.split(":")[-1]])[12:15]) * 0.01
        fed = {}
        for name in names:
            kinds, ends = set(), [values.source(nodes[name.split(":")[-1]], "offsetParentMatrix")]
            while ends:
                end = ends.pop()
                if end is None or text.is_a(end[0], "dagNode") or end[0].type in kinds:
                    continue
                kinds.add(end[0].type)
                ends += [values.source(end[0], plug) for plug in ("inMatrix", *(f"matrixIn[{at}]" for at in range(4)))] + [values.source(end[0], f"wtMatrix[{at}].matrixIn") for at in range(5)]
            fed[name] = kinds
        return out, fed, {node.type for node in text.nodes.values() if text.is_a(node, "dagNode")}

    def said(names):
        """``{owner: [(a constraint's type, name, targets, how each weight is set, what each is at each frame)]}``."""
        out = {name: [] for name in names}
        for name in names:
            for con in owner_of(name).constraints:
                root, anim = con.path_from_id(), con.id_data.animation_data
                targets = [(held.target.name, held.subtarget) for held in con.targets] if con.type == "ARMATURE" else []
                driven = sorted(fc.data_path[len(root) :] for fc in (anim.drivers if anim else ()) if fc.data_path.startswith(root + "."))
                curves = sorted((fc.data_path[len(root) :], tuple(round(key.co[0]) for key in fc.keyframe_points)) for fc in AnimUtils.get_fcurves([con.id_data]) if fc.data_path.startswith(root + "."))
                out[name].append([con.type, con.name, round(con.influence, 5), targets, driven, curves, []])
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            for name in names:
                for con, held in zip(owner_of(name).constraints, out[name]):
                    held[-1].append([round(target.weight, 4) + 0.0 for target in con.targets] if con.type == "ARMATURE" else None)
        return out

    def keys(names):
        """``{owner: the frames of the keys of its own channels}``."""
        out = {}
        for name in names:
            owner = owner_of(name)
            root = "" if owner == owner.id_data else owner.path_from_id() + "."
            curves = [fc for fc in AnimUtils.get_fcurves([owner.id_data]) if fc.data_path in (f"{root}location", f"{root}rotation_euler") and not fc.mute]
            out[name] = {(fc.data_path[len(root) :], fc.array_index): [round(key.co[0], 3) for key in fc.keyframe_points] for fc in curves}
        return out

    def differ(was, now):
        return {name: (was[name], now.get(name)) for name in was if was[name] != now.get(name)}

    def apart(truth, now):
        off = {}
        for (name, frame), want in truth.items():
            here = now[name, frame]
            far = (here - want.translation).length if isinstance(here, Vector) else max((here.col[at].to_3d() - want.col[at].to_3d()).length for at in range(4))
            if far > 2e-3:
                off[name] = max(off.get(name, 0.0), round(far, 4))
        return off

    make(HELD)
    names = [*HELD, "bone:below"]
    truth, was, had, objects = stands(names), said(names), keys(names), sorted(obj.name for obj in bpy.data.objects)
    check("the scene is the one meant", [held[-1][0] for held in was["bone:pick"]] == [[0.0, 0.0, 0.0]] and was["bone:pick"][0][-1][3] == [0.0, 1.0, 0.0], was["bone:pick"])
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        places, fed, drawn = filed(path, names)
        off = apart(truth, places)
        check(f"{trip} trip: the file's nodes stand each where Blender's constraints do, at every frame", off == {}, off)
        wrong = {name: kinds for name, kinds in fed.items() if name in HELD and not {"multMatrix"} <= kinds <= {"multMatrix", "wtAddMatrix", "passMatrix"}}
        check(f"{trip} trip: each is a weighted sum of matrices", wrong == {} and "wtAddMatrix" in fed["bone:pick"], fed)
        check(f"{trip} trip: with nothing beside it in the outliner", drawn <= {"transform", "joint", "locator"}, drawn)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        off = apart(truth, stands(names))
        check(f"{trip} trip: and stand so back in Blender", off == {}, off)
        now = said(names)
        check(f"{trip} trip: each constraint is as it was set, its weights driven and keyed as they were", now == was, differ(was, now))
        check(f"{trip} trip: each owner's own keys are its own still", keys(names) == had, differ(had, keys(names)))
        now = sorted(obj.name for obj in bpy.data.objects)
        check(f"{trip} trip: and no object is there beside them", now == objects, set(now) ^ set(objects))

    # What Maya's nodes do not work out as Blender does is said by what it is, and plays by keys.
    for settings, why in (({"use_deform_preserve_volume": True}, "volume"), ({"use_bone_envelopes": True}, "reach")):
        make({"bone:pick": (None, SWITCH)}, **settings)
        truth, heard = stands(["bone:pick"]), []

        hears = logging.Handler()
        hears.emit = lambda record: heard.append(record.getMessage())
        path = os.path.join(tmp, f"{why}.ma")
        bridge = MayaBridge()
        bridge.logger.addHandler(hears)
        try:
            bridge.write_transfer(path, params={"RIG_MODE": "rig"})
        finally:
            bridge.logger.removeHandler(hears)
        places, _fed, _drawn = filed(path, ["bone:pick"])
        check(f"one mixed by its {why} says so", any(why in line for line in heard), [line for line in heard if "onstraint" in line])
        check(f"one mixed by its {why} stands where it did", apart(truth, places) == {}, apart(truth, places))

    # A person's own network in Maya: each parent's matrix after its bind's inverse, weighed by a number
    # and what is left of one, joints under a group that moves or under none; and by ones that go
    # past all of it, which Blender's constraint stops at: no such constraint, and where it was.
    for under, weights in ((True, (0.25, 0.75)), (False, (0.25, 0.75)), (True, (1.5, -0.5)), (False, "mix")):
        text = ptk.MaText.new()

        def node(name, above=None, kind="joint", t=(0, 0, 0), r=(0, 0, 0)):
            made = text.make(kind, name, above)
            text.put(made, "t", *t, kind="double3")
            text.put(made, "jo" if kind == "joint" else "r", *r, kind="double3")
            return made

        def key(made, channel, *pairs):
            curve = text.make("animCurveTA" if channel[0] == "r" else "animCurveTL" if channel[0] == "t" else "animCurveTU", f"{made.name}_{channel}")
            text.run(curve, "ktv[]", [repr(v) for pair in pairs for v in pair], 2)
            text.wire(curve, "o", made, channel)

        group = node("group", kind="transform", t=(0, 5, 0), r=(0, 20, 0)) if under else None
        one, two = node("one", group, t=(1, 2, 3), r=(10, 0, 40)), node("two", group, t=(-4, 0, 1), r=(0, 35, 0))
        values = ptk.MaEval(text)
        binds = [ptk.MaMatrix.mul(values.world(group) if under else ptk.MaMatrix.IDENTITY, ptk.MaMatrix.inverse(values.world(each))) for each in (one, two)]
        rides = node("rides", group, t=(2, 6, 0), r=(0, 0, 15))
        key(one, "rx", (1, 0), (24, 60))
        key(two, "ty", (1, 0), (24, 8))
        key(rides, "rz", (1, 0), (12, 30), (24, 0))
        if under:
            key(group, "tz", (1, 0), (24, -9))
        total = text.make("wtAddMatrix", "rides_spaces")
        for at, (each, bind) in enumerate(zip((one, two), binds)):
            moved = text.make("multMatrix", f"rides_space{at}")
            text.put(moved, "i[0]", *bind, kind="matrix")
            text.wire(each, "wm", moved, "i[1]")
            if under:
                text.wire(group, "wim", moved, "i[2]")
            text.wire(moved, "o", total, f"i[{at}].m")
            if weights != "mix":
                text.put(total, f"i[{at}].w", weights[at])
        if weights == "mix":
            dial, rest = node("dial", kind="transform"), text.make("reverse", "rest")
            text.say(dial, 'addAttr -ci true -k true -sn "mix" -ln "mix" -at "double"')
            key(dial, "mix", (1, 0.2), (12, 1.6), (24, -0.4))
            text.wire(dial, "mix", total, "i[0].w")
            text.wire(dial, "mix", rest, "ix")
            text.wire(rest, "ox", total, "i[1].w")
        text.wire(total, "o", rides, "opm")
        path = os.path.join(tmp, "maya.ma")
        text.write(path)
        want, _fed, _drawn = filed(path, ["bone:rides"])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        here = {at: matrix.translation for at, matrix in stands(["bone:rides"]).items()}
        off = {at: round((here[at] - want[at]).length, 5) for at in want if (here[at] - want[at]).length > 2e-3}
        check(f"a sum by {weights} made in Maya{', under a group,' if under else ''} stands in Blender as there", off == {}, off)
        came = said(["bone:rides"])["bone:rides"]
        if weights != (0.25, 0.75):
            baked = [name for name, many in ((fc.data_path, len(fc.keyframe_points)) for fc in AnimUtils.get_fcurves(list(bpy.data.objects))) if "rides" in name and many > 3]
            check(f"a sum by {weights} is worked out live, by no constraint that stops at all of it", "ARMATURE" not in [held[0] for held in came] and not baked, (came, baked))
            continue
        check(f"a sum made in Maya{', under a group,' if under else ''} is Blender's own constraint", [(held[0], held[3], held[-1][0]) for held in came] == [("ARMATURE", [(came[0][3][0][0], "one"), (came[0][3][0][0], "two")], [0.25, 0.75])] if came and came[0][3] else False, came)
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
