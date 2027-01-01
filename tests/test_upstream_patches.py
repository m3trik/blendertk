"""blendertk upstream_patches headless test: each frame reads as itself where a property has keys and a
driver (``KEYED_AND_DRIVEN``) or a driver beside another (``DRIVEN_APART``), or moves through the lattice it hangs under
(``BENT_BEFORE_PLACED``), to a sampler, to Smart Bake and to each of Blender's exporters. The sweep
over every patch, and what the FBX and glTF ones write, are ``test_fbx_utils``'s.

How surely these find the defect: with nothing done about it a pass over the 300 empties of ``_raced`` read
74 to 321 numbers late in 25 passes, and 12 to 41 where the driver is live, so one that finds none by
chance is not to be expected; an FBX of 150 had 61 channels or more out of step. The two marked "seldom"
are the exceptions: they read few late as it is, and hold the value more than the race. What NLA strips play
is settled by evaluating again, not told ahead, and so is a driver beside another: a read may still be late
now and then, so those checks allow ``SLIP`` of them, where nothing done about it leaves some 40 a pass.

Run: blender --background --factory-startup --python blendertk/tests/test_upstream_patches.py
"""

import contextlib
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import bpy

    import blendertk as btk
    from blendertk.env_utils.upstream_patches import _bent_late, _caged, _driven_apart, _late_reads, _raced, _raced_at

    LAST = 40
    FRAMES = range(1, LAST + 1)
    SLIP = 2  # reads of a pass
    handlers = bpy.app.handlers.frame_change_pre

    def raced(count=300, live=False):
        """A file with ``_raced`` in it alone: ``(scene, its empties)``."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, LAST
        return scene, _raced(scene, count, LAST, live)

    def late(objects, step, graph=None):
        """How many numbers of *objects* are another frame's over a pass of *step*."""
        found = 0
        for frame in FRAMES:
            step(frame)
            found += _late_reads(objects, frame, bpy.context.evaluated_depsgraph_get())
        return found

    # ---- a sampler ----
    for live in (False, True):
        scene, objects = raced(live=live)
        found = late(objects, btk.CoreUtils.frame_player(scene))
        check(f"frame_player: each frame reads as itself beside a driver that is {'live' if live else 'muted'}", found == 0, found)
    # ---- a mesh that hangs under a lattice by the parent type that bends it, and moves through it ----
    after = bpy.app.handlers.frame_change_post
    for name, settled in (("frame_player", False), ("frames_settled", True)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        caged = _caged(scene)
        with btk.CoreUtils.frames_settled() if settled else contextlib.nullcontext():
            step = scene.frame_set if settled else btk.CoreUtils.frame_player(scene)
            found = [frame for frame in FRAMES if step(frame) or _bent_late(caged, bpy.context.view_layer)]
        check(f"{name}: a mesh is bent where it stands at that frame", not found, found)
        check("...and nothing of it stays there", not len(after) and not len(handlers), [*after, *handlers])
    scene, objects = raced()
    with btk.CoreUtils.frames_settled():
        found = late(objects, scene.frame_set)
    check("frames_settled: so does each that something else steps", found == 0, found)
    check("...and nothing of it stays", not len(handlers), list(handlers))
    try:
        with btk.CoreUtils.frames_settled():
            raise KeyError
    except KeyError:
        check("...nor where the block raises", not len(handlers), list(handlers))

    # ---- what else plays the keys ----
    def pushed(obj, tweaked=False):
        data = obj.animation_data
        action, slot = data.action, data.action_slot
        data.action = None
        track = data.nla_tracks.new()
        strip = track.strips.new("pushed", 1, action)
        strip.action_slot = slot
        if tweaked:
            data.nla_tracks.active, track.select, strip.select = track, True, True
            data.use_tweak_mode = True

    for name, change in (("an NLA strip", pushed), ("a strip in tweak mode", lambda obj: pushed(obj, True))):
        scene, objects = raced(150)
        for obj in objects:
            change(obj)
        found = late(objects, btk.CoreUtils.frame_player(scene))
        check(f"...and where {name} plays the keys", found <= SLIP, found)

    scene, objects = raced(150)
    for obj in objects:
        btk.CoreUtils.animating_fcurves(obj)[0].mute = True
        obj.location.x = -7.0
    go, stayed, found = btk.CoreUtils.frame_player(scene), set(), 0
    for frame in FRAMES:
        go(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        for index, obj in enumerate(objects):
            x, y, z = obj.evaluated_get(graph).location
            stayed.add(round(x, 4))
            found += abs(y - _raced_at(index, frame)[1]) > 1e-3 or abs(z - _raced_at(index, frame)[2]) > 1e-3
    check("a muted curve moves nothing, the two beside it play", stayed == {-7.0} and found == 0, (stayed, found))

    scene, objects = raced(150)
    for obj in objects:
        lift = btk.CoreUtils.animating_fcurves(obj)[2].modifiers.new("GENERATOR")
        lift.use_additive, lift.coefficients[0], lift.coefficients[1] = True, 5.0, 0.0
    go, found = btk.CoreUtils.frame_player(scene), 0
    for frame in FRAMES:
        go(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        found += sum(abs(obj.evaluated_get(graph).location.z - _raced_at(index, frame)[2] - 5.0) > 1e-3 for index, obj in enumerate(objects))
    check("a curve with a modifier plays with it", found == 0, found)

    scene, objects = raced(150)
    held = objects[0].animation_data
    for obj in objects[1:]:
        obj.animation_data.action, obj.animation_data.action_slot = held.action, held.action_slot
    go, found = btk.CoreUtils.frame_player(scene), 0
    for frame in FRAMES:
        go(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        found += sum(abs(a - b) > 1e-3 for obj in objects for a, b in zip(obj.evaluated_get(graph).location, _raced_at(0, frame)))
    check("an action slot that several play (seldom)", found == 0, found)

    scene, objects = raced(150)
    busy = []

    def steps(stepped, *_):
        """A person's own, which looks at the frame after and comes back."""
        if not busy:
            busy.append(True)
            now = stepped.frame_current
            stepped.frame_set(now + 1)
            stepped.frame_set(now)
            busy.clear()

    handlers.append(steps)
    found = late(objects, btk.CoreUtils.frame_player(scene))
    check("a handler that steps the frames itself (seldom)", found == 0 and list(handlers) == [steps], found)
    handlers.remove(steps)

    scene, objects = raced(3)
    go = btk.CoreUtils.frame_player(scene)
    go(5)
    bpy.data.objects.remove(objects.pop())
    go(6)
    check("an object removed between two frames is passed over", _late_reads(objects, 6, bpy.context.evaluated_depsgraph_get()) == 0)

    # ---- another scene of the file ----
    scene, objects = raced(3)
    other = bpy.data.scenes.new("other")
    apart, shared = _raced(other, 1, LAST), _raced(other, 150, LAST)
    for one in shared:  # so this scene evaluates them too
        objects[0].constraints.new("COPY_ROTATION").target = one
    window = bpy.context.window_manager.windows[0]
    window.scene = other
    other.frame_set(1)
    window.scene = scene
    bpy.context.view_layer.update()
    apart[0].location = (99.0, 98.0, 97.0)
    btk.CoreUtils.frame_player(scene)(20)
    check("another scene's object keeps its frame and what was set", tuple(apart[0].location) == (99.0, 98.0, 97.0), tuple(apart[0].location))
    # Bug (2026-12-29): these were passed over, as Depsgraph.ids does not name them
    found = late(shared, btk.CoreUtils.frame_player(scene))
    check("...but those that this scene evaluates play along", found == 0, found)

    # ---- a frame is settled once, however many view layers it has ----
    scene, objects = raced(150)
    for obj in objects:
        pushed(obj)
    for name in ("second", "third"):
        scene.view_layers.new(name)
    evaluated = []
    handlers.append(lambda *_: evaluated.append(True))
    btk.CoreUtils.frame_player(scene)(7)
    check("a frame is evaluated twice whole for each view layer", len(evaluated) == 3 * 2, len(evaluated))
    handlers.clear()

    # ---- numbers other than a place ----
    updated = []
    bpy.types.Object.own_amount = bpy.props.FloatProperty(update=lambda _owner, _context: updated.append(True))
    try:
        for name, path, read in (
            ("a light's energy", "energy", lambda frame: float(frame)),
            ("whether an object renders", "hide_render", lambda frame: frame >= LAST),
            ("a whole number", "pass_index", lambda frame: int(frame)),
            ("a property an add-on registered", "own_amount", lambda frame: float(frame)),
        ):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene, owners = bpy.context.scene, []
            for i in range(200):
                light = bpy.data.lights.new(f"held{i:03}", "POINT")
                obj = bpy.data.objects.new(f"held{i:03}", light)
                scene.collection.objects.link(obj)
                owner = light if path == "energy" else obj
                for frame in (1, LAST):
                    setattr(owner, path, read(frame))
                    owner.keyframe_insert(path, frame=frame)
                for curve in btk.CoreUtils.animating_fcurves(owner):
                    for key in curve.keyframe_points:
                        key.interpolation = "LINEAR"
                owner.driver_add(path).mute = True
                owners.append(owner)
            go, found = btk.CoreUtils.frame_player(scene), 0
            updated.clear()
            for frame in (*FRAMES, *FRAMES):
                go(frame)
                graph = bpy.context.evaluated_depsgraph_get()
                found += sum(abs(getattr(owner.evaluated_get(graph), path) - read(frame)) > 1e-3 for owner in owners)
            check(f"{name} is its own frame's", found == 0, found)
    finally:
        del bpy.types.Object.own_amount
    check("...and the add-on's update function is not run for it", not updated, len(updated))

    # ---- custom properties, told ahead where they are stored ----
    from blendertk.node_utils._node_groups import NodeInputs

    def input_of(obj, tree):
        """The Geometry Nodes input of *obj*: ``(what holds it, its path from obj)``."""
        modifier = obj.modifiers.new("nodes", "NODES")
        modifier.node_group = tree
        held = NodeInputs(modifier)
        return held, held.path("amount")

    for name, nodes in (("a Geometry Nodes input", True), ("a custom property held to its most", False)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene, owners = bpy.context.scene, []
        tree = bpy.data.node_groups.new("tree", "GeometryNodeTree")
        for way in ("INPUT", "OUTPUT"):
            tree.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
        tree.interface.new_socket("amount", in_out="INPUT", socket_type="NodeSocketFloat")
        for i in range(300):
            obj = bpy.data.objects.new(f"held{i:03}", bpy.data.meshes.new("held"))
            scene.collection.objects.link(obj)
            holder, path = input_of(obj, tree) if nodes else (obj, '["amount"]')
            for frame in (1, LAST):
                holder["amount"] = float(frame)
                obj.keyframe_insert(path, frame=frame)
            for curve in btk.CoreUtils.animating_fcurves(obj):
                for point in curve.keyframe_points:
                    point.interpolation = "LINEAR"
            if not nodes:
                holder.id_properties_ui("amount").update(max=30.0, description="held")
                obj.driver_add("color", 1).mute = True  # with another driver it races
            obj.driver_add(path).mute = True
            owners.append(obj)
        most = LAST if nodes else 30
        go, found = btk.CoreUtils.frame_player(scene), 0
        for frame in FRAMES:
            go(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in owners:
                held = obj.evaluated_get(graph)
                holder = NodeInputs(held.modifiers["nodes"]) if nodes else held
                found += abs(holder["amount"] - min(frame, most)) > 1e-3
        check(f"{name} is its own frame's", found == 0, found)
        if not nodes:
            said = owners[0].id_properties_ui("amount").as_dict()
            check("...and keeps what describes it", (said["max"], said["description"]) == (30.0, "held"), said)

    # ---- a driven property beside another driver ----
    # Bug (2026-12-29, Blender 5.3.1): three times left 222 of 320,000 reads of a custom property late, and a
    # rig's bones were read as they came. On a slow machine few of either are: test_core_utils holds the count.
    def armature(bones=100):
        """A rig whose bones each play the frame on Y, its object's place driven too."""
        data = bpy.data.armatures.new("rig")
        rig = bpy.data.objects.new("rig", data)
        bpy.context.scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for index in range(bones):
            bone = data.edit_bones.new(f"bone{index:03}")
            bone.head, bone.tail = (index, 0.0, 0.0), (index, 1.0, 0.0)
        bpy.ops.object.mode_set(mode="OBJECT")
        for bone in rig.pose.bones:
            rig.driver_add(f'pose.bones["{bone.name}"].location', 1).driver.expression = "frame"
        rig.driver_add("location", 2).driver.expression = "0"
        return [rig]

    for name, make, reads in (
        ("a custom property", lambda: _driven_apart(bpy.context.scene), lambda held: [held["own"]]),
        ("a bone", armature, lambda held: [bone.location[1] for bone in held.pose.bones]),
    ):
        for how in ("frame_player", "frames_played"):  # each frame settled in the scene, and all of a run apart from it
            bpy.ops.wm.read_factory_settings(use_empty=True)
            owners, found = make(), 0
            with btk.CoreUtils.frames_played() if how == "frames_played" else contextlib.nullcontext(btk.CoreUtils.frame_player()) as go:
                for frame in [*FRAMES] * 5:
                    go(frame)
                    graph = bpy.context.evaluated_depsgraph_get()
                    found += sum(abs(value - frame) > 1e-3 for obj in owners for value in reads(obj.evaluated_get(graph)))
            check(f"{how}: {name} that a driver plays beside another is its own frame's", found <= SLIP, found)

    # Bug, fixed 2026-12-30: one that is hidden, all of a run played apart from the scene, was settled nowhere: that scene
    # did not evaluate it, and what stands by it in the scene read some 2 of 100 frames late.
    def hosts(how, count=60):
        """What each of *count* objects follows, a custom property with another driver beside it, where that is hidden *how*."""
        followers = []
        for index in range(count):
            host, follower = (bpy.data.objects.new(f"{name}{index:02}", None) for name in ("host", "follower"))
            for obj in (host, follower):
                bpy.context.scene.collection.objects.link(obj)
            host["own"] = 0.0
            host.driver_add('["own"]').driver.expression = "frame"
            host.driver_add("location", 1).mute = True
            driver = follower.driver_add("location", 0).driver
            driver.type, variable = "AVERAGE", driver.variables.new()
            variable.targets[0].id, variable.targets[0].data_path = host, '["own"]'
            host.hide_viewport = how != "shown"
            if how == "by a key":
                host.keyframe_insert("hide_viewport", frame=1)
            elif how == "by a driver":
                host.driver_add("hide_viewport").driver.expression = "1"
            followers.append(follower)
        return followers

    for hidden in ("shown", "hidden", "by a key", "by a driver"):
        for how in ("frame_player", "frames_played"):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            followers, found = hosts(hidden), 0
            with btk.CoreUtils.frames_played() if how == "frames_played" else contextlib.nullcontext(btk.CoreUtils.frame_player()) as go:
                for frame in [*FRAMES] * 2:
                    go(frame)
                    graph = bpy.context.evaluated_depsgraph_get()
                    found += sum(abs(obj.evaluated_get(graph).location.x - frame) > 1e-3 for obj in followers)
            check(f"{how}: what goes by such a property of an object that is {hidden} is at its own frame", found <= SLIP, found)

    # ---- what Smart Bake keys ----
    scene, objects = raced(150, live=True)
    result = btk.SmartBake(objects=objects).execute()
    keys = [
        (key.co.y, _raced_at(index, key.co.x)[curve.array_index])
        for index, obj in enumerate(objects)
        for curve in btk.CoreUtils.animating_fcurves(obj)
        if curve.data_path == "location" and curve.array_index != 1
        for key in curve.keyframe_points
    ]
    wrong = sum(abs(got - want) > 1e-2 for got, want in keys)
    check("Smart Bake keys each frame's own numbers", len(keys) == 2 * 150 * LAST and wrong == 0, (wrong, len(keys)))

    # ---- each writer of Blender's ----
    folder = tempfile.mkdtemp(prefix="btk_settled_")

    def jumps():
        """``(the channels of the read file with a frame that is not on its line, the channels)``."""
        found = many = 0
        for action in bpy.data.actions:
            curves = [curve for curve in btk.CoreUtils._slot_fcurves(action) if curve.data_path == "location"]
            first = min((curve.range()[0] for curve in curves), default=0)
            for curve in curves:
                values = [curve.evaluate(first + frame) for frame in range(LAST)]
                steps = [b - a for a, b in zip(values, values[1:])]
                usual = sorted(steps)[len(steps) // 2]
                many += 1
                found += any(abs(step - usual) > 0.2 * abs(usual) + 1e-4 for step in steps)
        return found, many

    def fbx(objects):
        path = btk.FbxUtils.export(os.path.join(folder, "raced.fbx"), objects, bake_anim=True, bake_anim_simplify_factor=0.0)
        return lambda: bpy.ops.import_scene.fbx(filepath=path)

    def glb(objects):
        path = btk.LightmapWebExport().export_glb(os.path.join(folder, "raced.glb"), objects)
        return lambda: bpy.ops.import_scene.gltf(filepath=path)

    def usd(objects):
        path = btk.UsdUtils.export(os.path.join(folder, "raced.usdc"), objects, export_animation=True, frame_range=(1, LAST))
        return path

    for name, write in (("FBX", fbx), ("GLB", glb)):
        scene, objects = raced(150)
        read = write(objects)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        read()
        found, many = jumps()
        check(f"{name}: no channel of the file has a frame out of step", found == 0 and many == 450, (found, many))

    # A driven custom property beside another driver, which a rig's controls are. It is settled by
    # evaluating again, not told ahead, so a frame may still slip: with three times in all 3 channels of
    # 1,800 did in 5.1.2 and 13 of 1,200 in 5.3.1, where 889 had one out of step before.
    scene, objects = raced(0)
    for index in range(200):
        owner, reader = (bpy.data.objects.new(f"{name}{index:03}", None) for name in ("own", "read"))
        owner["own"] = 0.0
        owner.driver_add('["own"]').driver.expression = "frame"
        owner.driver_add("location", 1).driver.expression = "frame"
        driver = reader.driver_add("location", 0).driver
        variable = driver.variables.new()
        variable.targets[0].id, variable.targets[0].data_path, driver.expression = owner, '["own"]', variable.name
        for obj in (owner, reader):
            scene.collection.objects.link(obj)
            objects.append(obj)
    read = fbx(objects)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    read()
    found, many = jumps()
    check("FBX: nor one that reads a driven property of a rig", found <= 5 and many >= 400, (found, many))
    from pxr import Usd

    def places(path):
        """``{an empty's index: where the USD at *path* has it on each frame}``."""
        stage = Usd.Stage.Open(path)
        moved = {int(prim.GetName()[5:8]): prim.GetAttribute("xformOp:translate") for prim in stage.Traverse() if prim.GetName().startswith("raced")}
        return {index: [tuple(moves.Get(frame)) for frame in FRAMES] for index, moves in moved.items()}

    for name, change in (("", None), (" of an NLA strip", pushed)):
        scene, objects = raced(150)
        for obj in objects if change else ():
            change(obj)
        for frame in (1, LAST):
            objects[7].rotation_mode = "XYZ"
            objects[7].keyframe_insert("rotation_mode", frame=frame)
        scene.frame_set(5)
        objects[7].location.x, objects[7].rotation_mode = 99.0, "ZYX"  # and not keyed
        stood = (*objects[7].location, objects[7].rotation_mode)
        read = places(usd(objects))
        found = sum(any(abs(a - b) > 1e-2 for a, b in zip(at, _raced_at(index, frame))) for index, row in read.items() for frame, at in zip(FRAMES, row))
        check(f"USD: no frame{name} in the file is another's", found == 0 and len(read) == 150, (found, len(read)))
        check("...and what was set and not keyed is as it was", scene.frame_current == 5 and (*objects[7].location, objects[7].rotation_mode) == stood, stood)
    import shutil

    bpy.ops.wm.read_factory_settings(use_empty=True)
    shutil.rmtree(folder, ignore_errors=True)
except Exception as e:  # noqa: BLE001 -- reported as a FAIL line
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
