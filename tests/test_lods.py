"""blendertk.LodUtils headless test -- LOD groups in Blender, mirror of mayatk's
test_lods. Run: blender --background --factory-startup --python blendertk/tests/test_lods.py
"""

import math
import sys
import os
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (HERE, REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import numpy as np
    import blendertk as btk
    import pythontk as ptk
    from scene_states import gridded_drum, look_off

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def tris(o):
        return sum(len(p.vertices) - 2 for p in o.data.polygons)

    # every level holds the whole shape check, not the distance alone
    import bmesh

    reset()
    box = bmesh.new()
    bmesh.ops.create_cube(box, size=2)
    bmesh.ops.subdivide_edges(box, edges=box.edges[:], cuts=11, use_grid_fill=True)
    data = bpy.data.meshes.new("box")
    box.to_mesh(data)
    box.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("box", data))
    bpy.ops.mesh.primitive_torus_add(major_segments=30, minor_segments=20)
    bpy.context.active_object.name = "ring"
    for name in ("box", "ring"):
        (group,) = btk.LodUtils.generate([bpy.data.objects[name]])
        lod0, *lower = sorted(group.children, key=lambda o: o.name)
        shape = btk.Components.get_shape_check(lod0)
        issues = [i.message for o in lower for i in btk.Components.compare_shape(o, shape).issues]
        check(f"every level of the {name} holds the whole check", lower and not issues, issues)

    # a triangle with no width is flipped away, but for a UV seam
    corners = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0.5, 0.5, 0)]
    rows = [(0, 4, 2), (0, 2, 3), (0, 1, 4), (1, 2, 4)]
    square = bpy.data.meshes.new("square")
    square.from_pydata(corners[:4], [], [(0, 1, 2, 3)])
    square = bpy.data.objects.new("square", square)
    bpy.context.scene.collection.objects.link(square)
    shape = btk.Components.get_shape_check(square)
    for seam in (False, True):
        data = bpy.data.meshes.new("cut")
        data.from_pydata(corners, [], rows)
        uvs = data.uv_layers.new(name="map")
        for loop in data.loops:
            x, y, _z = corners[loop.vertex_index]
            uvs.data[loop.index].uv = (x + 2 * (seam and loop.index in (3, 4, 5)), y)
        cut = bpy.data.objects.new("cut", data)
        bpy.context.scene.collection.objects.link(cut)
        mended = btk.EditUtils._mend_reduced(cut, shape, 2)
        report = btk.Components.compare_shape(cut, shape)
        at = {
            (loop.vertex_index, tuple(round(c, 4) for c in cut.data.uv_layers[0].data[loop.index].uv))
            for loop in cut.data.loops
        }
        check(
            f"a triangle with no width goes{', but not at a UV seam' if seam else ''}",
            (mended, len(report.collapsed), len(cut.data.polygons)) == ((0, 1, 4) if seam else (1, 0, 4))
            and len(at) == (7 if seam else 5),
            (mended, len(report.collapsed), len(cut.data.polygons), sorted(at)),
        )

    # generate: a sphere becomes a group Empty with falling levels
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40, location=(1, 2, 3))
    ball = bpy.context.active_object
    ball.name = "ball"
    (group,) = btk.LodUtils.generate([ball])
    levels = sorted(group.children, key=lambda o: o.name)
    check(
        "generate makes ball with ball_LOD0..2",
        group.name == "ball" and group.type == "EMPTY"
        and [o.name for o in levels] == ["ball_LOD0", "ball_LOD1", "ball_LOD2"],
        f"{group.name} {[o.name for o in levels]}",
    )
    counts = [tris(o) for o in levels]
    check("each level has fewer triangles", counts == sorted(counts, reverse=True) and counts[1] < counts[0] * 0.6, counts)
    check("LOD0 keeps its world place", abs(levels[0].matrix_world.translation.z - 3.0) < 1e-4,
          tuple(levels[0].matrix_world.translation))
    check(
        "the group states its FBX type and its heights",
        group.get("fbx_type") == "LodGroup" and list(group.get("lod_heights")) == [0.5, 0.25, 0.0],
        dict(group.items()),
    )
    (read,) = btk.LodUtils.groups([group])
    check("the exporter reads one valid group", read["issues"] == [], read)

    # a light mesh and an existing level are skipped
    reset()
    bpy.ops.mesh.primitive_cube_add()
    box = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    old = bpy.context.active_object
    old.name = "old_LOD0"
    check("a light mesh and a level are skipped", btk.LodUtils.generate([box, old]) == [])

    # create_group: meshes in order become the levels
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=30, ring_count=30)
    hi = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(segments=8, ring_count=8)
    lo = bpy.context.active_object
    seat = btk.LodUtils.create_group([hi, lo], name="seat")
    check(
        "create_group names and groups the levels",
        sorted(o.name for o in seat.children) == ["seat_LOD0", "seat_LOD1"]
        and list(seat.get("lod_heights")) == [0.5, 0.0],
        sorted(o.name for o in seat.children),
    )

    # create_group: the group takes the base its first level held (2026-11-10 review)
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=30, ring_count=30)
    hi = bpy.context.active_object
    hi.name = "chair"
    bpy.ops.mesh.primitive_uv_sphere_add(segments=8, ring_count=8)
    lo = bpy.context.active_object
    made = btk.LodUtils.create_group([hi, lo])
    check("create_group names the group its first level's base", made.name == "chair", made.name)
    (read,) = btk.LodUtils.groups([made])
    check("levels that agree note nothing", read["notes"] == [], read["notes"])
    lo.location.x += 5.0  # evaluated matrices: no view-layer update between
    (read,) = btk.LodUtils.groups([made])
    check("a level away from LOD0 is noted, not blocked",
          read["issues"] == [] and "LOD1" in " ".join(read["notes"]), read)

    # a parented mesh keeps its world placement and its own transform (2026-11-10
    # review: the group's matrix_world was read before any evaluation)
    from mathutils import Matrix

    def world(o):
        bpy.context.view_layer.update()
        return o.matrix_world.copy()

    reset()
    holder = bpy.data.objects.new("holder", None)
    bpy.context.scene.collection.objects.link(holder)
    holder.location = (5, 0, 0)
    holder.rotation_euler = (0, 0, 0.7)
    holder.scale = (2, 2, 2)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    ball = bpy.context.active_object
    ball.name = "ball"
    ball.parent = holder
    ball.matrix_parent_inverse = Matrix.Translation((0.5, 0, 0))
    ball.location = (1, 2, 3)
    before, basis = world(ball), ball.matrix_basis.copy()
    (group,) = btk.LodUtils.generate([ball])
    after = world(ball)
    check("a parented mesh keeps its world placement",
          all(abs(a - b) < 1e-5 for ra, rb in zip(after, before) for a, b in zip(ra, rb)), (after, before))
    check("and its own transform", ball.matrix_basis == basis and group.parent is holder, (ball.matrix_basis, group.parent))
    copy = next(o for o in group.children if o.name == "ball_LOD1")
    check("each copy stands where LOD0 does",
          all(abs(a - b) < 1e-5 for ra, rb in zip(world(copy), before) for a, b in zip(ra, rb)), world(copy))

    # under a parent of no size the levels stand where the mesh did, and once it has one: the
    # group has the mesh's own link there, and no inverse undoes that parent
    def sized(name, scale, under=None):
        node = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(node)
        node.parent, node.location, node.rotation_euler, node.scale = under, (5, 0, 1), (0, 0, 0.7), scale
        return node

    for said, scale in (("flat", (1, 1, 0)), ("scaled to nothing", (0, 0, 0))):
        for above in (False, True):
            for made_by in ("generate", "create_group"):
                reset()
                holder = sized("holder", scale)
                flat, inner = holder, sized("inner", (2, 2, 2), holder) if above else holder
                balls = []
                for name, segments in (("ball", 40), ("low", 8), ("plain", 8)):
                    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=segments, location=(1, 2, 3))
                    balls.append(bpy.context.active_object)
                    balls[-1].name, balls[-1].parent = name, inner
                    balls[-1].matrix_parent_inverse = Matrix.Translation((0.5, 0, 0))
                ball, low, plain = balls
                if made_by == "generate":
                    group = (btk.LodUtils.generate([ball]) or [None])[0]
                else:
                    group = btk.LodUtils.create_group([ball, low])
                levels = list(group.children) if group else []
                now = [max(abs(a - b) for p, q in zip(world(o), world(plain)) for a, b in zip(p, q)) for o in levels]
                flat.scale = (1, 1, 1)
                then = [max(abs(a - b) for p, q in zip(world(o), world(plain)) for a, b in zip(p, q)) for o in levels]
                check(f"{made_by}: under a parent {said}{', one above it' if above else ''}, the levels stand where the mesh did",
                      len(levels) >= 2 and max(now + then) < 1e-5, f"off by {now}, then {then}")

    # one parented to a bone, or to vertices: the group follows them in its place, so every
    # level stands where the mesh did and goes where it would have gone. *plain* is that mesh.
    def near(one, other):
        return all(abs(a - b) < 1e-4 for ra, rb in zip(one, other) for a, b in zip(ra, rb))

    def follows(kind, segments, name):
        """A sphere called *name* on a bone of the rig, or on a vertex of the cage."""
        bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=segments, location=(1, 2, 3), rotation=(0.2, 0.1, 0))
        ball = bpy.context.active_object
        ball.name = name
        if kind == "BONE":
            ball.parent, ball.parent_type, ball.parent_bone = rig, "BONE", rig.pose.bones[0].name
        else:
            ball.parent, ball.parent_type, ball.parent_vertices[0] = cage, "VERTEX", 3
        ball.matrix_parent_inverse = Matrix.Translation((0.5, 0.25, 0))
        return ball

    def move(turn, reach):
        rig.pose.bones[0].rotation_mode, rig.pose.bones[0].rotation_euler = "XYZ", turn
        rig.pose.bones[0].location = (reach, 0, 0)
        cage.data.vertices[3].co.x = 1.0 + reach
        cage.data.update()

    rest, posed = ((0, 0, 0), 0.0), ((0.4, 0.5, 0.6), 2.0)
    for kind in ("BONE", "VERTEX"):
        for made_by in ("generate", "create_group"):
            for first, then in ((rest, posed), (posed, rest)):
                reset()
                bpy.ops.object.armature_add(location=(0.5, 0, 0), rotation=(0, 0, 0.3))
                rig = bpy.context.active_object
                bpy.ops.mesh.primitive_cube_add()
                cage = bpy.context.active_object
                move(*first)
                ball, plain = follows(kind, 40, "wheel"), follows(kind, 8, "plain")
                stood = world(plain)
                if made_by == "generate":
                    group = (btk.LodUtils.generate([ball]) or [None])[0]
                else:  # its last level is one that stands in the world, where the others do
                    bpy.ops.mesh.primitive_cube_add()
                    loose = bpy.context.active_object
                    loose.matrix_world = stood
                    group = btk.LodUtils.create_group([ball, follows(kind, 20, "low"), loose])
                levels = sorted(group.children, key=lambda o: o.name) if group else []
                stands = [near(world(level), stood) for level in levels]
                move(*then)
                went = [near(world(level), world(plain)) for level in levels]
                check(f"{made_by}: a mesh on a {kind.lower()}, grouped {'at rest' if first is rest else 'in a pose'}, stands and follows",
                      len(levels) == 3 and all(stands) and all(went) and not near(world(plain), stood)
                      and (group.parent, group.parent_type) == (plain.parent, kind)
                      and {(o.parent_type, o.parent_bone) for o in levels} == {("OBJECT", "")},
                      f"{group and group.parent_type} {stands} {went}")

    bent = follows("BONE", 40, "bent")
    bent.parent_type = "ARMATURE"
    check("a mesh its parent bends needs modeled levels", btk.LodUtils.ineligible(bent) == "skinned or with blend shapes",
          btk.LodUtils.ineligible(bent))

    # what is written of it: the group on the bone, the levels where the mesh goes as that turns
    reset()
    bpy.ops.object.armature_add(location=(0.5, 0, 0), rotation=(0, 0, 0.3))
    rig = bpy.context.active_object
    rig.name = "rig"
    ball, plain = follows("BONE", 40, "wheel"), follows("BONE", 8, "plain")
    for frame, turn in ((1, 0.0), (10, 0.7)):
        rig.pose.bones[0].rotation_mode, rig.pose.bones[0].rotation_euler = "XYZ", (turn, 0, 0)
        rig.pose.bones[0].keyframe_insert("rotation_euler", frame=frame)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10
    bpy.context.scene.frame_set(1)
    (group,) = btk.LodUtils.generate([ball])
    folder = ptk.TempArtifacts("lods_on_a_bone", policy="session")
    fbx, gltf = folder.path(extension=".fbx"), folder.path(extension=".glb")
    btk.FbxUtils.export(fbx, objects=[rig, group, *group.children, plain], object_types={"ARMATURE", "EMPTY", "MESH"},
                        bake_anim=True, add_leaf_bones=False)
    bpy.ops.export_scene.gltf(filepath=gltf)
    for said, read in (("FBX", lambda: bpy.ops.import_scene.fbx(filepath=fbx)), ("glTF", lambda: bpy.ops.import_scene.gltf(filepath=gltf))):
        reset()
        read()
        back = [bpy.data.objects.get(name) for name in ("wheel", "plain", "wheel_LOD0", "wheel_LOD1", "wheel_LOD2")]
        held = all(back) and [(o.parent_type, o.parent_bone) for o in back[:2]] == [("BONE", "Bone")] * 2
        stands, places = [], []
        for frame in (1, 10) if held else ():
            bpy.context.scene.frame_set(frame)
            places.append(world(back[1]))
            stands += [near(world(level), places[-1]) for level in back[2:]]
        check(f"the {said} holds the group on its bone, its levels where the mesh goes",
              held and all(stands) and not near(*places) and {o.parent for o in back[2:]} == {back[0]}, f"{back} {stands}")

    # a modifier stack: a level is what the FBX writes (2026-11-10 review)
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8)
    smooth = bpy.context.active_object
    smooth.name = "smooth"
    smooth.modifiers.new("Subdivision", "SUBSURF").levels = 2
    lod0_tris = btk.LodUtils.triangles(smooth)
    check("triangles count the evaluated mesh", lod0_tris > btk.CoreUtils._mesh_face_counts(smooth.data)[0] * 10, lod0_tris)
    (group,) = btk.LodUtils.generate([smooth])
    lod1 = next(o for o in group.children if o.name == "smooth_LOD1")
    check("a generated level carries no modifier", len(lod1.modifiers) == 0, [m.type for m in lod1.modifiers])
    check("and halves what LOD0 writes", 0.3 * lod0_tris < btk.LodUtils.triangles(lod1) < 0.7 * lod0_tris,
          (btk.LodUtils.triangles(lod1), lod0_tris))
    (read,) = btk.LodUtils.groups([group])
    check("the group reads valid on its written triangles", read["issues"] == [], read["issues"])

    # a mesh holding other objects is skipped
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    plate = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    bolt = bpy.context.active_object
    bolt.parent = plate
    check("a mesh holding another is skipped", btk.LodUtils.generate([plate]) == [])

    # a mesh under a moving parent is generated and its levels follow; only its
    # own animation needs authored LODs (production rigs key the _LOC above each
    # mesh: refusing an animated ancestor left 330 of 331 ungenerated, 2026-11-11)
    reset()
    rig = bpy.data.objects.new("arm_LOC", None)
    bpy.context.scene.collection.objects.link(rig)
    rig.rotation_euler = (0, 0, 0)
    rig.keyframe_insert("rotation_euler", index=2, frame=1)
    rig.rotation_euler = (0, 0, 1.5)
    rig.keyframe_insert("rotation_euler", index=2, frame=10)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    ball = bpy.context.active_object
    ball.name = "ball"
    ball.parent = rig
    ball.location = (2, 0, 0)
    check("a mesh under a moving parent is eligible", btk.LodUtils.ineligible(ball) is None, btk.LodUtils.ineligible(ball))
    made = btk.LodUtils.generate([ball])
    check("and generated", len(made) == 1, made)
    bpy.context.scene.frame_set(10)
    lod1 = next(o for o in made[0].children if o.name == "ball_LOD1")
    check("its level follows the parent",
          all(abs(a - b) < 1e-4 for ra, rb in zip(world(lod1), world(ball)) for a, b in zip(ra, rb)), (world(lod1), world(ball)))
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    spinner = bpy.context.active_object
    spinner.keyframe_insert("rotation_euler", index=2, frame=1)
    check("a mesh keyed itself stays animated", btk.LodUtils.ineligible(spinner) == "animated", btk.LodUtils.ineligible(spinner))

    # a shape-keyed mesh is left alone: a level is a static copy (2026-11-10 review)
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    morph = bpy.context.active_object
    morph.shape_key_add(name="Basis")
    check("a shape-keyed mesh is skipped, said", btk.LodUtils.generate([morph]) == []
          and btk.LodUtils.ineligible(morph) == "skinned or with blend shapes", btk.LodUtils.ineligible(morph))

    # create_group on the selection: most triangles first (Blender's selection holds no order)
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=8, ring_count=8)
    low = bpy.context.active_object
    low.name = "pot"
    bpy.ops.mesh.primitive_uv_sphere_add(segments=30, ring_count=30)
    high = bpy.context.active_object
    for o in (low, high):
        o.select_set(True)
    pot = btk.LodUtils.create_group()
    check("the selection's most detailed mesh becomes LOD0",
          pot is not None and high.name.endswith("_LOD0") and low.name.endswith("_LOD1"), (high.name, low.name))

    # USD: a group nested in another's level is stated too, inner first (the
    # twin is pure pxr; 2026-11-10 review: the outer edit left the inner's
    # prims stale and the call raised)
    import tempfile as _tf
    from pxr import Usd as _Usd, UsdGeom as _UsdGeom

    _nested = os.path.join(_tf.mkdtemp(), "nested.usda")
    _stage = _Usd.Stage.CreateNew(_nested)
    for _p in ("/car", "/car/car_LOD0", "/car/car_LOD1", "/car/car_LOD0/wheel"):
        _UsdGeom.Xform.Define(_stage, _p)
    for _p in ("/car/car_LOD0/body", "/car/car_LOD1/body", "/car/car_LOD0/wheel/wheel_LOD0", "/car/car_LOD0/wheel/wheel_LOD1"):
        _UsdGeom.Mesh.Define(_stage, _p)
    _stage.GetRootLayer().Save()
    del _stage
    import pythontk as _ptk

    _stated = _ptk.UsdLayers.author_lod_variants(_nested, [
        {"group": "car", "levels": ["car_LOD0", "car_LOD1"], "variants": ["LOD0", "LOD1"]},
        {"group": "wheel", "levels": ["wheel_LOD0", "wheel_LOD1"], "variants": ["LOD0", "LOD1"]},
    ])
    check("nested LOD groups are both stated as variant sets", sorted(_stated) == ["/car", "/car/car_LOD0/wheel"], _stated)

    # what a panel reads: each group with its node, its levels' objects, their
    # triangles and its switch heights (mirror of mayatk's rows)
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    ball = bpy.context.active_object
    ball.name = "ball"
    (group,) = btk.LodUtils.generate([ball])
    (row,) = btk.LodUtils.groups([group])
    levels = sorted(group.children, key=lambda o: o.name)
    check("a group is listed with its node and its levels' objects",
          row.get("node") is group and row.get("nodes") == levels, (row.get("node"), row.get("nodes")))
    check("with each level's triangles", row.get("triangles") == [tris(o) for o in levels], row.get("triangles"))
    check("and its switch heights", row.get("heights") == [0.5, 0.25, 0.0], row.get("heights"))
    (row,) = btk.LodUtils.groups(levels)  # the levels alone: the group is still theirs
    check("a group read from its levels names its node", row.get("node") is group, row.get("node"))

    reset()
    for name, segments in (("seat_LOD0", 30), ("seat_LOD1", 8)):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=segments)
        bpy.context.active_object.name = name
    (row,) = btk.LodUtils.groups()
    check("levels at the scene root have no node and no heights",
          row.get("node", 0) is None and row.get("heights") == [] and [o.name for o in row.get("nodes", [])] == ["seat_LOD0", "seat_LOD1"],
          row)

    # set_heights: one undo step of its own (a panel's edit); generation's own stays stepless
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    bpy.context.active_object.name = "ball"
    bpy.ops.ed.undo_push(message="baseline")
    btk.LodUtils.generate([bpy.data.objects["ball"]])
    btk.LodUtils.set_heights(bpy.data.objects["ball"], [0.8, 0.3, 0.0])
    edited = list(bpy.data.objects["ball"]["lod_heights"])
    bpy.ops.ed.undo()
    undone = bpy.data.objects.get("ball")
    undone = list(undone["lod_heights"]) if undone is not None and undone.get("lod_heights") else None
    check("setting the heights is one undo step", ([round(h, 6) for h in edited], undone) == ([0.8, 0.3, 0.0], [0.5, 0.25, 0.0]),
          (edited, undone))

    from unittest import mock

    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=40)
    with mock.patch.object(btk.CoreUtils, "undo_push") as pushed:
        btk.LodUtils._generate([bpy.context.active_object])
    check("generation's own heights push no undo step", pushed.call_count == 0, pushed.call_count)

    # generate(targets=, unit=): each level's target as stated, in place of the ladder
    def ball_of(segments=40, name="ball"):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=segments)
        made = bpy.context.active_object
        made.name = name
        return made

    def levels_of(group):
        return sorted(group.children, key=lambda o: o.name)

    reset()
    (group,) = btk.LodUtils.generate([ball_of()], targets=[1000, 200], unit="triangles")
    counts = [tris(o) for o in levels_of(group)]
    check("a triangle count per level is what each level gets",
          [o.name for o in levels_of(group)] == ["ball_LOD0", "ball_LOD1", "ball_LOD2"]
          and abs(counts[1] - 1000) <= 100 and abs(counts[2] - 200) <= 20, counts)

    reset()
    ball = ball_of()
    total = tris(ball)
    (group,) = btk.LodUtils.generate([ball], targets=[60, 10])
    counts = [tris(o) for o in levels_of(group)]
    check("a percent per level is a share of LOD0",
          len(counts) == 3 and abs(counts[1] - total * 0.6) <= total * 0.06 and abs(counts[2] - total * 0.1) <= total * 0.01,
          counts)

    reset()
    (group,) = btk.LodUtils.generate([ball_of(20)], targets=[5000, 300], unit="triangles")
    counts = [tris(o) for o in levels_of(group)]
    check("a light mesh gets the levels it is heavier than",
          [o.name for o in levels_of(group)] == ["ball_LOD0", "ball_LOD1"] and abs(counts[1] - 300) <= 30
          and list(group["lod_heights"]) == [0.5, 0.0], (counts, list(group["lod_heights"])))
    check("a mesh lighter than every stated count is too light",
          btk.LodUtils.ineligible(ball_of(8, "pebble"), targets=[5000, 300], unit="triangles")
          == "too few triangles for a lower level")

    reset()
    ball = ball_of()
    try:
        btk.LodUtils.generate([ball], targets=[10, 60])
        refused = False
    except ValueError:
        refused = True
    check("targets that do not fall are refused before the scene changes",
          refused and ball.name == "ball" and ball.parent is None and len(bpy.data.objects) == 1,
          (refused, [o.name for o in bpy.data.objects]))

    # rebuild: a group's lower levels remade from its LOD0
    reset()
    (group,) = btk.LodUtils.generate([ball_of()])
    lod0 = levels_of(group)[0]
    total = tris(lod0)
    unused = sum(1 for m in bpy.data.meshes if m.users == 0)
    rebuilt = btk.LodUtils.rebuild([group], targets=[800, 300, 100], unit="triangles")
    levels = levels_of(group)
    counts = [tris(o) for o in levels]
    (row,) = btk.LodUtils.groups([group])
    check("rebuild remakes the lower levels to the targets",
          rebuilt == [group] and [o.name for o in levels] == ["ball_LOD0", "ball_LOD1", "ball_LOD2", "ball_LOD3"]
          and levels[0] is lod0 and counts[0] == total
          and all(abs(count - target) <= target * 0.1 for count, target in zip(counts[1:], (800, 300, 100))),
          ([o.name for o in levels], counts))
    check("the rebuilt group reads valid, at the default heights of its new count",
          row["issues"] == [] and row["heights"] == [0.5, 0.25, 0.125, 0.0], (row["issues"], row["heights"]))
    check("the levels it replaced leave no mesh behind",
          sum(1 for m in bpy.data.meshes if m.users == 0) == unused,
          (unused, [m.name for m in bpy.data.meshes if m.users == 0]))

    reset()
    (group,) = btk.LodUtils.generate([ball_of()])
    btk.LodUtils.set_heights(group, [0.6, 0.2, 0.0])
    btk.LodUtils.rebuild([group], targets=[40, 10])
    check("a group that ends with as many levels keeps its heights",
          len(group.children) == 3 and [round(h, 6) for h in group["lod_heights"]] == [0.6, 0.2, 0.0],
          list(group["lod_heights"]))

    reset()
    (group,) = btk.LodUtils.generate([ball_of()])
    cut = levels_of(group)[0].modifiers.new("cut", "DECIMATE")
    cut.ratio = 0.1  # LOD0 remodeled: it now writes fewer triangles than its LOD1
    stale = btk.LodUtils.groups([group])[0]["issues"]
    rebuilt = btk.LodUtils.rebuild([group])
    (row,) = btk.LodUtils.groups([group])
    check("an edited LOD0 gets levels that fall again",
          bool(stale) and rebuilt == [group] and row["issues"] == []
          and row["triangles"] == sorted(row["triangles"], reverse=True), (stale, row["issues"], row["triangles"]))

    reset()
    (group,) = btk.LodUtils.generate([ball_of()])
    bpy.ops.object.select_all(action="DESELECT")
    levels_of(group)[0].select_set(True)
    check("a chosen level names its group", btk.LodUtils.rebuild(targets=[50]) == [group] and len(group.children) == 2,
          [o.name for o in group.children])

    reset()
    (first,) = btk.LodUtils.generate([ball_of()])
    (second,) = btk.LodUtils.generate([ball_of(name="drum")])
    holder = bpy.data.objects.new("props", None)
    bpy.context.scene.collection.objects.link(holder)
    first.parent = second.parent = holder
    below = btk.LodUtils.rebuild([holder], targets=[50])
    named = btk.LodUtils.rebuild([second], targets=[50])
    check("only the chosen groups are rebuilt, never the ones below a chosen node",
          below == [] and named == [second] and len(first.children) == 3 and len(second.children) == 2,
          (below, named, len(first.children), len(second.children)))

    reset()
    (group,) = btk.LodUtils.generate([ball_of(name="face")])
    levels_of(group)[0].shape_key_add(name="Basis")
    before = [o.name for o in levels_of(group)]
    left = btk.LodUtils.rebuild([group])
    bpy.ops.object.select_all(action="DESELECT")
    check("a group no level can be copied from is left, and nothing chosen rebuilds nothing",
          left == [] and [o.name for o in levels_of(group)] == before
          and btk.LodUtils.rebuild() == [] and btk.LodUtils.rebuild([]) == [], (left, before))
    try:
        btk.LodUtils.rebuild([group], targets=[10, 60])
        refused = False
    except ValueError:
        refused = True
    check("rebuild refuses targets that do not fall", refused)

    reset()
    ball_of()
    btk.LodUtils.generate([bpy.data.objects["ball"]])
    bpy.ops.ed.undo_push(message="baseline")
    btk.LodUtils.rebuild([bpy.data.objects["ball"]], targets=[10])
    after = len(bpy.data.objects["ball"].children)
    bpy.ops.ed.undo()
    undone = bpy.data.objects.get("ball")
    check("rebuilding is one undo step",
          after == 2 and undone is not None and sorted(o.name for o in undone.children) == ["ball_LOD0", "ball_LOD1", "ball_LOD2"]
          and list(undone["lod_heights"]) == [0.5, 0.25, 0.0],
          (after, sorted(o.name for o in undone.children) if undone is not None else None))

    # A count the mesh cannot reach: each separate piece keeps a few triangles.
    # The first level over its count is the last, and one no lighter than the
    # level above is not made (twin of mayatk's TestACountTheMeshCannotReach).
    import bmesh
    from mathutils import Matrix

    def mesh_of(name, build):
        bm = bmesh.new()
        build(bm)
        data = bpy.data.meshes.new(name)
        bm.to_mesh(data)
        bm.free()
        made = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(made)
        return made

    def pieces(bm):
        for index in range(40):
            bmesh.ops.create_uvsphere(bm, u_segments=8, v_segments=8, radius=1.0, matrix=Matrix.Translation((index * 3, 0, 0)))

    def studs(bm):
        """Separate tetrahedra: each piece keeps a few triangles."""
        for index in range(72):
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=3, radius1=1.0, radius2=0.0, depth=1.0,
                                  matrix=Matrix.Translation((index * 3, 0, 0)))

    def at_its_floor(name):
        """A mesh decimated as far as it goes: nothing lighter can be made of it."""
        made = mesh_of(name, studs)
        modifier = made.modifiers.new("floor", "DECIMATE")
        modifier.ratio = 0.0
        data = bpy.data.meshes.new_from_object(made.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        made.modifiers.clear()
        old, made.data = made.data, data
        bpy.data.meshes.remove(old)
        data.name = name
        return made

    def named(prefix):
        return sorted(m.name for m in bpy.data.meshes if m.name.startswith(prefix))

    reset()
    rivets = mesh_of("rivets", pieces)
    total = tris(rivets)
    said = []
    may_go = dict(unit="triangles", part_thinning=100, note=said.append)  # what ends it is the reducer's floor alone
    (group,) = btk.LodUtils.generate([rivets], targets=[total // 2, 40, 20, 8], **may_go)
    (row,) = btk.LodUtils.groups([group])
    counts = row["triangles"]
    check("the chain ends at the first level over its count: no twin level, no issue",
          row["issues"] == [] and counts == sorted(set(counts), reverse=True) and counts[-1] > 44 and len(counts) < 5
          and [o.name for o in levels_of(group)] == [f"rivets_LOD{i}" for i in range(len(counts))]
          and len(row["heights"]) == len(counts), (counts, row["issues"], [o.name for o in levels_of(group)]))
    check("and where it ended is said once",
          len(said) == 1 and "rivets: ends at LOD" in said[0] and "the mesh reduces no further" in said[0], said)

    reset()
    flat = at_its_floor("studs")
    total = tris(flat)
    said = []
    made = btk.LodUtils.generate([flat], targets=[50], note=said.append)
    check("a mesh no level can be made of is left as it was",
          made == [] and sorted(o.name for o in bpy.data.objects) == ["studs"] and flat.parent is None
          and tris(flat) == total and named("studs") == ["studs"],
          (made, sorted(o.name for o in bpy.data.objects), named("studs"), total))
    check("and that is said", len(said) == 1 and "studs: no level made" in said[0], said)

    reset()
    rivets = mesh_of("rivets", pieces)
    total = tris(rivets)
    (group,) = btk.LodUtils.generate([rivets], targets=[50, 25])
    btk.LodUtils.set_heights(group, [0.6, 0.2, 0.0])
    said = []
    may_go = dict(unit="triangles", part_thinning=100, note=said.append)
    rebuilt = btk.LodUtils.rebuild([group], targets=[total // 2, 40, 20], **may_go)
    (row,) = btk.LodUtils.groups([group])
    check("a rebuild ends the chain the same way, and as many levels keep their heights",
          rebuilt == [group] and row["issues"] == [] and len(row["triangles"]) == 3
          and [round(h, 6) for h in row["heights"]] == [0.6, 0.2, 0.0] and len(said) == 1,
          (row["triangles"], row["heights"], said))

    reset()
    flat = at_its_floor("pegs_LOD0")
    low = mesh_of("pegs_LOD1", lambda bm: bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=6.0))
    group = btk.LodUtils.create_group([flat, low])
    btk.LodUtils.set_heights(group, [0.4, 0.0])
    before = [(o.name, o.data.name, tris(o)) for o in levels_of(group)]
    said = []
    rebuilt = btk.LodUtils.rebuild([group], targets=[50], note=said.append)
    check("a rebuild that can make no level keeps the levels it had",
          rebuilt == [] and [(o.name, o.data.name, tris(o)) for o in levels_of(group)] == before and low.parent is group
          and [round(h, 6) for h in btk.LodUtils.groups([group])[0]["heights"]] == [0.4, 0.0]
          and named("pegs") == ["pegs_LOD0", "pegs_LOD1"]
          and len(said) == 1 and "pegs: no level made" in said[0],
          (rebuilt, [(o.name, o.data.name, tris(o)) for o in levels_of(group)], named("pegs"), said))

    # A level holds LOD0's shape: each is measured against LOD0 and none that
    # breaks it is kept (twin of mayatk's TestALevelHoldsItsShape).
    import math

    def bumpy(name="rock"):
        """An organic surface: a ball with swells."""

        def build(bm):
            bmesh.ops.create_uvsphere(bm, u_segments=60, v_segments=40, radius=5.0)
            for vert in bm.verts:
                x, y, z = vert.co
                swell = 1.0 + 0.12 * math.sin(3 * x) * math.cos(2.5 * y) + 0.06 * math.sin(7 * z + x)
                vert.co = (x * swell, y * swell, z * swell)

        return mesh_of(name, build)

    reset()
    ball = ball_of(24, "ball")
    twin = ball_of(24, "twin")
    same = btk.Components.get_surface_deviation(twin, ball)
    twin.scale = (1.1, 1.1, 1.1)
    apart = btk.Components.get_surface_deviation(twin, ball)
    size = sum(d * d for d in ball.dimensions) ** 0.5
    check("deviation reads how far one surface stands off another, as a percent of LOD0's size",
          abs(same) < 1e-3 and abs(apart - 100 * 0.1 * (ball.dimensions.x / 2) / size) < 0.2, (same, apart, size))
    held = btk.Components.get_shape_check(ball)
    check("a chain measures many levels against one LOD0: its shape, read once, reads the same",
          btk.Components.get_surface_deviation(twin, held) == apart)

    # A pillar or a rail is little of a mesh's area and all of its outline: a
    # level without it strays by how far the part stood (twin of mayatk's).
    reset()

    def deck_of(name, pole):
        def build(bm):
            bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=5.0)
            if pole:  # 0.6 percent of the area, standing 3 off a deck 10 square
                made = bmesh.ops.create_cube(bm, size=1.0)["verts"]
                bmesh.ops.scale(bm, vec=(0.05, 0.05, 3.0), verts=made)
                bmesh.ops.translate(bm, vec=(0.0, 0.0, 1.5), verts=made)

        return mesh_of(name, build)

    deck, mast = deck_of("deck", False), deck_of("mast", True)
    lost = btk.Components.get_surface_deviation(deck, mast)
    check("a thin part that is gone is read in full, however little of the area it was",
          abs(lost - 100 * 3 / 209 ** 0.5) < 2.0 and abs(btk.Components.get_surface_deviation(mast, mast)) < 1e-2,
          (lost, btk.Components.get_surface_deviation(mast, mast)))

    reset()
    rock = bumpy()
    total = tris(rock)
    said = []
    (group,) = btk.LodUtils.generate([rock], targets=[total // 2, 24, 8], unit="triangles", note=said.append)
    levels = levels_of(group)
    check("a count that breaks the shape is raised to the lightest that holds, and is the last",
          len(levels) == 3 and tris(levels[2]) > 24 * 1.2
          and btk.Components.get_surface_deviation(levels[2], levels[0]) <= ptk.MeshReduction.SHAPE_LIMIT + 0.01
          and btk.LodUtils.groups([group])[0]["issues"] == [],
          ([tris(o) for o in levels], [round(btk.Components.get_surface_deviation(o, levels[0]), 2) for o in levels[1:]]))
    check("and that is said once",
          len(said) == 1 and "rock: ends at LOD2 with" in said[0] and "not the 24 asked: fewer strays past 2% of its size" in said[0], said)

    reset()
    rock = bumpy()
    said = []
    total = tris(rock)
    measured = []
    original = btk.Components.get_surface_deviation
    btk.Components.get_surface_deviation = classmethod(lambda cls, *args, **kwargs: measured.append(args) or original(*args, **kwargs))
    try:
        (group,) = btk.LodUtils.generate([rock], targets=[total // 2, 24], unit="triangles", deviation=None, note=said.append)
    finally:
        btk.Components.get_surface_deviation = original
    levels = levels_of(group)
    check("no max deviation keeps a count as asked, and nothing is measured",
          len(levels) == 3 and tris(levels[2]) <= 24 * 1.1 + 2 and said == [] and measured == [],
          ([tris(o) for o in levels], said, len(measured)))

    reset()
    rock = bumpy()
    total = tris(rock)
    said = []
    (group,) = btk.LodUtils.generate(
        [rock], targets=[total // 2, 24], unit="triangles", deviation=[2, 60], note=said.append
    )
    levels = levels_of(group)
    check("a max deviation per level holds each count to its own",
          len(levels) == 3 and tris(levels[2]) <= 24 * 1.1 + 2 and said == []
          and btk.Components.get_surface_deviation(levels[1], levels[0]) <= 2.01,
          ([tris(o) for o in levels], said))
    try:
        btk.LodUtils.generate([bumpy()], targets=[50], deviation=[1, 2])
        refused = False
    except ValueError:
        refused = True
    check("more max deviations than levels are refused", refused)

    reset()
    rock = bumpy()
    said = []
    (group,) = btk.LodUtils.generate([rock], targets=ptk.LodChain.LIGHTEST, deviation=[1, 3], note=said.append)
    levels = levels_of(group)
    strays = [btk.Components.get_surface_deviation(o, levels[0]) for o in levels[1:]]
    check("a deviation per level makes the lightest levels within it",
          said == [] and len(levels) == 3 and strays[0] <= 1.01 and strays[1] <= 3.01
          and tris(levels[2]) < tris(levels[1]) < tris(levels[0]) * 0.7
          and len(btk.LodUtils.groups([group])[0]["heights"]) == 3,
          ([tris(o) for o in levels], strays, said))
    rebuilt = btk.LodUtils.rebuild([group], targets=ptk.LodChain.LIGHTEST, deviation=[2])
    levels = levels_of(group)
    check("a rebuild takes a deviation too",
          rebuilt == [group] and len(levels) == 2 and btk.Components.get_surface_deviation(levels[1], levels[0]) <= 2.01,
          [tris(o) for o in levels])

    # rebuild(keep=): levels added below the ones that stand
    reset()
    (group,) = btk.LodUtils.generate([ball_of()])
    btk.LodUtils.set_heights(group, [0.6, 0.2, 0.0])
    before = levels_of(group)
    counts = [tris(o) for o in before]
    target = counts[2] // 2
    rebuilt = btk.LodUtils.rebuild([group], targets=[target], unit="triangles", keep=2)
    levels = levels_of(group)
    check("levels are added below the ones kept, which stay the meshes they were",
          rebuilt == [group] and [o.name for o in levels] == ["ball_LOD0", "ball_LOD1", "ball_LOD2", "ball_LOD3"]
          and all(a is b for a, b in zip(levels[:3], before)) and [tris(o) for o in levels[:3]] == counts
          and abs(tris(levels[3]) - target) <= target * 0.1
          and [round(h, 6) for h in group["lod_heights"]] == [0.6, 0.2, 0.1, 0.0]
          and btk.LodUtils.groups([group])[0]["issues"] == [],
          ([o.name for o in levels], [tris(o) for o in levels], list(group["lod_heights"])))
    said = []
    rebuilt = btk.LodUtils.rebuild([group], targets=[tris(levels[3])], unit="triangles", keep=3, note=said.append)
    check("a level no lighter than the last kept adds nothing, and says so",
          rebuilt == [] and len(levels_of(group)) == 4 and len(said) == 1 and "ball: ends at LOD3" in said[0], said)
    check("a group with fewer levels than are to be kept is left",
          btk.LodUtils.rebuild([group], targets=[50], keep=7) == [] and len(levels_of(group)) == 4)
    rebuilt = btk.LodUtils.rebuild([group], targets=[50])
    check("another level count keeps the switches of the levels left",
          rebuilt == [group] and [round(h, 6) for h in group["lod_heights"]] == [0.6, 0.0], list(group["lod_heights"]))

    # remove_levels: levels taken out, the ones below moving up a number
    reset()
    (group,) = btk.LodUtils.generate([ball_of()], targets=[800, 400, 200], unit="triangles")
    btk.LodUtils.set_heights(group, [0.6, 0.3, 0.1, 0.0])
    before = levels_of(group)
    counts = [tris(o) for o in before]
    meshes = len(bpy.data.meshes)
    left = btk.LodUtils.remove_levels(group, [2])
    levels = levels_of(group)
    check("a level goes, the ones below move up, and each level left switches where it did",
          [o.name for o in levels] == ["ball_LOD0", "ball_LOD1", "ball_LOD2"] and left == levels
          and levels[2] is before[3]
          and [tris(o) for o in levels] == [counts[0], counts[1], counts[3]]
          and [round(h, 6) for h in group["lod_heights"]] == [0.6, 0.1, 0.0]
          and len(bpy.data.meshes) == meshes - 1
          and btk.LodUtils.groups([group])[0]["issues"] == [],
          ([o.name for o in levels], [tris(o) for o in levels], list(group["lod_heights"]), len(bpy.data.meshes), meshes))
    refusals = []
    for numbers in ([0], [3], [1, 2]):
        try:
            btk.LodUtils.remove_levels(group, numbers)
            refusals.append(False)
        except ValueError:
            refusals.append(True)
    try:
        btk.LodUtils.remove_levels(levels[0], [1])
        refusals.append(False)
    except ValueError:
        refusals.append(True)
    check("LOD0 stays, so does a level under it, and a level is no group",
          all(refusals) and len(levels_of(group)) == 3, refusals)

    # add_levels: levels added below a group's own, the ones it has standing
    reset()
    (group,) = btk.LodUtils.generate([ball_of()], targets=[800], unit="triangles", deviation=None)
    before = levels_of(group)
    counts = [tris(o) for o in before]
    added = btk.LodUtils.add_levels(group, 2, deviation=None)
    levels = levels_of(group)
    after = [tris(o) for o in levels]
    check("levels are added below the ones a group has, each about half the level above it",
          added == [group] and [o.name for o in levels] == ["ball_LOD0", "ball_LOD1", "ball_LOD2", "ball_LOD3"]
          and levels[:2] == before and after[:2] == counts
          and abs(after[2] / after[1] - 0.5) < 0.1 and abs(after[3] / after[2] - 0.5) < 0.1,
          ([o.name for o in levels], after))
    refusals = []
    for call in (lambda: btk.LodUtils.add_levels(levels[0], 1), lambda: btk.LodUtils.add_levels(group, 0)):
        try:
            call()
            refusals.append(False)
        except ValueError:
            refusals.append(True)
    check("a level is no group to add to, and no levels is no count",
          all(refusals) and len(levels_of(group)) == 4, refusals)

    # A part deviation per level: each level is finished with its own, and
    # the levels added below a group's own with the last.
    reset()
    with mock.patch.object(btk.LodUtils, "_drop_broken_parts", return_value=(0, 0)) as dropped:
        (group,) = btk.LodUtils.generate(
            [ball_of()], targets=[50, 25], deviation=None, part_deviation=[4.0, 16.0], part_thinning=100
        )
    parts = [call.args[3] for call in dropped.call_args_list]
    check("each level is held to its own part deviation",
          len(levels_of(group)) == 3 and parts == [4.0, 16.0], parts)
    with mock.patch.object(btk.LodUtils, "_drop_broken_parts", return_value=(0, 0)) as dropped:
        btk.LodUtils.add_levels(group, 1, deviation=None, part_deviation=[4.0, 16.0], part_thinning=100)
    parts = [call.args[3] for call in dropped.call_args_list]
    check("the added levels take the last part deviation", parts == [16.0], parts)
    reset()
    ball = ball_of()
    try:
        btk.LodUtils.generate([ball], targets=[50, 25, 12], part_deviation=[4.0, 16.0])
        refused = ""
    except ValueError as error:
        refused = str(error)
    check("a part deviation list out of step with the levels is refused, nothing changed",
          "2 part deviations for 3 levels" in refused and ball.name == "ball" and ball.parent is None, refused)

    # Custom normals cannot follow a level's new faces: a level's are rebuilt
    # from its own faces, soft under NORMAL_ANGLE; LOD0 keeps its own.
    reset()
    def cut_cube(bm):
        bmesh.ops.create_cube(bm, size=2.0)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=8, use_grid_fill=True)

    box = mesh_of("box", cut_cube)
    box.data.normals_split_custom_set([tuple(polygon.normal) for polygon in box.data.polygons for _ in polygon.vertices])
    held = box.data.has_custom_normals
    (group,) = btk.LodUtils.generate([box], targets=[50])
    lod0, lod1 = levels_of(group)
    sharp = lod1.data.attributes.get("sharp_edge")
    flags = [item.value for item in sharp.data] if sharp else []
    check("custom normals are rebuilt on each level: hard at its corners, soft on its faces; LOD0 keeps its own",
          held and lod0.data.has_custom_normals and not lod1.data.has_custom_normals
          and any(flags) and not all(flags), (held, lod0.data.has_custom_normals, lod1.data.has_custom_normals, sum(flags), len(flags)))

    reset()
    ball = ball_of(16, "ball")
    for polygon in ball.data.polygons:
        polygon.use_smooth = True
    (group,) = btk.LodUtils.generate([ball], targets=[50])
    lod1 = levels_of(group)[1]
    sharp = lod1.data.attributes.get("sharp_edge")
    check("normals that are the mesh's own are left as the reduction carries them",
          not lod1.data.has_custom_normals and not any(item.value for item in (sharp.data if sharp else [])),
          sum(1 for item in (sharp.data if sharp else []) if item.value))

    # an edge of a level is hard where it runs along a hard one of LOD0, and nowhere else: Blender's reducer
    # drops the marks of the edges it collapses
    reset()
    drum = gridded_drum()
    drum.modifiers.new("shown", "TRIANGULATE")  # LOD0 is what its modifiers make
    (group,) = btk.LodUtils.generate([drum], levels=4)
    lod0, *lower = levels_of(group)
    was = btk.Components.get_surface_check([lod0])
    for level in lower:
        off = look_off(level, was)
        judged = off if tris(level) > 500 else off[2:]  # the few chords left of a rim lie too far off it to be told
        check(f"{level.name} has the hard edges of LOD0, and no other", max(judged) < 0.5, [round(x, 1) for x in off])
    check("a drum has levels to look at", len(lower) > 1, len(lower))
    (group,) = btk.LodUtils.rebuild([group], targets=[20])
    off = look_off(levels_of(group)[1], was)
    check("a level made again has them too", max(off) < 0.5, [round(x, 1) for x in off])

    for custom in (False, True):
        reset()
        ball = ball_of(48, "ball")
        ball.data.shade_smooth()
        height = {vertex.index: abs(vertex.co.z) for vertex in ball.data.vertices}
        for edge in ball.data.edges:
            edge.use_edge_sharp = max(height[v] for v in edge.vertices) < 1e-4
        if custom:
            ball.data.normals_split_custom_set([tuple(normal.vector) for normal in ball.data.corner_normals])
        (group,) = btk.LodUtils.generate([ball], targets=[50, 20, 8, 4], deviation=None)
        for level in levels_of(group)[1:]:
            hard = [edge for edge in level.data.edges if edge.use_edge_sharp]
            if custom:  # rebuilt by angle, whatever LOD0 marks
                level.data.set_sharp_from_angle(angle=math.radians(btk.LodUtils.NORMAL_ANGLE))
                folds = [edge.index for edge in level.data.edges if edge.use_edge_sharp]
                check(f"{level.name} of custom normals is hard by angle", [e.index for e in hard] == folds, len(hard))
                continue
            ends = [[level.data.vertices[v].co for v in edge.vertices] for edge in hard]
            off = [(one, two) for one, two in ends if max(abs(one.z), abs(two.z)) > 0.06 * (one - two).length]
            check(f"{level.name} marks no edge that was soft", not off, f"{len(off)} of {len(hard)}")

    # A mesh linked from another file is read-only: left and named, never tried
    # (twin of mayatk's referenced mesh).

    reset()
    with ptk.TempArtifacts(prefix="btk_lods_") as tmp:
        library = str(tmp.path(".blend"))
        crate = ball_of(name="crate")
        bpy.data.libraries.write(library, {crate})
        reset()
        with bpy.data.libraries.load(library, link=True) as (source, target):
            target.objects = ["crate"]
        linked = target.objects[0]
        bpy.context.scene.collection.objects.link(linked)
        own = ball_of(name="ball")
        reason = btk.LodUtils.ineligible(linked)
        made = btk.LodUtils.generate([linked, own])
        check("a mesh linked from another file is skipped and said",
              reason == "linked from another file" and [o.name for o in made] == ["ball"]
              and linked.name == "crate" and linked.parent is None, (reason, [o.name for o in made], linked.name))
        reset()
        for lib in list(bpy.data.libraries):
            bpy.data.libraries.remove(lib)

    # conform: LOD_<n> containers (Houdini, an FBX from Maya's generator)
    reset()
    holder = bpy.data.objects.new("LOD_Group_1", None)
    bpy.context.scene.collection.objects.link(holder)
    for index, segments in enumerate((24, 8)):
        container = bpy.data.objects.new(f"LOD_{index}", None)
        bpy.context.scene.collection.objects.link(container)
        container.parent = holder
        bpy.ops.mesh.primitive_torus_add(major_segments=segments, minor_segments=segments)
        wheel = bpy.context.active_object
        wheel.name = "wheel.L"  # a dot of its own: kept (2026-11-10 review)
        wheel.parent = container
    btk.LodUtils.conform([holder])
    (after,) = btk.LodUtils.groups([holder])
    check(
        "conform turns containers into named levels",
        sorted(o.name for o in holder.children) == ["wheel.L_LOD0", "wheel.L_LOD1"]
        and after["form"] == "names" and after["issues"] == [],
        sorted(o.name for o in holder.children),
    )

    # A part of a combined mesh that a level left as a sliver is removed from
    # that level (ptk.MeshReduction.broken_parts) -- twin of mayatk's TestBrokenParts.
    # A body twenty units across carries a knob 1.6 across: a small part,
    # under a tenth of the mesh however it is turned.
    def truck(bm, aside=0.0):
        bmesh.ops.create_cube(bm, size=20.0)
        bmesh.ops.create_cube(bm, size=1.6, matrix=Matrix.Translation((aside, 0, 10.8)))

    def worn(bm):
        """The body, and one triangle where the knob stood."""
        bmesh.ops.create_cube(bm, size=20.0)
        bm.faces.new([bm.verts.new(spot) for spot in ((-0.8, 0, 10), (0.8, 0, 10), (0, 0.05, 11.6))])

    reset()
    lod0, level = mesh_of("truck", truck), mesh_of("truck_low", worn)
    counts = (tris(lod0), tris(level))
    dropped = btk.LodUtils.drop_broken_parts(level, lod0)
    check("a part left as a sliver is removed from the level",
          counts == (24, 13) and dropped == (1, 1) and (tris(lod0), tris(level)) == (24, 12)
          and max(vertex.co.z for vertex in level.data.vertices) < 10.001,
          (counts, dropped, tris(lod0), tris(level)))

    reset()
    lod0, level = mesh_of("truck", truck), mesh_of("truck_low", truck)
    dropped = btk.LodUtils.drop_broken_parts(level, lod0)
    check("a part that holds its shape is left", dropped == (0, 0) and tris(level) == 24, (dropped, tris(level)))

    reset()
    lod0, level = mesh_of("truck", truck), mesh_of("truck_low", worn)
    bpy.ops.object.empty_add(location=(100, 50, 0))
    holder = bpy.context.active_object
    holder.scale = (3, 3, 3)
    holder.rotation_euler = (0.0, 0.5, 0.3)
    lod0.parent = level.parent = holder
    dropped = btk.LodUtils.drop_broken_parts(level, lod0)
    check("the meshes are read where they stand", dropped == (1, 1) and tris(level) == 12, (dropped, tris(level)))

    # A tile 0.2 thick, left with its top face alone: under half its surface,
    # a fourteenth of its size from its form. Whole at the default 8 percent,
    # broken at 2.
    def tiled(bm):
        bmesh.ops.create_cube(bm, size=20.0)
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 10.1)) @ Matrix.Diagonal((2, 2, 0.2, 1)))

    def tile_top(bm):
        bmesh.ops.create_cube(bm, size=20.0)
        bm.faces.new([bm.verts.new(spot) for spot in ((-1, -1, 10.2), (1, -1, 10.2), (1, 1, 10.2), (-1, 1, 10.2))])

    reset()
    lod0, level = mesh_of("truck", tiled), mesh_of("truck_low", tile_top)
    counts = (tris(lod0), tris(level))
    held = btk.LodUtils.drop_broken_parts(level, lod0, deviation=60.0)
    gone = btk.LodUtils.drop_broken_parts(level, lod0, deviation=60.0, part_deviation=2.0)
    check("how far a part may stray is stated",
          counts == (24, 14) and held == (0, 0) and gone == (1, 2) and tris(level) == 12, (counts, held, gone))

    # The knob stands 0.4 aside at the level, a seventh of its size from its
    # form, every face of it still there: past the limit, and still a knob.
    # Its absence would show more than it does, so it stays, whatever the
    # level's own limit allows.
    reset()
    lod0, level = mesh_of("truck", truck), mesh_of("truck_low", lambda bm: truck(bm, aside=0.4))
    held = btk.LodUtils.drop_broken_parts(level, lod0, deviation=60.0, part_deviation=20.0)
    kept = btk.LodUtils.drop_broken_parts(level, lod0, deviation=60.0)
    check("a part whose remains read better than its absence stays",
          held == (0, 0) and kept == (0, 0) and tris(level) == 24, (held, kept, tris(level)))

    # A level's written faces are its modifier stack's: not the ones its mesh holds.
    reset()
    lod0, level = mesh_of("truck", truck), mesh_of("truck_low", worn)
    level.modifiers.new("cut", "TRIANGULATE")
    dropped = btk.LodUtils.drop_broken_parts(level, lod0)
    check("a level that carries a modifier is left as it is",
          dropped == (0, 0) and len(level.data.polygons) == 7, (dropped, len(level.data.polygons)))

    def fake_reducer(template):
        """In place of the reducer: every level is a copy of *template*."""

        def reduce_copy(source, name, target, collection):
            copy = template.copy()
            copy.data = template.data.copy()
            copy.name = copy.data.name = name
            collection.objects.link(copy)
            copy.parent, copy.matrix_parent_inverse = source.parent, source.matrix_parent_inverse.copy()
            return copy

        return mock.patch.object(btk.LodUtils, "_reduce_copy", side_effect=reduce_copy)

    results = []
    for asked, limit in ((None, None), (8.0, None), (8.0, 10.0)):
        reset()
        lod0, template = mesh_of("truck", truck), mesh_of("template", worn)
        said = []
        with fake_reducer(template):
            (group,) = btk.LodUtils.generate(
                [lod0], targets=[13], unit="triangles", deviation=limit, part_deviation=asked, part_thinning=100,
                note=said.append,
            )
        results.append((tris(levels_of(group)[1]), said, tris(template)))
    sentence = "truck: parts that no longer held their shape are left out: 1 of LOD1 (1 triangle)."
    check("generate leaves them unless asked, and says what went",
          "part_deviation" in btk.LodUtils.GENERATE_OPTIONS
          and results == [(13, [], 13), (12, [sentence], 13), (12, [sentence], 13)], results)

    reset()
    lod0, template = mesh_of("truck", truck), mesh_of("template", worn)
    with fake_reducer(template):
        asked = dict(targets=[13], unit="triangles", deviation=None, part_thinning=100)
        (group,) = btk.LodUtils.generate([lod0], **asked)
        before = tris(levels_of(group)[1])
        btk.LodUtils.rebuild([group], part_deviation=8.0, **asked)
    check("a rebuild drops them too", (before, tris(levels_of(group)[1])) == (13, 12), (before, tris(levels_of(group)[1])))

    # A large part of a combined mesh that a level left past its max deviation,
    # of the part's OWN size, is made again on its own from LOD0 and takes the
    # place of what the level kept of it (ptk.MeshReduction.failing_parts) -- twin
    # of mayatk's TestMendParts. A body twenty units across carries a rail ten long.
    def railed(bm, lift=0.0, cuts=0, ends=True, body_cuts=0):
        """The body (each edge cut *body_cuts* times), and a rail lying on
        it: one end lifted by *lift*, each edge cut *cuts* times, and
        without *ends* open (8 triangles of 12)."""
        body = bmesh.ops.create_cube(bm, size=20.0)["verts"]
        if body_cuts:
            edges = list({edge for vertex in body for edge in vertex.link_edges})
            bmesh.ops.subdivide_edges(bm, edges=edges, cuts=body_cuts, use_grid_fill=True)
        rail = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 10.5)) @ Matrix.Diagonal((10, 1, 1, 1)))["verts"]
        for vertex in rail:
            if vertex.co.x > 0:
                vertex.co.z += lift
        faces = {face for vertex in rail for face in vertex.link_faces}
        if cuts:
            bmesh.ops.subdivide_edges(bm, edges=list({edge for face in faces for edge in face.edges}), cuts=cuts, use_grid_fill=True)
        if not ends:
            for face in faces:
                face.normal_update()
            bmesh.ops.delete(bm, geom=[face for face in faces if abs(face.normal.x) > 0.9], context="FACES_ONLY")

    def top(obj):
        bpy.context.view_layer.update()
        return max((obj.matrix_world @ vertex.co).z for vertex in obj.data.vertices)

    def held_names():
        return sorted(o.name for o in bpy.data.objects), sorted(m.name for m in bpy.data.meshes)

    here = bpy.context.scene.collection
    reset()
    lod0, level = mesh_of("truck", railed), mesh_of("truck_low", lambda bm: railed(bm, lift=1.0))
    before, names = top(level), held_names()
    again = btk.LodUtils._mend_parts(level, lod0, 2.0, here)
    check("a large part that strays is made again from LOD0",
          abs(before - 12.0) < 1e-4 and again == (1, 0) and abs(top(level) - 11.0) < 1e-4
          and (tris(lod0), tris(level)) == (24, 24) and held_names() == names and level.name == "truck_low",
          (before, again, top(level), tris(level), held_names() == names))

    # A part made again comes from LOD0: its custom normals are not the level's.
    reset()
    lod0, level = mesh_of("truck", railed), mesh_of("truck_low", lambda bm: railed(bm, lift=1.0))
    lod0.data.normals_split_custom_set([tuple(polygon.normal) for polygon in lod0.data.polygons for _ in polygon.vertices])
    held = lod0.data.has_custom_normals
    again = btk.LodUtils._mend_parts(level, lod0, 2.0, here)
    check("a mended level carries no custom normals, and LOD0 keeps its own",
          held and again == (1, 0) and not level.data.has_custom_normals and lod0.data.has_custom_normals,
          (held, again, level.data.has_custom_normals, lod0.data.has_custom_normals))

    reset()
    lod0, level = mesh_of("truck", railed), mesh_of("truck_low", lambda bm: railed(bm, lift=1.0))
    again = btk.LodUtils._mend_parts(level, lod0, 20.0, here)
    check("a large part within the limit is left", again == (0, 0) and abs(top(level) - 12.0) < 1e-4, (again, top(level)))

    # A rail of 192 triangles that the level left bent: made again as a box
    # that holds its shape, a fraction of the whole part.
    reset()
    lod0, level = mesh_of("truck", lambda bm: railed(bm, cuts=3)), mesh_of("truck_low", lambda bm: railed(bm, lift=1.0))
    whole = tris(lod0)
    parts, added = btk.LodUtils._mend_parts(level, lod0, 2.0, here)
    check("the part is reduced on its own to the fewest triangles that hold",
          whole == 12 + 192 and parts == 1 and added == tris(level) - 24 and tris(level) < 12 + 96
          and abs(top(level) - 11.0) < 0.2, (whole, parts, added, tris(level), top(level)))

    reset()
    lod0, level = mesh_of("truck", railed), mesh_of("truck_low", lambda bm: railed(bm, lift=1.0))
    bpy.ops.object.empty_add(location=(100, 50, 0))
    holder = bpy.context.active_object
    holder.scale = (3, 3, 3)
    holder.rotation_euler = (0.0, 0.5, 0.3)
    lod0.parent = level.parent = holder
    lod0.location = level.location = (4, 0, 1)
    lod0.scale = level.scale = (1, 2, 1)
    basis = level.matrix_basis.copy()
    again = btk.LodUtils._mend_parts(level, lod0, 2.0, here)
    bpy.context.view_layer.update()

    def world_box(obj):
        spots = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
        return [f(spot[axis] for spot in spots) for f in (min, max) for axis in range(3)]

    check("the meshes are read and mended where they stand",
          again == (1, 0) and level.matrix_basis == basis
          and all(abs(a - b) < 1e-3 for a, b in zip(world_box(level), world_box(lod0))),
          (again, world_box(level), world_box(lod0)))

    reset()
    lod0, level = mesh_of("truck", railed), mesh_of("truck_low", lambda bm: railed(bm, lift=1.0))
    paint = bpy.data.materials.new("paint")
    lod0.data.materials.append(paint)
    level.data.materials.append(paint)
    btk.LodUtils._mend_parts(level, lod0, 2.0, here)
    check("a mended level keeps its material",
          list(level.data.materials) == [paint] and {polygon.material_index for polygon in level.data.polygons} == {0},
          [m.name for m in level.data.materials])

    def fake_part_reducer(template):
        """In place of the reducer: every level is a copy of *template*, and
        a part reduces no further (the copy asked of it is the part)."""

        def reduce_copy(source, name, target, collection):
            model = source if source.name.startswith("lodPartForm") else template
            copy = model.copy()
            copy.data = model.data.copy()
            copy.name = copy.data.name = name
            collection.objects.link(copy)
            copy.parent, copy.matrix_parent_inverse = source.parent, source.matrix_parent_inverse.copy()
            return copy

        return mock.patch.object(btk.LodUtils, "_reduce_copy", side_effect=reduce_copy)

    # The rail's end lifted half a unit: 1.4 percent of the mesh, so the level
    # holds its limit of 2, and 5 percent of the rail. LOD0's body is cut
    # finer (204 triangles), so the level mended to 24 is still a level.
    def fine(bm):
        railed(bm, body_cuts=3)

    sentence = "truck: parts that lost their shape are made again on their own: 1 of LOD1 (4 more triangles)."
    results = []
    for limit in (2.0, None):
        reset()
        lod0, template = mesh_of("truck", fine), mesh_of("template", lambda bm: railed(bm, lift=0.5, ends=False))
        said = []
        with fake_part_reducer(template):
            (group,) = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=limit, part_thinning=None, note=said.append)
        lod1 = levels_of(group)[1]
        results.append((round(top(lod1), 4), said, tris(template), lod1.name))
    check("generate mends each level held to a limit, and says so",
          results == [(11.0, [sentence], 20, "truck_LOD1"), (11.5, [], 20, "truck_LOD1")], results)

    # LOD0 as coarse as the level: mended, the level holds LOD0's 24 triangles, a
    # twin of it, so it is no level and the mesh stands as it stood.
    reset()
    lod0, template = mesh_of("truck", railed), mesh_of("template", lambda bm: railed(bm, lift=0.5, ends=False))
    said = []
    with fake_part_reducer(template):
        groups = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=2.0, part_thinning=None, note=said.append)
    twin = "truck: no level made. LOD1 came to 24 triangles with its parts made again, no lighter than LOD0."
    check("a level its remade parts bring up to the one above is no level",
          groups == [] and said == [twin] and lod0.name == "truck" and lod0.parent is None
          and sorted(o.name for o in bpy.data.objects) == ["template", "truck"],
          (groups, said, sorted(o.name for o in bpy.data.objects)))

    # one on a bone goes back on it
    reset()
    bpy.ops.object.armature_add(rotation=(0, 0, 0.3))
    rig = bpy.context.active_object
    lod0, template = mesh_of("truck", railed), mesh_of("template", lambda bm: railed(bm, lift=0.5, ends=False))
    lod0.parent, lod0.parent_type, lod0.parent_bone = rig, "BONE", "Bone"
    lod0.matrix_parent_inverse = Matrix.Translation((0.5, 0.25, 0))
    stood = world(lod0)
    with fake_part_reducer(template):
        groups = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=2.0, part_thinning=None, note=said.append)
    check("one that gets no level is back on its bone",
          groups == [] and (lod0.parent, lod0.parent_type, lod0.parent_bone) == (rig, "BONE", "Bone") and world(lod0) == stood,
          (groups, lod0.parent_type, lod0.parent_bone, world(lod0), stood))

    reset()
    lod0, template = mesh_of("truck", fine), mesh_of("template", lambda bm: railed(bm, lift=0.5, ends=False))
    with fake_part_reducer(template):
        (group,) = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=None, part_thinning=None)
        before = round(top(levels_of(group)[1]), 4)
        btk.LodUtils.rebuild([group], targets=[20], unit="triangles", deviation=2.0, part_thinning=None)
    check("a rebuild mends too", (before, round(top(levels_of(group)[1]), 4)) == (11.5, 11.0),
          (before, round(top(levels_of(group)[1]), 4)))

    # Each part judged by what is left of it to see -- twin of mayatk's TestPartsBySight.
    def shells(obj):
        """Each separate part of *obj*: its triangles and its box's size."""
        points, rows, _ = btk.Components.get_world_triangles([obj])
        label = ptk.MathUtils.connected_components(len(points), rows)
        found = {}
        for row in rows:
            found.setdefault(int(label[row[0]]), []).append(row)
        return [(len(own), np.ptp(points[np.concatenate(own)], axis=0)) for own in found.values()]

    def cylinder(bm, sides, radius, height, at=(0, 0, 0)):
        bmesh.ops.create_cone(bm, cap_ends=True, segments=sides, radius1=radius, radius2=radius, depth=height,
                              matrix=Matrix.Translation(at))

    def globe(bm, segments, radius, at):
        bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=segments, radius=radius, matrix=Matrix.Translation(at))

    def stand(bm):
        globe(bm, 40, 10, (0, 0, 0))
        for number in range(6):
            cylinder(bm, 24, 0.1, 12, (14 + number, 0, 0))

    reset()
    said = []
    (group,) = btk.LodUtils.generate([mesh_of("stand", stand)], targets=[8], deviation=None, note=said.append)
    lod0, lod1 = levels_of(group)
    alone = ptk.ShapeLimits(*[None] * len(ptk.ShapeLimits._fields))._replace(thinned=25.0)
    thinned = btk.Components.get_shape_check(lod0).compare(*btk.Components.get_world_triangles([lod1])[:2], limits=alone).thinned
    rods = [count for count, size in shells(lod1) if size[0] < 1]
    check("a rod beside a dense part keeps its silhouette at a few triangles",
          not thinned and len(rods) == 6 and max(rods) <= 24, (thinned, rods, said))

    def pipe(bm, sides, ball):
        """A pipe of 40 sides, a band of *sides* proud of it by a thirtieth of its radius, and a ball apart."""
        cylinder(bm, 40, 1.0, 60)
        rings = [
            [bm.verts.new((r * np.cos(turn), r * np.sin(turn), z)) for turn in np.arange(sides) * 2 * np.pi / sides]
            for r, z in ((1.03, 0), (1.03, 1), (1.0, 1), (1.0, 0))
        ]
        for ring, following in zip(rings, rings[1:] + rings[:1]):
            for k in range(sides):
                bm.faces.new((ring[k], ring[(k + 1) % sides], following[(k + 1) % sides], following[k]))
        globe(bm, ball, 3, (8, 0, 0))

    reset()
    (group,) = btk.LodUtils.generate([mesh_of("pipe", lambda bm: pipe(bm, 24, 40))], targets=[4], deviation=None)
    check("a band that would sink into its pipe is kept", len(shells(levels_of(group)[1])) == 3, shells(levels_of(group)[1]))

    def open_edges(obj):
        """How many edges of *obj* have one face, those that stand in one place taken as one edge."""
        points, rows, _ = btk.Components.get_world_triangles([obj])
        at = np.unique(points.round(4), axis=0, return_inverse=True)[1].reshape(-1)
        ends = np.sort(at[rows][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        return int((np.unique(ends, axis=0, return_counts=True)[1] == 1).sum())

    def rod(bm, sides, loops, height, split=False):
        """A rod of *loops* loops, each cap a fan about its middle or, *split*, one face of its own vertices."""
        rings = [
            [bm.verts.new((np.cos(turn), np.sin(turn), z)) for turn in np.arange(sides) * 2 * np.pi / sides]
            for z in np.linspace(-height / 2, height / 2, loops)
        ]
        for low, high in zip(rings, rings[1:]):
            for k in range(sides):
                bm.faces.new((low[k], low[(k + 1) % sides], high[(k + 1) % sides], high[k]))
        ends = [[bm.verts.new(vertex.co) for vertex in ring] if split else ring for ring in (rings[0][::-1], rings[-1])]
        for ring in ends:
            if split:
                bm.faces.new(ring)
            else:
                bmesh.ops.poke(bm, faces=[bm.faces.new(ring)])
        globe(bm, 30, 10, (30, 0, 0))

    # An imported pipe's wall and caps have their own vertices: thinned apart, a gap opened at each rim.
    reset()
    split = mesh_of("split", lambda bm: rod(bm, 16, 2, 20, split=True))
    was = len(shells(split))
    (group,) = btk.LodUtils.generate([split], targets=[4], deviation=None)
    lod0, lod1 = levels_of(group)
    own = [count for count, size in shells(lod1) if size[0] < 3]
    check("a pipe split at its rims thins whole",
          was == 4 and (open_edges(lod0), open_edges(lod1)) == (0, 0) and len(own) == 3 and sum(own) <= 28,
          (was, open_edges(lod0), open_edges(lod1), own))

    # A straight rod's loops are dissolved: not one its UVs kink at, nor one its colors do.
    def kinked(mesh):
        layer = mesh.uv_layers.new(name="map")
        for loop in mesh.loops:
            x, y, z = mesh.vertices[loop.vertex_index].co
            layer.data[loop.index].uv = (x / 10, z / 12 + (0.1 if abs(z) < 0.1 else 0.0))

    def painted(mesh):
        layer = mesh.color_attributes.new(name="paint", type="FLOAT_COLOR", domain="POINT")
        for vertex, held in zip(mesh.vertices, layer.data):
            held.color = (1.0 if abs(vertex.co.z) < 0.1 else 0.0, 0, 0, 1)

    found = []
    for draw in (lambda mesh: None, kinked, painted):
        reset()
        straight = mesh_of("straight", lambda bm: rod(bm, 24, 5, 12))
        draw(straight.data)
        (group,) = btk.LodUtils.generate([straight], targets=[4], deviation=None)
        points = btk.Components.get_world_triangles([levels_of(group)[1]])[0]
        found.append(sorted({round(float(z), 2) for x, _y, z in points if x < 10}))
    check("a loop what is drawn turns at stays", found[0] == [-6, 6] and 0 in found[1] and found[2] == [-6, -3, 0, 3, 6], found)

    # A level made whole took the number of the one by parts given up for it, which had no part to mend.
    def descend(base, triangles, goals, *, make, by_parts, discard, finish, **_):
        discard(by_parts(1, 400, None, None, 25.0)[0])
        level = make(1, 400)
        finish(level, 1, None, None, 25.0)
        return [level]

    reset()
    with mock.patch.object(ptk.LodChain, "descend", side_effect=descend):
        with mock.patch.object(btk.LodUtils, "_mend_parts", return_value=(0, 0)) as mend:
            btk.LodUtils.generate([mesh_of("straight", lambda bm: rod(bm, 24, 5, 12))], targets=[25], deviation=None)
    check("a level made whole in place of one by parts has its parts mended", mend.call_count == 1, mend.call_count)

    # A mat came down to 4 triangles, and its picture slid by a tenth. Twin of mayatk's.
    def mat_in_a_tray():
        """A dense tray, its picture on the first UV layer, and a thin mat over its floor, its own on the second."""

        def slab(bm, cells, size, up):
            for side, z in ((1, up + size[2] / 2), (-1, up - size[2] / 2)):
                rows = [
                    [bm.verts.new((size[0] * (i / cells[0] - 0.5), size[1] * (j / cells[1] - 0.5), z)) for i in range(cells[0] + 1)]
                    for j in range(cells[1] + 1)
                ]
                for low, high in zip(rows, rows[1:]):
                    for i in range(cells[0]):
                        bm.faces.new((low[i], low[i + 1], high[i + 1], high[i])[::side])
            bmesh.ops.bridge_loops(bm, edges=[e for e in bm.edges if e.is_boundary])

        def both(bm):
            slab(bm, (30, 20), (30, 20, 2), 0)
            slab(bm, (26, 16), (26, 16, 0.15), 1.1)

        tray = mesh_of("tray", both)
        layers = [tray.data.uv_layers.new(name=name, do_init=False) for name in ("first", "second")]
        for polygon in tray.data.polygons:
            middle = polygon.center
            mat = middle.z > 1.02
            for loop in polygon.loop_indices:
                x, y, z = tray.data.vertices[tray.data.loops[loop].vertex_index].co
                layers[mat].uv[loop].vector = (x / 40 + 0.5, y / 40 + (0.3 if polygon.normal.z > 0 else 0.7) + z / 100)
        return tray

    def mats_slip(lod0, level):
        """How far the mat's picture slips, in percent of its size, and how much of its width is there."""

        def mat(obj):
            points, rows, _ = btk.Components.get_world_triangles([obj])
            sets = btk.Components._drawn_on(obj.data, rows)["uvs"]
            own = np.abs(sets[1]).max(axis=(1, 2)) > 0
            return points, rows[own], [each[own] for each in sets]

        points, rows, uvs = mat(lod0)
        made, size = mat(level), float(np.linalg.norm(np.ptp(points[np.unique(rows)], axis=0)))
        wide = [np.ptp(each[0][np.unique(each[1])], axis=0) for each in ((points, rows), made)]
        return 100.0 * ptk.UvSlip(points[rows], uvs).of(*made) / size, float((wide[1] / wide[0])[:2].min())

    reset()
    (group,) = btk.LodUtils.generate([mat_in_a_tray()], targets=[25, 6], deviation=[1, 2])
    lod0, *levels = levels_of(group)
    found = [mats_slip(lod0, level) for level in levels]
    check("a mat in a tray keeps its form and its picture, on any UV layer",
          found and all(slips < 2.5 and wide > 0.95 for slips, wide in found), found)

    # Each part cut from a copy of the whole, a mesh of a thousand parts was copied a thousand times.
    def row_of(bm):
        for number in range(32):
            bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((2 * number, 0, 0)))

    reset()
    row, copied, cut = mesh_of("row", row_of), [], btk.LodUtils._cut_part
    meshes = len(bpy.data.meshes)

    def cut_part(written, *args):
        copied.append(len(written.polygons))
        return cut(written, *args)

    asked = [list(range(6 * number, 6 * number + 6)) for number in range(32)][::-1]
    with mock.patch.object(btk.LodUtils, "_cut_part", side_effect=cut_part):
        made = list(btk.LodUtils._cut_parts(row.data, asked, "lodPartForm", row.matrix_world.copy(), here))
    middles = [round(float(btk.Components.get_world_triangles([form])[0][:, 0].mean()), 3) for form in made]
    check("the parts are cut by halves, in the order asked",
          middles == [2.0 * number for number in range(32)][::-1] and {len(form.data.polygons) for form in made} == {6}
          and sum(copied) <= 192 * 12 and len(bpy.data.objects) == 33 and len(bpy.data.meshes) == meshes + 32,
          (middles, sum(copied), len(bpy.data.objects), len(bpy.data.meshes) - meshes))

    def sheet(bm):
        """Cards that share their corners' places, and a ball over them."""
        bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=5)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bmesh.ops.split_edges(bm, edges=bm.edges[:])
        globe(bm, 40, 3, (0, 0, 5))

    reset()
    said = []
    (group,) = btk.LodUtils.generate([mesh_of("sheet", sheet)], targets=[50], deviation=None, note=said.append)
    check("a sheet of loose cards loses none, and nothing is said of them",
          len(shells(levels_of(group)[1])) == 33 and not [line for line in said if "made again" in line],
          (len(shells(levels_of(group)[1])), said))
    reset()
    try:
        btk.LodUtils.generate([ball_of()], targets=[50, 25, 12], part_thinning=[25, 50])
        refused = ""
    except ValueError as error:
        refused = str(error)
    check("a part thinning list out of step with the levels is refused",
          "part_thinning" in btk.LodUtils.GENERATE_OPTIONS and "2 part thinnings for 3 levels" in refused, refused)

    # one with no surface has no shape to hold a level to; those after it get theirs
    reset()
    three = []
    for name in ("first", "flat", "last"):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=24)
        three.append(bpy.context.active_object)
        three[-1].name = name
    three[1].scale = (0, 0, 0)
    bpy.context.view_layer.update()
    said = []
    made = {group.name for group in btk.LodUtils.generate(three, targets=[50], deviation=2.0, note=said.append)}
    check("a mesh with no surface stops no other",
          {"first", "last"} <= made and len([o for o in bpy.data.objects if o.name.startswith("last_LOD")]) == 2, (made, said))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(ln.startswith("OK") for ln in lines)
print("\n===LODS===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
