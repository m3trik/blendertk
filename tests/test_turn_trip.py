# !/usr/bin/python
# coding=utf-8
"""A turn comes home keyed as it was, and turned as it was at every quarter of a frame, two laps
of each app: Blender's four numbers of a quaternion, or an axis and an angle, on a person's own
keys, and Maya's three angles played as a quaternion (``rotationInterpolation``).

Maya's scene was written by Maya (``ma_quaternion_curves.ma.gz``), with what it plays
(``.json.gz``: each node's angles in degrees, and its axes in the world).

Run: blender -b --factory-startup --python blendertk/tests/test_turn_trip.py
"""

import gzip
import json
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
#: How far a turn may stand from what it was, in degrees: twice what a curve is fitted within.
NEAR = 0.03


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_turn_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk
    from mathutils import Quaternion

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    TURNS = {1: Quaternion(), 7: Quaternion((0.6, 0, 0.8), 0.6), 13: Quaternion((0, 0, 1), -0.6), 19: Quaternion((1, 0, 0), 0.9), 24: Quaternion((0, 1, 0), -0.8)}

    def owners():
        """``{name: an object, or a bone}``."""
        out = {}
        for obj in bpy.context.scene.objects:
            out.update({bone.name: bone for bone in obj.pose.bones} if obj.type == "ARMATURE" else {obj.name: obj})
        return out

    def curves_of(owner):
        path = owner.path_from_id("location").rpartition("location")[0]
        return [curve for curve in AnimUtils.get_fcurves([owner.id_data]) if curve.data_path.startswith(f"{path}rotation_")]

    def keys_of(owner):
        """``(mode, [the frames each curve of the turn is keyed at])``, a person's alone."""
        theirs = [[round(key.co[0], 3) for key in curve.keyframe_points if key.type != "GENERATED"] for curve in curves_of(owner)]
        return owner.rotation_mode, theirs

    def stands(frames):
        """``{name: each one's axes in the world, a row a frame}``."""
        out = {}
        for frame in frames:
            bpy.context.scene.frame_set(math.floor(frame), subframe=frame % 1.0)
            graph = bpy.context.evaluated_depsgraph_get()
            for name, owner in owners().items():
                held = owner.id_data.evaluated_get(graph)
                turn = held.matrix_world if owner == owner.id_data else held.matrix_world @ held.pose.bones[name].matrix
                out.setdefault(name, []).append(np.array(turn.to_3x3().normalized()))
        bpy.context.scene.frame_set(1)
        return {name: np.array(rows) for name, rows in out.items()}

    def apart(was, now, near=NEAR):
        """``{name: how far off it turns, in degrees}`` of each that does."""
        off = {name: float(np.degrees(np.linalg.norm(rows - now[name], axis=(1, 2)).max() / math.sqrt(2.0))) if name in now else math.inf for name, rows in was.items()}
        return {name: round(by, 4) for name, by in off.items() if by > near}

    def sent(name):
        path = os.path.join(tmp, name)
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        return path, ptk.MaText.load(path)

    def landed(path):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)

    def marked(text):
        """The nodes given Blender's way of turning them."""
        return {node.name for node in text.nodes.values() if ptk.MaNodes.TURN_MODE in node.added}

    # Bug, fixed 2026-12-24: an object the landing had since taken away stopped the step, and
    # every turn after it kept its angles.
    from blendertk.env_utils.ma_file.ma_making import MaMaking

    bpy.ops.wm.read_factory_settings(use_empty=True)
    gone, stays = (bpy.data.objects.new(name, None) for name in ("gone", "stays"))
    turns = [(gone, "", "QUATERNION", {}), (stays, "", "QUATERNION", {})]
    bpy.data.objects.remove(gone, do_unlink=True)
    MaMaking.turn(turns)
    check("an object taken away since keeps none of the others from their mode", stays.rotation_mode == "QUATERNION", stays.rotation_mode)

    # ================================================================ a scene of Blender's
    def key(owner, path, values, index=-1):
        for frame, value in values.items():
            if index < 0:
                setattr(owner, path, value)
            else:
                getattr(owner, path)[index] = value
            owner.keyframe_insert(path, index=index, frame=frame)

    def mixed(owner):
        key(owner, "rotation_quaternion", TURNS)
        for curve in curves_of(owner):
            for point, kind in zip(curve.keyframe_points, ("LINEAR", "BEZIER", "CONSTANT", "BEZIER", "BEZIER")):
                point.interpolation = kind

    def small(owner):  # one Maya's own curves play
        key(owner, "rotation_quaternion", {frame: Quaternion().slerp(turn, 0.2) for frame, turn in TURNS.items()})
        for curve in curves_of(owner):
            for point in curve.keyframe_points:
                point.interpolation = "LINEAR"

    def parts(owner):  # W and X, each at frames of its own; Y and Z hold
        owner.rotation_quaternion = (1, 0, 0.3, 0)
        key(owner, "rotation_quaternion", {1: 1.0, 13: 0.9, 24: 0.7}, 0)
        key(owner, "rotation_quaternion", {1: 0.0, 7: 0.3, 19: -0.4}, 1)

    def pulled(owner):  # handles no curve of a third's length has
        key(owner, "rotation_quaternion", TURNS)
        for curve in curves_of(owner):
            point = curve.keyframe_points[2]
            point.handle_left_type = point.handle_right_type = "FREE"
            point.handle_left, point.handle_right = (point.co[0] - 3.5, point.co[1] + 0.15), (point.co[0] + 1.0, point.co[1] - 0.1)

    def followed(owner):  # a constraint takes a part of its turn
        key(owner, "rotation_quaternion", TURNS)
        con = owner.constraints.new("COPY_ROTATION")
        con.target, con.influence = bpy.data.objects["lead"], 0.4

    def angles(owner):
        owner.rotation_mode = "XYZ"
        key(owner, "rotation_euler", {frame: turn.to_euler() for frame, turn in TURNS.items()})

    def spun(owner):
        owner.rotation_mode = "AXIS_ANGLE"
        key(owner, "rotation_axis_angle", {1: (0.2, 0.6, 0, 0.8), 12: (1.5, 0, 0.6, 0.8), 24: (1.0, 0.8, 0.6, 0)})

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end, scene.render.fps = 1, 24, 24

    def link(name, data=None):
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        return obj

    lead = link("lead")
    key(lead, "rotation_euler", {1: (0, 0, 0), 24: (0.5, 0.7, -0.3)})
    for at, make in enumerate((mixed, small, parts, pulled, followed, angles, spun)):
        name = make.__name__
        obj = link(f"{name}_object")
        obj.location, obj.rotation_mode = (3 * at, 3, 0), "QUATERNION"
        make(obj)
        rig = link(f"{name}_rig", bpy.data.armatures.new(name))
        rig.location, bpy.context.view_layer.objects.active = (3 * at, 0, 0), rig
        bpy.ops.object.mode_set(mode="EDIT")
        first, last = (rig.data.edit_bones.new(f"{name}_{part}") for part in ("root", "tip"))
        first.tail, last.head, last.tail, last.roll, last.parent = (0, 0, 1), (0, 0, 1), (0.3, 0.2, 2), 0.7, first
        bpy.ops.object.mode_set(mode="OBJECT")
        for bone in rig.pose.bones:
            make(bone)

    quarters = np.arange(1.0, 24.01, 0.25)
    truth, keyed = stands(quarters), {name: keys_of(owner) for name, owner in owners().items()}
    whole = {name: held for name, held in keyed.items() if not name.startswith("parts")}
    for lap in ("there and back", "and again"):
        path, text = sent(f"{lap}.ma")
        # Maya's own quaternion curves say they are; what rides as three angles says what it was.
        given = marked(text)
        check(f"{lap}: what no curve of Maya's says is given by name, and nothing else", given == {name for name, (mode, _keys) in keyed.items() if len(mode) != 3 and not name.startswith("small")}, given)
        ways = {name: text.find(f"{name}_rotateX")[0].values.get("rotationInterpolation") for name in ("small_object", "small_root", "mixed_object") if text.find(f"{name}_rotateX")}
        check(f"{lap}: Maya's own curves play what they can", ways == {"small_object": 4, "small_root": 4, "mixed_object": None}, ways)
        landed(path)
        now = {name: keys_of(owner) for name, owner in owners().items()}
        differ = {name: (held, now.get(name)) for name, held in whole.items() if now.get(name) != held}
        check(f"{lap}: each turns by its own mode, on a person's own keys", not differ, differ)
        parted = {name: now.get(name) for name in keyed if name.startswith("parts")}
        check(f"{lap}: two numbers keyed apart are four keyed together", set(map(str, parted.values())) == {str(("QUATERNION", [[1.0, 7.0, 13.0, 19.0, 24.0]] * 4))}, parted)
        added = {name for name, owner in owners().items() if any(point.type == "GENERATED" for curve in curves_of(owner) for point in curve.keyframe_points)}
        check(f"{lap}: a tool's key only where a handle was pulled past a third", all(name.startswith("pulled") for name in added), added)
        off = apart(truth, stands(quarters))
        check(f"{lap}: each turns as it did, between its keys too", not off, off)

    # ================================================================ a scene of Maya's
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_quaternion_curves")
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as handle:
        plays = {float(frame): held for frame, held in json.load(handle).items()}
    source = os.path.join(tmp, "source.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as packed, open(source, "wb") as handle:
        handle.write(packed.read())
    frames, up = list(plays), np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], "f8")

    def turned(rows):
        """Each as it turns from where it stood: a bone lies along its own axes, not a joint's."""
        return {name: held @ np.linalg.inv(held[frames.index(1.0)]) for name, held in rows.items()}

    maya = turned({name: np.array([up @ np.reshape(held[name][1], (3, 3)).T @ up.T for held in plays.values()]) for name in plays[1.0]})

    def told(text):
        """``{node: (its order, the way its curves play, the frames they are keyed at)}``."""
        values, out = ptk.MaEval(text), {}
        for name in plays[1.0]:
            node = text.find(name)[0]
            held = [values.keyed(*(values.mixed(node, f"rotate{axis}") or (node, f"rotate{axis}"))) for axis in "XYZ"]
            way = {int(curve.values.get("rotationInterpolation") or 1) for curve in held if curve is not None}
            out[name] = int(values.number(node, "rotateOrder")), way, [[round(key.time, 3) for key in values.key_curve(curve, 24.0).keys if not key.generated] for curve in held if curve is not None]
        return out

    was = told(ptk.MaText.load(source))
    # Each angle by a curve of its own plays as synchronized ones do, and as three of unlike
    # modes; three keyed apart play as three keyed together.
    want = {**was, **{name: (0, {1}, was[name][2]) for name in ("synced", "unlike")}, "uneven": (0, {4}, was["slerp"][2])}
    turning = {"slerp": "QUATERNION", "squad": "QUATERNION", "hip": "QUATERNION", "held": "QUATERNION", "read": "XYZ", "slerp_order": "ZXY", "squad_order": "YXZ", "plain": "XYZ", "plain_order": "XZY"}
    path = source
    for lap in ("from Maya", "from Maya again"):
        landed(path)
        off = apart(maya, turned(stands(frames)))
        check(f"{lap}: each turns as Maya turns it, between its keys and past them", not off, off)
        modes = {name: owners()[name].rotation_mode for name in turning}
        check(f"{lap}: a turn of one axis is a quaternion, one its angles are read of is not", modes == turning, modes)
        path, text = sent(f"{lap}.ma")
        check(f"{lap}: a scene each thing of which lands by rule carries no mark", not marked(text), marked(text))
        now = told(text)
        differ = {name: (held, now[name]) for name, held in want.items() if now[name] != held}
        check(f"{lap}: home on the same keys, each played the way it was", not differ, differ)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
