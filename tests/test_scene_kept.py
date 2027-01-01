# coding=utf-8
"""A scene written as a Maya file is left as it was, written whole or met by a fault half way.

The write changes what it has to of the scene a person has open, for as long as it reads it: the
names Maya cannot hold, a frame rate it has no unit for, what is hidden or left out of the view, an
armature at rest, a parenting that bends, what the NLA plays, the frame. Everything the open file
holds is compared before and after (``scene_states.scene_holds``), once for the write as it is and
once for a fault raised at each place that has something to put back.

Run: blender -b --factory-startup --python blendertk/tests/test_scene_kept.py

Added: 2026-12-28
"""

import os
import shutil
import sys
import tempfile
import traceback
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _path in (HERE, *(os.path.join(ROOT, _repo) for _repo in ("pythontk", "uitk", "blendertk"))):
    sys.path.insert(0, _path)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_scene_kept_")
try:
    import bpy
    import pythontk as ptk
    import scene_states

    from blendertk.anim_utils.anim_layers import AnimLayers
    from blendertk.anim_utils.shots.shot_sequencer.sequencer_host import SequencerHost
    from blendertk.env_utils._env_utils import EnvUtils
    from blendertk.env_utils.fbx_utils import FbxUtils
    from blendertk.env_utils.ma_file._clips import Clips
    from blendertk.env_utils.ma_file._parented import Parented
    from blendertk.env_utils.ma_file._said import SceneSaid
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.usd import UsdUtils
    from blendertk.env_utils.web_export import LightmapWebExport
    from blendertk.rig_utils._node_switches import NodeSwitches
    from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

    class Fault(Exception):
        """Raised where a write is made to fail."""

    def mesh(name):
        made = bpy.data.meshes.new(name)
        made.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)], [], [(0, 1, 2), (0, 2, 3)])
        return made

    def add(name, data=None, home=None, at=(0, 0, 0)):
        obj = bpy.data.objects.new(name, data)
        (home or bpy.context.scene.collection).objects.link(obj)
        obj.location = at
        return obj

    def keyed(obj, path, *keys):
        for frame, value in keys:
            setattr(obj, path, value)
            obj.keyframe_insert(path, frame=frame)
        return obj.animation_data.action

    def collection(name, above=None):
        made = bpy.data.collections.new(name)
        (above or bpy.context.scene.collection).children.link(made)
        return made

    def entry(*names):
        found = bpy.context.view_layer.layer_collection
        for name in names:
            found = found.children[name]
        return found

    def armature(name, data=None):
        rig = add(name, data or bpy.data.armatures.new(name))
        if data is None:
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            for at, bone in enumerate(("hip.L", "knee.L")):
                made = rig.data.edit_bones.new(bone)
                made.head, made.tail = (0, 0, at), (0, 0, at + 1)
            bpy.ops.object.mode_set(mode="OBJECT")
        return rig

    def stage(mode="EDIT", at=7):
        """One scene with all a write changes for a while, left as a person at work leaves one, at the frame *at*."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end, scene.use_preview_range = 1, 20, True
        scene.frame_preview_start, scene.frame_preview_end = 3, 12
        scene.render.fps, scene.render.fps_base = 47, 2.0  # no unit of Maya's
        for name in ("1st cube", "a-b"):  # names Maya cannot hold, one's data named as it is
            add(name, mesh(name))
        # Hidden each way there is, and left out of the view: one held in another left out too.
        out, inside = collection("Out"), None
        inside = collection("Out within", out)
        add("left out", mesh("left out"), inside)
        eye, monitor = collection("By eye"), collection("By monitor")
        add("in eye", mesh("in eye"), eye)
        add("in monitor", mesh("in monitor"), monitor)
        monitor.hide_viewport = True
        add("off", mesh("off")).hide_viewport = True
        add("unseen", mesh("unseen"))
        switched = add("switched", mesh("switched"))
        switched.driver_add("hide_viewport").driver.expression = "frame > 5"
        # A modifier that renders and is not shown, an armature at rest, another that pops in, and what
        # is bent by its parenting alone.
        add("rendered", mesh("rendered")).modifiers.new("Turned", "SOLIDIFY").show_viewport = False
        rests = armature("rests")
        rests.data.pose_position = "REST"
        pops = armature("pops")
        keyed(pops, "scale", (1, (0, 0, 0)), (9, (0, 0, 0)), (12, (1, 1, 1)))
        for curve in AnimCurves(pops):
            for key in curve.keyframe_points:
                key.interpolation = "CONSTANT"
        for name, by, kind in (("bent", rests, "ARMATURE"), ("caged", add("cage", bpy.data.lattices.new("cage")), "LATTICE")):
            held = add(name, mesh(name))
            held.parent, held.parent_type = by, kind
            held.matrix_parent_inverse.translation = (0.5, 0.0, 0.25)  # hung keeping its place
            held.vertex_groups.new(name="hip.L").add([0, 1], 1.0, "REPLACE")
        # A curve something follows.
        way = bpy.data.curves.new("way", "CURVE")
        way.dimensions, way.resolution_u = "3D", 5
        line = way.splines.new("BEZIER")
        line.bezier_points.add(2)
        for at, point in enumerate(line.bezier_points):
            point.co, point.handle_left_type, point.handle_right_type = (at, at % 2, 0), "AUTO", "AUTO"
        follows = add("follows", mesh("follows")).constraints.new("FOLLOW_PATH")
        follows.target, follows.use_curve_follow = add("way", way), True
        keyed(way, "eval_time", (1, 0.0), (20, 80.0))
        # Layers, and tracks that play as none: a strip that fades beside one that is off.
        layered = add("layered", mesh("layered"))
        fades = add("fades", mesh("fades"))
        for obj, fade in ((layered, 0.0), (fades, 4.0)):
            for name, blend in (("Under", "REPLACE"), ("Over", "ADD")):
                obj.animation_data_create().action = bpy.data.actions.new(f"{obj.name} {name}")
                action = keyed(obj, "location", (1, (0, 0, 0)), (10, (1, 2, 0)))
                obj.animation_data.action = None
                track = obj.animation_data.nla_tracks.new()
                strip = track.strips.new(action.name, 1, action)
                track.name, strip.blend_type, strip.use_auto_blend, strip.blend_in = name, blend, False, fade
        # One whose tracks the person is in the middle of editing: a strip opened, over its own action.
        opened = add("opened", mesh("opened"))
        for name in ("low", "high", "own"):
            opened.animation_data_create().action = bpy.data.actions.new(f"opened {name}")
            action = keyed(opened, "location", (1, (0, 0, 0)), (10, (len(name), 0, 0)))
            if name != "own":
                opened.animation_data.action = None
                opened.animation_data.nla_tracks.new().strips.new(action.name, 1, action).select = name == "low"
        opened.animation_data.nla_tracks.active = opened.animation_data.nla_tracks[0]
        opened.animation_data.use_tweak_mode = True
        waits = keyed(add("waits"), "location", (1, (0, 0, 0)), (10, (3, 0, 0)))
        waits.use_fake_user = True
        # A strip whose influence has keys of its own, and a camera the markers cut to. What plays through
        # tracks is laid together for the write, and played anew as they come back.
        eased = add("eased", mesh("eased"))
        lies = keyed(eased, "location", (1, (0, 0, 0)), (20, (5, 0, 0)))
        eased.animation_data.action = None
        strip = eased.animation_data.nla_tracks.new().strips.new("lies", 1, lies)
        strip.use_animated_influence = True
        for frame in (1, 20):
            strip.fcurves.find("influence").keyframe_points.insert(frame, 0.5)
        cut, chosen = (add(name, bpy.data.cameras.new(name)) for name in ("cut", "chosen"))
        scene.timeline_markers.new("cut", frame=1).camera = cut
        # Where the person is: at a frame between two, one thing hidden by its eye, one selected with
        # the one they work in, a keyed one moved and not keyed yet.
        moved = add("moved", mesh("moved"))
        keyed(moved, "location", (1, (0, 0, 0)), (20, (5, 0, 0)))
        works = add("works", mesh("works"))
        scene.frame_set(at, subframe=0.25 if at == 7 else 0.0)
        bpy.data.objects["unseen"].hide_set(True)
        entry("Out").exclude = True
        entry("By eye").hide_viewport = True
        for obj in scene.objects:
            obj.select_set(obj in (works, moved))
        active = {"EDIT": works, "POSE": pops}.get(mode, moved)
        active.select_set(True)
        bpy.context.view_layer.objects.active = active
        if mode != "OBJECT":
            bpy.ops.object.mode_set(mode=mode)
        bpy.context.view_layer.update()  # what is new to a scene plays its keys once more
        moved.location, eased.location, strip.influence, scene.camera = (0, 9, 0), (0, 9, 0), 0.9, chosen

    def AnimCurves(obj):
        return [curve for layer in obj.animation_data.action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves]

    def beside():
        """What a write changes of the run that holds the scene, not of the scene."""
        frames = [len(getattr(bpy.app.handlers, name)) for name in ("frame_change_pre", "frame_change_post")]
        return sys.getrecursionlimit(), ptk.ShotStore.in_transient_edit(), sorted(map(str, NodeSwitches._lifted)), frames

    def written(*patches, write=lambda: MaStating.save(os.path.join(tmp, "kept.ma"))):
        """What is not as it was after *write*, with *patches* in place, and how that ended."""
        was, ran = scene_states.scene_holds(), beside()
        for patch in patches:
            patch.start()
        try:
            write()
            how = "written"
        except Fault:
            how = "failed"
        finally:
            for patch in patches:
                patch.stop()
        return how, scene_states.what_differs(was, scene_states.scene_holds()) + ([f"{beside()} for {ran}"] if beside() != ran else [])

    # ---- the write as it is, from each mode a person may be in
    for mode in ("OBJECT", "EDIT", "POSE"):
        stage(mode)
        scene_states.scene_holds()
        eased = bpy.data.objects["eased"].animation_data.nla_tracks[0].strips[0]
        opened = bpy.data.objects["opened"].animation_data
        stands = tuple(bpy.data.objects["moved"].location), round(eased.influence, 3), bpy.context.scene.camera.name, opened.use_tweak_mode, opened.action.name
        check(f"in {mode} mode, what is not keyed stands until the write", stands == ((0, 9, 0), 0.9, "chosen", True, "opened low"), stands)
        how, off = written()
        check(f"written from {mode} mode, the scene is as it was", how == "written" and not off, (how, off[:12]))

    # ---- a strip opened to be edited: Blender locks what its object plays, and plays that strip alone
    # Bug/Fixed 2026-12-29: the write failed there, and left the scene's tracks off.
    def stated():
        with open(os.path.join(tmp, "kept.ma"), encoding="utf-8") as file:
            return [line for line in file if not line.startswith("//")]

    stage("OBJECT")
    written()
    as_opened = stated()
    bpy.data.objects["opened"].animation_data.use_tweak_mode = False
    written()
    check("what is written is what its tracks play, opened or not", as_opened == stated(), [pair for pair in zip(as_opened, stated()) if pair[0] != pair[1]][:4])

    # ---- no camera, where markers cut to one
    # Bug/Fixed 2026-12-29: the scene was given the camera of the marker the write last played.
    stage("OBJECT")
    bpy.context.scene.camera = None
    how, off = written()
    check("a scene whose camera was taken away is left with none", how == "written" and bpy.context.scene.camera is None and not off, (how, off[:12]))

    # ---- every other file a scene is written to, by the panel's way and by a script's
    # Bug/Fixed 2026-12-29: each that plays the frames left what was set by hand and not keyed as the keys have it.
    def beneath(name):
        return os.path.join(tmp, name)

    for at in (7, 1):  # 1: where the file rests
        for name, write in (
            *((f"Export Scene's {kind}", lambda kind=kind: EnvUtils.export_scene(beneath(f"kept.{kind}"), kind)) for kind in EnvUtils.SCENE_WRITERS),
            ("an FBX", lambda: FbxUtils.export(beneath("own.fbx"), selection_only=False, bake_anim=True)),
            ("a USD", lambda: UsdUtils.export(beneath("own.usdc"), selection_only=False)),
            ("a GLB for the web", lambda: LightmapWebExport().export_glb(beneath("own.glb"))),
        ):
            stage("OBJECT", at)
            how, off = written(write=write)
            check(f"{name} written at frame {at}, the scene is as it was", how == "written" and not off, (how, off[:12]))

    # Blender's glTF writer rests a file's only skeleton as it goes from one of its actions to another, a mesh's
    # shapes between two tracks, and puts what plays tracks back by its place in the world.
    def only_skeleton():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 10
        rig, body, lead = armature("rig"), add("body", mesh("body")), add("lead", mesh("lead"), at=(5, 0, 0))
        body.modifiers.new("Skin", "ARMATURE").object, body.parent = rig, rig
        body.vertex_groups.new(name="hip.L").add([0, 1, 2, 3], 1.0, "REPLACE")
        hip, knee = (rig.pose.bones[name] for name in ("hip.L", "knee.L"))
        hip.rotation_mode = knee.rotation_mode = "XYZ"
        for name in ("walk", "run"):
            rig.animation_data_create().action = bpy.data.actions.new(name)
            rig.animation_data.action.use_fake_user = True
            for frame, angle in ((1, 0.0), (10, 1.0)):
                hip.rotation_euler.x = angle
                hip.keyframe_insert("rotation_euler", index=0, frame=frame)
        copies = add("copies", mesh("copies"))
        copies.constraints.new("COPY_LOCATION").target = lead
        action = keyed(copies, "scale", (1, (1, 1, 1)), (10, (2, 2, 2)))
        copies.animation_data.action = None
        copies.animation_data.nla_tracks.new().strips.new("grows", 1, action)
        shaped = add("shaped", mesh("shaped"))
        for name in ("Basis", "keyed", "by hand"):
            shaped.shape_key_add(name=name, from_mix=False)
        keys = shaped.data.shape_keys
        for frame, value in ((1, 0.0), (10, 1.0)):
            keys.key_blocks["keyed"].value = value
            keys.key_blocks["keyed"].keyframe_insert("value", frame=frame)
        for name in ("one", "two"):
            keys.animation_data.nla_tracks.new().strips.new(name, 1, keys.animation_data.action if name == "one" else keys.animation_data.action.copy())
        keys.animation_data.action = None
        scene.frame_set(4)
        knee.rotation_euler, keys.key_blocks["by hand"].value = (0, 0.5, 0), 0.75
        bpy.context.view_layer.update()

    for name, write in (("Export Scene's", lambda: EnvUtils.export_scene(beneath("one.glb"), "glb", include_skins=True)), ("the web's", lambda: LightmapWebExport().export_glb(beneath("one.glb")))):
        only_skeleton()
        how, off = written(write=write)
        check(f"{name} GLB of one skeleton with two actions leaves its pose, the shapes and a constrained place", how == "written" and not off, (how, off[:12]))

    # ---- a fault at each place that has something to put back
    fault = mock.Mock(side_effect=Fault("a fault"))
    for where, what, name in (
        ("as the scene is set to be read", SequencerHost, "transient_edit"),
        ("as its names are made Maya's", ptk.MaText, "spelled"),
        ("once its names are Maya's", AnimLayers, "together_now"),
        ("as its layers are laid together", AnimLayers, "_land"),
        ("once its layers play together", MaStating, "find"),
        ("as what it says is read", SceneSaid, "read"),
        ("as the rig is read", RigGraphExtractor, "section"),
        ("as what hides is lifted", NodeSwitches, "lifted"),
        ("as what a parenting bends is worn", Parented, "worn"),
        ("as a curve is drawn finer", RigGraphExtractor, "drawn_fine"),
        ("as the places are gathered", MaStating, "gather"),
        ("as the nodes are stated", MaStating, "_state"),
        ("as the shapes are drawn", MaStating, "_rests"),
        ("as the clips are stated", Clips, "write"),
        ("as the file is written", ptk.MaText, "write"),
    ):
        stage()
        how, off = written(mock.patch.object(what, name, fault))
        check(f"a fault {where} leaves the scene as it was", how == "failed" and not off, (how, off[:12]))
except Exception:
    lines.append("FAIL the suite ran -- " + traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
bad = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if bad else 'PASS'}=== ({len(lines) - len(bad)}/{len(lines)})")
sys.stdout.flush()
os._exit(1 if bad else 0)
