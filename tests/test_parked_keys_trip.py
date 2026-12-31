# coding=utf-8
"""Keys a person parked in Key Stash, there and home twice: each clip keeps its name, its notes
and its curves, plays nothing until it is retrieved, and plays then what it did where it was
parked. Then the same of a scene Blender made, whose clips move the nodes in Maya's math as a
retrieve moves them here. What the tools of one application keep for the scene alone goes along,
held for that application, and is the scene's own again at home.

The scene and what its clips hold are ``ma_parked`` in ``pythontk/tests/fixtures``, made with
Maya's own Key Stash: ``{"clips": [{"label", "metadata", "objects", "curves": [{"plug", "keys",
"plays": its value at nine frames across it}]}]}``.

Run: blender -b --factory-startup --python blendertk/tests/test_parked_keys_trip.py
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


tmp = tempfile.mkdtemp(prefix="btk_parked_keys_trip_")
try:
    import bpy
    import numpy as np
    import pythontk as ptk

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.anim_utils.key_stash._key_stash import KeyStash
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils.data_nodes import DataNodes
    from pythontk.file_utils.ma_file.ma_records import MaRecords

    fixture = os.path.join(ROOT, "pythontk", "tests", "fixtures", "ma_parked")
    sent = os.path.join(tmp, "sent.ma")
    with gzip.open(fixture + ".ma.gz", "rb") as said, open(sent, "wb") as plain:
        plain.write(said.read())
    with gzip.open(fixture + ".json.gz", "rt", encoding="utf-8") as said:
        truth = {clip["label"]: clip for clip in json.load(said)["clips"]}

    def empty():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        KeyStash.set_persistence(None)  # the store is read again from the scene

    def read(path):
        """``({label: clip}, the file)`` of the Maya file at *path*."""
        scene = ptk.MaTextScene(ptk.MaText.load(path))
        return {clip.label: clip for clip in ptk.MaKeyStash.read(scene, path)}, scene

    def held(scene, said):
        """The keys of one curve of a clip read, and what it plays at nine frames across it."""
        curve = scene.key_curve(said["curve"])
        times = curve.times()
        return [(key.time, key.value) for key in curve.keys], [curve.evaluate(times[0] + (times[-1] - times[0]) * step / 8.0) for step in range(9)]

    def near(got, want, by=2e-4):
        return len(got) == len(want) and bool(np.allclose(np.array(got, "f8"), np.array(want, "f8"), atol=by, rtol=1e-5))

    def live():
        """What plays: every keyed value of the scene's own actions, by object and path."""
        return {(obj.name, curve.data_path, curve.array_index): [tuple(key.co) for key in curve.keyframe_points] for obj in bpy.data.objects for curve in AnimUtils.get_fcurves([obj])}

    # What Maya's tools keep for this scene alone, as they store it.
    PRIVATE, MAYAS, OURS = ptk.Scope.PRIVATE, '{"key": {"rig":  "studio"}}', '{"probe": [1, 2]}'
    text = ptk.MaText.load(sent)
    MaRecords.of(ptk.MaTextScene(text), sent).write(PRIVATE, "light_rigs", MAYAS)
    text.write(sent)

    played = None
    for trip in ("first", "second"):
        empty()
        MayaSceneImport().import_scene(sent)
        told = json.loads(DataNodes.read(PRIVATE, "held_records") or "{}")
        check(f"{trip}: Maya's own records are held for it, read by nothing here", told == {"maya": {"light_rigs": MAYAS}} and not DataNodes.read(PRIVATE, "light_rigs"), told)
        if trip == "first":
            DataNodes.write(PRIVATE, "lightmap_probe", OURS)
        check(f"{trip}: Blender's own are its own again", DataNodes.read(PRIVATE, "lightmap_probe") == OURS, DataNodes.read(PRIVATE, "lightmap_probe"))
        store = KeyStash.active()
        check(f"{trip}: every clip is in Blender's Key Stash, in order", [clip.label for clip in store.clips] == list(truth), [clip.label for clip in store.clips])
        check(f"{trip}: a clip keeps what is noted of it", store.clips and store.clips[0].metadata == truth["box middle"]["metadata"], store.clips and store.clips[0].metadata)
        now = live()
        # (The ball rests where its keys left it: its clip at 15 left a key at 5 alone.)
        check(f"{trip}: what plays keeps the keys that were not parked", [round(time) for time, _v in now["box", "location", 0]] == [1, 30, 40], now.get(("box", "location", 0)))
        check(f"{trip}: nothing parked plays", not [key for key in now if key[1] == "scale" and key[0] == "box"], sorted(now))
        check(f"{trip}: a take of a parked clip leaves no action of its own", not [a.name for a in bpy.data.actions if "key_stash" in a.name], [a.name for a in bpy.data.actions])
        kinds = {key.interpolation for clip in store.clips for _o, path, _i, curve in store.key_curves(clip.clip_id) if "page" in path for key in curve.keys}
        check(f"{trip}: a step stays one", kinds == {"step"}, kinds)
        check(f"{trip}: what plays is the same after both trips", played is None or now.keys() == played.keys() and all(near(now[key], played[key], 1e-3) for key in now), "")
        played = now

        home = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(home, params={"RIG_MODE": "rig"})
        clips, scene = read(home)
        records = MaRecords.of(scene, home)
        check(f"{trip}: Maya's own records are its own again, Blender's held for it", records.read(PRIVATE, "light_rigs") == MAYAS and json.loads(records.read(PRIVATE, "held_records") or "{}") == {"blender": {"lightmap_probe": OURS}}, records.values(PRIVATE))
        check(f"{trip}: every clip is in the file's Key Stash", list(clips) == list(truth), list(clips))
        for label, want in truth.items():
            clip = clips.get(label)
            if clip is None:
                continue
            check(f"{trip}: {label!r} is told by the same objects", [name.split("|")[-1] for name in clip.objects] == want["objects"], clip.objects)
            got = {f"{said['node'].name}.{said['plug']}": held(scene, said) for said in clip.curves}
            wanted = {row["plug"]: (row["keys"], row["plays"]) for row in want["curves"]}
            check(f"{trip}: {label!r} holds the same curves and no other", sorted(got) == sorted(wanted), sorted(got))
            off = {plug: (got[plug], wanted[plug]) for plug in wanted if plug in got and not (near(got[plug][0], wanted[plug][0]) and near(got[plug][1], wanted[plug][1]))}
            check(f"{trip}: {label!r} has the same keys and plays between them", not off, off)
        copies = {said["curve"].id for clip in clips.values() for said in clip.curves}
        read_by = {node.name for node in scene.scene.nodes.values() for source in node.sources.values() if source[0] in copies}
        check(f"{trip}: a parked curve plays nothing", read_by == {ptk.MaKeyStash.REGISTRY}, read_by)
        sent = home

    # Into a scene with a life of its own: the clips come, what the tools keep for the other does not.
    empty()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("mine", bpy.data.meshes.new("mine")))
    MayaSceneImport().import_scene(sent, scene_settings=False)
    check("beside a person's own: the clips come", [clip.label for clip in KeyStash.active().clips] == list(truth), [clip.label for clip in KeyStash.active().clips])
    check("beside a person's own: no record of the other scene's tools", not DataNodes.read(PRIVATE, "held_records") and not DataNodes.read(PRIVATE, "lightmap_probe"), DataNodes.channels(PRIVATE))

    # ------------------------------------------------- a scene Blender made
    empty()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 40

    def tip(name, parent, at, bone=""):
        """An empty that hangs off *parent*: where it stands tells how that turned and grew."""
        obj = bpy.data.objects.new(f"{name}_tip", None)
        scene.collection.objects.link(obj)
        obj.parent, obj.location = parent, at
        if bone:
            obj.parent_type, obj.parent_bone = "BONE", bone
        return obj

    def key(owner, path, rows, kind="BEZIER"):
        for frame, value in rows:
            setattr(owner, path, value)
            owner.keyframe_insert(path, frame=frame)
        block = owner.id_data
        for curve in AnimUtils.get_fcurves([block]):
            for point in curve.keyframe_points if curve.data_path.endswith(path) else ():
                point.interpolation = kind

    made = {}
    for name in ("mover", "spinner", "swinger", "blinker"):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], [], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
        made[name] = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(made[name])
        tip(name, made[name], (0.4, 0.2, 0.7))
    holder = bpy.data.objects.new("holder", None)
    scene.collection.objects.link(holder)
    holder.location, holder.rotation_euler, holder.scale = (1, 2, 0.5), (0.3, 0.5, -0.4), (2, 2, 2)
    made["swinger"].parent = holder
    made["mover"].rotation_euler = (0.2, 0.1, 0.4)
    key(made["mover"], "location", ((3, (0, 0, 0)), (9, (1, 2, 0.5)), (15, (0, -1, 2))))
    key(made["mover"], "rotation_euler", ((3, (0.2, 0.1, 0.4)), (15, (1.4, -0.6, 2.0))))
    made["spinner"].rotation_mode = "QUATERNION"
    key(made["spinner"], "rotation_quaternion", ((5, (1, 0, 0, 0)), (12, (0.7, 0.5, 0.1, -0.2)), (20, (0.2, 0.1, 0.9, 0.3))))
    key(made["swinger"], "rotation_euler", ((4, (0, 0, 0)), (14, (0.5, 1.2, -0.7))))
    key(made["swinger"], "scale", ((4, (1, 1, 1)), (14, (1.5, 0.5, 2.0))), "LINEAR")
    made["blinker"]["page"], made["blinker"]["tint"] = 2, [0.1, 0.2, 0.3]
    for frame, page, tint, off in ((2, 1, 0.5, False), (8, 5, 0.9, True), (16, 3, 0.2, False)):
        made["blinker"]["page"], made["blinker"]["tint"][1] = page, tint
        made["blinker"].hide_viewport = made["blinker"].hide_render = off
        for path in ('["page"]', "hide_viewport", "hide_render"):
            made["blinker"].keyframe_insert(path, frame=frame)
        made["blinker"].keyframe_insert('["tint"]', index=1, frame=frame)
    rig = bpy.data.objects.new("rig", bpy.data.armatures.new("rig"))
    scene.collection.objects.link(rig)
    rig.location = (0, 0, 1)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    above = None
    for name, tail in (("root", (0, 0, 1)), ("bend", (0.6, 0.2, 1.8)), ("end", (1.4, 0.1, 2.0))):
        bone = rig.data.edit_bones.new(name)
        bone.head, bone.tail, bone.roll = (0, 0, 0) if above is None else above.tail, tail, 0.3
        bone.parent, bone.use_connect = above, above is not None
        above = bone
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.pose.bones["bend"].rotation_mode = "XYZ"
    key(rig.pose.bones["bend"], "rotation_euler", ((6, (0, 0, 0)), (18, (0.8, 0.3, -0.9))))
    key(rig.pose.bones["root"], "rotation_quaternion", ((6, (1, 0, 0, 0)), (18, (0.9, 0.1, 0.4, 0.1))))
    # What plays beside the clips.
    tail = tip("still", None, (0, 0, 0))
    key(tail, "location", ((1, (0, 0, 0)), (40, (1, 0, 0))))

    empty_store = KeyStash.active()
    LABELS = {"walk": ["mover"], "spin": ["spinner"], "swing": ["swinger"], "blink": ["blinker"], "pose": ["rig"]}
    for label, objects in LABELS.items():
        empty_store.stash(objects=objects, time_range=(1, 40), label=label, metadata={"by": label})
    # Each rests where a person left it, not where its last key did.
    made["mover"].location, made["mover"].rotation_euler = (0.5, 0, 0), (0.2, 0.1, 0.4)
    made["spinner"].rotation_quaternion = (1, 0, 0, 0)
    made["swinger"].rotation_euler, made["swinger"].scale = (0, 0, 0), (1, 1, 1)
    made["blinker"].hide_viewport = made["blinker"].hide_render = False
    scene.frame_set(1)
    sent = os.path.join(tmp, "made.ma")
    MayaBridge().write_transfer(sent, params={"RIG_MODE": "rig"})

    FRAMES = [2.0, 3.0, 4.0, 5.0, 6.0, 7.5, 9.0, 12.0, 14.0, 15.0, 16.0, 18.0, 20.0]
    TIPS = {"walk": ["mover_tip"], "spin": ["spinner_tip"], "swing": ["swinger_tip"], "pose": ["bend", "end"]}
    crossing = np.array(ptk.SceneCrossing("z", 1.0, "y", "cm").matrix)

    def stands(name):
        """Where the node *name* stands here, in the file's axes and centimeters."""
        bone = rig.pose.bones.get(name)
        at = bpy.data.objects[name].matrix_world.translation if bone is None else rig.matrix_world @ bone.head
        return (crossing @ np.array((*at, 1.0)))[:3]

    def retrieved_there(path):
        """``{label: {frame: {node: where it stands}}}`` in Maya's math, each clip's curves
        wired to what they were parked from; and what each other one holds."""
        found, own = {}, {}
        for label in LABELS:
            clips, text = read(path)
            clip = clips.get(label)
            if clip is None:
                continue
            for said in clip.curves:
                said["node"].sources.pop(said["plug"], None)
                text.scene.wire(said["curve"], "o", said["node"], said["plug"])
                if label == "blink":
                    own[said["plug"]] = held(text, said)[0]
            values = ptk.MaEval(text.scene)
            found[label] = {}
            for frame in FRAMES if label in TIPS else ():
                values.go(frame)
                found[label][frame] = {name: values.world(text.scene.find(name)[0])[12:15] for name in TIPS[label]}
        return found, own

    wanted = {}
    there, own = retrieved_there(sent)
    check("made here: every clip is in the file's Key Stash", list(there) == list(LABELS), list(there))
    names = sorted(own)
    check("made here: a switch, a whole number and one part of a vector are parked as what they are", names[1:] == ["tintY", "visibility"] or names == ["page", "tint1", "visibility"], names)
    check("made here: what hid it hides it", own.get("visibility") == [(2.0, 1.0), (8.0, 0.0), (16.0, 1.0)], own.get("visibility"))
    check("made here: its whole numbers are the same", own.get("page") == [(2.0, 1.0), (8.0, 5.0), (16.0, 3.0)], own.get("page"))
    text = open(sent, encoding="utf-8").read()
    kept = bpy.data.filepath

    # The same retrieved here, one clip at a time.
    blend = os.path.join(tmp, "made.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True)

    def retrieved_here(label):
        store = KeyStash.active()
        clip = next(clip for clip in store.clips if clip.label == label)
        store.retrieve(clip.clip_id)
        out = {}
        for frame in FRAMES:
            scene.frame_set(int(frame), subframe=frame - int(frame))
            out[frame] = {name: stands(name) for name in TIPS[label]}
        return out

    far = {}
    for label in TIPS:
        here = retrieved_here(label)
        wanted[label] = here
        far[label] = ptk.RigVerify.worst((float(np.abs(np.array(there.get(label, {}).get(frame, {}).get(name, (math.inf,) * 3)) - at).max()) for frame, row in here.items() for name, at in row.items() if frame == int(frame)))
    check("made here: each clip moves its nodes in Maya as a retrieve does here (cm)", ptk.RigVerify.worst(far.values()) < 0.02, far)

    # There, home and there again: the clips Maya would hold are the same.
    empty()
    MayaSceneImport().import_scene(sent)
    check("made here: every clip comes home", [clip.label for clip in KeyStash.active().clips] == list(LABELS), [clip.label for clip in KeyStash.active().clips])
    again = os.path.join(tmp, "again.ma")
    MayaBridge().write_transfer(again, params={"RIG_MODE": "rig"})
    second, owned = retrieved_there(again)
    far = {label: ptk.RigVerify.worst((float(np.abs(np.array(second.get(label, {}).get(frame, {}).get(name, (math.inf,) * 3)) - at).max()) for frame, row in here.items() for name, at in row.items() if frame == int(frame))) for label, here in wanted.items()}
    check("made here: and move them the same after a second trip (cm)", ptk.RigVerify.worst(far.values()) < 0.03, far)
    check("made here: and hold the same numbers", sorted(owned) == names and all(near(owned[name], own[name]) for name in names), owned)

    # A scene where nothing plays but what waits lost it, unsaid. Bug, fixed 2026-12-30.
    empty()
    MayaSceneImport().import_scene(sent)
    for obj in bpy.data.objects:
        if obj.animation_data and not obj.name.startswith("data_"):
            obj.animation_data.action = None
    MayaBridge().write_transfer(again, params={"RIG_MODE": "rig"})
    second, owned = retrieved_there(again)
    check("made here: every clip of a scene that stands still is in the file's Key Stash", list(second) == list(LABELS), list(second))
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
