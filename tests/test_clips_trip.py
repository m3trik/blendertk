# coding=utf-8
"""The actions of a Blender scene, there and home twice: those that play and those that wait (a
character's other clips, kept by a fake user, stashed or on a muted track). Each comes home called
as it was, one action with its slots, and waits or plays where it did; the file holds each as an
animation source of Maya's Time Editor, which plays nothing.

Then the same of a scene whose clips all wait, and of the names of what plays through NLA tracks.

Run: blender -b --factory-startup --python blendertk/tests/test_clips_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_clips_trip_")
try:
    import bpy
    import pythontk as ptk
    from bpy_extras import anim_utils
    from mathutils import Euler, Quaternion

    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    STASH = "[Action Stash]"

    def linked(name, data=None):
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        return obj

    def block(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        return linked(name, mesh)

    def clip(name, slots, fake=True):
        """A new action: ``{(a data-block's type, a slot's name): {(path, index): [(frame, value), ...]}}``."""
        action = bpy.data.actions.new(name)
        action.use_fake_user = fake
        for (kind, called), channels in slots.items():
            slot = action.slots.new(kind, called)
            bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
            for (path, index), keys in channels.items():
                curve = bag.fcurves.new(path, index=index)
                for frame, value in keys:
                    curve.keyframe_points.insert(frame, value).interpolation = "BEZIER"
        return action

    def play(data, action, slot=0):
        ad = data.animation_data or data.animation_data_create()
        ad.action, ad.action_slot = action, action.slots[slot]

    def lay(data, track, action, slot=0, strip="", blend="REPLACE", mute=False, lock=False, start=None):
        ad = data.animation_data or data.animation_data_create()
        made = ad.nla_tracks.new()
        made.name = track
        first, last = action.curve_frame_range
        held = made.strips.new(strip or action.name, int(first if start is None else start), action)
        held.name, held.action_slot = strip or action.name, action.slots[slot]
        held.use_sync_length = False
        held.blend_type, held.extrapolation = blend, "HOLD"
        made.mute, made.lock = mute, lock
        return held

    def turned(path, *keys):
        """The four numbers of a bone's turn about X, by ``(frame, degrees)``."""
        out = {(path, index): [] for index in range(4)}
        for frame, angle in keys:
            for index, value in enumerate(Quaternion((1, 0, 0), math.radians(angle))):
                out[path, index].append((frame, value))
        return out

    def plain(value):
        return round(value, 3) if isinstance(value, float) else value

    def curves(action, slot):
        """What each path of *slot* that moves anything holds at nine frames across the action,
        a turn as a quaternion however it is keyed."""
        out, held = {}, {}
        first, last = action.curve_frame_range
        for curve in CoreUtils._slot_fcurves(action, slot):
            held.setdefault(curve.data_path, {})[curve.array_index] = [curve.evaluate(first + (last - first) * step / 8.0) for step in range(9)]
        for path, channels in held.items():
            rest = [1.0, 0.0, 0.0, 0.0] if path.endswith("quaternion") else [1.0] * 3 if path.endswith("scale") else [0.0] * 3 if path.endswith("euler") else [0.0] * (max(channels) + 1)
            rows = [[channels[index][step] if index in channels else rest[index] for index in range(max(len(rest), max(channels) + 1))] for step in range(9)]
            if path.endswith(("rotation_euler", "rotation_quaternion")):
                turns = [Euler(row).to_quaternion() if len(row) == 3 else Quaternion(row).normalized() for row in rows]
                path, rows = path.replace("euler", "quaternion"), list(map(list, turns))
            if any(row != rest for row in rows):
                out[path] = [value for row in rows for value in row]
        for curve in CoreUtils._slot_fcurves(action, slot):  # and the frames a person keyed it at
            if curve.data_path in out:
                out[curve.data_path, "keys"] = sorted({*out.get((curve.data_path, "keys"), ()), *(plain(key.co[0]) for key in curve.keyframe_points if key.type != "GENERATED")})
        return out

    def same(one, two):
        """Whether two things told are one, their numbers as near as a curve fitted anew is."""
        if isinstance(one, dict) and isinstance(two, dict):
            return one.keys() == two.keys() and all(same(one[key], two[key]) for key in one)
        if isinstance(one, list) and isinstance(two, list):
            return len(one) == len(two) and all(map(same, one, two))
        return abs(one - two) < 2e-3 if isinstance(one, float) and isinstance(two, float) else one == two

    def actions():
        """``{an action's name: what it is}``."""
        told = lambda value: list(map(plain, value)) if hasattr(value, "__len__") and not isinstance(value, str) else plain(value)  # noqa: E731
        out = {}
        for action in bpy.data.actions:
            slots = {slot.identifier: curves(action, slot) for slot in action.slots}
            out[action.name] = {"slots": {name: held for name, held in slots.items() if held}, "range": tuple(map(plain, action.frame_range)), "manual": action.use_frame_range, "cyclic": action.use_cyclic, "own": {name: told(value) for name, value in action.items()}}
        return out

    def seats():
        """Where the actions are: what each data-block plays, and its tracks."""
        out = {}
        for obj in bpy.data.objects:
            for data in (obj, getattr(obj.data, "shape_keys", None)):
                ad = data.animation_data if data is not None else None
                if ad is None:
                    continue
                name = obj.name if data is obj else f"{obj.name}'s shapes"
                tracks = [
                    (track.name, track.mute, track.lock, [(strip.name, strip.action.name, strip.action_slot.identifier, plain(strip.frame_start), plain(strip.frame_end), strip.blend_type, plain(strip.influence), *(plain(getattr(strip, name)) for name in ("action_frame_start", "action_frame_end", "repeat", "scale", "mute", "use_reverse", "extrapolation", "blend_in", "blend_out"))) for strip in track.strips])
                    for track in ad.nla_tracks
                ]
                playing = (ad.action.name, ad.action_slot.identifier, ad.action_blend_type if tracks else "", plain(ad.action_influence)) if ad.action is not None and ad.action_slot is not None else None
                if playing or tracks:
                    out[name] = (playing, tracks)
        return out

    def stands():
        """Where each object, each bone of one and each shape stands at seven frames."""
        out = {}
        for frame in (1, 6, 11, 17, 21, 30, 40):
            bpy.context.scene.frame_set(frame)
            for obj in bpy.data.objects:
                held = {obj.name: obj.matrix_world, **{f"{obj.name}.{bone.name}": obj.matrix_world @ bone.matrix for bone in (obj.pose.bones if obj.pose else ())}}
                out.update({(frame, name): [value for row in matrix for value in row] for name, matrix in held.items()})
                out.update({(frame, f"{obj.name}.{key.name}"): key.value for key in (obj.data.shape_keys.key_blocks if getattr(obj.data, "shape_keys", None) else ())})
        bpy.context.scene.frame_set(1)
        return out

    def differs(now, was):
        return {name: (was.get(name), now.get(name)) for name in {*now, *was} if not same(now.get(name), was.get(name))}

    def trips(title, make, sources, quiet=(), one=None, renamed=()):
        """Take the scene *make* makes there and home twice. *sources*: the clips its file holds;
        *one*: ``{object: the action}`` of what plays there as one, its clips on tracks that rest.
        *renamed*: actions that come home called so. Returns what the first write says."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 40
        make()
        scene.frame_set(1)
        made = os.path.join(tmp, "made.blend")
        bpy.ops.wm.save_as_mainfile(filepath=made)
        bpy.ops.wm.open_mainfile(filepath=made)
        for name in quiet:
            bpy.data.actions[name].use_fake_user = False
        was, sat, stood, count = actions(), seats(), stands(), None
        for name in quiet:
            bpy.data.actions[name].use_fake_user = True
            del was[name]
        for name, action in (one or {}).items():
            sat[name] = (action, sat[name][1][0][3][0][2], "REPLACE", 1.0), [(track, True, lock, strips) for track, _mute, lock, strips in sat[name][1]]
        told = []
        for trip in ("first", "second"):
            path = os.path.join(tmp, f"{title.replace(' ', '_')}_{trip}.ma")
            bridge = MayaBridge()
            bridge.logger.warning = lambda text, *_more, _of=told if trip == "first" else []: _of.append(str(text))
            before = {data: data.last_slot_identifier for obj in bpy.data.objects for data in (obj.animation_data,) if data is not None}
            bridge.write_transfer(path, params={"RIG_MODE": "rig"})
            after = {data: data.last_slot_identifier for data in before}
            check(f"{title}, {trip} trip: a write leaves each object the slot it had last", after == before, (before, after))  # bug, fixed 2026-12-24: the next save lost what waits
            text = ptk.MaText.load(path)
            held = sorted(ptk.MaText.given(node) for node in text.nodes.values() if node.type == "timeEditorAnimSource")
            check(f"{title}, {trip} trip: the file holds each clip by its name", held == sorted(sources), held)
            check(f"{title}, {trip} trip: and as many nodes as the last", count in (None, len(text.nodes)), (count, len(text.nodes)))
            count = len(text.nodes)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            MayaSceneImport().import_scene(path)
            off = differs({name: held for name, held in actions().items() if name not in {*(one or {}).values(), *renamed}}, was)
            check(f"{title}, {trip} trip: each action is as it was", off == {}, off)
            off = differs(seats(), sat)
            check(f"{title}, {trip} trip: and where it was", off == {}, off)
            off = differs(stands(), stood)
            check(f"{title}, {trip} trip: and plays what it did", off == {}, off)
        return told

    # -------------------------------------------------- a character's clips, and what else waits
    def character():
        data = bpy.data.armatures.new("Hero")
        rig = linked("Hero", data)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name, head, tail in (("root", (0, 0, 0), (0, 0, 1)), ("arm", (0, 0, 1), (0, 1, 1))):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail = head, tail
        data.edit_bones["arm"].parent = data.edit_bones["root"]
        bpy.ops.object.mode_set(mode="OBJECT")
        arm, root = 'pose.bones["arm"].rotation_quaternion', 'pose.bones["root"].location'
        hero = ("OBJECT", "Hero")
        play(rig, clip("Idle", {hero: turned(arm, (1, 0), (20, 10), (40, 0))}))
        walk = clip("Walk", {hero: {**turned(arm, (1, -30), (13, 30), (25, -30)), (root, 0): [(1, 0.0), (25, 1.5)]}})
        walk.use_frame_range, walk.use_cyclic, walk.frame_start, walk.frame_end = True, True, 1.0, 24.0
        walk["speed"], walk["foot"] = 1.5, "left"
        clip("Run cycle.001", {hero: {**turned(arm, (1, -50), (9, 50), (17, -50)), (root, 0): [(1, 0.0), (17, 3.0)]}})

    def others():
        move = lambda *values: {("location", 0): list(zip((1, 11, 21), values))}  # noqa: E731
        box = block("Box.001")  # a name Maya folds; its action, as Blender names it
        play(box, clip("Box.001Action", {("OBJECT", "Box.001"): move(0.0, 1.0, 2.0)}))
        lay(box, STASH, clip("Old push", {("OBJECT", "Box.001"): move(5.0, 6.0, 7.0)}, fake=False), strip="Pushed", mute=True, lock=True)
        lay(box, "Later", clip("Slow", {("OBJECT", "Box.001"): move(3.0, 3.5, 4.0)}), blend="ADD", mute=True, start=30).scale = 2.0
        face = block("Face")
        face.shape_key_add(name="Basis")
        face.shape_key_add(name="Smile")
        shapes = face.data.shape_keys
        shapes.name = "Key"
        value = ('key_blocks["Smile"].value', 0)
        both = clip("FaceAction", {("OBJECT", "Face"): move(0.0, 0.5, 0.0), ("KEY", "Key"): {value: [(1, 0.0), (21, 1.0)]}})
        play(face, both)
        play(shapes, both, 1)
        clip("Grin", {("KEY", "Key"): {value: [(1, 1.0), (9, 0.0)]}})
        door = block("Door")  # renamed since it was keyed
        play(door, clip("CubeAction", {("OBJECT", "Cube"): move(1.0, 0.0, 1.0)}))
        clip("Slam", {("OBJECT", "Cube"): move(0.0, 4.0, 4.0)})
        one, two = block("Twin"), block("Twin.001")  # a copy, which shares its action
        for twin in (one, two):
            play(twin, bpy.data.actions.get("TwinAction") or clip("TwinAction", {("OBJECT", "Twin"): move(2.0, 1.0, 2.0)}))
        clip("Nobody's", {("OBJECT", "Gone"): {('["none"]', 0): [(1, 0.0), (5, 1.0)]}})
        eye = linked("Eye", bpy.data.cameras.new("Eye"))
        play(eye.data, clip("Zoom", {("CAMERA", "Eye"): {("lens", 0): [(1, 35.0), (21, 50.0)]}}))

    trips("a character", character, ["Idle", "Walk", "Run cycle.001"])
    said = trips("what waits", others, ["Old push", "Slow", "Grin", "CubeAction", "Slam", "TwinAction"], quiet=["Nobody's", "Zoom"], renamed={"EyeAction"})
    for told in ("1 action (Nobody's) stays behind, which nothing plays (kept by a fake user).", "1 action (Zoom) lands without its name (a camera's)."):
        check(f"what waits: the write says {told!r}", told in said, said)

    # -------------------------------------------------- a scene whose clips all wait
    def waits():
        block("Still")
        clip("Hop", {("OBJECT", "Still"): {("location", 2): [(1, 0.0), (6, 1.0), (11, 0.0)], ("rotation_euler", 1): [(1, 0.0), (11, 1.0)]}})

    trips("all wait", waits, ["Hop"])

    # -------------------------------------------------- what plays through tracks
    def tracks():
        move = lambda *values: {("location", 0): list(zip((1, 11, 21), values))}  # noqa: E731
        lamp, ball = block("Lamp"), block("Ball")
        sway = clip("Sway", {("OBJECT", "Lamp"): move(0.0, 1.0, 2.0)})
        lay(lamp, "NlaTrack", sway)
        sway["take"], sway.use_frame_range, sway.frame_start, sway.frame_end = 3, True, 1.0, 30.0
        nudge = clip("Nudge", {("OBJECT", "Lamp"): move(0.5, 0.0, 0.5)})
        nudge["gait"] = 2  # bug, fixed 2026-12-24: one on an action that plays as a layer stopped the write
        lay(lamp, "Adjust", nudge, strip="A little", blend="COMBINE")
        play(lamp, clip("Tweak", {("OBJECT", "Lamp"): move(0.0, 0.2, 0.0)}))
        lamp.animation_data.action_blend_type = "ADD"
        lay(ball, "NlaTrack", clip("Roll", {("OBJECT", "Ball"): move(1.0, 1.0, 3.0)}))
        lay(ball, "Adjust", clip("Nudge ball", {("OBJECT", "Ball"): move(0.5, 0.1, 0.5)}), blend="COMBINE")

        lay(block("Bell"), "Pushed down", clip("Ring", {("OBJECT", "Bell"): move(0.0, 3.0, 0.0)}), strip="Ringing")

    trips("tracks", tracks, ["Sway", "Nudge", "Roll", "Nudge ball", "Ring"])

    # -------------------------------------------------- a bone that layers turn by quaternion:
    # no channel of Maya's is one of its four numbers, so they play as one, and each clip waits.
    # Bug, fixed 2026-12-24: that one was up to 2.6 degrees off, and the clips were lost.
    def turns():
        data = bpy.data.armatures.new("Arm")
        rig = linked("Arm", data)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        bone = data.edit_bones.new("arm")
        bone.head, bone.tail = (0, 0, 1), (0, 1, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        path = 'pose.bones["arm"].rotation_quaternion'
        about = lambda axis, *keys: {(path, index): [(frame, Quaternion(axis, math.radians(angle))[index]) for frame, angle in keys] for index in range(4)}  # noqa: E731
        lay(rig, "Base", clip("Reach", {("OBJECT", "Arm"): about((1, 0, 0), (1, 0), (21, 80))}))
        lay(rig, "Adjust", clip("Twist", {("OBJECT", "Arm"): about((0, 1, 0), (1, 0), (21, 60))}), blend="COMBINE")

    trips("turns", turns, ["Reach", "Twist"], one={"Arm": "ArmAction"})

    # -------------------------------------------------- strips as they were laid, each track in its place.
    # Bug, fixed 2026-12-24: a repeat came home as a stretch, a trim squeezed the whole action, a second
    # strip of one action was lost, and a track of two strips came home as two tracks.
    move = lambda *values: {("location", 0): list(zip((1, 11, 21), values))}  # noqa: E731

    def placed():
        box = block("Box")
        of = lambda name, *values: clip(name, {("OBJECT", "Box"): move(*values)}, fake=False)  # noqa: E731
        lay(box, STASH, of("Stashed", 9.0, 8.0, 7.0), mute=True, lock=True)
        lay(box, "Base", of("Sway", 0.0, 1.0, 2.0))
        lay(box, "Kept", of("Twice", 1.0, 2.0, 3.0), mute=True).repeat = 2.0
        lay(box, "Adjust", of("Nudge", 0.5, 0.0, 0.5), blend="COMBINE")
        trimmed = lay(box, "Trimmed", of("Cut", 4.0, 5.0, 4.0), mute=True, start=30)
        trimmed.action_frame_start, trimmed.action_frame_end, trimmed.use_reverse = 6.0, 16.0, True
        trimmed.blend_in, trimmed.blend_out = 2.0, 4.0  # bug, fixed 2026-12-25: moving a strip to its place lost its fade
        row = lay(box, "Row", of("Step", 0.0, 2.0, 0.0), mute=True)
        for name, action, start in (("Step again", row.action, 30), ("Other", of("Hop", 0.0, 3.0, 0.0), 60)):
            strip = box.animation_data.nla_tracks[-1].strips.new(name, start, action)
            strip.name, strip.action_slot = name, action.slots[0]
        row.mute = True

    trips("placed", placed, ["Stashed", "Sway", "Twice", "Nudge", "Cut", "Step", "Hop"])

    # -------------------------------------------------- one action in many places: it plays on one
    # object and waits on another, or plays and waits on one, or is laid for two that share it, each
    # when it is its turn. Bug, fixed 2026-12-24: it had one place, and what else it had was lost.
    def shared():
        one, two, three = block("One"), block("Two"), block("Three")
        walk, jump = clip("Walk", {("OBJECT", "One"): move(0.0, 1.0, 2.0)}), clip("Jump", {("OBJECT", "Three"): move(0.0, 4.0, 0.0)})
        play(one, walk)
        lay(two, "Kept", walk, mute=True)
        play(three, jump)
        lay(three, "Kept", jump, mute=True)
        both = clip("Both", {("OBJECT", "Four"): move(0.0, 1.0, 5.0)})
        for name, start in (("Four", 1), ("Five", 11)):
            lay(block(name), "Moved", both, start=start).scale = 0.5

    trips("shared", shared, ["Walk", "Jump", "Both"])

    # -------------------------------------------------- strips no layer is: in a row, repeated, stretched,
    # faded, held under another's fade, a walk that loops on a rig, one beside a muted track. Each is a
    # clip of Maya's Time Editor and comes home as it was laid; before 2026-12-26 all of them were keys.
    def laid():
        def then(obj, name, start, **more):
            track = obj.animation_data.nla_tracks[-1]
            strip = track.strips.new(name, start, bpy.data.actions[name])
            strip.name, strip.action_slot, strip.use_sync_length, strip.extrapolation = name, strip.action.slots[0], False, "HOLD_FORWARD"
            for word, value in more.items():
                setattr(strip, word, value)

        of = lambda obj, name, *values: clip(name, {("OBJECT", obj.name): move(*values)}, fake=False)  # noqa: E731
        row, twice, fades = block("Row"), block("Twice"), block("Fades")
        lay(row, "Row", of(row, "Step", 0.0, 2.0, 1.0))
        of(row, "Hop", 1.0, 3.0, 0.0)
        then(row, "Hop", 26, scale=0.5)
        lay(twice, "Loop", of(twice, "Swing", 0.0, 1.0, 0.0)).repeat = 1.5
        lay(fades, "Low", of(fades, "Lean", 0.0, 1.0, 2.0)).frame_end = 11.0
        fades.animation_data.nla_tracks[0].strips[0].action_frame_end = 11.0
        lay(fades, "High", of(fades, "Rise", 4.0, 5.0, 6.0), start=15).blend_in = 6.0
        lay(fades, "Kept", of(fades, "Off", 9.0, 8.0, 9.0), mute=True)
        data = bpy.data.armatures.new("Arm")
        rig = linked("Arm", data)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name in ("upper", "lower"):
            bone = data.edit_bones.new(name)
            bone.head, bone.tail = (0, 0, 1), (0, 1, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        turns = {channel: keys for name in ("upper", "lower") for channel, keys in turned(f'pose.bones["{name}"].rotation_quaternion', (1, 0), (6, 60), (11, 0)).items()}
        lay(rig, "Walk", clip("Walk", {("OBJECT", "Arm"): turns}, fake=False)).repeat = 2.0
        lay(block("Plain"), "Plain", clip("Sit", {("OBJECT", "Plain"): move(0.0, 1.0, 1.5)}))
        added = block("Added")
        lay(added, "Row", of(added, "Push", 0.0, 1.0, 0.0), blend="ADD")
        of(added, "Pull", 0.0, 2.0, 0.0)
        then(added, "Pull", 26, blend_type="ADD")

    said = trips("laid", laid, ["Step", "Hop", "Swing", "Lean", "Rise", "Off", "Walk", "Sit", "Push", "Pull"], one={"Added": "AddedAction"})
    text = ptk.MaText.load(os.path.join(tmp, "laid_second.ma"))
    values = ptk.MaEval(text)
    held = sorted(clip.laid.name for clip in values.editor.clips)
    check("laid: each is a clip of the Time Editor, a plain one none", held == ["Hop", "Lean", "Off", "Rise", "Step", "Swing", "Walk"], held)
    check("laid: what no clip plays so is keys, and named", any("play as keys: Added." in line for line in said), said)

    # -------------------------------------------------- what a person gave an action, whatever they
    # called it. Bug, fixed 2026-12-24: a name Maya cannot hold stopped the write. Bug, fixed 2026-12-25:
    # one called as a mark of the converter's own was lost, unsaid.
    def noted():
        given = {"Tool Version": 2, "1st": "a", "message": 5, "nodeState": 3, "s": 500.0, "start": 7, "tint": [0.5, 0.25, 0.125], "givenName": "Bo", "lastSlotIdentifier": 4}
        box, lamp = block("Box"), block("Lamp")
        play(box, clip("Push", {("OBJECT", "Box"): move(0.0, 1.0, 2.0)}))
        lay(lamp, "Base", clip("Sway", {("OBJECT", "Lamp"): move(0.0, 1.0, 2.0)}))
        lay(lamp, "Adjust", clip("Nudge", {("OBJECT", "Lamp"): move(0.5, 0.0, 0.5)}), blend="COMBINE")
        clip("Rest", {("OBJECT", "Box"): move(3.0, 1.0, 3.0)})
        for action in bpy.data.actions:
            for name, value in given.items():
                action[name] = value
        box["givenName"], box["rotationMode"] = "Bo", 3

    trips("noted", noted, ["Push", "Sway", "Nudge", "Rest"])
    has = dict(bpy.data.objects["Box"].items()) if "Box" in bpy.data.objects else {}
    check("noted: an object keeps what a person gave it by such a name", (has.get("givenName"), has.get("rotationMode")) == ("Bo", 3), has)

    # -------------------------------------------------- eased keys that wait, and what no key says.
    # Bug, fixed 2026-12-24: an eased channel that waits was lost, and an action of modifiers alone, unsaid.
    def eased():
        block("Box")
        spring = clip("Spring", {("OBJECT", "Box"): {("location", index): [(1, 0.0), (17, 2.0 + index)] for index in range(3)}})
        for curve, way in zip(CoreUtils._slot_fcurves(spring), ("BOUNCE", "ELASTIC", "BEZIER")):
            curve.keyframe_points[0].interpolation = way
        noisy = clip("Noisy", {("OBJECT", "Box"): {("location", 0): []}})
        CoreUtils._slot_fcurves(noisy)[0].modifiers.new("NOISE")
        bpy.data.actions.new("Empty").use_fake_user = True
        spring.pose_markers.new("hit").frame = 5

    said = trips("eased", eased, ["Spring"], quiet=["Noisy", "Empty"])
    for name, why in (("Noisy", "moved by modifiers alone"), ("Empty", "holds no keys")):
        check(f"eased: the write says {name} stays, {why}", any(name in line and why in line for line in said), said)
    # Bug, fixed 2026-12-25: a marker of an action that waits was lost, unsaid.
    check("eased: and that a marker of what waits does", any("1 marker (hit) stays behind, of an action (Spring)" in line for line in said), said)

    # -------------------------------------------------- what tracks play otherwise than layers do, and what rides it.
    # Bug, fixed 2026-12-25: a property of an object's own that clips in a row play stood still at home.
    def ridden():
        box, rider = block("Box"), block("Rider")
        box["glow"] = 0.0
        rider.constraints.new("COPY_LOCATION").target = box
        glows = {**move(0.0, 4.0, 1.0), ('["glow"]', 0): [(1, 0.0), (21, 3.0)]}
        lay(box, "Row", clip("Step", {("OBJECT", "Box"): glows}, fake=False))
        strip = box.animation_data.nla_tracks[-1].strips.new("Step again", 30, bpy.data.actions["Step"])
        strip.action_slot = strip.action.slots[0]

    bpy.ops.wm.read_factory_settings(use_empty=True)
    ridden()
    path = os.path.join(tmp, "ridden.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    text = ptk.MaText.load(path)
    values, own, rides = ptk.MaEval(text), text.find("Box")[0], text.find("Rider")[0]
    values.go(40.0)
    check("ridden: a property clips in a row play is played", 1.0 < values.number(own, "glow") < 2.0, values.number(own, "glow"))
    drives = values.source(rides, "translateX")
    check("ridden: and what rides them is a constraint still", drives is not None and "Constraint" in drives[0].type, drives and drives[0].type)

    # -------------------------------------------------- shapes that land applied, whose keys go with them.
    # Bug, fixed 2026-12-25: the clips of such a mesh were lost, unsaid; one another mesh has too is kept.
    def applied():
        face, twin = block("Face"), block("Twin")
        for obj in (face, twin):
            obj.shape_key_add(name="Basis")
            obj.shape_key_add(name="Smile").data[0].co.z = 1.0
        face.modifiers.new("Solidify", "SOLIDIFY").thickness = 0.2
        face.modifiers.new("Remesh", "REMESH").mode = "SHARP"
        keys = {name: [(1, a), (10, b)] for name, a, b in (("Grin", 0.0, 1.0), ("Frown", 1.0, 0.0), ("Both", 0.0, 0.5))}
        grin, frown, both = (clip(name, {("KEY", "Key"): {('key_blocks["Smile"].value', 0): rows}}) for name, rows in keys.items())
        play(face.data.shape_keys, frown)
        lay(face.data.shape_keys, "Kept", grin, mute=True)
        lay(face.data.shape_keys, "Shared", both, mute=True)
        play(twin.data.shape_keys, both)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    applied()
    path, warned, bridge = os.path.join(tmp, "applied.ma"), [], MayaBridge()
    bridge.logger.warning = lambda text, *_more: warned.append(str(text))
    bridge.write_transfer(path, params={"RIG_MODE": "rig"})
    lost = [line for line in warned if "what is moved so is not in the file" in line]
    check("applied: each clip that goes with the shapes is named", len(lost) == 1 and all(name in lost[0] for name in ("Grin", "Frown", "Both", "Face")), warned)
    text = ptk.MaText.load(path)
    kept = [ptk.MaText.given(node) for node in text.nodes.values() if node.type == "timeEditorAnimSource"]
    check("applied: but one that stands on another mesh crosses", kept == ["Both"], kept)

    # Bug, fixed 2026-12-25: shape keys of a mesh with no point left stopped the save.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bare = bpy.data.objects.new("Bare", bpy.data.meshes.new("Bare"))
    bpy.context.collection.objects.link(bare)
    bare.shape_key_add(name="Basis"), bare.shape_key_add(name="Grin")
    block("Box")
    path = os.path.join(tmp, "bare.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    check("bare: a mesh of no points, with shape keys, is saved with the rest", os.path.exists(path) and bool(ptk.MaText.load(path).find("Box")))

    # -------------------------------------------------- one object, two slots of one action: a clip keys each channel once
    bpy.ops.wm.read_factory_settings(use_empty=True)
    both, path, warned, bridge = clip("Both", {("OBJECT", "Box"): move(0.0, 5.0, 0.0), ("OBJECT", "Other"): move(1.0, 0.0, 1.0)}), os.path.join(tmp, "slots.ma"), [], MayaBridge()
    play(block("Box"), both)
    lay(bpy.data.objects["Box"], "Kept", both, slot=1, mute=True)
    bridge.logger.warning = lambda text, *_more: warned.append(str(text))
    bridge.write_transfer(path, params={"RIG_MODE": "rig"})
    check("slots: the second is said to stay, and no track lands with the first's keys", any("Both, Other" in line for line in warned) and "nlaTracks" not in ptk.MaText.load(path).find("Box")[0].added, warned)

    # -------------------------------------------------- an object whose data has keys of its own, both called
    # alike: Blender numbers the action made last, and that is no name anybody gave it. Bug, fixed
    # 2026-12-30: the object's went to Maya as a clip. One numbered beside nothing of its data's keeps its name.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lamp, path = linked("Lamp", bpy.data.lights.new("Lamp", "POINT")), os.path.join(tmp, "numbered.ma")
    play(lamp.data, clip("LampAction", {("LIGHT", "Lamp"): {("energy", 0): [(1, 10.0), (20, 50.0)]}}))
    play(lamp, clip("LampAction", {("OBJECT", "Lamp"): move(0.0, 5.0, 0.0)}))
    play(block("Box"), clip("BoxAction.001", {("OBJECT", "Box"): move(0.0, 5.0, 0.0)}))
    was = {data.bl_rna.name: data.animation_data.action.name for data in (lamp, lamp.data)}
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    text = ptk.MaText.load(path)
    held = [ptk.MaText.given(node) for node in text.nodes.values() if node.type == ptk.MaClips.NODE]
    check("numbered: Blender's own number after a name makes no clip, but one a person gave does", was["Object"] == "LampAction.001" and held == ["BoxAction.001"], (was, held))

    # -------------------------------------------------- what is linked from another file crosses as what
    # is here. Bug, fixed 2026-12-24: its waiting keys went to the local object of its name.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    box = block("Box")
    play(box, clip("Lib walk", {("OBJECT", "Box"): move(0.0, 5.0, 0.0)}))
    lay(box, "Kept", clip("Lib rest", {("OBJECT", "Box"): move(6.0, 7.0, 8.0)}), mute=True)
    library, path = os.path.join(tmp, "library.blend"), os.path.join(tmp, "linked.ma")
    bpy.ops.wm.save_as_mainfile(filepath=library)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    play(block("Box"), clip("BoxAction", {("OBJECT", "Box"): move(1.0, 1.0, 2.0)}))
    with bpy.data.libraries.load(library, link=True) as (_there, here):
        here.objects = ["Box"]
    bpy.context.collection.objects.link(here.objects[0])
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    where = {playing[0]: [(track[0], track[3][0][1]) for track in tracks] for playing, tracks in seats().values()}
    check("linked: each object has its own actions", where == {"BoxAction": [], "Lib walk": [("Kept", "Lib rest")]}, where)
except Exception:
    lines.append("FAIL the run -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = sum(line.startswith("FAIL") for line in lines)
print(f"===RESULT: {'PASS' if not failed else 'FAIL'}=== ({len(lines) - failed}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if failed else 0)
