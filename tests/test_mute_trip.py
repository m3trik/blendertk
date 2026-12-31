"""A muted channel there and back: its keys are kept, and play nothing.

Maya mutes one by a ``mute`` node that holds the channel at a number, Blender by a flag on the
curve, whose channel stays as it stands. Each is the other's.

Run: blender --background --factory-startup --python blendertk/tests/test_mute_trip.py
"""

import gzip
import os
import shutil
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for pkg in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, pkg))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_mute_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    def keyed():
        """``{(object, path, index): (whether it is muted, its keys)}``."""
        return {
            (obj.name, curve.data_path, curve.array_index): (curve.mute, [(round(k.co[0], 3), round(k.co[1], 4)) for k in curve.keyframe_points])
            for obj in bpy.data.objects
            for curve in AnimUtils.get_fcurves([obj])
        }

    def mutes(path):
        """``{channel: (what it is held at, the keys behind it)}`` of the file, and the channels
        its other curves set."""
        text = ptk.MaText.load(path)
        values, held, plays = ptk.MaEval(text), {}, set()
        for node in text.nodes.values():
            for plug, (uid, _out) in node.sources.items():
                by = text.nodes[uid]
                if by.type == "mute":
                    curve = values.source(by, "input")[0]
                    held[f"{node.name}.{plug}"] = (round(values.number(by, "hold"), 4), len(values.curve(curve).xs), bool(values.get(by, "mute")))
                elif by.type.startswith("animCurveT") and node.type != "mute":
                    plays.add(f"{node.name}.{plug}")
        return held, plays

    # ---- made in Maya ---------------------------------------------------------------------------
    source = os.path.join(tmp, "made.ma")
    with gzip.open(os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_mutes.ma.gz"), "rb") as packed, open(source, "wb") as plain:
        shutil.copyfileobj(packed, plain)
    was, first = mutes(source), None
    for lap in (1, 2):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(source)
        now, still = keyed(), bpy.data.objects["still"]
        # Bug, fixed 2026-12-30: what lands hidden stood nowhere of its own till something showed it.
        check(f"lap {lap}: a hidden node stands where its channels have it", still.hide_viewport and abs(still.matrix_world.translation.x - still.location.x) < 1e-6 and abs(still.location.x) > 0.1, (tuple(still.matrix_world.translation), tuple(still.location)))
        muted = {key[:2] for key, (mute, _keys) in now.items() if mute}
        wanted = {("still", path) for path in ("rotation_euler", "scale", '["gain"]', '["lean"]', "hide_viewport", "hide_render")}
        check(f"lap {lap}: each channel Maya mutes is muted here", muted == wanted | {("Armature", 'pose.bones["bone"].rotation_euler')}, muted)
        check(f"lap {lap}: with its three keys", all(len(keys) == 3 for mute, keys in now.values() if mute), now)
        check(f"lap {lap}: one whose mute is off plays", not now["still", "location", 0][0], now)
        for frame in (1, 24):
            bpy.context.scene.frame_set(frame)
            check(f"lap {lap}: and stands where it was muted, at {frame}", abs(still["gain"] - 40.0) < 1e-4 and abs(max(still.scale) / min(still.scale) - 40.0) < 1e-4 and still.hide_viewport, (still["gain"], tuple(still.scale), still.hide_viewport))
        source = os.path.join(tmp, f"home{lap}.ma")
        MayaBridge().write_transfer(source, params={"RIG_MODE": "rig"})
        home = mutes(source)
        # An angle attribute of a person's own returns as a plain number, in degrees.
        wanted = {**{key: row for key, row in was[0].items() if row[2]}, "still.lean": (40.0, 3, True)}
        check(f"lap {lap}: home, the same channels are muted, held where they were, over their keys", home[0] == wanted, (home[0], wanted))
        check(f"lap {lap}: and the rest plays", home[1] == {"still.translateX"}, home[1])
        first = first or now
        check(f"lap {lap}: with no key moved", now == first, now)

    # ---- made in Blender ------------------------------------------------------------------------
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 20
    box = bpy.data.objects.new("box", None)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    for obj in (box, rig):
        scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail in (("up", (0, 0, 0), (0, 0, 1)), ("arm", (0, 0, 1), (0, 0, 2))):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
    rig.data.edit_bones["arm"].parent = rig.data.edit_bones["up"]
    bpy.ops.object.mode_set(mode="OBJECT")
    box["gain"] = 0.0
    arm = rig.pose.bones["arm"]
    arm.rotation_mode = "XYZ"
    for frame, by in ((1, 0.0), (10, 1.0), (20, 0.25)):
        box.location, box["gain"], arm.rotation_euler = (by, -by, 2.0 * by), 5.0 * by, (by, 0.0, -by)
        for held, path in ((box, "location"), (box, '["gain"]'), (arm, "rotation_euler")):
            held.keyframe_insert(path, frame=frame)
    for obj, path, index in ((box, "location", 1), (box, '["gain"]', 0), (rig, 'pose.bones["arm"].rotation_euler', 2)):
        next(c for c in AnimUtils.get_fcurves([obj]) if (c.data_path, c.array_index) == (path, index)).mute = True
    box.location.y, box["gain"], arm.rotation_euler[2] = 0.5, 3.0, 0.125
    scene.frame_set(10)
    was = keyed()
    for lap in (1, 2):
        path = os.path.join(tmp, f"away{lap}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        held, plays = mutes(path)
        check(f"Blender's, lap {lap}: three channels are muted in the file, each over its three keys", len(held) == 3 and all(row[1:] == (3, True) for row in held.values()), held)
        check(f"Blender's, lap {lap}: held where they stood", sorted(abs(row[0]) for row in held.values()) == [0.125, 3.0, 50.0], held)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        now = keyed()
        check(f"Blender's, lap {lap}: home as it left", {key: row for key, row in now.items() if row[0]} == {key: row for key, row in was.items() if row[0]}, (now, was))

    # ---- under animation layers --------------------------------------------------------------
    # Bug: what layers play is written as one action, whose muted keys were left out and not named.
    from bpy_extras import anim_utils

    from blendertk.env_utils.ma_file.ma_stating import MaStating

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 20
    box = bpy.data.objects.new("box", None)
    scene.collection.objects.link(box)

    def layer(name, blend, channels):
        """A layer of the box's that keys *channels*, ``{(path, index): (whether it is muted, the value it ends at)}``."""
        action = bpy.data.actions.new(name)
        slot = action.slots.new("OBJECT", "box")
        bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
        for (path, index), (mute, value) in channels.items():
            curve = bag.fcurves.new(path, index=index)
            for frame, by in ((1, 0.0), (10, 0.5), (20, 1.0)):
                curve.keyframe_points.insert(frame, value * by)
            curve.mute = mute
        track = box.animation_data_create().nla_tracks.new()
        track.name = name
        strip = track.strips.new(name, 1, action)
        strip.action_slot, strip.blend_type, strip.extrapolation = slot, blend, "HOLD"

    X, Y, Z = (("location", index) for index in range(3))
    layer("Under", "REPLACE", {X: (False, 2.0), Y: (True, 7.0), Z: (True, 5.0)})
    layer("Over", "COMBINE", {X: (False, 1.0), Z: (False, 3.0), ("rotation_euler", 0): (True, 1.0)})
    box.location.y = 0.5
    for lap in (1, 2):
        path = os.path.join(tmp, f"layered{lap}.ma")
        told = [line for line in MaStating.save(path).notices if "without its muted keys" in line or "without their muted keys" in line]
        held, _plays = mutes(path)
        check(f"layers, lap {lap}: a channel no layer plays is muted, over its keys, held where it stood", held == {"box.translateZ": (-50.0, 3, True)}, held)
        if lap == 1:
            check("layers: the muted keys that stay behind are named", len(told) == 1 and "box.location[2]" in told[0] and "box.rotation_euler[0]" in told[0] and "location[1]" not in told[0], told)
        else:
            check("layers, lap 2: none is left behind", not told, told)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        box = bpy.data.objects["box"]
        curves = [(track.name, curve) for track in box.animation_data.nla_tracks for strip in track.strips for bag in strip.action.layers[0].strips[0].channelbags for curve in bag.fcurves]
        muted = [(name, curve.data_path, curve.array_index, [round(key.co.y, 4) for key in curve.keyframe_points]) for name, curve in curves if curve.mute]
        check(f"layers, lap {lap}: home in the layer it was in, and stands", muted == [("Under", "location", 1, [0.0, 3.5, 7.0])] and abs(box.location.y - 0.5) < 1e-6, (muted, tuple(box.location)))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
