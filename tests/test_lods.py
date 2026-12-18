"""blendertk.LodUtils headless test -- LOD groups in Blender, mirror of mayatk's
test_lods. Run: blender --background --factory-startup --python blendertk/tests/test_lods.py
"""

import sys
import os
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []


def check(name, cond, detail=""):
    lines.append(
        f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
    )


try:
    import bpy
    import blendertk as btk
    import pythontk as ptk

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def tris(o):
        return sum(len(p.vertices) - 2 for p in o.data.polygons)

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
    (group,) = btk.LodUtils.generate([rivets], targets=[total // 2, 40, 20, 8], unit="triangles", note=said.append)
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
    rebuilt = btk.LodUtils.rebuild([group], targets=[total // 2, 40, 20], unit="triangles", note=said.append)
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
    held = btk.Components.get_surface_points([ball], ptk.MeshReduction.DEVIATION_SAMPLES)
    check("a chain measures many levels against one LOD0: its points, handed in, read the same",
          btk.Components.get_surface_deviation(twin, ball, reference_points=held) == apart)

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
          abs(lost - 100 * 3 / 209 ** 0.5) < 2.0 and abs(btk.Components.get_surface_deviation(mast, mast)) < 1e-2,  # the search tree's single precision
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
        (group,) = btk.LodUtils.generate([ball_of()], targets=[50, 25], deviation=None, part_deviation=[4.0, 16.0])
    parts = [call.args[3] for call in dropped.call_args_list]
    check("each level is held to its own part deviation",
          len(levels_of(group)) == 3 and parts == [4.0, 16.0], parts)
    with mock.patch.object(btk.LodUtils, "_drop_broken_parts", return_value=(0, 0)) as dropped:
        btk.LodUtils.add_levels(group, 1, deviation=None, part_deviation=[4.0, 16.0])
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
                [lod0], targets=[13], unit="triangles", deviation=limit, part_deviation=asked, note=said.append
            )
        results.append((tris(levels_of(group)[1]), said, tris(template)))
    sentence = "truck: parts that no longer held their shape are left out: 1 of LOD1 (1 triangle)."
    check("generate leaves them unless asked, and says what went",
          "part_deviation" in btk.LodUtils.GENERATE_OPTIONS
          and results == [(13, [], 13), (12, [sentence], 13), (12, [sentence], 13)], results)

    reset()
    lod0, template = mesh_of("truck", truck), mesh_of("template", worn)
    with fake_reducer(template):
        (group,) = btk.LodUtils.generate([lod0], targets=[13], unit="triangles", deviation=None)
        before = tris(levels_of(group)[1])
        btk.LodUtils.rebuild([group], targets=[13], unit="triangles", deviation=None, part_deviation=8.0)
    check("a rebuild drops them too", (before, tris(levels_of(group)[1])) == (13, 12), (before, tris(levels_of(group)[1])))

    # A large part of a combined mesh that a level left past its max deviation,
    # of the part's OWN size, is made again on its own from LOD0 and takes the
    # place of what the level kept of it (ptk.MeshReduction.strained_parts) -- twin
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

    sentence = "truck: large parts that strayed are made again on their own: 1 of LOD1 (4 more triangles)."
    results = []
    for limit in (2.0, None):
        reset()
        lod0, template = mesh_of("truck", fine), mesh_of("template", lambda bm: railed(bm, lift=0.5, ends=False))
        said = []
        with fake_part_reducer(template):
            (group,) = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=limit, note=said.append)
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
        groups = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=2.0, note=said.append)
    twin = "truck: no level made. LOD1 came to 24 triangles with its large parts made again, no lighter than LOD0."
    check("a level its remade parts bring up to the one above is no level",
          groups == [] and said == [twin] and lod0.name == "truck" and lod0.parent is None
          and sorted(o.name for o in bpy.data.objects) == ["template", "truck"],
          (groups, said, sorted(o.name for o in bpy.data.objects)))

    reset()
    lod0, template = mesh_of("truck", fine), mesh_of("template", lambda bm: railed(bm, lift=0.5, ends=False))
    with fake_part_reducer(template):
        (group,) = btk.LodUtils.generate([lod0], targets=[20], unit="triangles", deviation=None)
        before = round(top(levels_of(group)[1]), 4)
        btk.LodUtils.rebuild([group], targets=[20], unit="triangles", deviation=2.0)
    check("a rebuild mends too", (before, round(top(levels_of(group)[1]), 4)) == (11.5, 11.0),
          (before, round(top(levels_of(group)[1]), 4)))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(ln.startswith("OK") for ln in lines)
print("\n===LODS===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
