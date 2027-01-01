"""A mirrored copy is the mirror image of its source: its points, origin, axes and channels, so it plays as the
image of it. ``EditUtils.mirror`` (Merge off) and ``EditUtils.mirror_instance``. Twin of mayatk's.
Run: blender --background --factory-startup --python blendertk/tests/test_mirrored_copies.py
"""
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (HERE, REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")


try:
    import bpy
    import numpy as np
    import blendertk as btk
    from mathutils import Euler, Matrix, Quaternion, Vector
    from scene_states import tried

    ACROSS = {"x": np.array([-1.0, 1, 1]), "y": np.array([1.0, -1, 1]), "z": np.array([1.0, 1, -1])}

    def reset():
        bpy.context.scene.frame_set(1)
        for kind in ("objects", "meshes", "curves", "actions"):
            bpy.data.batch_remove(list(getattr(bpy.data, kind)))

    def new(name, data=None, parent=None, at=(0, 0, 0), turn=(0, 0, 0), size=(1, 1, 1)):
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        obj.location, obj.rotation_euler, obj.scale = at, turn, size
        obj.parent = parent
        return obj

    def slab(name="slab", off=(1, 0, 0)):
        """A box no plane mirrors into itself, *off* from its origin: a door on its hinge."""
        points = [(x * 1.0, y * 0.2, z * 1.5) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        points[-1] = (1.4, 0.3, 2)
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([Vector(p) + Vector(off) for p in points], [], [
            (0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
        return mesh

    def rig(turn=(0, 0, 0)):
        """``(GRP, LOC, DOOR)``: a door hung on an Empty at its hinge, its group turned by *turn*."""
        group = new("GRP", at=(3, 1, 0), turn=turn)
        loc = new("LOC", parent=group)
        return group, loc, new("DOOR", slab(), loc)

    def points(obj):
        bpy.context.view_layer.update()
        return np.array([obj.matrix_world @ v.co for v in obj.data.vertices])

    def off(source, copy, axis="x"):
        """How far *copy*'s points are from *source*'s across the world's plane of *axis*, each its own."""
        return round(float(np.abs(points(copy) - points(source) * ACROSS[axis]).max()), 4)

    def named(name):
        return bpy.data.objects.get(name)

    def outward(obj):
        """Whether the faces of *obj* still face away from its middle."""
        mesh = obj.data
        middle = sum((v.co for v in mesh.vertices), Vector()) / len(mesh.vertices)
        return all(f.normal.dot(f.center - middle) > 0 for f in mesh.polygons)

    TOOLS = (("mirror", btk.mirror), ("mirror_instance", btk.mirror_instance))

    # ---- the origin is mirrored with the points, not centered
    reset()
    door = new("door", slab(), at=(4, 1, 0), turn=(0.2, 0.3, 0.5))
    copy = btk.mirror(door, axis="x", pivot="world")[0]
    check("the points are the image of the source's", off(door, copy) < 1e-4, off(door, copy))
    check("so is the origin: a hinge stays on its edge", (copy.matrix_world.translation - Vector((-4, 1, 0))).length < 1e-5,
          tuple(copy.matrix_world.translation))
    check("the faces are still outward", outward(copy))
    check("the channels are mirrored: the location", np.allclose(copy.location, (-4, 1, 0)), tuple(copy.location))
    check("the channels are mirrored: the turn", np.allclose(copy.rotation_euler, (0.2, -0.3, -0.5), atol=1e-6),
          tuple(copy.rotation_euler))
    check("the channels are mirrored: the scale stays", np.allclose(copy.scale, (1, 1, 1)), tuple(copy.scale))
    centered = btk.mirror(door, axis="x", pivot="world", center_pivot=True)[0]
    check("center_pivot=True still centers it", abs(centered.matrix_world.translation.x + 4) > 0.3
          and off(door, centered) < 1e-4)

    # ---- a rig opens as the image of its source, however its group is turned
    for label, tool in TOOLS:
        for turn in ((0, 0, 0), (0.2, 0.4, 0.7)):
            for axis in "xyz":
                reset()
                parts = rig(turn)
                tool(parts, axis=axis, pivot="world")
                loc, door = named("LOC_mirror"), named("DOOR_mirror")
                still = off(parts[2], door, axis)
                parts[1].rotation_euler = (0.9, 0.3, -0.6)
                signs = [1 if label == "mirror_instance" or a == axis else -1 for a in "xyz"]
                loc.rotation_euler = [v * s for v, s in zip((0.9, 0.3, -0.6), signs)]
                got = (still, off(parts[2], door, axis), door.parent == loc, loc.parent == named("GRP_mirror"))
                check(f"{label}: a rig turned {turn} opens mirrored across {axis}", got[0] < 1e-4 and got[1] < 1e-4 and all(got[2:]), got)

    # ---- awkward transforms: each order and kind of turn, deltas, a stretched and turned parent
    def euler(order):
        def hold(obj):
            obj.rotation_mode, obj.rotation_euler = order, Euler((0.3, 0.8, -0.4), order)
        return hold

    def quaternion(obj):
        obj.rotation_mode, obj.rotation_quaternion = "QUATERNION", Quaternion((0.5, 0.3, -0.7, 0.2)).normalized()

    def axis_angle(obj):
        obj.rotation_mode, obj.rotation_axis_angle = "AXIS_ANGLE", (0.8, 0.6, 0.0, 0.8)

    def deltas(obj):
        obj.delta_location, obj.delta_rotation_euler, obj.delta_scale = (0.5, 1, -2), (0.3, -0.2, 0.6), (2, 1, 1)

    def quaternion_deltas(obj):
        quaternion(obj)
        obj.delta_location, obj.delta_rotation_quaternion = (1, 2, 3), Quaternion((0.8, 0.1, 0.5, -0.3)).normalized()

    HOLDS = {"XYZ": euler("XYZ"), "ZXY": euler("ZXY"), "YZX": euler("YZX"), "a quaternion": quaternion,
             "an axis and angle": axis_angle, "deltas": deltas, "quaternion deltas": quaternion_deltas}
    for label, tool in TOOLS:
        for name, hold in HOLDS.items():
            for hung in (False, True):
                for pivot in ("world", "object", (1, 2, 3)):
                    reset()
                    parent = new("over", at=(1, 2, 3), turn=(0.5, 0.1, 0.9), size=(1, 2, 0.5)) if hung else None
                    obj = new("obj", slab(), parent, at=(2, -1, 1), size=(1, 2, 1))
                    hold(obj)
                    bpy.context.view_layer.update()
                    copy = tool(obj, axis="x", pivot=pivot)[0]
                    bpy.context.view_layer.update()
                    place = obj.matrix_world
                    normal = (place.to_3x3() @ Vector((1, 0, 0))).normalized() if pivot == "object" else Vector((1, 0, 0))
                    at = place.translation if pivot == "object" else Vector() if pivot == "world" else Vector(pivot)
                    want = np.array([p - 2 * (p - at).dot(normal) * normal for p in map(Vector, points(obj))])
                    far = float(np.abs(points(copy) - want).max())
                    origin = place.translation - 2 * (place.translation - at).dot(normal) * normal
                    apart = (copy.matrix_world.translation - origin).length
                    check(f"{label}: {name}, {'under a stretched parent' if hung else 'under nothing'}, about {pivot}",
                          far < 2e-4 and apart < 2e-4, (round(far, 5), round(apart, 5)))

    # ---- what is given is mirrored, and nothing else
    for label, tool in TOOLS:
        reset()
        group, loc, door = rig()
        made = tool(loc, axis="x", pivot="world")
        check(f"{label}: a helper alone is mirrored alone", [o.name for o in made] == ["LOC_mirror"]
              and len(bpy.data.objects) == 4 and made[0].type == "EMPTY" and made[0].parent == group, [o.name for o in made])
        reset()
        group, loc, door = rig()
        made = tool([group, door], axis="x", pivot="world")
        check(f"{label}: one passed over: its child goes under the nearest copy", len(bpy.data.objects) == 5
              and named("DOOR_mirror").parent == named("GRP_mirror") and off(door, named("DOOR_mirror")) < 1e-4,
              off(door, named("DOOR_mirror")))
        reset()
        group, loc, door = rig((0.2, 0.4, 0.7))
        made = tool(group, axis="x", pivot="world", children=True)
        check(f"{label}: children=True takes all under it", sorted(o.name for o in made)
              == ["DOOR_mirror", "GRP_mirror", "LOC_mirror"] and off(door, named("DOOR_mirror")) < 1e-4)

    reset()
    group, loc, door = rig()
    side = new("side", slab("side"), group, at=(5, 0, 0))
    btk.mirror(group, axis="x", pivot="world", mergeMode=0, children=True)
    check("merged, children=True: each mesh under it, across its plane", len(door.data.vertices) == 16
          and len(side.data.vertices) == 16 and abs(points(side)[:, 0].sum()) < 1e-3)
    reset()
    group, loc, door = rig()
    said = tried(lambda: btk.mirror(group, axis="x", pivot="world", mergeMode=0))
    check("merged: with no mesh given nothing changes, and it is said",
          len(door.data.vertices) == 8 and "GRP" in said and "raised" not in said, said)

    # ---- Center makes the whole symmetric across one plane, or each object given across its own
    def halves(children):
        reset()
        whole = new("whole")
        parts = {name: new(name, slab(name, (0, 0, 0)), whole, at=(x, 0, 0)) for name, x in (("across", 0.25), ("kept", 5), ("gone", -5))}
        card = bpy.data.meshes.new("card")
        card.from_pydata([(0, -1, -1), (0, 1, -1), (0, 1, 1), (0, -1, 1)], [], [(0, 1, 2, 3)])
        parts["card"] = new("card", card, whole, at=(8, 0, 0))
        given = [whole] if children else [whole, parts["across"]]
        btk.cut_along_axis(given, axis="x", invert=True, pivot=(0, 0, 0), delete=True, mirror=True, children=children)
        reach = {}
        for name, part in parts.items():
            xs = points(part)[:, 0] if part.data.vertices else np.zeros(1)
            reach[name] = (round(float(xs.min()), 2), round(float(xs.max()), 2))
        return reach

    got = halves(True)
    check("symmetrize, children=True: one plane for the whole", got == {
        "across": (-1.65, 1.65), "kept": (-6.4, 6.4), "gone": (0, 0), "card": (-8, 8)}, got)
    got = halves(False)
    check("symmetrize: the mesh given alone", got["across"] == (-1.65, 1.65) and got["kept"] == (4, 6.4)
          and got["gone"] == (-6, -3.6), got)

    # ---- the pivots of a box take in all that is mirrored, an Empty having none
    reset()
    group, loc, door = rig()
    far = points(door)[:, 0].max()
    btk.mirror(group, axis="x", pivot="xmax", children=True)
    got = points(named("DOOR_mirror"))[:, 0].min()
    check("the border is that of what is under the Empty", abs(got - far) < 1e-4, (far, got))

    # ---- curves are flipped as meshes are; what cannot be is named
    reset()
    path = bpy.data.curves.new("path", "CURVE")
    path.dimensions = "3D"
    line = path.splines.new("BEZIER")
    line.bezier_points.add(1)
    for point, x in zip(line.bezier_points, (0, 2)):
        point.co, point.handle_left, point.handle_right, point.tilt = (x, x, 1), (x - 1, 0, 1), (x + 1, 1, 2), 0.4
    cable = new("cable", path, at=(3, 0, 0), turn=(0, 0.3, 0))
    lamp = new("lamp", bpy.data.lights.new("lamp", "POINT"), at=(1, 0, 0))
    made = []
    said = tried(lambda: made.extend(btk.mirror([cable, lamp], axis="x", pivot="world")))
    bpy.context.view_layer.update()
    ends = [[tuple(round(c, 4) for c in o.matrix_world @ getattr(p, part)) for p in o.data.splines[0].bezier_points
             for part in ("co", "handle_left", "handle_right")] for o in (cable, made[0])]
    check("a curve is mirrored with its handles", ends[1] == [(-x, y, z) for x, y, z in ends[0]], ends)
    check("its twist turns the other way", [round(p.tilt, 4) for p in made[0].data.splines[0].bezier_points] == [-0.4, -0.4])
    check("the source keeps its own", [round(p.tilt, 4) for p in path.splines[0].bezier_points] == [0.4, 0.4])
    check("a light is left out, and named", len(made) == 1 and "lamp" in said and "raised" not in said, said)

    # ---- a skin: the copy holds the pose, off the rig of its source
    def shown(obj):
        bpy.context.view_layer.update()
        seen = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return np.array([seen.matrix_world @ v.co for v in seen.data.vertices])

    for shaped in (False, True):
        for tool in (btk.mirror, btk.mirror_instance):
            reset()
            bones = bpy.data.armatures.new("bones")
            rigged = new("rigged", bones, at=(5, 0, 0))
            bpy.context.view_layer.objects.active = rigged
            bpy.ops.object.mode_set(mode="EDIT")
            for name, z in (("low", -2), ("high", 0)):
                bone = bones.edit_bones.new(name)
                bone.head, bone.tail = (0, 0, z), (0, 0, z + 2)
            bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.mesh.primitive_cube_add(size=2, location=(5, 0, 0))
            arm = bpy.context.object
            for name, side in (("low", -1), ("high", 1)):
                arm.vertex_groups.new(name=name).add([v.index for v in arm.data.vertices if v.co.z * side > 0], 1, "ADD")
            if shaped:
                arm.shape_key_add(name="Basis")
                fat = arm.shape_key_add(name="fat")
                for point in fat.data:
                    point.co.x *= 2
                fat.value = 0.5
            arm.modifiers.new("Skin", "ARMATURE").object = rigged
            rest = shown(arm)
            rigged.pose.bones["high"].rotation_mode = "XYZ"
            rigged.pose.bones["high"].rotation_euler = (0.7, 0, 0.3)
            posed, made = shown(arm), []
            said = tried(lambda: made.extend(tool([arm], axis="x", pivot="world")))
            what = f"{tool.__name__}, {'with' if shaped else 'without'} shape keys"
            # An instance shares the mesh, which holds no pose.
            want = (posed if tool is btk.mirror else rest) * [-1, 1, 1]
            check(f"a skinned mesh is mirrored as it stands ({what})", np.abs(shown(made[0]) - want).max() < 1e-4,
                  float(np.abs(shown(made[0]) - want).max()))
            check(f"its skin is named, and the source keeps its own ({what})", "arm" in said.lower() and "Skin" in said
                  and not made[0].modifiers and np.allclose(shown(arm), posed, atol=1e-5), said)
            if shaped and tool is btk.mirror:
                keys = made[0].data.shape_keys.key_blocks
                keys["fat"].value = arm.data.shape_keys.key_blocks["fat"].value = 1
                check("its shape keys still play, in the pose", np.abs(shown(made[0]) - shown(arm) * [-1, 1, 1]).max() < 1e-4)

    # ---- a modifier that works by an object mirrored with it works by the copy of that
    for given in (("body", "cutter"), ("cutter", "body"), ("body",)):
        reset()
        for name, size, at in (("body", 2, (4, 0, 0)), ("cutter", 1, (5, 0.8, 0.7))):
            bpy.ops.mesh.primitive_cube_add(size=size, location=at)
            bpy.context.object.name = name
        cut = named("body").modifiers.new("Cut", "BOOLEAN")
        cut.object, cut.solver = named("cutter"), "EXACT"
        made = btk.mirror([named(n) for n in given], axis="x", pivot="world")
        body = next(o for o in made if o.name.startswith("body"))
        both = len(given) == 2
        check(f"a Boolean mirrored with its cutter is cut by the copy of it {given}",
              body.modifiers["Cut"].object == (named("cutter_mirror") if both else named("cutter")))
        if both:
            ends = [np.sort(shown(o) * side, axis=0) for o, side in ((named("body"), [-1, 1, 1]), (body, [1, 1, 1]))]
            check(f"and looks its image {given}", ends[0].shape == ends[1].shape and np.allclose(*ends, atol=1e-4))

    for tool in (btk.mirror, btk.mirror_instance):
        reset()
        row = new("row", slab(), at=(3, 0, 0), turn=(0, 0.3, 0))
        array = row.modifiers.new("Row", "ARRAY")
        array.use_constant_offset, array.constant_offset_displace = True, (0.5, 0.2, 0)
        copy = tool([row], axis="x", pivot="world")[0]
        far = np.abs(shown(copy) - shown(row) * [-1, 1, 1]).max()
        check(f"an Array goes the other way ({tool.__name__})", far < 1e-4, float(far))

    # ---- Delete Original: the copy takes the place and the name, and what else was under it stays
    reset()
    group, loc, door = rig()
    where = points(door)
    btk.mirror(loc, axis="x", pivot="world", delete_original=True)
    bpy.context.view_layer.update()
    check("Delete Original: the copy has its source's name and place", sorted(o.name for o in bpy.data.objects)
          == ["DOOR", "GRP", "LOC"] and named("LOC").matrix_world.translation.x < 0)
    check("Delete Original: a child not mirrored stands where it did, under it",
          named("DOOR").parent == named("LOC") and np.allclose(points(named("DOOR")), where, atol=1e-4))

    # ---- keys
    def keyed(obj, more=()):
        for frame, share in ((1, 0.3), (8, 1.2), (20, -0.6)):
            obj.location.x, obj.rotation_euler.y, obj.rotation_euler.z = share, share, share / 2
            obj.scale.z = 1 + share / 4
            for path in ("location", "rotation_euler", "scale"):
                obj.keyframe_insert(path, frame=frame)
        for fc in btk.CoreUtils.animating_fcurves(obj):
            fc.keyframe_points[1].handle_left_type = fc.keyframe_points[1].handle_right_type = "FREE"
            fc.keyframe_points[1].handle_right.y += 0.3
            fc.keyframe_points[0].interpolation = "LINEAR"
        bpy.context.scene.frame_set(5)

    def plays(source, copy, frames=range(1, 21)):
        """The farthest *copy* is from *source*'s image over *frames*."""
        worst = 0
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            worst = max(worst, off(source, copy))
        return worst

    for label, tool in TOOLS:
        for turn in ((0, 0, 0), (0.2, 0.4, 0.7)):
            reset()
            group, loc, door = rig(turn)
            keyed(loc)
            tool([group, loc, door], axis="x", pivot="world", keys=True)
            far = plays(door, named("DOOR_mirror"))
            check(f"{label}: a rig turned {turn} plays mirrored, between its keys too", far < 1e-3, far)
            mine, theirs = named("LOC_mirror").animation_data.action, loc.animation_data.action
            check(f"{label}: by keys of its own", mine is not None and mine != theirs)
            # its parent not copied: the parent inverse holds the plane
            alone = tool(loc, axis="x", pivot="world", keys=True)[0]
            named("DOOR_mirror").parent = None
            hung = new("hung", door.data, alone)
            if label == "mirror":
                hung.data = named("DOOR_mirror").data
            far = plays(door, hung)
            check(f"{label}: so does one mirrored alone under a parent turned {turn}", far < 1e-3, far)

        reset()
        door = new("door", slab(), at=(3, 0, 0))
        keyed(door)
        copy = tool(door, axis="x", pivot="world", keys=True)[0]
        check(f"{label}: under nothing it plays mirrored, across the world", plays(door, copy) < 1e-3, plays(door, copy))
        copy = tool(door, axis="x", pivot=(2, 0, 0), keys=True)[0]
        far = max(abs(points(copy)[:, 0].sum() + points(door)[:, 0].sum() - 32) for f in range(1, 21)
                  if bpy.context.scene.frame_set(f) is None)
        check(f"{label}: or across a plane off its middle", far < 1e-2, far)

        # Across its own turned axes no sign states it: each key is solved again, what is between them eased.
        for mode in ("XYZ", "QUATERNION"):
            reset()
            door = new("door", slab(), at=(3, 0, 0), turn=(0.3, 0.2, 0.4))
            keyed(door)
            if mode == "QUATERNION":
                door.rotation_mode = mode
                for frame, turn in ((1, 0.2), (8, 1.1), (20, 2.0)):
                    door.rotation_quaternion = Quaternion((0.6, 0, 0.8), turn)
                    door.keyframe_insert("rotation_quaternion", frame=frame)
            bpy.context.scene.frame_set(8)
            place, was = door.matrix_world.copy(), points(door)
            normal = (place.to_3x3() @ Vector((1, 0, 0))).normalized()
            copy = tool(door, axis="x", pivot="object", keys=True)[0]
            across = Matrix.Translation(place.translation) @ Matrix.Scale(-1, 4, normal) @ Matrix.Translation(-place.translation)
            worst = 0
            for frame in (1, 8, 20):
                bpy.context.scene.frame_set(frame)
                want = np.array([across @ Vector(p) for p in points(door)])
                worst = max(worst, float(np.abs(points(copy) - want).max()))
            check(f"{label}: across its own turned axes ({mode}), at each key", worst < 1e-3, worst)

    reset()
    door = new("door", slab(), at=(3, 0, 0))
    keyed(door)
    before = [[tuple(k.co) for k in fc.keyframe_points] for fc in btk.CoreUtils.animating_fcurves(door)]
    copy = btk.mirror(door, axis="x", pivot="world")[0]
    check("no keys unless asked", copy.animation_data is None or copy.animation_data.action is None)
    btk.mirror(door, axis="x", pivot="world", keys=True)
    check("the source keeps its own keys", before
          == [[tuple(k.co) for k in fc.keyframe_points] for fc in btk.CoreUtils.animating_fcurves(door)])
    # Bug, fixed 2026-12-29: a curve that holds itself between two ends had its keys mirrored, and not those.
    reset()
    door = new("door", slab(), at=(3, 0, 0))
    keyed(door)
    btk.AnimUtils.hold_between(next(fc for fc in btk.CoreUtils.animating_fcurves(door) if (fc.data_path, fc.array_index) == ("rotation_euler", 2)), -0.1, 0.4)
    said = tried(lambda: btk.mirror(door, axis="x", pivot="world", keys=True))
    copy = named("door_mirror")
    check("a curve held between two ends is mirrored with them", plays(door, copy) < 1e-3, plays(door, copy))
    check("and is no more than its keys", "door" not in said, said)
    held = new("held", slab(), at=(5, 0, 0))
    held.constraints.new("COPY_ROTATION").target = door
    driven = new("driven", slab(), at=(7, 0, 0))
    driven.driver_add("location", 1).driver.expression = "frame / 10"
    said = tried(lambda: btk.mirror([held, driven], axis="x", pivot="world", keys=True))
    check("what plays by something other than keys is named", "held" in said and "driven" in said and "raised" not in said, said)

    # ---- the shape keys' own keys come along
    reset()
    door = new("door", slab(), at=(3, 0, 0))
    door.shape_key_add(name="Basis")
    wide = door.shape_key_add(name="wide")
    wide.data[7].co.x += 2
    for frame, value in ((1, 0.0), (10, 1.0)):
        wide.value = value
        wide.keyframe_insert("value", frame=frame)
    copy = btk.mirror(door, axis="x", pivot="world", keys=True)[0]
    shapes = copy.data.shape_keys
    check("the shape keys play, by keys of their own", shapes.animation_data is not None
          and shapes.animation_data.action not in (None, door.data.shape_keys.animation_data.action))

    # ---- one action that plays several objects: each copy has its part of one copy of it
    reset()
    a, b = new("a", slab(), at=(3, 0, 0)), new("b", slab(), at=(6, 0, 0))
    keyed(a)
    action = a.animation_data.action
    b.animation_data_create().action = action
    b.animation_data.action_slot = action.slots.new("OBJECT", "b")
    for frame, y in ((1, 0), (20, 4)):
        b.location.y = y
        b.keyframe_insert("location", frame=frame)
    copies = btk.mirror([a, b], axis="x", pivot="world", keys=True)
    check("two objects of one action: their copies play one, theirs", copies[0].animation_data.action
          == copies[1].animation_data.action != action and max(plays(a, copies[0]), plays(b, copies[1])) < 1e-3)
    alone = btk.mirror(b, axis="x", pivot="world", keys=True)[0]
    check("one of them alone brings nothing of the other", len(alone.animation_data.action.slots) == 1 and plays(b, alone) < 1e-3)

    # ---- the preview takes it back whole
    from blendertk.core_utils.preview import BlenderPreviewSession

    class Operation:
        MUTATES_CHILDREN = True

        def __init__(self, **options):
            self.options = options

        def perform_operation(self, objects):
            btk.mirror(objects, axis="x", pivot="world", **{"keys": True, **self.options})

    def state():
        bpy.context.view_layer.update()
        return {o.name: (o.type, o.parent and o.parent.name, [tuple(round(v, 5) for v in row) for row in o.matrix_world],
                         len(o.modifiers), [getattr(c, "target", None) for c in o.constraints],
                         bool(o.animation_data and o.animation_data.action),
                         [tuple(round(c, 5) for c in v.co) for v in o.data.vertices] if o.type == "MESH" else None)
                for o in bpy.data.objects}, len(bpy.data.actions), len(bpy.data.meshes)

    for options in ({}, {"children": True}, {"delete_original": True}, {"children": True, "delete_original": True},
                    {"children": True, "mergeMode": 1, "keys": False}):
        reset()
        parts = rig((0.2, 0.4, 0.7))
        keyed(parts[1])
        parts[2].modifiers.new("Bevel", "BEVEL")
        parts[2].constraints.new("LIMIT_SCALE")
        new("lamp", bpy.data.lights.new("lamp", "POINT"), parts[2], at=(1, 0, 0))  # not mirrored: hung under the copy
        new("watcher").constraints.new("TRACK_TO").target = parts[2]
        before = state()
        session = BlenderPreviewSession(Operation(**options))
        session.begin(parts[:1] if "children" in options else parts)
        for _ in range(2):
            session.run()
            check(f"preview {options}: it shows", len(bpy.context.scene.objects) == (5 if {"delete_original", "mergeMode"} & {*options} else 8),
                  sorted(o.name for o in bpy.data.objects))
            session.rollback()
            after = state()
            check(f"preview {options}: a rollback leaves the scene as it was", after == before,
                  "" if after == before else [(a, b) for a, b in zip(after[0].items(), before[0].items()) if a != b] or (after[1:], before[1:]))
        session.run()
        session.commit()
        check(f"preview {options}: the commit keeps it, and nothing aside", not [
              held.name for kind in ("objects", "meshes", "actions") for held in getattr(bpy.data, kind)
              if held.name.startswith(".previewed") or not held.users], [o.name for o in bpy.data.objects])

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(l.startswith("OK") for l in lines) and lines
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})")
