# coding=utf-8
"""Joints a rig sets, or reads, one channel at a time, there and back: turned by an orient, by
the pose their skin was bound in, or both. Each channel stays live in both apps, and each joint
returns with the channels it had.

The scene was written by Maya (``ma_driven_joints.ma.gz``), with where Maya stands each joint and
each locator a joint's channels move (``.json.gz``, centimeters).

Run: blender -b --factory-startup --python blendertk/tests/test_driven_joint_trip.py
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


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_driven_joint_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Matrix

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils._rig_utils import RigUtils

    FIXTURE = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_driven_joints")
    with gzip.open(FIXTURE + ".json.gz", "rt", encoding="utf-8") as handle:
        TRUTH = {int(frame): held for frame, held in json.load(handle).items()}
    first = os.path.join(tmp, "driven.ma")
    with gzip.open(FIXTURE + ".ma.gz", "rb") as packed, open(first, "wb") as handle:
        handle.write(packed.read())
    #: A chain an IK stretches is as near as Blender's solver converges; any other, exact.
    NEAR = {"leg": 0.03}
    CHANNELS = [f"{what}{axis}" for what in ("translate", "rotate", "scale", "jointOrient") for axis in "XYZ"]
    BY_KEYS = {"keyed_j1", "boundkey_j1", "readmid_j1", "readroot_j0"}  # the joints the scene keys

    def apart(stands, of=None):
        """``{chain: (how far off Maya, frame, node)}`` of each chain that stands off (*of*: of
        these nodes alone)."""
        worst = {}
        for frame, held in TRUTH.items():
            here = stands(frame)
            for name, at in held.items():
                if of is not None and name not in of:
                    continue
                off, chain = ptk.RigVerify.worst(abs(a - b) for a, b in zip(here(name), at)), name.split("_")[0]
                if off > NEAR.get(chain[:3], 0.002) and off > worst.get(chain, (0.0,))[0]:
                    worst[chain] = (round(off, 4), frame, name)
        return worst

    def blender(frame):
        bpy.context.scene.frame_set(frame)
        deps = bpy.context.evaluated_depsgraph_get()
        bones = {bone.name: obj for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}

        def at(name):
            if name in bones:
                obj = bones[name].evaluated_get(deps)
                spot = obj.matrix_world @ obj.pose.bones[name].head
            else:
                spot = bpy.data.objects[name].evaluated_get(deps).matrix_world.translation
            return spot[0] * 100.0, spot[2] * 100.0, -spot[1] * 100.0

        return at

    def maya(path):
        text = ptk.MaText.load(path)
        values, nodes = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}

        def stands(frame):
            values.go(float(frame))
            return lambda name: values.world(nodes[name])[12:15]

        def channels(frame):
            values.go(float(frame))
            return {name: [values.number(node, plug) * (math.degrees(1.0) if plug[0] in "rj" else 1.0) for plug in CHANNELS] for name, node in nodes.items() if node.type == "joint"}

        keyed = {name for name, node in nodes.items() if node.type == "joint" and any(text.nodes[uid].type.startswith("animCurve") for uid, _plug in node.sources.values())}
        return stands, channels, keyed, text

    stands, channels, keyed, _text = maya(first)
    check("the reader stands the scene as Maya does", not apart(stands), apart(stands))
    check("the joints the scene keys are the ones named here", keyed == BY_KEYS, keyed)
    want = {frame: channels(frame) for frame in TRUTH}

    source = first
    for trip in ("there", "there again"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        bpy.context.view_layer.update()
        off = apart(blender)
        check(f"{trip}: each joint, and each thing that reads one, stands where Maya's does", not off, off)
        bones = {bone.name: (obj, bone) for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}
        curves = {}
        for obj in {obj for obj, _bone in bones.values()}:
            for fc in AnimUtils.get_fcurves(obj):
                if not fc.mute and fc.data_path.startswith("pose.bones"):
                    curves.setdefault(fc.data_path.split('"')[1], []).append((fc.data_path.rpartition(".")[2], fc.array_index, len(fc.keyframe_points)))
        check(f"{trip}: a channel the scene keys is one channel here, its keys the scene's", [row[0::2] for row in curves.get("keyed_j1", ())] == [("location", 3)], curves.get("keyed_j1"))
        read = sorted(row[0::2] for row in curves.get("readmid_j1", ()))
        check(f"{trip}: so is each of a joint bound turned that a rig reads", read == [("location", 3), ("rotation_euler", 3), ("rotation_euler", 3)], curves.get("readmid_j1"))
        apart_axes = {name for name, (_obj, bone) in bones.items() if not bone.use_local_location}
        check(f"{trip}: a joint turned off its parent's axes moves along those", {"keyed_j1", "mixed_j1", "legt_j1", "bound_j1"} <= apart_axes and "keyed_j2" not in apart_axes, apart_axes)
        counted = {name for name, (obj, _bone) in bones.items() if RigUtils.counted_from(obj.pose.bones[name]) is not None}
        check(f"{trip}: one bound turned and driven, or read, by an angle counts from its orient, and no other", counted == {"boundrot_j1", "boundexp_j1", "readmid_j1", "readroot_j0"}, counted)

        home = os.path.join(tmp, f"{trip.replace(' ', '_')}.ma")
        bridge = MayaBridge()
        bridge.write_transfer(home, params={"RIG_MODE": "rig"})
        stands, channels, keyed, text = maya(home)
        off = apart(stands)
        check(f"{trip}, and home: each stands where it did", not off, off)
        check(f"{trip}, and home: nothing is keyed that was not", keyed == BY_KEYS, keyed ^ BY_KEYS)
        wrong = {}
        for frame in TRUTH:
            here = channels(frame)
            for name, rows in want[frame].items():
                # A leg its stretch holds straight: its knee turns by the root of what its lengths are off.
                near = 0.2 if name.startswith("leg") else 0.02
                for plug, a, b in zip(CHANNELS, rows, here[name]):
                    by = abs(a - b)
                    if not min(by, abs(by - 360.0) if plug[0] in "rj" else by) <= near:  # half a turn, either way about
                        wrong.setdefault(name, (frame, plug, round(a, 3), round(b, 3)))
        check(f"{trip}, and home: each joint holds the channels it had, its orient with them", not wrong, wrong)
        said = [node.name for node in text.nodes.values() if "useLocalLocation" in node.added]
        check(f"{trip}, and home: no axis is noted, the landing's rule says them all", not said, said)
        source = home

    # ---- baked: no rig is built, so no joint is made ready for one, and a second trip is the first
    source, first_home = first, None
    for trip in ("baked", "baked again"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source, rig_mode="bake", use_cache=False)
        bpy.context.view_layer.update()
        left = {bone.name for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.data.bones}  # a bake leaves what a skin hangs on
        off = apart(blender, left)
        check(f"{trip}: each joint left stands where Maya's does", {"bound_j1", "boundrot_j1", "readmid_j1"} <= left and not off, off or left)
        counted = [bone.name for obj in bpy.data.objects if obj.type == "ARMATURE" for bone in obj.pose.bones if RigUtils.counted_from(bone) is not None]
        check(f"{trip}: none counts from its orient", not counted, counted)
        home = os.path.join(tmp, f"{trip.replace(' ', '_')}.ma")
        MayaBridge().write_transfer(home, params={"RIG_MODE": "bake"})
        stands, channels, keyed, text = maya(home)
        off = apart(stands, left)
        check(f"{trip}, and home: each stands where it did", not off, off)
        said = [node.name for node in text.nodes.values() if "useLocalLocation" in node.added]
        check(f"{trip}, and home: no axis is noted", not said, said)
        kinds = sorted((node.type, node.name) for node in text.nodes.values())
        check(f"{trip}, and home: the scene is the same each time", first_home in (None, kinds), set(first_home or ()) ^ set(kinds))
        source, first_home = home, kinds

    # ---- a scene made in Blender: the switch is the bone's own, whichever way a landing would set it
    bpy.ops.wm.read_factory_settings(use_empty=True)
    data = bpy.data.armatures.new("rig")
    rig = bpy.data.objects.new("rig", data)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    tilt = Matrix.Rotation(0.6, 4, "X") @ Matrix.Rotation(0.4, 4, "Z")
    for at, name in enumerate(("own_keyed", "apart_keyed", "apart_still", "own_still")):
        root = data.edit_bones.new(f"{name}_root")
        root.head, root.tail = (at * 3.0, 0.0, 0.0), (at * 3.0, 1.0, 0.0)
        bone = data.edit_bones.new(name)
        bone.tail = (0.0, 0.0, 1.0)
        bone.matrix = Matrix.Translation((at * 3.0, 1.5, 0.0)) @ tilt
        bone.parent, bone.use_local_location = root, name.startswith("own")
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in ("own_keyed", "apart_keyed"):
        for frame, value in ((1, 0.0), (10, 0.7)):
            pose = rig.pose.bones[name]
            pose.location = (0.0, value, 0.0)
            pose.keyframe_insert("location", index=1, frame=frame)

    def spots():
        out = {}
        for frame in (1, 5, 10):
            bpy.context.scene.frame_set(frame)
            held = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
            out.update({(bone.name, frame): held.matrix_world @ bone.head for bone in held.pose.bones})
        return out

    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10
    was, path = spots(), os.path.join(tmp, "made_here.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    text = ptk.MaText.load(path)
    noted = {node.name for node in text.nodes.values() if "useLocalLocation" in node.added}
    check("made here: noted on the bones a landing would set otherwise, and no other", noted == {"own_keyed", "apart_still"}, noted)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    held = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
    switches = {bone.name: bone.use_local_location for bone in held.data.bones if not bone.name.endswith("_root")}
    check("made here, back: each bone's switch is as it was", switches == {"own_keyed": True, "apart_keyed": False, "apart_still": False, "own_still": True}, switches)
    now = spots()
    off = {key: round((now[key] - spot).length, 5) for key, spot in was.items() if not (now[key] - spot).length <= 1e-4}
    check("made here, back: each bone plays as it did", not off, off)
    given = [bone.name for bone in held.data.bones if "useLocalLocation" in bone.keys() or "useLocalLocation" in held.pose.bones[bone.name].keys()]
    check("made here, back: and the note is no property of its own", not given, given)
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
