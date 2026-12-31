# !/usr/bin/python
# coding=utf-8
"""What a scene holds that its Maya file has no place for is named, kind by kind, and what it
does have a place for is not (``env_utils/ma_file/_left_out.py``); a camera's focus on an
object and the scene's own camera cross.

    blender -b --factory-startup --python blendertk/tests/test_left_out.py
"""

import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
for repo in ("blendertk", "pythontk", "uitk"):
    sys.path.insert(0, os.path.join(HERE, "..", "..", repo))

import bpy  # noqa: E402

lines = []


def check(name, ok, detail=""):
    lines.append(f"{'OK  ' if ok else 'FAIL'} {name}" + ("" if ok else f" -- {detail}"))


try:
    import pythontk as ptk
    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.ma_file._left_out import LeftOut
    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport
    from blendertk.node_utils._node_utils import NodeUtils
    from blendertk.rig_utils._rig_root import RigRoot

    tmp = tempfile.mkdtemp(prefix="btk_left_out_")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10

    def link(obj):
        scene.collection.objects.link(obj)
        return obj

    def box(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        return link(bpy.data.objects.new(name, mesh))

    said_of = []  # each sentence a scene here brings about

    def left(whole=True, plays=True):
        found = LeftOut(scene, scene.objects, whole, plays).sentences()
        said_of.extend(found)
        return found

    # A plain scene, all of which crosses.
    plain = box("plain")
    plain["note"], plain["size"] = "a word", 2.0
    for frame, value in ((1, 0.0), (10, 2.0)):
        plain.location.x = value
        plain.keyframe_insert("location", frame=frame)
    (cycled,) = [fc for fc in plain.animation_data.action.layers[0].strips[0].channelbag(plain.animation_data.action_slot).fcurves if fc.array_index == 0]
    cycled.modifiers.new("CYCLES")
    check("a scene that crosses whole has nothing said of it", left() == [], left())
    # Bug, fixed 2026-12-27: a mark the transfer itself had left there was counted as a person's group.
    plain[NodeUtils.MAYA_KEYING_PROP], plain["mine"] = {"note": "hidden"}, {"a": 1}
    check("a person's group of values is named, a mark of the transfer's is not", left() == ["1 property (plain.mine) stays behind: no Maya attribute holds a group (a group)."], left())
    del plain["mine"]
    # Bug, fixed 2026-12-27: a group of links to objects, as a rig keeps, crosses as links and was said to stay behind.
    plain["links"] = {"0": box("one"), "1": box("two")}
    check("a group of links to objects crosses, and is not named", left() == [], left())
    del plain["links"]

    # A rig copied without what it keeps out of sight goes by the other's. It was silent.
    roots, held = [RigRoot.make(name) for name in ("hero", "twin")], link(bpy.data.objects.new("space", None))
    held["rig_graph"], held.parent = True, roots[0]
    pair = [box("hand"), box("hand_copy")]
    for obj, root in zip(pair, roots):
        obj.parent = root
        obj.constraints.new("COPY_LOCATION").target = held
    check("what reads the helpers of another rig is named", left() == ["1 object (hand_copy) goes by another rig's hidden helpers: copy a whole rig by Select All, then Alt+D (hero)."], left())
    for obj in (*pair, held, *roots):
        bpy.data.objects.remove(obj)

    # Objects of one mesh have its vertex groups in common. Bug, fixed 2026-12-29: one that another alone was bent by was named.
    bent = box("bent")
    beside = link(bpy.data.objects.new("beside", bent.data))
    for name in ("held", "loose"):
        bent.vertex_groups.new(name=name)
    bent.modifiers.new("Cast", "CAST").vertex_group = "held"
    said = ["2 groups (bent.loose, beside.loose) stay behind, of vertices no bone and no modifier reads by it (weights)."]
    check("a vertex group no object of its mesh is bent by is named, and no other", left() == said, left())
    for obj in (bent, beside):
        bpy.data.objects.remove(obj)

    # A light held to some objects lights all of them in Maya. Bug, fixed 2026-12-23: unsaid.
    lamp = link(bpy.data.objects.new("rim", bpy.data.lights.new("rim", "AREA")))
    check("a light that lights everything has nothing said of it", left() == [], left())
    lamp.light_linking.receiver_collection = bpy.data.collections.new("Hero")
    check("a light held to some objects is named", left() == ["1 light (rim) lights every object: its light linking stays behind (Hero)."], left())
    bpy.data.collections.remove(lamp.light_linking.receiver_collection)
    bpy.data.objects.remove(lamp)

    # Keys that play nothing are named, by why. Bug, fixed 2026-12-24: unsaid.
    spun = box("spun")
    spun.rotation_mode = "QUATERNION"
    for path in ("rotation_quaternion", "rotation_euler", "location"):
        spun.keyframe_insert(path, frame=1)
    spun["gone"] = 1.0
    spun.keyframe_insert('["gone"]', frame=1)
    check("a turn keyed by a mode it is not in is named", left() == ["1 channel (spun.rotation_euler) stays behind, whose keys play nothing (it turns by QUATERNION)."], left())
    spun.rotation_mode = "XYZ"
    del spun["gone"]
    said = ['2 channels (spun.rotation_quaternion, spun.["gone"]) stay behind, whose keys play nothing (it has none, it turns by XYZ).']
    check("and so is what it has no more", left() == said, left())
    # Bug, fixed 2026-12-27: named again for each empty a rig's build has play the node's own action.
    stand = link(bpy.data.objects.new("spun.head", None))
    stand["rig_graph"] = "head"
    bound = stand.animation_data_create()
    bound.action, bound.action_slot = spun.animation_data.action, spun.animation_data.action_slot
    check("once, though a helper plays the same", left() == said, left())
    bpy.data.objects.remove(stand)
    spun.keyframe_insert("rotation_mode", frame=1)
    check("one whose mode is keyed plays each in its time", left() == [said[0].replace("2 channels (spun.rotation_quaternion, ", "1 channel (").replace("stay ", "stays ").replace(", it turns by XYZ", "")], left())
    bpy.data.objects.remove(spun)

    # A rig at rest is named. Bug, fixed 2026-12-24: unsaid.
    hero = link(bpy.data.objects.new("hero", bpy.data.armatures.new("hero")))
    check("a rig that is posed has nothing said of it", left() == [], left())
    hero.data.pose_position = "REST"
    check("a rig at rest is named", left() == ["1 armature (hero) plays in Maya, where it rests here (Rest Position)."], left())
    check("and not where nothing plays", left(plays=False) == [], left(plays=False))
    hero.data.pose_position = "POSE"

    # A path that bends as it plays turns what is on it by how the whole of it twists then.
    data = bpy.data.curves.new("hill", "CURVE")
    data.dimensions, data.use_path = "3D", True
    line = data.splines.new("BEZIER")
    line.bezier_points.add(1)
    line.bezier_points[1].co = (3, 1, 2)
    way, rider = link(bpy.data.objects.new("hill", data)), box("rider")
    ride = rider.constraints.new("FOLLOW_PATH")
    ride.target, ride.use_curve_follow = way, True
    check("what follows a still way round has nothing said of it", left() == [], left())
    way.shape_key_add(name="Basis")
    way.shape_key_add(name="Bend").data[1].co.z += 1.0
    check("and on one that bends is named", len(left()) == 1 and left()[0].startswith("1 path (rider) turns what is on it about the way it runs by a key a frame") and left()[0].endswith("(Minimum)."), left())
    data.twist_mode = "Z_UP"
    check("but not where the way's own Z is up", left() == [], left())
    bpy.data.objects.remove(way)
    bpy.data.objects.remove(rider)
    bpy.data.curves.remove(data)
    # Bug, fixed 2026-12-24: the weights of a mesh its parenting alone bends were said to be read by no bone.
    hero.data.pose_position = "POSE"
    bpy.context.view_layer.objects.active = hero
    bpy.ops.object.mode_set(mode="EDIT")
    hero.data.edit_bones.new("spine").tail = (0, 0, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    worn = box("shirt")
    worn.vertex_groups.new(name="spine").add([0], 1.0, "REPLACE")
    worn.parent, worn.parent_type = hero, "ARMATURE"
    check("the weights of a mesh its parenting bends have nothing said of them", left() == [], left())
    bpy.data.objects.remove(worn)
    bpy.data.armatures.remove(hero.data)

    # One of each kind that stays.
    scene.timeline_markers.new("hit", frame=5)
    scene["shot_code"] = "sh010"
    other = bpy.data.scenes.new("Other")
    other.collection.objects.link(bpy.data.objects.new("elsewhere", None))
    scene.collection.children.link(bpy.data.collections.new("Hollow"))
    kept = box("kept")
    kept["settings"] = {"a": 1}
    kept.vertex_groups.new(name="mask").add([0], 1.0, "REPLACE")
    kept.vertex_groups.new(name="edge").add([0], 1.0, "REPLACE")
    kept.modifiers.new("Bevel", "BEVEL").vertex_group = "edge"
    for name in ("worn", "spare"):
        kept.data.materials.append(bpy.data.materials.new(name))
    noisy, lamp = box("noisy"), link(bpy.data.objects.new("quiet", bpy.data.lights.new("quiet", "POINT")))
    for frame in (1, 10):
        noisy.location.x, lamp.data.energy = frame * 2, frame
        noisy.keyframe_insert("location", index=0, frame=frame)
        lamp.data.keyframe_insert("energy", frame=frame)
    for held in (noisy, lamp.data):
        (curve,) = held.animation_data.action.layers[0].strips[0].channelbag(held.animation_data.action_slot).fcurves
        if held is noisy:
            curve.modifiers.new("NOISE")
        else:  # an object's own muted channel crosses
            curve.mute = True
    target = link(bpy.data.objects.new("target", None))
    target.location = (0, 0, 0)
    cams = {}
    for name in ("shotcam", "spare_cam"):
        cams[name] = cam = link(bpy.data.objects.new(name, bpy.data.cameras.new(name)))
        cam.location, cam.rotation_euler = (3, -20, 4), (1.5707963267948966, 0, 0)
    cams["shotcam"].data.dof.use_dof = True
    cams["shotcam"].data.dof.focus_object = target
    cams["spare_cam"].data.type = "PANO"
    scene.camera = scene.timeline_markers["hit"].camera = cams["shotcam"]
    bpy.context.view_layer.update()
    said = left()
    for word in ("(hit) lands", "(Other) stays", "(shot_code) stays", "(Hollow) stays", "(kept.settings) stays", "(kept.mask) stays", "(kept[1]) stays", "(spare_cam) lands", "(quiet.energy[0]) lands", "(noisy.location[0]) lands"):
        check(f"named: {word}", sum(word in line for line in said) == 1, said)
    check("each kind is said once, and nothing else", len(said) == 10, said)
    check("of a part of the scene, only what is its own", len(left(whole=False)) == 6, left(whole=False))
    check("of one that stands still, nothing of its keys", len(left(plays=False)) == 8, left(plays=False))

    path = os.path.join(tmp, "one.ma")
    stating = MaStating.save(path)
    check("the write names them", [line for line in stating.notices if line in said] == said, stating.notices)
    text = ptk.MaText.load(path)
    values = ptk.MaEval(text)
    (shape,) = [node for node in text.nodes.values() if node.type == "camera" and text.nodes[node.parents[0]].name == "shotcam"]
    check("a camera focused on an object is focused where it stands along the view", abs(values.number(shape, "focusDistance") - 2000.0) < 1e-3, values.number(shape, "focusDistance"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    check("the scene is seen through its own camera again", getattr(bpy.context.scene.camera, "name", None) == "shotcam", bpy.context.scene.camera)
    text.put(next(node for node in text.nodes.values() if node.type == "camera" and text.nodes[node.parents[0]].name == "spare_cam"), "rnd", True)
    text.drop(*[node.id for node in text.nodes.values() if node.type == ptk.MaBookmarks.NODE])  # a marker's camera is the scene's from there on
    text.write(os.path.join(tmp, "two.ma"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(os.path.join(tmp, "two.ma"))
    check("of two that Maya renders, neither is picked", bpy.context.scene.camera is None, bpy.context.scene.camera)

    # A sky dome brought into a scene that keeps its own World was dropped unsaid.
    for own in ("own sky", None):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        world = bpy.data.worlds.new("dome")
        CoreUtils.node_tree_of(world, create=True).nodes["Background"].inputs["Color"].default_value = (0.1, 0.3, 0.8, 1.0)
        bpy.context.scene.world = world
        bpy.context.scene.collection.objects.link(bpy.data.objects.new("theirs", None))
        MaStating.save(path)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.collection.objects.link(bpy.data.objects.new("mine", None))
        bpy.context.scene.world = bpy.data.worlds.new(own) if own else None
        importer, heard = MayaSceneImport(), []
        importer.logger.warning = lambda text, *_more: heard.append(str(text))
        importer.import_scene(path)
        lit = bpy.context.scene.world
        if own:
            check("a scene with a World of its own keeps it, and the dome is named", lit.name == own and any("keeps its own World" in line for line in heard), (lit, heard))
        else:
            check("a scene with none takes the dome", lit is not None and not any("keeps its own World" in line for line in heard), (lit, heard))

    # The other kinds, one of each, so that a new one with no scene is red.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10
    scene.unit_settings.system, scene.unit_settings.scale_length = "METRIC", 0.01
    posed = box("posed")
    for frame in (1, 10):
        posed.location.x = frame
        posed.keyframe_insert("location", index=0, frame=frame)
    posed.animation_data.action.pose_markers.new("wave").frame = 4
    sound = scene.sequence_editor_create().strips.new_sound("hum", os.path.join(tmp, "hum.wav"), 1, 1)
    sound.mute = True
    bpy.ops.surface.primitive_nurbs_surface_surface_add()
    for spline in bpy.context.object.data.splines:
        spline.use_smooth = False
    seen = link(bpy.data.objects.new("seen", bpy.data.cameras.new("seen")))
    seen.data.show_background_images = True
    seen.data.background_images.new().image = bpy.data.images.new("plate", 4, 4)
    turned = box("turned")
    turned.delta_rotation_euler, turned.delta_scale = (0.3, 0, 0), (2, 1, 1)
    rides = box("rides")
    rides.parent, rides.parent_type, rides.parent_vertices[0] = posed, "VERTEX", 1
    over, reader = box("over"), box("reader")
    limit = over.constraints.new("LIMIT_LOCATION")
    limit.use_max_x, limit.max_x, limit.owner_space, over.parent = True, 1.0, "LOCAL", turned
    for frame, value in ((1, 0.0), (10, 3.0)):
        over.location.x = value
        over.keyframe_insert("location", index=0, frame=frame)
    reads = reader.driver_add("location", 1).driver
    by = reads.variables.new()
    by.name, by.targets[0].id, by.targets[0].data_path = "x", over, "location[0]"
    reads.expression = "x * 0.5"
    waits = box("waits").constraints.new("ACTION")
    waits.target, waits.action, waits.mute = posed, posed.animation_data.action, True
    grows, builds, falls = box("grows"), box("builds"), box("falls")
    level = grows.modifiers.new("Subdivision", "SUBSURF")
    for frame, value in ((1, 0), (10, 2)):
        level.levels = value
        level.keyframe_insert("levels", frame=frame)
    builds.modifiers.new("Build", "BUILD")
    bpy.ops.rigidbody.world_add()
    bpy.context.view_layer.objects.active = falls
    bpy.ops.rigidbody.object_add()
    bpy.context.view_layer.update()
    left()
    never = [what for *_rest, what in LeftOut.KINDS if not any(what in line for line in said_of)]
    check("each kind of what is left out has a scene here", not never, never)
    shutil.rmtree(tmp, ignore_errors=True)
except Exception:
    lines.append("FAIL error\n" + traceback.format_exc())
finally:
    failed = [line for line in lines if line.startswith("FAIL")]
    print("\n".join(lines))
    print(f"===RESULT: {'FAIL' if failed else 'PASS'}=== ({len(lines) - len(failed)}/{len(lines)})")
