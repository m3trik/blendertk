# coding=utf-8
"""A transform's limits there and back: Maya's own, and Blender's Limit constraints in their
owner's own space. Each holds the channel it held, live, and what reads the channel reads it held.

The Maya scene was written by Maya (``ma_limits.ma.gz``), with where Maya stands each node
(``.json.gz``, centimeters). The Blender one is made here.

Run: blender -b --factory-startup --python blendertk/tests/test_limit_trip.py
"""

import gzip
import json
import logging
import math
import os
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_limit_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils import Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.anim_utils.anim_layers import AnimLayers
    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils._node_landing import _NodeLanding
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._own_limits import OwnLimits
    from blendertk.rig_utils._rig_utils import RigUtils
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    FIXTURE = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_limits")
    with gzip.open(FIXTURE + ".json.gz", "rt", encoding="utf-8") as handle:
        TRUTH = {int(frame): held for frame, held in json.load(handle).items()}
    first = os.path.join(tmp, "limits.ma")
    with gzip.open(FIXTURE + ".ma.gz", "rb") as packed, open(first, "wb") as handle:
        handle.write(packed.read())
    POINT = (1.0, 2.0, 3.0)  # of each node, so its turn and size show
    PIVOTS = {"pivoted": (1.0, 2.0, 0.0)}  # an object stands at its node's pivot
    NEAR = {"solved": 0.1}  # as near as Blender's solver converges

    def of(matrix, point):
        return [sum((*point, 1.0)[i] * matrix[4 * i + j] for i in range(4)) for j in range(3)]

    def apart(stands, truth=TRUTH):
        worst = {}
        for frame, held in truth.items():
            here = stands(frame)
            for name, matrix in held.items():
                off = here(name, matrix)
                if off > NEAR.get(name.split("_")[0], 2e-3) and off > worst.get(name, (0.0,))[0]:
                    worst[name] = (round(off, 4), frame)
        return worst

    def blender(frame):
        bpy.context.scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get()
        bones = {bone.name: obj for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}

        def off(name, matrix):
            if name in bpy.data.objects:
                center = PIVOTS.get(name, (0.0, 0.0, 0.0))
                spot = bpy.data.objects[name].evaluated_get(deps).matrix_world @ Vector([a - b for a, b in zip(POINT, center)])
                at = of(matrix, POINT)
            else:
                obj = bones[name].evaluated_get(deps)
                spot, at = obj.matrix_world @ obj.pose.bones[name].head, matrix[12:15]
            return ptk.RigVerify.worst(abs(a - b) for a, b in zip((spot[0] * 100.0, spot[2] * 100.0, -spot[1] * 100.0), at))

        return off

    def maya(path):
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}

        def stands(frame):
            values.go(float(frame))
            return lambda name, matrix: ptk.RigVerify.worst(abs(a - b) for a, b in zip(of(values.world(nodes[name]), POINT), of(matrix, POINT)))

        return stands

    def held(path):
        """``({node: its limits}, {node: how many keys each channel has})`` of the file *path*."""
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        nodes = {node.name: node for node in text.nodes.values() if node.name in TRUTH[1]}
        limits = {name: {plug: tuple(None if side is None else round(side, 4) for side in sides) for plug, sides in values.limits(node).items()} for name, node in nodes.items()}
        keys = {name: {plug: len(values.curve(values.keyed(node, plug)).xs) for plug in node.sources if values.keyed(node, plug) is not None} for name, node in nodes.items()}
        added = {name: sorted(word for word in node.added if "imit" in word or word.startswith("ik")) for name, node in nodes.items()}
        return limits, keys, {name: words for name, words in added.items() if words}

    path = first
    was = held(first)
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        bpy.context.view_layer.update()
        off = apart(blender)
        check(f"{trip} trip: every node stands in Blender where Maya stood it, at every frame", off == {}, off)
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        off, now = apart(maya(path)), held(path)
        check(f"{trip} trip: and in the file written back", off == {}, off)
        for what, before, after in zip(("limits", "keys", "names said beside them"), was, now):
            told = {name: (before.get(name), after.get(name)) for name in {*before, *after} if before.get(name) != after.get(name)}
            check(f"{trip} trip: each node returns with its {what}", told == {}, told)

    # What reads a limited channel reads it held; read back, the limit is the channel's own to
    # say, whichever kind of math reads it (a program's input as a driver of one channel).
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    clamped = [fc for obj in bpy.data.objects if obj.animation_data for fc in obj.animation_data.drivers if "min(max(" in fc.driver.expression]
    worded = {RigGraphExtractor._worded(fc.driver)[0] for fc in clamped}
    check("a driver that reads a limited channel is worded less its limits", bool(clamped) and not any("min(max(" in word for word in worded), worded)

    # ------------------------------------------------ made in Blender
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24

    def keyed(owner, name, start, end):
        for frame, value in ((1, start), (24, end)):
            setattr(owner, name, value)
            owner.keyframe_insert(name, frame=frame)

    def limited(owner, kind, space, **sides):
        con = owner.constraints.new(f"LIMIT_{kind}")
        con.owner_space = space
        for name, value in sides.items():
            word = "limit" if kind == "ROTATION" else None
            setattr(con, name, value)
            setattr(con, f"use_limit_{name[-1]}" if word else f"use_{name}", True)
        return con

    def empty(name, parent=None):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        obj.parent = parent
        return obj

    top = empty("top")
    top.rotation_euler, top.location = (0.3, 0.5, 0.7), (1.0, 2.0, 3.0)
    box = empty("box", top)
    keyed(box, "location", (-3.0, 0.0, 1.0), (3.0, 4.0, -1.0))
    limited(box, "LOCATION", "LOCAL", min_x=-1.0, max_x=2.0, max_y=1.5)
    turn = empty("turn", top)
    keyed(turn, "rotation_euler", (-1.2, 0.0, 0.4), (1.2, 0.6, -0.9))
    limited(turn, "ROTATION", "LOCAL", min_x=-0.5, max_x=0.8, min_z=-0.3, max_z=0.2)
    grow = empty("grow")
    keyed(grow, "scale", (0.5, 1.0, 1.0), (3.0, 2.0, 1.0))
    limited(grow, "SCALE", "WORLD", min_x=1.0, max_x=2.0)
    bones = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    scene.collection.objects.link(bones)
    bpy.context.view_layer.objects.active = bones
    bpy.ops.object.mode_set(mode="EDIT")
    over = None
    for index, (head, tail) in enumerate((((0, 0, 0), (0, 0.4, 1)), ((0, 0.4, 1), (0.3, 0, 2)), ((0.3, 0, 2), (0.3, 0, 3)))):
        bone = bones.data.edit_bones.new(f"b{index}")
        bone.head, bone.tail, bone.parent = head, tail, over
        over = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    bend, whole = bones.pose.bones["b1"], bones.pose.bones["b2"]
    bend.rotation_mode = "XYZ"
    keyed(bend, "rotation_euler", (-1.0, 0.1, 0.0), (1.0, 0.4, 0.5))
    limited(bend, "ROTATION", "LOCAL", min_x=-0.4, max_x=0.6)
    keyed(whole, "rotation_quaternion", (1.0, 0.0, 0.0, 0.0), (0.8, 0.6, 0.0, 0.0))  # turned by a quaternion
    limited(whole, "ROTATION", "LOCAL", min_x=0.0, max_x=0.7, min_y=0.0, max_y=0.0, min_z=0.0, max_z=0.0)
    worn = empty("worn", bones)
    worn.parent_type, worn.parent_bone = "BONE", "b1"

    THOSE = ("top", "box", "turn", "grow", "worn")
    FRAMES = (1, 6, 12, 18, 24)

    def places():
        out = {}
        for frame in FRAMES:
            scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            rig = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and "b1" in obj.data.bones).evaluated_get(deps)
            for name in THOSE:
                out[name, frame] = np.array(bpy.data.objects[name].evaluated_get(deps).matrix_world @ Vector((0.3, 0.2, 0.1)))
            for name in ("b0", "b1", "b2"):
                out[name, frame] = np.array(rig.matrix_world @ rig.pose.bones[name].tail)
        return out

    def limits():
        """What each owner's own limits hold, on the channels it has."""
        out = {}
        for owner in [*bpy.data.objects, *(bone for obj in bpy.data.objects if obj.pose for bone in obj.pose.bones)]:
            said = RigUtils.limits_of(owner)
            if said:
                out[owner.name] = {key: tuple(None if side is None else round(side, 3) for side in sides) for key, sides in said.items()}
        return out

    def curves():
        """How many keys each curve holds, but for the bone a quaternion turns: Maya has none, so
        its turn is refit to angles."""
        return sorted(len(curve.keyframe_points) for held in bpy.data.objects for curve in AnimUtils.get_fcurves(held) if '"b2"' not in curve.data_path)

    stood, stated = places(), limits()
    keys = curves()
    for trip in ("first", "second"):
        scene.frame_set(1)
        path = os.path.join(tmp, f"made_{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        values.go(24.0)
        spot = [v / 100.0 for v in values.world(text.find("box")[0])[12:15]]
        there = stood["box", 24] - np.array(bpy.data.objects["top"].matrix_world.to_3x3() @ Vector((0.3, 0.2, 0.1)))
        check(f"made in Blender, {trip} trip: Maya holds a limited place where Blender does", np.abs(np.array((spot[0], -spot[2], spot[1])) - there).max() < 1e-4, (spot, there))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        MayaSceneImport().import_scene(path)
        scene = bpy.context.scene
        now = places()
        off = {key: round(float(np.abs(now[key] - at).max()), 5) for key, at in stood.items() if not np.abs(now[key] - at).max() <= 1e-4}
        check(f"made in Blender, {trip} trip: each stands where it stood, at every frame", off == {}, off)
        check(f"made in Blender, {trip} trip: each keeps its limits", limits() == stated, (limits(), stated))
        check(f"made in Blender, {trip} trip: no key is added", curves() == keys, (curves(), keys))

    # ---- over another constraint, the owner's own place past its limits as the scene opens
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    goal, rail = empty("goal"), bpy.data.objects.new("rail", bpy.data.curves.new("rail", "CURVE"))
    scene.collection.objects.link(rail)
    rail.data.splines.new("POLY").points.add(1)
    rail.data.splines[0].points[1].co = (4.0, 1.0, 0.0, 1.0)
    keyed(goal, "location", (3.0, 1.0, 0.0), (1.0, 0.0, 2.0))
    for name, kind, share in (("eased", "COPY_LOCATION", 0.5), ("clamped", "CLAMP_TO", 1.0)):  # one Maya has, one it has not
        owner = empty(name)
        keyed(owner, "location", (-2.0, 1.0, 1.0), (2.0, -1.0, 0.0))
        con = owner.constraints.new(kind)
        con.target, con.influence = goal if name == "eased" else rail, share
        limited(owner, "LOCATION", "WORLD", min_x=0.0)
    stood = {}
    for frame in FRAMES:
        scene.frame_set(frame)
        stood.update({(name, frame): np.array(bpy.data.objects[name].matrix_world.translation) for name in ("eased", "clamped")})
    scene.frame_set(1)
    path = os.path.join(tmp, "over.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    text = ptk.MaText.load(path)
    values, off = ptk.MaEval(text), {}
    for (name, frame), at in stood.items():
        values.go(float(frame))
        x, y, z = (v / 100.0 for v in values.world(text.find(name)[0])[12:15])
        if not np.abs(np.array((x, -z, y)) - at).max() <= 1e-4:
            off[name, frame] = (x, -z, y), at.tolist()
    check("over another constraint: each stands in Maya where it stood", off == {}, off)
    check("over another constraint: each limit is the one it was", [values.limits(text.find(name)[0]) for name in ("eased", "clamped")] == [{"translateX": (0.0, None)}] * 2)
    check("over another constraint: Maya's own stays live", [node.type for node in text.nodes.values() if node.type == "pointConstraint"] == ["pointConstraint"])

    # ---- under a matrix that takes each past its limits, limits of its turn among them. Bugs, fixed 2026-12-28:
    # saved while the scene stood where a turn is held, the check took it for its bare keys and those six came
    # baked; and what is baked kept its limits, which held in Maya what took it past them (8 cm off).
    path = os.path.join(tmp, "on_joints.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_on_joints.ma.gz"), "rb") as packed, open(path, "wb") as handle:
        handle.write(packed.read())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    held = ("grp_l", "grp_w", "top_l", "top_w")
    joints = {name: next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name in obj.pose.bones) for name in ("j_l", "j_w")}
    stood = {}
    for frame in FRAMES:
        bpy.context.scene.frame_set(frame)
        stood.update({(name, frame): bpy.data.objects[name].matrix_world.translation.copy() for name in held})
        stood.update({(name, frame): arm.matrix_world @ arm.pose.bones[name].head for name, arm in joints.items()})
    for what, frame, apply in (("saved where its limits bite", 24, ptk.RigTransfer.apply), ("its rig not built", 1, lambda *args, **kwargs: None)):
        bpy.context.scene.frame_set(frame)
        with mock.patch.object(ptk.RigTransfer, "apply", staticmethod(apply)):
            MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(path)
        values, off = ptk.MaEval(text), {}
        for (name, at), spot in stood.items():
            values.go(float(at))
            x, y, z = (v / 100.0 for v in values.world(text.find(name)[0])[12:15])
            far = (Vector((x, -z, y)) - spot).length
            if far > 1e-4:
                off[name] = max(off.get(name, 0.0), round(far, 4))
        check(f"past its limits by a matrix, {what}: each stands in Maya where it stood", off == {}, off)
        if frame == 24:
            live = {name for name in (*held, *joints) if "offsetParentMatrix" in text.find(name)[0].sources}
            check(f"past its limits by a matrix, {what}: each matrix stays live", live == {*held, *joints}, live)

    # ---- where Blender's limit reads what no channel holds. It takes a turn by the angles nearest none that make
    # it, each folded about the middle of its limits, and a size without its sign; Maya holds each channel as it is
    # set. Bugs, fixed 2026-12-29: keys past half a turn went over raw beneath the limit and came out at its other
    # side (90 degrees off), a mirrored size turned round, a limit that bit beside a constraint had the whole scene
    # stated twice, and which turns such a node was keyed by hung on the frame it was saved at.
    from mathutils import Euler

    from blendertk.env_utils.ma_file.ma_stating import MaStating

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 40
    lead = empty("lead")

    def shown(name, path, *values, beside="", limits=None, parent=None):
        """An object keyed on *path* at 1, 20 and 40, beside a constraint of the kind *beside* where given."""
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.parent, obj.location = parent, (1.0, 2.0, 3.0)
        if path == "rotation_quaternion":
            obj.rotation_mode = "QUATERNION"
        if beside:
            obj.constraints.new(beside).target = lead
        for held, sides in (limits or {}).items():
            RigUtils.limit(obj, held, sides)
        for frame, value in zip((1, 20, 40), values):
            setattr(obj, path, value)
            obj.keyframe_insert(path, frame=frame)
        return obj

    def rad(*angles):
        return tuple(map(np.radians, angles))

    for frame, spot in ((1, (0.0, 0.0, 0.0)), (40, (3.0, 1.0, 0.5))):
        lead.location, lead.rotation_euler = spot, spot
        lead.keyframe_insert("location", frame=frame)
        lead.keyframe_insert("rotation_euler", frame=frame)
    half, still = {"rotation_euler": {2: rad(-45, 45)}}, rad(0, 0, 0)
    quarters = [Euler(rad(0, 0, angle)).to_quaternion() for angle in (0, 160, 320)]
    alike = {"near": shown("near", "rotation_euler", still, rad(30, 60, 100), still, beside="COPY_LOCATION", limits=half)}
    others = {
        "round": shown("round", "rotation_euler", still, rad(0, 0, 350), still, limits=half),
        "beside": shown("beside", "rotation_euler", still, rad(0, 0, 350), still, beside="COPY_LOCATION", limits=half),
        "over": shown("over", "rotation_euler", still, rad(100, 130, 100), still, beside="COPY_LOCATION", limits={"rotation_euler": {0: rad(-60, 60)}}),
        "aside": shown("aside", "rotation_euler", still, rad(0, 0, -90), still, limits={"rotation_euler": {2: rad(100, 200)}}),
        "four": shown("four", "rotation_quaternion", *quarters, beside="COPY_LOCATION", limits=half),
        "both": shown("both", "scale", (1, 1, 1), (-3, 1, 1), (1, 1, 1), limits={"scale": {0: (0.5, 1.5)}}),
        "comes round": shown("comes round", "scale", (3, 1, 1), (-1, 1, 1), (3, 1, 1), limits={"scale": {0: (None, 2.0)}}),
        "back to front": shown("back to front", "rotation_euler", still, rad(0, 0, 30), still),
        "whole turn": shown("whole turn", "rotation_euler", still, rad(0, 0, 350), still, limits={"rotation_euler": {2: rad(-180, 180)}}),
    }
    others["back to front"].scale.x = -1.0
    RigUtils.limit(others["back to front"], "rotation_euler", half["rotation_euler"])
    sized = {name: shown(name, "scale", (way, 1, 1), (3 * way, 1, 1), (way, 1, 1), beside=beside) for name, way, beside in (("mirrored", -1, ""), ("mirrored too", -1, "COPY_LOCATION"), ("turned over", 1, ""))}
    sized["turned over"].delta_scale = (-1, 1, 1)
    for name, obj in sized.items():
        RigUtils.limit(obj, "scale", {0: (0.5, 1.5) if name == "turned over" else (-1.5, -0.5)})
    placed = shown("placed", "location", (0, 0, 0), (0, 0, 5), (0, 0, 0), beside="COPY_ROTATION", limits={"location": {2: (-1.0, 1.0)}})
    kid = shown("kid", "location", (1, 0, 0), (1, 1, 0), (1, 0, 0), parent=others["beside"])
    free = {"carried": shown("carried", "rotation_euler", beside="COPY_LOCATION"), "wheels": shown("wheels", "rotation_quaternion", beside="COPY_ROTATION")}
    free["carried"].rotation_euler = rad(20, 30, 40)
    free["wheels"].constraints[0].target = shown("turner", "rotation_euler", still, rad(0, 0, 160), rad(0, 0, 320))
    those = {**alike, **others, **sized, **free, "placed": placed, "kid": kid}
    AXES = np.array(((100.0, 0, 0, 0), (0, 0, 100.0, 0), (0, -100.0, 0, 0), (0, 0, 0, 1.0)))
    stood = {}
    for frame in range(1, 41):
        scene.frame_set(frame)
        stood.update({(name, frame): AXES @ np.array(obj.matrix_world) for name, obj in those.items()})
    check("what Blender's limit reads: a mirrored size keeps its side of none", all(-150.01 <= stood[name, frame][0, 0] <= -49.99 for name in sized for frame in range(1, 41)), {name: stood[name, 20][0, 0] for name in sized})
    said, passes, real = {}, [], MaStating._state
    for at in (1, 7, 20, 33):
        scene.frame_set(at)
        passes.clear()
        with mock.patch.object(MaStating, "_state", lambda self: passes.append(1) or real(self)):
            told = MaStating.save(path).notices
        text = ptk.MaText.load(path)
        values, off, now = ptk.MaEval(text), {}, {}
        for (name, frame), want in stood.items():
            values.go(float(frame))
            far = float(np.abs(np.reshape(values.world(text.find(name.replace(" ", "_"))[0]), (4, 4)).T - want).max())
            if far > 0.05:  # of 100
                off[name] = max(off.get(name, 0.0), round(far, 3))
        check(f"what Blender's limit reads, saved at {at}: each stands in Maya as it does here", off == {}, off)
        check(f"what Blender's limit reads, saved at {at}: the scene is stated once", len(passes) == 1, len(passes))
        # What goes over by what is shown, for Maya would not hold its keys so, is named. Bug, fixed 2026-12-29: unsaid.
        named = {name for name in those for line in told if "as the scene shows it" in line and f"{name}." in line}
        check(f"what Blender's limit reads, saved at {at}: each keyed by what is shown is named", {"round", "beside", "aside"} <= named <= {*others}, (named, told))
        for name in those:
            node = text.find(name.replace(" ", "_"))[0]
            curves_of = {plug: values.curve(values.keyed(node, plug)) for plug in sorted(node.sources) if values.keyed(node, plug) is not None}
            now[name] = {plug: tuple(None if side is None else round(side, 3) for side in sides) for plug, sides in values.limits(node).items()}, {plug: (len(curve.xs), [round(float(y), 3) for y in curve.ys]) for plug, curve in curves_of.items()}
        said[at] = now
        # What a rig plays is said as it stands now: by the digits it is set to, or the least angles.
        turned = {name: np.array([text.find(name)[0].values.get(f"rotate{axis}", 0.0) for axis in "XYZ"]) for name in free}
        x, y, z = np.degrees(np.array(free["carried"].rotation_euler, "f8"))
        check(f"what stands now, saved at {at}: a still turn is said to the digit it is set to", list(turned["carried"]) == [ptk.MaText.typed(angle) for angle in (x, z, -y)], (list(turned["carried"]), (x, z, -y)))
        check(f"what stands now, saved at {at}: a turn set in no angles is said by the least", np.abs(turned["wheels"]).max() <= 180.0, list(turned["wheels"]))
    first = said[1]
    for at in (7, 20, 33):
        told = {name: (first[name], said[at][name]) for name in those if first[name] != said[at][name]}
        check(f"what Blender's limit reads, saved at {at}: the same limits and keys as at the first frame", not told, told)
    # One whose keys spell the turn past them has none: the log says so.
    check("what Blender's limit reads: each limit is there", not [name for name in those if name not in ("kid", "both", "over", "whole turn", *free) and not first[name][0]], {name: first[name][0] for name in those})
    # Bugs, fixed 2026-12-29: which side of none a size was held on was read off the frame it stood at, so its limit
    # turned round and its keys were baked at some; one mirrored under a turn's limit, which Blender turns and stands
    # mirrored no more, was said by its keys.
    check("what Blender's limit reads: a size that comes round is held above none", first["comes round"][0] == {"scaleX": (None, 200.0)}, first["comes round"][0])
    check("what Blender's limit reads: one that holds no turn at all says none", not first["whole turn"][0], first["whole turn"][0])
    set_ = {name: {plug: count for plug, (count, _values) in first[name][1].items()} for name in ("placed", "near", "mirrored", "mirrored too", "turned over", "comes round", "whole turn")}
    check("what Blender's limit reads: one Maya holds alike keeps its keys as they were set", all(counts and set(counts.values()) == {3} for counts in set_.values()), set_)

    # Bug, fixed 2026-12-29: what a driver takes past half a turn was refused as a rig, then keyed as it is set beneath
    # the limit, at its other side.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 40
    lead, led = empty("lead"), {}
    for frame, spot in ((1, 0.0), (20, 6.0), (40, 0.0)):
        lead.location.x = spot
        lead.keyframe_insert("location", frame=frame)
    for name, by in (("led far", 1.0), ("led near", 0.2)):
        led[name] = empty(name)
        curve = led[name].driver_add("rotation_euler", 2)
        curve.driver.type, curve.driver.expression = "SCRIPTED", f"x * {by}"
        read = curve.driver.variables.new()
        read.name, read.targets[0].id, read.targets[0].data_path = "x", lead, "location[0]"
        RigUtils.limit(led[name], "rotation_euler", half["rotation_euler"])
    # Bug, fixed 2026-12-29: one of a node's turns went live and the others by where it stands, the angles of no turn
    # together where its limit had read it otherwise.
    led["led in part"] = empty("led in part")
    RigUtils.limit(led["led in part"], "rotation_euler", {0: rad(-45, 45), 2: rad(-45, 45)})
    for frame, angle in ((1, 0), (20, 350), (40, 0)):
        led["led in part"].rotation_euler = rad(0, 0, angle)
        led["led in part"].keyframe_insert("rotation_euler", index=2, frame=frame)
    curve = led["led in part"].driver_add("rotation_euler", 0)
    curve.driver.type, curve.driver.expression = "SCRIPTED", "x"
    read = curve.driver.variables.new()
    read.name, read.targets[0].id, read.targets[0].data_path = "x", lead, "location[0]"
    scene.frame_set(1)
    told = MaStating.save(path).notices
    text, off = ptk.MaText.load(path), {}
    values, nodes = ptk.MaEval(text), {name: text.find(name.replace(" ", "_"))[0] for name in led}
    go = CoreUtils.frame_player()  # keys and a driver on one turn: frame_set alone reads the frame before now and then
    for frame in range(1, 41):
        go(frame)
        values.go(float(frame))
        for name, obj in led.items():
            far = float(np.abs(np.reshape(values.world(nodes[name]), (4, 4)).T - AXES @ np.array(obj.matrix_world)).max())
            off[name] = max(off.get(name, 0.0), far)
    check("what a driver plays under a limit stands in Maya as it does here", max(off.values()) < 0.05, off)
    check("one it plays in part, beside keys, is told to go by keys", any("led_in_part" in line and "lands as keys" in line for line in told), told)
    check("and is live where both apps' limits hold it alike", not text.nodes[nodes["led near"].sources["rotateY"][0]].is_time_curve)

    # Strips that play a limited turn: within a half turn they are layers of Maya's, past it what is shown, and named.
    # Bugs, fixed 2026-12-29: each was a key a frame, and nothing said why.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 40
    those = {}
    for name, rows in (("adds_near", (30, 60)), ("adds_far", (30, 200))):
        obj = those[name] = empty(name)
        RigUtils.limit(obj, "rotation_euler", half["rotation_euler"])
        for most, blend in zip(rows, ("REPLACE", "ADD")):
            for frame, angle in ((1, 0), (20, most), (40, 0)):
                obj.rotation_euler = rad(0, 0, angle)
                obj.keyframe_insert("rotation_euler", index=2, frame=frame)
            action, slot = obj.animation_data.action, obj.animation_data.action_slot
            obj.animation_data.action = None
            strip = obj.animation_data.nla_tracks.new().strips.new(action.name, 1, action)
            strip.action_slot, strip.blend_type = slot, blend
    told = MaStating.save(path).notices
    text = ptk.MaText.load(path)
    values, off = ptk.MaEval(text), dict.fromkeys(those, 0.0)
    for frame in range(1, 41):
        scene.frame_set(frame)
        values.go(float(frame))
        for name, obj in those.items():
            off[name] = max(off[name], float(np.abs(np.reshape(values.world(text.find(name)[0]), (4, 4)).T - AXES @ np.array(obj.matrix_world)).max()))
    check("strips that play a limited turn: the file plays what is shown", max(off.values()) < 0.05, off)
    named = {name for name in those for line in told if name in line and "as the scene shows it" in line}
    check("strips that play a limited turn: those Maya would hold otherwise are named", named == {"adds_far"}, told)
    layered = {name: any(text.nodes[source].type.startswith("animBlendNode") for source, _plug in text.find(name)[0].sources.values()) for name in those}
    check("strips that play a limited turn: the others are layers", layered == {"adds_near": True, "adds_far": False}, layered)

    # ---- the same from Maya (``ma_limits_round``, which ``test_maya_scene_trip`` stands and plays both ways): the
    # keys arrive as they were set, held by the curve itself, and go home so, each limit with them
    round_ = os.path.join(tmp, "round.ma")
    with gzip.open(os.path.join(os.path.dirname(FIXTURE), "ma_limits_round.ma.gz"), "rb") as packed, open(round_, "wb") as handle:
        handle.write(packed.read())

    ROUND = ("turned", "beside", "sized", "leaning", "bitten", "knee")

    def said_of(path, names=ROUND):
        text = ptk.MaText.load(path)
        values, out = ptk.MaEval(text), {}
        for name in names:
            node = text.find(name)[0]
            keyed = {plug: values.curve(values.keyed(node, plug)) for plug in sorted(node.sources) if values.keyed(node, plug) is not None}  # of its limits too
            limits = {plug: tuple(None if side is None else round(side, 4) for side in sides) for plug, sides in values.limits(node).items()}
            out[name] = limits, {plug: [round(float(y), 3) for y in curve.ys] for plug, curve in keyed.items()}
        return out

    want, at = said_of(round_), round_
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(at)
        turned = bpy.data.objects["turned"]
        curves = {curve.array_index: curve for curve in AnimUtils.get_fcurves([turned])}
        about = max(curves, key=lambda index: np.ptp([key.co[1] for key in curves[index].keyframe_points]))
        check(f"a turn keyed past half a turn, lap {lap}: its keys are as they were set, held by the curve", [round(float(np.degrees(key.co[1]))) for key in curves[about].keyframe_points] == [0, 350, 0] and AnimUtils.held_between(curves[about]) is not None)
        check(f"a turn keyed past half a turn, lap {lap}: its limit is there for a hand", RigUtils.only_limited(turned))
        # Bug, fixed 2026-12-30: they lay in the order of a set, another each time the file was opened.
        node, held = ptk.MaText.load(at).find("bitten")[0], [name for name in bpy.data.objects["bitten"].keys() if name.endswith("LimitEnable")]
        check(f"limits told as properties, lap {lap}: they lie in the order the file sets them", len(held) == 6 and held == [name for name in node.values if name in held], held)
        at = os.path.join(tmp, f"round_{lap}.ma")
        MaStating.save(at)
        home = said_of(at)
        check(f"a turn keyed past half a turn, lap {lap}: each comes home by the keys it left with, and its limits", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})

    # What a person does to it then: the file has the limit as it stands now and plays what is shown here, by the keys
    # as they are set where Maya holds those to it; where it would not (the curve still holds the old ends), by a key
    # a frame, and names the channel. Bug, fixed 2026-12-29: it had the keys as they are set, which play on past
    # where the curve stops here.
    def plays_so(obj, path, name):
        """How far the node *name* of the file *path* goes from where *obj* stands, over what is keyed."""
        text, far = ptk.MaText.load(path), 0.0
        values, node = ptk.MaEval(text), text.find(name)[0]
        for frame in range(1, 41):
            bpy.context.scene.frame_set(frame)
            values.go(float(frame))
            at = obj.matrix_world @ Vector(POINT) * 100.0
            far = max(far, ptk.RigVerify.worst(abs(a - b) for a, b in zip((at[0], at[2], -at[1]), of(values.world(node), POINT))))
        return far

    def heard_of(name, told):
        return [line for line in told if name in line and "as the scene shows it" in line]

    def landed():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(round_)
        obj = bpy.data.objects["turned"]
        curves = {curve.array_index: curve for curve in AnimUtils.get_fcurves([obj])}
        about = max(curves, key=lambda index: np.ptp([key.co[1] for key in curves[index].keyframe_points]))
        return obj, next(con for con in obj.constraints if con.type == "LIMIT_ROTATION"), curves[about], "xyz"[about]

    def widened(obj, con, curve, axis):
        setattr(con, f"min_{axis}", np.radians(-60.0)), setattr(con, f"max_{axis}", np.radians(120.0))

    def narrowed(obj, con, curve, axis):
        setattr(con, f"min_{axis}", np.radians(-10.0)), setattr(con, f"max_{axis}", np.radians(20.0))

    def muted(obj, con, curve, axis):
        con.mute = True

    def taken_off(obj, con, curve, axis):
        obj.constraints.remove(con)

    def set_alike(obj, con, curve, axis):
        widened(obj, con, curve, axis)
        held = AnimUtils.held_between(curve)[0]
        held.min_y, held.max_y = np.radians(-60.0), np.radians(120.0)

    (plug, (least, most)), = want["turned"][0].items()
    for edit, ends, names in ((widened, [60, 120], True), (narrowed, [10, 20], False), (muted, [], True), (taken_off, [], True), (set_alike, [60, 120], False)):
        obj, *rest = landed()
        edit(obj, *rest)
        told = MaStating.save(path).notices
        now, keys = said_of(path)["turned"]
        what, off = edit.__name__.replace("_", " "), plays_so(obj, path, "turned")
        check(f"a landed limit {what} by hand: the file plays what is shown here", off < 1e-3, off)
        check(f"a landed limit {what} by hand: the keys {'say that' if names else 'as they are set'}", (keys == want["turned"][1]) != names, keys)
        check(f"a landed limit {what} by hand: the file has it so", sorted(abs(round(float(np.degrees(end)), 1)) for sides in now.values() for end in sides) == ends, now)
        check(f"a landed limit {what} by hand: the channel is {'named' if names else 'not named'}", len(heard_of("turned", told)) == names, told)
    # Something else set to play its place, after its limit: the turn's keys are its own still. Bug, fixed 2026-12-29:
    # they went over by a key a frame, and its limit was off in the file, unsaid.
    for word in ("a Copy Location", "a driver"):
        obj, *rest = landed()
        if word == "a driver":
            curve = obj.driver_add("location", 0)
            curve.driver.type, curve.driver.expression = "SCRIPTED", "frame * 0.001"
        else:
            obj.constraints.new("COPY_LOCATION").target = goal = bpy.data.objects.new("goal", None)
            bpy.context.scene.collection.objects.link(goal)
            for frame, spot in ((1, 0.0), (40, 0.2)):
                goal.location = (spot, 0.0, 0.0)
                goal.keyframe_insert("location", frame=frame)
        told = MaStating.save(path).notices
        off, home = plays_so(obj, path, "turned"), said_of(path)["turned"]
        check(f"a landed limit beside {word} set by hand: the file plays what is shown here", off < 1e-3, off)
        check(f"a landed limit beside {word} set by hand: its keys as they are set, and its limit", home[0] == want["turned"][0] and home[1]["rotateY"] == want["turned"][1]["rotateY"], home)
        check(f"a landed limit beside {word} set by hand: nothing is said of it", not heard_of("turned", told), told)
    # Its action pushed down to a strip, the limit moved then: one curve plays it still. Bug, fixed 2026-12-29: it
    # went by its keys less what holds them, unsaid (270 degrees where 45 is shown).
    for edit, names in ((None, False), (widened, True)):
        obj, *rest = landed()
        action, slot = obj.animation_data.action, obj.animation_data.action_slot
        obj.animation_data.action = None
        track = obj.animation_data.nla_tracks.new()
        track.strips.new(action.name, 1, action).action_slot = slot
        if edit is not None:
            edit(obj, *rest)
        told = MaStating.save(path).notices
        off, keys, what = plays_so(obj, path, "turned"), said_of(path)["turned"][1], "its limit widened" if names else "nothing else"
        check(f"a landed take pushed down, {what}: the file plays what is shown here", off < 1e-3, off)
        check(f"a landed take pushed down, {what}: its keys {'say that' if names else 'as they are set'}", (keys == want["turned"][1]) != names, keys)
        check(f"a landed take pushed down, {what}: the channel is {'named' if names else 'not named'}", len(heard_of("turned", told)) == names, told)
    obj, con, curve, axis = landed()
    AnimUtils.cycles_of(curve).mode_after = "REPEAT"
    aside = obj.animation_data.action.copy()
    track = obj.animation_data.nla_tracks.new()
    track.name, track.mute = "aside", True
    track.strips.new("aside", 1, aside).action_slot = aside.slots[0]
    told = MaStating.save(path).notices
    text = ptk.MaText.load(path)
    values, node = ptk.MaEval(text), text.find("turned")[0]
    check("a landed curve that is held can be made to repeat, its keys and its limit as they were", int(values.curve(values.keyed(node, plug)).infinity[1]) == 3 and said_of(path)["turned"] == want["turned"], said_of(path)["turned"])
    check("and one that waits leaves nothing behind", not [line for line in told if "modifiers of a curve" in line], told)

    # ---- ``ma_limits_past`` (Maya's own): all that plays is looked at, by numbers and before anything is made, and
    # what no limit of Blender's holds is told alone, by its axis. ``test_maya_scene_trip`` stands and plays it.
    past, heard = os.path.join(tmp, "past.ma"), []
    with gzip.open(os.path.join(os.path.dirname(FIXTURE), "ma_limits_past.ma.gz"), "rb") as packed, open(past, "wb") as handle:
        handle.write(packed.read())
    PAST = ("all_yzx", "all_zyx", "cycles", "climbs", "low", "flips", "mirrored", "spun", "half", "halves", "led")
    want, at = said_of(past, PAST), past
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with mock.patch.object(_NodeLanding, "_some", staticmethod(lambda names: heard.append(list(names)) or "")):
            MayaSceneImport().import_scene(at)
        limited = {obj.name: sorted(con.type for con in obj.constraints if con.type.startswith("LIMIT_")) for obj in bpy.data.objects if obj.name in PAST}
        check(f"what goes past its limits, lap {lap}: Blender's own is there wherever it leaves what plays alone", {name for name, kinds in limited.items() if kinds} == {"cycles", "climbs", "flips", "halves", "led"}, limited)
        check(f"what goes past its limits, lap {lap}: what it holds nothing of is named, by its axis", heard[-1] == ["|all_yzx.rotateXYZ", "|all_zyx.rotateXYZ", "|low.rotateZ", "|low.scaleX", "|flips.rotateY", "|mirrored.rotateZ", "|spun.rotateZ", "|half.rotateZ"], heard[-1])
        at = os.path.join(tmp, f"past_{lap}.ma")
        told = MaStating.save(at).notices
        home = said_of(at, PAST)
        check(f"what goes past its limits, lap {lap}: each comes home by the keys it left with, and its limits", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})
        check(f"what goes past its limits, lap {lap}: and nothing is told of it", not [line for line in told if "limit" in line.lower()], told)

    # ---- ``ma_limits_beside`` (Maya's own; ``test_maya_scene_trip`` stands and plays it): a turn past its limits
    # between two whole frames alone is found, so its curve holds itself; and what else plays a node (a layer, an
    # expression, a mute) has nothing said against it. Bugs, fixed 2026-12-29.
    beside = os.path.join(tmp, "beside.ma")
    with gzip.open(os.path.join(os.path.dirname(FIXTURE), "ma_limits_beside.ma.gz"), "rb") as packed, open(beside, "wb") as handle:
        handle.write(packed.read())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(beside)
    plays = {name: [*CoreUtils.animating_fcurves(bpy.data.objects[name]), *(curve for _strip, curve in CoreUtils._nla_fcurves(bpy.data.objects[name]))] for name in ("said", "swung", "summed", "asleep", "covered", "sized", "popped", "jumps")}
    held = {name for name, curves in plays.items() if any(OwnLimits.held_by(curve) for curve in curves)}
    check("beside what else plays: each curve that goes past by itself, a layer's too, holds itself", held == {"said", "asleep", "covered", "jumps"}, held)
    check("beside what else plays: a size of 0 lands as the least there is, which a limit holds as Maya's does", [con.type for con in bpy.data.objects["popped"].constraints] == ["LIMIT_SCALE"], held)

    def part_of(name):
        """The object, or the bone, *name* is here."""
        return bpy.data.objects.get(name) or next(obj.pose.bones[name] for obj in bpy.data.objects if obj.type == "ARMATURE" and name in obj.pose.bones)

    def each_once(names):
        """Whether what holds each of *names* is there once, however often it was settled: a second limit, or hold,
        beneath the one a hand moves holds on where it was, and no pose and no file shows it."""
        cons = {name: [con.type for con in part_of(name).constraints if con.type.startswith("LIMIT_")] for name in names}
        curves = [curve for obj in {part_of(name).id_data for name in names} for curve in (*CoreUtils.animating_fcurves(obj), *(curve for _strip, curve in CoreUtils._nla_fcurves(obj)))]
        holds = {(curve.id_data.name, curve.data_path, curve.array_index): sum(held.name.startswith(OwnLimits.HELD) for held in curve.modifiers) for curve in curves}
        return {name: kinds for name, kinds in cons.items() if len(kinds) > 1} | {at: count for at, count in holds.items() if count > 1}

    check("beside what else plays: what holds a node settled anew is there once", not each_once(plays), each_once(plays))
    told = MaStating.save(path).notices
    check("beside what else plays: nothing is said against any", not [line for line in told if "expression" in line or "limit" in line.lower() or "holds itself" in line], told)
    check("beside what else plays: a turn an expression plays beside keeps its three keys", said_of(path, ["said"])["said"][1]["rotateZ"] == [0.0, 4.712, 0.0], said_of(path, ["said"]))

    # ---- ``ma_limits_apart`` (Maya's own): beside what is played by a key a frame here, a channel keeps its own keys
    # (a rig puts no key on what it does not play), and what several layers take together past its limits, which nothing
    # here holds, is named. Bugs, fixed 2026-12-29: eleven keys for three, held at the other side; and unsaid.
    # ``ma_limits_led_layers``: the same where keys or a rig play those limits, and more is played by them, which goes on at
    # the node's own settings. Bugs, fixed 2026-12-29: keys there were 57 times what they were, and what read a bound at Maya's default read none.
    FAR = {f"{how}Far{kind}" for how in ("led", "keyed", "still") for kind in "CJ"}
    LAYERED = tuple(sorted({*FAR, *(name.replace("Far", "Near") for name in FAR)}))
    for scene, names, free in (("ma_limits_apart", ("aimed", "looped", "past"), {"past"}), ("ma_limits_led_layers", LAYERED, FAR)):
        where, said = os.path.join(os.path.dirname(FIXTURE), scene), f"{scene}, lap"
        with gzip.open(where + ".json.gz", "rt", encoding="utf-8") as handle:
            stands = {int(frame): held for frame, held in json.load(handle).items()}
        at = os.path.join(tmp, f"{scene}.ma")
        with gzip.open(where + ".ma.gz", "rb") as packed, open(at, "wb") as handle:
            handle.write(packed.read())
        want = {name: (limits, keys.get("rotateZ")) for name, (limits, keys) in said_of(at, names).items()}
        for lap in (1, 2):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            heard.clear()
            with mock.patch.object(_NodeLanding, "_some", staticmethod(lambda names: heard.append(list(names)) or "")):
                MayaSceneImport().import_scene(at)
            off = apart(blender, stands)
            check(f"{said} {lap}: each stands here where Maya has it, but the ones named (of a bone its head alone is looked at)", set(off) == {name for name in free if name in bpy.data.objects}, off)
            check(f"{said} {lap}: those are named", {f"|{name}.rotation_euler[2]" for name in free} in map(set, heard), heard)
            none = {name for name in free if any(con.type.startswith("LIMIT_") for con in part_of(name).constraints)}
            check(f"{said} {lap}: what holds a node is there once, and nothing of those", not each_once(names) and not none, (each_once(names), none))
            at = os.path.join(tmp, f"{scene}_{lap}.ma")
            bpy.context.scene.frame_set(1)  # what a limit that plays is told to be is what it is then
            MaStating.save(at)
            off = apart(maya(at), stands)
            check(f"{said} {lap}: and all are home where they stood", off == {}, off)
            home = {name: (limits, keys.get("rotateZ")) for name, (limits, keys) in said_of(at, names).items()}
            check(f"{said} {lap}: by the keys they left with, and the limits", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})

    # ---- ``ma_limits_layered`` (Maya's own): a skeleton of twelve limited joints, a layer over three of its channels.
    # What plays a skeleton is read once for all of them. Bug, fixed 2026-12-29: three times a joint, by which a landing
    # grew as the square of its joints. So is what plays the settings of its constraints. Bug, fixed 2026-12-30: 151 times
    # to land these and 123 to save them, by which 600 joints with limits took 44 seconds, not 10.
    where = os.path.join(os.path.dirname(FIXTURE), "ma_limits_layered")
    with gzip.open(where + ".json.gz", "rt", encoding="utf-8") as handle:
        stands = {int(frame): held for frame, held in json.load(handle).items()}
    at = os.path.join(tmp, "layered.ma")
    with gzip.open(where + ".ma.gz", "rb") as packed, open(at, "wb") as handle:
        handle.write(packed.read())
    JOINTS = [f"{chain}{step}" for chain in "abc" for step in range(4)]
    want, reads, read = said_of(at, JOINTS), [], AnimLayers.read.__func__
    walks, walk = [], CoreUtils._nla_fcurves
    counted = lambda: mock.patch.object(CoreUtils, "_nla_fcurves", staticmethod(lambda owner: walks.append(owner.name) or walk(owner)))  # noqa: E731
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        heard.clear(), reads.clear(), walks.clear()
        with mock.patch.object(_NodeLanding, "_some", staticmethod(lambda names: heard.append(list(names)) or "")), mock.patch.object(AnimLayers, "read", classmethod(lambda cls, data: reads.append(data.name) or read(cls, data))), counted():
            MayaSceneImport().import_scene(at)
        check(f"a layered skeleton, lap {lap}: its layers are read for all its joints together", 0 < len(reads) < len(JOINTS), len(reads))
        check(f"a layered skeleton, lap {lap}: and so is what plays its limits", 0 < len(walks) < len(JOINTS), len(walks))
        off = apart(blender, stands)
        check(f"a layered skeleton, lap {lap}: each joint stands here where Maya has it, but those under the one named", set(off) == {"b2", "b3", "b4"}, off)
        past = [name for names in heard for name in names if name.endswith("b1.rotation_euler[2]")]
        check(f"a layered skeleton, lap {lap}: that one is named", len(past) == 1, heard)
        arm = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
        kinds = {name: [con.type for con in arm.pose.bones[name].constraints if con.type.startswith("LIMIT_")] for name in JOINTS}
        check(f"a layered skeleton, lap {lap}: each other has its limit, once", kinds == {name: [] if name == "b1" else ["LIMIT_ROTATION"] for name in JOINTS}, kinds)
        at = os.path.join(tmp, f"layered_{lap}.ma")
        walks.clear()
        with counted():
            MaStating.save(at)
        check(f"a layered skeleton, lap {lap}: on the way home too", 0 < len(walks) < len(JOINTS), len(walks))
        off, home = apart(maya(at), stands), said_of(at, JOINTS)
        check(f"a layered skeleton, lap {lap}: and all are home where they stood", off == {}, off)
        check(f"a layered skeleton, lap {lap}: by the keys they left with, and the limits", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})

    # A bone turned onto other axes takes what holds its curves with it (``RigGraphBuilder._relabel_keys``).
    bpy.ops.wm.read_factory_settings(use_empty=True)
    arm = bpy.data.objects.new("arm", bpy.data.armatures.new("arm"))
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    arm.data.edit_bones.new("b").tail = (0.0, 1.0, 0.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    bone = arm.pose.bones["b"]
    bone.rotation_mode = "XYZ"
    for frame, angle in ((1, 0.0), (20, 6.0)):
        bone.rotation_euler = (angle, 0.0, 0.0)
        bone.keyframe_insert("rotation_euler", index=0, frame=frame)
    AnimUtils.hold_between(AnimUtils.get_fcurves([arm])[0], -0.2, 0.7)
    RigGraphBuilder._relabel_keys(arm, {"b": [(1, 1.0), (0, -1.0), (2, 1.0)]})
    curve = AnimUtils.get_fcurves([arm])[0]
    check("a bone turned onto other axes: what holds its curve turns with it", curve.array_index == 1 and abs(curve.evaluate(20) + 0.7) < 1e-6, (curve.array_index, curve.evaluate(20)))

    # ---- and where the limit plays (``ma_limits_far``): a curve Blender's would hold to another side is held by the widest the limit's keys let it, never by
    # what that is as the scene stands
    far, names = os.path.join(tmp, "far.ma"), ("keyedFar", "wiredFar", "topFar", "offFar", "halfFar", "roundS", "knee")
    with gzip.open(os.path.join(os.path.dirname(FIXTURE), "ma_limits_far.ma.gz"), "rb") as packed, open(far, "wb") as handle:
        handle.write(packed.read())
    want, at = said_of(far, names), far
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(at)
        held = {name: AnimUtils.held_between(next(curve for curve in AnimUtils.get_fcurves([bpy.data.objects[name]]) if curve.data_path == "rotation_euler" and len(curve.keyframe_points) > 1)) for name in ("keyedFar", "wiredFar", "topFar")}
        ends = {name: found and tuple(None if end is None else round(float(np.degrees(end))) for end in found[1:]) for name, found in held.items()}
        check(f"a turn past limits that play, lap {lap}: held by the widest they are, and only where Blender's own is not enough", ends == {"keyedFar": None, "wiredFar": None, "topFar": (None, 60)}, ends)
        at = os.path.join(tmp, f"far_{lap}.ma")
        bpy.context.scene.frame_set(1)
        MaStating.save(at)
        home = said_of(at, names)
        check(f"a turn past limits that play, lap {lap}: each comes home by the keys it left with, and its limits", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})

    # ---- and where no limit of Blender's would hold a node as Maya does (``ma_limits_loose``): nothing here does, and it is said. What it is held
    # within, and what plays that, are properties of the node: they and its own keys go home as the file set them. Bug, fixed 2026-12-29: Blender held it to
    # another side, and it came home by keys of that at every frame, its limit gone; a joint's an IK turns came home with no keys on its limits
    loose, names = os.path.join(tmp, "loose.ma"), ("gate", "past360", "gateBone", "full", "wired", "reads", "readsKeys", "later", "round", "j2")
    with gzip.open(os.path.join(os.path.dirname(FIXTURE), "ma_limits_loose.ma.gz"), "rb") as packed, open(loose, "wb") as handle:
        handle.write(packed.read())

    def played(path, names=names):
        values, out = ptk.MaEval(ptk.MaText.load(path)), {}
        for frame in (1, 5, 9, 14, 24):
            values.go(float(frame))
            for name in names:
                out[name, frame] = [round(v, 2) for v in values.world(values.scene.find(name)[0])]
        return out

    want, plays, at = said_of(loose, names), played(loose), loose
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with mock.patch.object(MayaSceneImport().logger, "warning") as told:
            MayaSceneImport().import_scene(at)
        told = " ".join(str(call.args[0]) for call in told.call_args_list)
        bones = {bone.name: bone for obj in bpy.data.objects if obj.pose for bone in obj.pose.bones}
        here = {name: bpy.data.objects.get(name) or bones[name] for name in names}
        free = ("gate", "past360", "gateBone", "full", "later")
        check(f"no limit of Blender's, lap {lap}: none is made, and each is told", all(not here[name].constraints and f"|{name}.rotation_euler[" in told for name in free), told)
        check(f"no limit of Blender's, lap {lap}: one that does is made, or its curve holds itself, and is not told", len(here["wired"].constraints) > 0 and not any(f"|{name}." in told for name in ("wired", "round")), told)
        check(f"no limit of Blender's, lap {lap}: an IK's joint keeps the keys of its limits, and is told", "j2.rotate" in told and any("maxRotLimit" in curve.data_path for curve in AnimUtils.get_fcurves([here["j2"].id_data])), told)
        at = os.path.join(tmp, f"loose_{lap}.ma")
        bpy.context.scene.frame_set(1)
        MaStating.save(at)
        home, there = said_of(at, names), played(at)
        check(f"no limit of Blender's, lap {lap}: each comes home by the keys it left with, on its limits too", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})
        off = {at: (there[at], plays[at]) for at in plays if max(abs(a - b) for a, b in zip(there[at], plays[at])) > 0.02}
        check(f"no limit of Blender's, lap {lap}: and plays there as it did", not off, dict(list(off.items())[:3]))
    # Saved while it is past them, the file is the same one: no rig of it is lost to the frame it was sent from.
    with open(at, encoding="utf-8") as handle:
        first = handle.read().partition(":time1")
    bpy.context.scene.frame_set(24)
    MaStating.save(at)
    with open(at, encoding="utf-8") as handle:
        last = handle.read().partition(":time1")
    check("no limit of Blender's, saved past them: the file is the same but for its frame", first[0] == last[0] and first[1] == last[1] != "", (len(first[0]), len(last[0])))
    # The bound a rig is not built for is keyed on the node's own setting: once.
    build = RigGraphBuilder._build_linear

    def refused(self, record, params):
        if str(record.target).startswith("/full."):
            raise ptk.RigRefusal("a bound no driver plays")
        build(self, record, params)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    with mock.patch.object(MayaSceneImport().logger, "warning") as told, mock.patch.object(RigGraphBuilder, "_build_linear", refused):
        MayaSceneImport().import_scene(at)
    told = " ".join(str(call.args[0]) for call in told.call_args_list)
    bound = [curve.array_index for curve in AnimUtils.get_fcurves([bpy.data.objects["full"]]) if curve.data_path == '["maxRotLimit"]']
    check("no limit of Blender's: a bound whose rig is not built is keyed on the node's own setting", bound == [2] and "could not be given" not in told, (bound, told))

    # ---- and so a size whose limits play through none, or past each other, on a mirrored node (``ma_limits_mirrored``): Blender's one limit after another
    # leaves a size of none at none, and turns one round by the last's sign. Bug, fixed 2026-12-30: it was held by those, 1 to 2 off unsaid, and its two keys came home as five.
    mirrored, names = os.path.join(tmp, "mirrored.ma"), ("p_cross", "m_cross", "m_cross2", "m_calm", "m_keyed")
    with gzip.open(os.path.join(os.path.dirname(FIXTURE), "ma_limits_mirrored.ma.gz"), "rb") as packed, open(mirrored, "wb") as handle:
        handle.write(packed.read())
    want, plays, at = said_of(mirrored, names), played(mirrored, names), mirrored
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with mock.patch.object(MayaSceneImport().logger, "warning") as told:
            MayaSceneImport().import_scene(at)
        told = " ".join(str(call.args[0]) for call in told.call_args_list)
        free = {name for name in names if not bpy.data.objects[name].constraints}
        check(f"a mirrored size's limits, lap {lap}: none that would hold it otherwise is made, and each is told", free == {"m_cross", "m_keyed"} == {name for name in names if f"|{name}.scale[" in told.partition("go past their node's limits")[2]}, (free, told))
        off = {}
        for frame in (1, 5, 9, 14, 24):
            bpy.context.scene.frame_set(frame)
            sized = {name: bpy.data.objects[name].matrix_world.col[0].length * 100.0 for name in set(names) - free}  # its unit is the centimeter
            off.update({(name, frame): (size, plays[name, frame][:3]) for name, size in sized.items() if abs(size - math.hypot(*plays[name, frame][:3])) > 0.02})
        check(f"a mirrored size's limits, lap {lap}: the others are held as Maya holds them", not off, off)
        at = os.path.join(tmp, f"mirrored_{lap}.ma")
        bpy.context.scene.frame_set(1)
        MaStating.save(at)
        home, there = said_of(at, names), played(at, names)
        check(f"a mirrored size's limits, lap {lap}: each comes home by the keys it left with, on its limits too", home == want, {name: (home[name], want[name]) for name in want if home[name] != want[name]})
        off = {key: (there[key], plays[key]) for key in plays if max(abs(a - b) for a, b in zip(there[key], plays[key])) > 0.02}
        check(f"a mirrored size's limits, lap {lap}: and plays there as it did", not off, dict(list(off.items())[:3]))

    # ---- an end at half a turn is one that was set where the other is told to be none (``RigUtils.NO_END``), and no end of a person's plain
    # limit. Bug, fixed 2026-12-30: a least of -180 beside a most switched on as the scene plays, a limit each, was gone at home.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    apart, plain = (bpy.data.objects.new(name, None) for name in ("apart", "plain"))
    for obj in (apart, plain):
        bpy.context.scene.collection.objects.link(obj)
    RigUtils.limit(apart, "rotation_euler", {0: (-math.pi, None)})
    RigUtils.limit(apart, "rotation_euler", {0: (None, math.radians(30.0))})
    for frame, on in ((1, False), (12, True)):
        apart.constraints[1].use_limit_x = on
        apart.constraints[1].keyframe_insert("use_limit_x", frame=frame)
    of_a_person = plain.constraints.new("LIMIT_ROTATION")
    of_a_person.owner_space, of_a_person.use_legacy_behavior, of_a_person.use_limit_x, of_a_person.min_x, of_a_person.max_x = "LOCAL", True, True, -math.pi, math.pi
    ends = [RigUtils.limits_of(obj).get(("rotation_euler", 0)) for obj in (apart, plain)]
    check("an end at half a turn beside one that is none is an end", ends[1] is None and ends[0] is not None and abs((ends[0][0] or 0.0) + math.pi) < 1e-6, ends)

    # ---- a slider at the end of its limit, which Blender holds in single precision (0.23999999463558197), switches all off in Maya.
    # Bug, fixed 2026-12-30: 6e-08 was left on, and Maya's IK, still solving, turned back every joint a hand did.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    slider, switched = (bpy.data.objects.new(name, None) for name in ("slider", "switched"))
    for obj in (slider, switched):
        bpy.context.scene.collection.objects.link(obj)
    slider.location[0] = slider["reach"] = 0.24
    RigUtils.limit(slider, "location", {0: (0.0, 0.24)})
    switched["on"] = 1.0
    share = switched.driver_add('["on"]').driver
    slid = share.variables.new()
    slid.name, slid.targets[0].id, slid.targets[0].data_path, share.expression = "slid", slider, "location[0]", "1 - slid / 0.24"
    for lap in (1, 2):
        path = os.path.join(tmp, f"slider{lap}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        text = ptk.MaText.load(path)
        node, most = text.find("slider")[0], 0.24 if text.units["linear"] in ("m", "meter") else 24.0
        (shares,) = [node for node in text.nodes.values() if node.type == "multiplyDivide"]
        held = [node.values.get(plug) for plug in ("translateX", "maxTransXLimit")], shares.values.get("operation"), shares.values.get("input2X")
        check(f"lap {lap}: a slider's end is the number it was set to, and what it is a share of is divided by it", held == ([most, most], 2, most), held)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        says = [curve.driver.expression for obj in bpy.data.objects if obj.animation_data for curve in obj.animation_data.drivers]
        check(f"lap {lap}: and its driver here says that number", len(says) == 1 and "0.2399" not in says[0], says)

    # ---- a least past its most, which Maya's parallel evaluation holds to the most and its other way of playing to the least.
    # Bug, fixed 2026-12-30: it played here as the first, and nothing said the scene has two answers.
    crossing = os.path.join(tmp, "crossing.ma")
    with open(crossing, "w") as handle:
        handle.write('//Maya ASCII 2025 scene\nrequires maya "2025";\ncurrentUnit -l centimeter -a degree -t film;\n')
        for name, least, most in (("crosses", 5, 2), ("holds", 2, 5)):
            handle.write(f'createNode transform -n "{name}";\n\tsetAttr ".mntl" -type "double3" {least} -1 -1;\n\tsetAttr ".mxtl" -type "double3" {most} 1 1;\n\tsetAttr ".mtxe" yes;\n\tsetAttr ".xtxe" yes;\n\tsetAttr ".tx" 3;\n')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    told, engine = [], MayaSceneImport()
    kept = type("Kept", (logging.Handler,), {"emit": lambda self, record: told.append(record.getMessage())})()
    engine.logger.addHandler(kept)
    engine.import_scene(crossing)
    engine.logger.removeHandler(kept)
    bpy.context.view_layer.update()
    names = [line for line in told if "least goes past their most" in line]
    check("limits that cross are named, by their channel, and those that do not are not", len(names) == 1 and "|crosses.location[0]" in names[0] and "holds" not in names[0], told)
    stands = {name: round(bpy.data.objects[name].matrix_world.translation[0], 5) for name in ("crosses", "holds")}
    check("and hold as Maya's parallel evaluation does, to the most", stands == {"crosses": 0.02, "holds": 0.03}, stands)

    # ---- of a scene made here, what a driver sets of limits is read off the scene, in one play of it for all: one Maya's would not hold alike is told apart
    bpy.ops.wm.read_factory_settings(use_empty=True)
    owners = []
    for name, most in (("past", 250.0), ("within", 80.0)):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        for frame, angle in ((1, 0.0), (24, most)):
            obj.rotation_euler[0] = np.radians(angle)
            obj.keyframe_insert("rotation_euler", index=0, frame=frame)
        RigUtils.limit(obj, "rotation_euler", {0: (None, float(np.radians(30.0)))})
        obj.constraints[0].driver_add("use_limit_x").driver.expression = "frame > 8"
        owners.append(obj)
    limits, gone = [OwnLimits(obj, [(range(1, 25), AnimUtils.get_fcurves([obj]))]) for obj in owners], []
    player = CoreUtils.frame_player
    with mock.patch.object(CoreUtils, "frame_player", lambda scene=None: lambda frame, subframe=0.0, go=player(scene): (gone.append(frame), go(frame, subframe=subframe))):
        OwnLimits.read_driven(limits)
        alike = [held.alike() for held in limits]
    check("a limit a driver switches on: read off one play for all", gone[:24] == list(range(1, 25)) and gone[24:] in ([], [1]), gone)
    check("a limit a driver switches on: past half a turn, no such limit of Maya's is alike", alike == [False, True], alike)
    # Bug, fixed 2026-12-30: of one that is hidden none of it was read: it was never switched on.
    owners[0].hide_viewport = True
    limits = OwnLimits(owners[0], [(range(1, 25), AnimUtils.get_fcurves([owners[0]]))])
    OwnLimits.read_driven([limits])
    said = [bool(on) for on in limits._takes[0].settings['constraints["%s"].use_limit_x' % owners[0].constraints[0].name]]
    check("a limit a driver switches on: read of a hidden one as well", said == [frame > 8 for frame in range(1, 25)], said)
except Exception:
    lines.append("FAIL " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
