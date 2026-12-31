# coding=utf-8
"""What is laid on a mesh, there and back twice: a Shrinkwrap to the nearest point of a surface
is Maya's geometry constraint, live in the file over the node's own keys, and Blender's own
again after, by the same name, strength and keys; one Maya has no such constraint for is
baked. A mesh made in Maya lands with the surface it is there, its faces as they were after.

Where the file's nodes stand is worked out by ``ptk.MaEval``, which its own test holds against
Maya (``pythontk/tests/test_ma_surfaces.py``).

Run: blender -b --factory-startup --python blendertk/tests/test_surface_trip.py
"""

import math
import os
import re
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


tmp = tempfile.mkdtemp(prefix="btk_surface_trip_")
try:
    import bpy
    import pythontk as ptk
    from mathutils import Vector

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    FRAMES = (1, 7, 12, 18, 24)
    #: How far a node may stand from where it stood, in meters.
    NEAR = 2e-5
    #: What each node is held by besides its Shrinkwrap, and the surface it is laid on.
    LIVE = {"keyed": "ground", "resting": "ground", "sliding": "ground", "switched": "ground", "let": "ground", "pointed": "ground", "aimed": "ground", "bounded": "ground", "taken": "rock", "beside": "rock", "partly": "rock", "bone": "ground", "skinned": "skin"}
    #: What Maya's own does not do, on a ground apart: a rig's parts are rebuilt or baked together.
    BAKED = {"half": {"influence": 0.5}, "lifted": {"distance": 0.02}, "turned": {"use_track_normal": True, "track_axis": "TRACK_Z"}, "inside": {"wrap_mode": "INSIDE"}, "corner": {"shrinkwrap_type": "NEAREST_VERTEX"}, "limited": {}}
    RUN = ((-0.09, 0.06, 0.05), (0.03, 0.1, 0.08), (0.11, -0.07, 0.02))

    def keyed(owner, name, *values, index=-1, way="LINEAR"):
        for frame, value in zip((1, 12, 24), values):
            if index < 0:
                setattr(owner, name, value)
            else:
                getattr(owner, name)[index] = value
            owner.keyframe_insert(name, index=index, frame=frame)
        path = f"{owner.path_from_id()}.{name}" if owner != owner.id_data else name
        for curve in AnimUtils.get_fcurves([owner.id_data]):
            if curve.data_path == path:
                for point in curve.keyframe_points:
                    point.interpolation = way

    def empty(name, at=(0.0, 0.0, 0.0)):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = at
        return obj

    def sheet(name, height, count=7, size=0.4):
        """A mesh of faces of four corners, each point as high as *height* has it."""
        at = [(i / (count - 1) - 0.5) * size for i in range(count)]
        faces = [(r * count + c, r * count + c + 1, (r + 1) * count + c + 1, (r + 1) * count + c) for r in range(count - 1) for c in range(count - 1)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(x, y, height(i, j)) for i, y in enumerate(at) for j, x in enumerate(at)], [], faces)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def armature(name, bones):
        """An armature of *bones*, ``{name: (head, tail)}``."""
        data = bpy.data.armatures.new(name)
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        for called, (head, tail) in bones.items():
            bone = data.edit_bones.new(called)
            bone.head, bone.tail = head, tail
        bpy.ops.object.mode_set(mode="OBJECT")
        return obj

    def lay(owner, surface, **settings):
        con = owner.constraints.new("SHRINKWRAP")
        con.target = surface
        for word, value in settings.items():
            setattr(con, word, value)
        return con

    def limit(owner):
        """Hold the own place of *owner* along X, as a transform's limits do in Maya."""
        con = owner.constraints.new("LIMIT_LOCATION")
        con.owner_space, con.use_min_x, con.min_x = "WORLD", True, 0.0

    def make():
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        ground = sheet("ground", lambda i, j: 0.012 * math.sin(2.3 * i + 1.1 * j * j))  # no face of it is flat
        keyed(ground, "location", (0.0, 0.0, -0.08), (0.05, 0.0, -0.06), (0.1, 0.0, -0.03))
        keyed(ground, "rotation_euler", (0.0, 0.0, 0.0), (0.0, 0.1, 0.3), (0.0, 0.2, 0.6))
        ground.scale = (1.2, 1.0, 0.8)
        goal = empty("goal")
        keyed(goal, "location", (0.08, 0.0, 0.01), (0.0, -0.08, 0.01), (-0.08, 0.0, 0.01))
        made = {name: empty(name, (0.05, 0.02, 0.03)) for name in LIVE if name not in ("bone", "bounded")}
        made["bounded"] = sheet("bounded", lambda i, j: 0.0, count=2, size=0.02)  # drawn, so a bake keeps it
        for name in ("keyed", "switched", "let", "aimed", "bounded"):
            keyed(made[name], "location", *RUN)
        limit(made["bounded"])  # what lays it on the ground takes it past that
        keyed(made["sliding"], "location", -0.05, 0.02, 0.1, index=0)
        made["pointed"].constraints.new("COPY_LOCATION").target = goal
        # taken along over a ground that stands still, which Maya lays axis after axis unless told
        sheet("rock", lambda i, j: 0.015 * math.sin(1.9 * i + 0.7 * j * j))
        for name in ("taken", "beside", "partly"):
            made[name].constraints.new("COPY_LOCATION").target = goal
        keyed(made["beside"], "location", 0.1, -0.02, 0.06, index=1)
        made["beside"].constraints[0].use_y = False
        keyed(made["partly"], "location", *RUN)
        made["partly"].constraints[0].influence = 0.4
        rig = armature("rig", {"bone": ((0, 0, 0), (0, 0, 0.05))})
        made["bone"] = rig.pose.bones["bone"]
        keyed(made["bone"], "location", *RUN)
        # a ground a skin bends: flat until it does
        skin, bend = sheet("skin", lambda i, j: 0.01 * math.sin(3.0 * j)), armature("bend", {"left": ((-0.15, 0, 0), (-0.15, 0, 0.1)), "right": ((0.15, 0, 0), (0.15, 0, 0.1))})
        for name, side in (("left", -1.0), ("right", 1.0)):
            group = skin.vertex_groups.new(name=name)
            for vertex in skin.data.vertices:
                group.add([vertex.index], min(1.0, max(0.0, 0.5 + side * vertex.co.x / 0.4)), "REPLACE")
        skin.modifiers.new("Armature", "ARMATURE").object = bend
        skin.parent = bend
        bend.pose.bones["right"].rotation_mode = "XYZ"
        keyed(bend.pose.bones["right"], "rotation_euler", (0.0, 0.0, 0.0), (0.2, 0.3, 0.0), (0.0, 0.6, 0.0))
        for name, surface in LIVE.items():
            con = lay(made[name], bpy.data.objects[surface])
            if name == "sliding":
                con.name = "Stick"
            elif name == "switched":
                keyed(con, "influence", 1.0, 0.0, 1.0, way="CONSTANT")
            elif name == "let":
                con.influence = 0.0
        aim = made["aimed"].constraints.new("TRACK_TO")
        aim.target, aim.track_axis, aim.up_axis = goal, "TRACK_X", "UP_Z"
        apart = sheet("apart", lambda i, j: 0.0)
        apart.location = (0.0, 0.0, -0.3)
        for name, settings in BAKED.items():
            keyed(empty(name), "location", *RUN)
            lay(bpy.data.objects[name], apart, **settings)
        limit(bpy.data.objects["limited"])  # where Maya's limits hold it before it is laid

    def owner_of(name):
        if name == "bone":
            return next(obj for obj in bpy.data.objects if obj.type == "ARMATURE" and name in obj.pose.bones).pose.bones[name]
        return bpy.data.objects[name]

    def stands(names=(*LIVE, *BAKED)):
        out = {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            bpy.context.view_layer.update()
            for name in names:
                owner = owner_of(name)
                held = owner.matrix_world if owner == owner.id_data else owner.id_data.matrix_world @ owner.matrix
                out[name, frame] = held.translation.copy()
        bpy.context.scene.frame_set(1)
        return out

    def filed(path):
        """``({(name, frame): where the file's node stands}, the file)``."""
        text = ptk.MaText.load(path)
        values, nodes, out = ptk.MaEval(text), {node.name: node for node in text.nodes.values()}, {}
        for frame in FRAMES:
            values.go(float(frame))
            for name in (*LIVE, *BAKED):
                x, y, z = values.world(nodes[name])[12:15]
                out[name, frame] = Vector((x, -z, y)) * 0.01
        return out, text

    def off(got, want):
        """``{a name: how far it stands off at the worst, in meters}``."""
        out = {}
        for (name, frame), place in want.items():
            far = (got[name, frame] - place).length
            if not far <= NEAR:
                out[name] = ptk.RigVerify.worst((out.get(name, 0.0), round(far, 6)))
        return out

    def said(name):
        """What *name* is held by, each with its strength's keys, and how many keys it has."""
        owner = owner_of(name)
        curves = [fc for fc in AnimUtils.get_fcurves([owner.id_data]) if not fc.mute]
        cons = []
        for con in owner.constraints:
            keys = [round(key.co[1], 4) for fc in curves if fc.data_path == con.path_from_id("influence") for key in fc.keyframe_points]
            cons.append((con.type, con.name, round(con.influence, 4) if not keys else keys, con.target.name if getattr(con, "target", None) else None))
        path = "location" if owner == owner.id_data else owner.path_from_id("location")
        return cons, {fc.array_index: len(fc.keyframe_points) for fc in curves if fc.data_path == path}, [word for word in owner.keys() if "." in word]

    def faces(path, name):
        """``(each face's points in the file, what it says of how they are parted)`` of the mesh of *name*."""
        text = ptk.MaText.load(path)
        values = ptk.MaEval(text)
        shapes = [text.nodes[uid] for uid in text.find(name)[0].children if text.nodes[uid].type == "mesh"]
        shape = next(shape for shape in shapes if not values.stored(shape, "intermediateObject"))
        return ptk.MaMesh.of(values, shape).faces, values.stored(shape, "quadSplit")

    # ---- made in Blender -----------------------------------------------------------
    make()
    truth, was = stands(), {name: said(name) for name in LIVE}
    path = ""
    for trip in ("first", "second"):
        path = os.path.join(tmp, f"{trip}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        places, text = filed(path)
        check(f"{trip} trip: the file's nodes stand each where Blender's do", off(places, truth) == {}, off(places, truth))
        holders = {text.nodes[uid].name for node in text.nodes.values() if node.type == "geometryConstraint" for uid, _plug in node.outs.get("constraintGeometry", ())}
        check(f"{trip} trip: each is laid by a constraint of the file, and none Maya cannot lay", holders == set(LIVE), holders ^ set(LIVE))
        check(f"{trip} trip: the faces are parted as Blender parts them", [faces(path, name)[1] for name in ("ground", "skin", "apart")] == [1, 1, 2], [faces(path, name)[1] for name in ("ground", "skin", "apart")])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        check(f"{trip} trip: they stand there again in Blender", off(stands(), truth) == {}, off(stands(), truth))
        now = {name: said(name) for name in LIVE}
        for name in LIVE:
            check(f"{trip} trip: {name} is held as it was, over its own keys", now[name] == was[name], (now[name], was[name]))
        check(f"{trip} trip: its faces say nothing", all(mesh.attributes.get(ptk.MaSurface.SPLIT) is None and ptk.MaSurface.SPLIT not in mesh for mesh in bpy.data.meshes))

    # ---- made in Maya: its faces are parted by their shape --------------------------
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    maya = os.path.join(tmp, "maya.ma")
    with open(maya, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(re.sub(r'\tsetAttr "\.quadSplit" 1;\n', "", text))
    truth, text = filed(maya)
    check("the other way to part them is another surface", len(off(stands(), truth)) > 3, off(stands(), truth))
    for trip in ("first", "second"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(maya)
        far = off(stands(), truth)
        bent = far.pop("skinned", 0.0)  # Maya parts a face by its shape at the time, Blender by the one it rests in
        check(f"Maya's, {trip} trip: each stands where Maya stands it, on a ground a skin bends to a millimeter", far == {} and bent < 1e-3, (far, bent))
        check(f"Maya's, {trip} trip: each is a Shrinkwrap", all("SHRINKWRAP" in [con.type for con in owner_of(name).constraints] for name in LIVE))
        back = os.path.join(tmp, f"maya_{trip}.ma")
        MayaBridge().write_transfer(back, params={"RIG_MODE": "rig"})
        check(f"Maya's, {trip} trip: each stands there in the file it comes home in", off(filed(back)[0], truth) == {}, off(filed(back)[0], truth))
        for name in ("ground", "skin"):
            check(f"Maya's, {trip} trip: the faces of {name} start where they did, and Maya parts them", faces(back, name) == faces(maya, name) and faces(back, name)[1] == 2)
        maya = back
    # ---- one of two surfaces, the heavier or the first, is Maya's alone: keyed, past its limits
    with open(maya, encoding="utf-8") as fh:
        text = fh.read()
    wire = 'connectAttr "groundShape.w" "bounded_geometryConstraint1.tg[0].tgm";\n'
    check("a surface is wired once", text.count(wire) == 1)
    with open(maya, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text.replace(wire, wire + wire.replace("ground", "apart").replace("tg[0]", "tg[1]")))
    want = {(name, frame): place for (name, frame), place in truth.items() if name == "bounded"}
    check("a node stands past its limits", min(place.x for place in want.values()) < -0.005, want)
    for mode in ("rig", "bake"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(maya, rig_mode=mode)
        far = off(stands(("bounded",)), want)
        check(f"Maya's, keyed ({mode}): it stands there too, and nothing holds it", far == {} and not owner_of("bounded").constraints, (far, said("bounded")))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
