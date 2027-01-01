# !/usr/bin/python
# coding=utf-8
"""Animation layers in Blender (``AnimLayers``): NLA tracks a person stacked are read as layers,
played together where a reader wants one action, and come home from Maya as the layers they
were; a GLB plays what they play together.

Run: blender -b --factory-startup --python blendertk/tests/test_anim_layers.py
"""

import gzip
import json
import os
import shutil
import struct
import sys
import tempfile
import traceback
from collections import Counter
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_anim_layers_")
try:
    import bpy
    import pythontk as ptk
    from bpy_extras import anim_utils

    import blendertk as btk
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

    FRAMES = (1, 4, 8, 13, 17, 24)
    X, Y, RZ = ("location", 0), ("location", 1), ("rotation_euler", 2)

    def fresh():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 24

    def cube(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def action(name, obj, rows):
        made = bpy.data.actions.new(name)
        slot = made.slots.new(obj.id_type, obj.name)
        bag = anim_utils.action_ensure_channelbag_for_slot(made, slot)
        for (path, index), keys in rows.items():
            curve = bag.fcurves.new(path, index=index)
            for frame, value in keys:
                curve.keyframe_points.insert(frame, value)
            curve.update()
        return made, slot

    def strip(obj, made, blend="REPLACE", at=1, track=None, name=None):
        track = track or (obj.animation_data or obj.animation_data_create()).nla_tracks.new()
        track.name = name or track.name
        held = track.strips.new(made[0].name, at, made[0])
        held.action_slot, held.blend_type = made[1], blend
        return held

    def weigh(held, keys):
        held.use_animated_influence = True
        points = held.fcurves.find("influence").keyframe_points
        points.clear()
        if isinstance(keys, float):
            held.influence = keys
        for frame, value in keys if not isinstance(keys, float) else ():
            points.insert(frame, value)

    def person():
        """A scene a person layered, by the tracks' own default names and by their own."""
        fresh()
        stacked = cube("stacked")
        strip(stacked, action("walk", stacked, {X: ((1, 0), (24, 4)), RZ: ((1, 0), (24, 1))}))
        weigh(strip(stacked, action("sway", stacked, {X: ((1, 0), (12, 2), (24, 0))}), "COMBINE"), 0.5)
        live, slot = action("live", stacked, {RZ: ((1, 0.5), (24, 2))})  # what a person is still keying, over them all
        ad = stacked.animation_data
        ad.action, ad.action_slot, ad.action_blend_type = live, slot, "ADD"
        faded = cube("faded")
        strip(faded, action("under", faded, {X: ((1, 0), (24, 4))}))
        weigh(strip(faded, action("over", faded, {X: ((1, 3), (24, 3)), Y: ((1, 0), (24, 2))}), name="Fade"), ((1, 0), (24, 1)))
        quiet = cube("quiet")
        strip(quiet, action("heard", quiet, {X: ((1, 0), (24, 4))}))
        strip(quiet, action("unheard", quiet, {X: ((1, 9), (24, 9))}), name="Mute")
        quiet.animation_data.nla_tracks["Mute"].mute = True
        clips = cube("clips")
        first = strip(clips, action("cycle", clips, {X: ((1, 0), (5, 1))}))
        first.repeat = 2
        strip(clips, action("run", clips, {X: ((1, 0), (9, 5))}), at=14, track=clips.animation_data.nla_tracks[0]).blend_in = 3
        eased = cube("eased")
        strip(eased, action("flat", eased, {X: ((1, 0), (24, 4))}))
        strip(eased, action("ease", eased, {Y: ((1, 1), (24, 2))}), "ADD").blend_in = 6
        solo = cube("solo")
        strip(solo, action("unplayed", solo, {X: ((1, 0), (24, 4))}))
        strip(solo, action("played", solo, {X: ((1, 2), (24, 0))}), name="Only")
        solo.animation_data.nla_tracks["Only"].is_solo = True

    def places():
        scene, out = bpy.context.scene, {}
        for frame in FRAMES:
            scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in scene.objects:
                rows = obj.evaluated_get(graph).matrix_world
                out[obj.name, frame] = [v for row in rows for v in row]
        return out

    def apart(one, two):
        return {key: round(off, 5) for key in one if (off := max(map(abs, (a - b for a, b in zip(one[key], two.get(key, [9e9] * 16)))))) > 1e-4}

    def tracks():
        return {
            obj.name: [(track.name, track.mute, [(held.blend_type, held.mute, round(held.influence, 3)) for held in track.strips]) for track in obj.animation_data.nla_tracks]
            for obj in bpy.context.scene.objects
            if obj.animation_data
        }

    # --- read, played together, put back ---
    person()
    truth, stood = places(), tracks()
    objects = {obj.name: obj for obj in bpy.context.scene.objects}
    held, rows = btk.AnimLayers.read(objects["stacked"])
    said = [(layer.name, layer.how, layer.weight) for layer in held]
    how = ptk.AnimationLayer
    check("read: each track over the lowest is a layer, and so is the action a person still keys", said == [("NlaTrack.001", how.COMBINE, 0.5), ("live", how.ADD, 1.0)], said)
    check("read: a channel holds what is under the layers and what each gives it", {at: len(parts) for at, parts in rows.items()} == {X: 2, RZ: 2}, rows)
    unsaid = [data.name for data in btk.AnimLayers.unsaid(btk.AnimLayers.blocks(objects.values()))]
    check("read: clips in a row, a strip that fades and a track played alone are no layers", unsaid == ["clips", "eased", "solo"], unsaid)
    with btk.AnimLayers.together_now(objects.values()) as played:
        one = {obj.name: (obj.animation_data.use_nla, bool(obj.animation_data.action)) for obj in played}
        check("together: one action plays each layered object", one == {name: (False, True) for name in ("stacked", "faded", "quiet")}, one)
        check("together: it plays what the layers play", not apart(truth, places()), apart(truth, places()))
    check("together: the tracks are as they were after", tracks() == stood and not apart(truth, places()) and objects["stacked"].animation_data.action.name == "live", tracks())
    # Bug, fixed 2026-12-24: the slot each had last was rewritten, by which an action that waits is found.
    ad = objects["faded"].animation_data
    ad.last_slot_identifier = "OBwas"
    with btk.AnimLayers.together_now([objects["faded"]]):
        pass
    check("together: the slot it had last is the one it had", ad.last_slot_identifier == "OBwas", ad.last_slot_identifier)

    # --- two objects of one action, each with layers of its own rows ---
    # Bug, fixed 2026-12-24: the second had each layer twice.
    fresh()
    pair, add = (cube("one"), cube("two")), ptk.AnimationLayer("Add")
    made, slot = action("both", pair[0], {X: ((1, 0), (24, 4))})
    for obj in pair:
        ad = obj.animation_data_create()
        ad.action, ad.action_slot = made, slot
    btk.AnimLayers.stack({obj: {X: [(None, btk.AnimUtils.get_key_curves(obj.animation_data.action.layers[0].strips[0].channelbags[0].fcurves)[0]), (add, 1.0)]} for obj in pair}, [add])
    held = [[(track.name, track.strips[0].action.name) for track in obj.animation_data.nla_tracks] for obj in pair]
    check("stack: two that share an action have each layer once", held == [[("Base", "both"), ("Add", "Add")]] * 2, held)

    # Bug, fixed 2026-12-29: one that has not all the layers' action keys raised, and a save to Maya wrote no
    # file: the Empty a rig stands in for a node plays that node's action, and has none of its dials.
    fresh()
    pair = [cube("dialed"), cube("plain")]
    pair[0]["dial"] = 0.0
    under, over = (action(name, pair[0], {X: ((1, 0), (24, 4)), ('["dial"]', 0): ((1, 0), (24, 1))}) for name in ("under", "over"))
    for obj in pair:
        strip(obj, under)
        strip(obj, over, "ADD", name="Over")
    rows, stood = [set(btk.AnimLayers.read(obj)[1]) for obj in pair], places()
    check("read: what a shared action keys that its owner has not is none of its channels", rows == [{X, ('["dial"]', 0)}, {X}], rows)
    with btk.AnimLayers.together_now(pair) as played:
        check("together: each plays there as it did", len(played) == 2 and not apart(stood, places()), apart(stood, places()))

    # --- a turn by four numbers: a strip plays it whole, and one that combines turns what is below ---
    # Bug, fixed 2026-12-24: the numbers were added one by one, and one no key held was left as it was.
    fresh()
    WALK = ((0.8, 0.6, 0.0, 0.0), (0.2, -0.3, 0.9, 0.2), (0.5, 0.5, -0.5, 0.5))
    SWAY = ((0.9, 0.0, 0.3, 0.1), (-0.4, 0.7, 0.1, -0.6), (0.7, 0.1, 0.0, -0.7))
    named = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}

    def turns(name, rows, mode, only=(0, 1, 2, 3)):
        return action(name, bpy.data.objects[name], {(named[mode], i): tuple(zip((1, 12, 24), (row[i] for row in rows))) for i in only})

    for mode in named:
        for blend in ("COMBINE", "ADD", "REPLACE"):
            for share in (1.0, 0.4):
                for held, only in (("whole", (0, 1, 2, 3)), ("in part", (1, 2)), ("over none", (0, 1, 2, 3)), ("live", (0, 1, 2, 3)), ("thrice", (0, 1, 2, 3))):
                    obj = cube(f"{mode} {blend} {share} {held}")
                    obj.rotation_mode = mode
                    if held != "over none":
                        strip(obj, turns(obj.name, WALK, mode))
                    if held == "thrice":
                        weigh(strip(obj, turns(obj.name, WALK[::-1], mode), "COMBINE"), ((1, 0.2), (24, 1)))
                    if held == "live":
                        ad = obj.animation_data
                        ad.action, ad.action_slot = turns(obj.name, SWAY, mode)
                        ad.action_blend_type, ad.action_influence = blend, share
                    else:
                        weigh(strip(obj, turns(obj.name, SWAY, mode, only), blend), share)
    truth = places()
    with btk.AnimLayers.together_now(bpy.context.scene.objects):
        off = apart(truth, places())
    check("together: a turn by four numbers plays as its tracks do, whatever each does with what is below it", len(truth) == 360 and not off, sorted({name for name, _frame in off}))

    # --- a GLB plays what they play together ---
    person()
    objects = {obj.name: obj for obj in bpy.context.scene.objects}

    def clips(path):
        with open(path, "rb") as held:
            data = held.read()
        doc = json.loads(data[20 : 20 + struct.unpack("<I", data[12:16])[0]])
        return sorted({doc["nodes"][channel["target"]["node"]]["name"] for channel in clip["channels"]}.pop() for clip in doc.get("animations", ()) if clip["channels"])

    layered = ["stacked", "faded", "quiet"]
    for name in ("clips", "eased", "solo"):
        bpy.data.objects.remove(objects.pop(name))
    truth = places()
    for route, write in (
        ("Export Scene", lambda path: btk.EnvUtils.export_scene(path, "glb")),
        ("the web export", lambda path: btk.LightmapWebExport().export_glb(path)),
    ):
        path = os.path.join(tmp, route.replace(" ", "_") + ".glb")
        write(path)
        found = clips(path)
        check(f"{route}: one clip an object, none of a layer's own", found == sorted(layered), found)
        kept = os.path.join(tmp, "kept.blend")
        bpy.ops.wm.save_as_mainfile(filepath=kept, copy=True)
        fresh()
        bpy.context.scene.render.fps = 24
        bpy.ops.import_scene.gltf(filepath=path)
        for ad in (obj.animation_data for obj in bpy.context.scene.objects if obj.animation_data):
            clip = ad.nla_tracks[0].strips[0]  # Blender's importer plays the first clip of a file alone
            ad.action, ad.action_slot = clip.action, clip.action_slot
        back = {(name.split(".")[0], frame): rows for (name, frame), rows in places().items()}
        check(f"{route}: its GLB plays as the scene does", not apart(truth, back), apart(truth, back))
        bpy.ops.wm.open_mainfile(filepath=kept)

    # Bug/Fixed 2026-12-29: a file's only skeleton had each of its layers as a clip besides, its other bones at rest there.
    fresh()
    bones = bpy.data.armatures.new("rig")
    rig = bpy.data.objects.new("rig", bones)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for at, name in enumerate(("hip", "knee")):
        bone = bones.edit_bones.new(name)
        bone.head, bone.tail = (0, 0, at), (0, 0, at + 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in ("under", "over"):
        rig.animation_data_create().action = bpy.data.actions.new(name)
        for frame, at in ((1, 0.0), (10, 1.0)):
            rig.pose.bones["hip"].location.x = at
            rig.pose.bones["hip"].keyframe_insert("location", index=0, frame=frame)
        track = rig.animation_data.nla_tracks.new()
        track.strips.new(name, 1, rig.animation_data.action).blend_type = "ADD" if name == "over" else "REPLACE"
        rig.animation_data.action = None
    for route, write in (("Export Scene", lambda path: btk.EnvUtils.export_scene(path, "glb", include_skins=True)), ("the web export", lambda path: btk.LightmapWebExport().export_glb(path))):
        path = os.path.join(tmp, "skeleton.glb")
        write(path)
        check(f"{route}: a skeleton's layers are one clip too", len(clips(path)) == 1, clips(path))

    # --- to Maya and home, twice ---
    person()
    truth = places()
    for lap in (1, 2):
        path = os.path.join(tmp, f"home{lap}.ma")
        bridge = MayaBridge()
        warned = []
        bridge.logger.warning = lambda message, *_args, **_kw: warned.append(str(message))
        bridge.write_transfer(path, params={"RIG_MODE": "rig"})
        if lap == 1:
            check("there: what Maya has no layer for is named", any("clips, eased, solo" in line for line in warned), warned)
        text = ptk.MaText.load(path)
        named = sorted(node.name for node in text.nodes.values() if node.type == "animLayer")
        check(f"there, lap {lap}: Maya's own layers", named == ["BaseAnimation", "Fade", "Mute", "NlaTrack_001", "live"], named)
        fresh()
        MayaSceneImport().import_scene(path)
        check(f"home, lap {lap}: it plays the same", not apart(truth, places()), apart(truth, places()))
        # Bug, fixed 2026-12-24: the lowest came home as "BaseAnimation", and the action over them on a track.
        now = tracks()
        want = {
            "stacked": [("NlaTrack", False, "REPLACE"), ("NlaTrack.001", False, "COMBINE")],
            "faded": [("NlaTrack", False, "REPLACE"), ("Fade", False, "REPLACE")],
            "quiet": [("NlaTrack", False, "REPLACE"), ("Mute", True, "REPLACE")],
        }
        found = {name: [(track, mute, held[0][0]) for track, mute, held in now[name]] for name in want}
        check(f"home, lap {lap}: each layer is one again", found == want, found)
        over = bpy.data.objects["stacked"].animation_data
        check(f"home, lap {lap}: and the action over them plays over them", (over.action and over.action.name, over.action_blend_type) == ("live", "ADD"), over.action)
        weight = btk.AnimLayers.read(bpy.data.objects["faded"])[0][0].weight
        check(f"home, lap {lap}: a keyed influence keeps its keys", isinstance(weight, ptk.KeyCurve) and [(key.time, key.value) for key in weight.keys] == [(1.0, 0.0), (24.0, 1.0)], weight)

    # --- a constraint over layers, sent as keys ---
    # Bug, fixed 2026-12-24: its keys were replaced by what the layers beneath it give, up to 4 m off.
    fresh()
    lead, rock = cube("lead"), cube("rock")
    strip(lead, action("leads", lead, {X: ((1, 1), (24, 4)), ("scale", 1): ((1, 1), (24, 2))}))
    rock.location = 3.0, 3.0, 3.0
    for name, kind, target in (("followed", "COPY_LOCATION", lead), ("sized", "COPY_SCALE", lead), ("held", "COPY_LOCATION", rock), ("free", "", None)):
        obj, channel = cube(name), ("scale", 1) if name == "sized" else X
        strip(obj, action(f"{name}_base", obj, {channel: ((1, 1), (24, 2))}))
        strip(obj, action(f"{name}_over", obj, {channel: ((1, 1), (24, 3))}), "COMBINE", name="Over")
        if kind:
            obj.constraints.new(kind).target = target
    truth, path, bridge, warned = places(), os.path.join(tmp, "baked.ma"), MayaBridge(), []
    bridge.logger.warning = lambda message, *_args, **_kw: warned.append(str(message))
    bridge.write_transfer(path, params={"RIG_MODE": "bake"})
    check("sent as keys: what lost its layers is named", any("followed, sized, held" in line for line in warned), warned)
    fresh()
    MayaSceneImport().import_scene(path)
    check("sent as keys: a constraint over layers is in them", not apart(truth, places()), apart(truth, places()))
    check("sent as keys: layers no constraint moves are layers", [len(held) for held in (tracks().get("free") or (),)] == [2], tracks().get("free"))

    # --- layers over what a rig moves, where the rig is left to the bake ---
    # Bug, fixed 2026-12-24: such a channel was keyed as the rig and its layers play it together,
    # then layered again by what each gives it, the rig's part gone.
    path, held = os.path.join(tmp, "over.ma"), os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_angles")
    with gzip.open(held + ".ma.gz", "rb") as said, open(path, "wb") as plain:
        shutil.copyfileobj(said, plain)
    with gzip.open(held + ".json.gz", "rt", encoding="utf-8") as said:
        truth = json.load(said)
    fresh()
    with mock.patch.object(RigGraphBuilder, "REGISTRY", {}):
        MayaSceneImport().import_scene(path)
    left = Counter()
    for frame, said in truth.items():
        bpy.context.scene.frame_set(int(frame))
        bones = {bone.name: obj.matrix_world @ bone.matrix for obj in bpy.data.objects if obj.pose for bone in obj.pose.bones}
        for name, rows in said.items():
            x, y, z = (bones[name] if name in bones else bpy.data.objects[name].matrix_world).translation * 100.0
            left[name] = max(left[name], *(abs(a - b) for a, b in zip((x, z, -y), rows[12:15])))
    left = {name: round(off, 3) for name, off in left.items() if off > 2e-3}
    check("left to the bake: each node stands where Maya has it", len(truth) == 24 and not left, left)

    # --- layers over what a rig moves, muted or weighed here ---
    # Bug, fixed 2026-12-28: such a layer left the rig a share Maya has no layer for, which came back as keys.
    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_layers_over_rides.ma.gz")
    path, home = os.path.join(tmp, "rides.ma"), os.path.join(tmp, "rides_home.ma")
    with gzip.open(fixture, "rb") as said, open(path, "wb") as plain:
        shutil.copyfileobj(said, plain)
    fresh()
    MayaSceneImport().import_scene(path)
    ridden = ("axis", "part", "hair", "lock", "pin", "pip")

    def stands():
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            out.update({(name, frame): tuple(bpy.data.objects[name].matrix_world.translation * 100.0) for name in ridden})
        return out

    def off(one, two):
        return {at: round(by, 4) for at in one if (by := max(abs(a - b) for a, b in zip(one[at], two[at]))) > 2e-3}

    before = stands()
    for name in ridden:
        for track in bpy.data.objects[name].animation_data.nla_tracks:
            track.mute = track.name in ("Over", "Part")
    played = stands()
    check("muted here: each layer is out", {name for name, _frame in off(before, played)} == set(ridden), off(before, played))
    MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
    graph = ptk.MaReading(home).graph()
    graph = graph if isinstance(graph, dict) else graph.to_dict()
    told = {record["target"]["id"].rpartition("/")[2] for record in graph["records"] if record["op"] in ("path", "rivet")}
    check("muted here: what each rides is a record at home", told >= set(ridden), set(ridden) - told)
    fresh()
    MayaSceneImport().import_scene(home)
    check("muted here: landed again it plays the same", not off(played, stands()), off(played, stands()))
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
