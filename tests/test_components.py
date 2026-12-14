"""blendertk Components (mirror of mayatk's) headless test: the normals operations a panel
shared by both hosts calls, each with mayatk's name and signature; ``None`` takes the selection.
Also ``get_standoff_distances``, the Marmoset bake cage's measure (re-homed from ``EditUtils``).
Run: blender --background --factory-startup --python blendertk/tests/test_components.py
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

    Components = btk.Components

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def cube(x=0.0):
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(x, 0.0, 0.0))
        return bpy.context.active_object

    def smooth(o):
        return all(p.use_smooth for p in o.data.polygons)

    # ---- soften / harden: smooth vs flat shading
    reset()
    o = cube()
    Components.set_edge_softness([o], soft=True)
    check("set_edge_softness soft smooths every face", smooth(o))
    Components.set_edge_softness([o], soft=False)
    check("set_edge_softness hard flattens every face", not any(p.use_smooth for p in o.data.polygons))

    # ---- None takes the selection; nothing selected does nothing
    reset()
    o = cube()
    o.select_set(True)
    Components.set_edge_softness(None, soft=True)
    check("None takes the selection", smooth(o))
    o.select_set(False)
    check("nothing selected returns []", Components.set_edge_softness(None) == [])

    # ---- a keyword target is honored: the given objects, never the selection
    reset()
    o, other = cube(), cube(x=4.0)
    other.select_set(True)
    Components.set_edge_softness(objects=[o], soft=True)
    check(
        "objects= by keyword acts on the given objects",
        smooth(o) and not any(p.use_smooth for p in other.data.polygons),
    )
    Components.set_edge_softness(objects=None, soft=True)
    check("objects=None by keyword takes the selection", smooth(other))

    # ---- set_to_face_normals: flat
    reset()
    o = cube()
    Components.set_edge_softness([o], soft=True)
    Components.set_to_face_normals([o])
    check("set_to_face_normals flattens", not any(p.use_smooth for p in o.data.polygons))

    # ---- set_edge_hardness: a cube's 90 degree edges are hard over a 45 threshold
    reset()
    o = cube()
    out = Components.set_edge_hardness([o], 45, upper_hardness=0, lower_hardness=180)
    check(
        "set_edge_hardness marks the upper bucket hard",
        out == [] and all(e.use_edge_sharp for e in o.data.edges),
        f"out={out}",
    )

    # ---- locked (custom split) normals: skipped and named unless unlocked
    reset()
    o = cube()
    btk.EditUtils.add_custom_split_normals([o])
    out = Components.set_edge_hardness([o], 45, upper_hardness=0)
    check("locked normals are skipped and named", out == [o.name], f"out={out}")
    out = Components.set_edge_hardness([o], 45, upper_hardness=0, unlock_normals=True)
    check(
        "unlock_normals clears them and runs",
        out == [] and not o.data.has_custom_normals,
        f"out={out}",
    )

    # ---- toggle_normal_lock: True, then False, then None for nothing
    reset()
    o = cube()
    check("toggle locks", Components.toggle_normal_lock([o]) is True and o.data.has_custom_normals)
    check("toggle unlocks", Components.toggle_normal_lock([o]) is False and not o.data.has_custom_normals)
    check("toggle on no mesh is None", Components.toggle_normal_lock([]) is None)

    # ---- reverse_normals mode 0 flips every face
    reset()
    o = cube()
    before = [p.normal.copy() for p in o.data.polygons]
    Components.reverse_normals([o], mode=0)
    after = [p.normal for p in o.data.polygons]
    check("reverse_normals flips", all(a.dot(b) < -0.99 for a, b in zip(after, before)))

    # ---- average_normals smooths
    reset()
    o = cube()
    Components.average_normals([o])
    check("average_normals smooths", smooth(o))

    # ---- transfer_normals: first mesh is the source; fewer than two raises
    reset()
    src, tgt = cube(), cube(x=4.0)
    btk.EditUtils.add_custom_split_normals([src])
    Components.transfer_normals([src, tgt], space="world")
    check("transfer_normals gives the target custom normals", tgt.data.has_custom_normals)
    # None: the selected active mesh is the source; nothing selected is []
    bpy.ops.object.select_all(action="DESELECT")
    check("transfer_normals(None) with nothing selected is []", Components.transfer_normals(None) == [])
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = src  # active, NOT selected
    try:
        Components.transfer_normals(None)
        check("an unselected active mesh is never the source", False)
    except ValueError:
        check("an unselected active mesh is never the source", True)
    try:
        Components.transfer_normals([src])
        check("transfer_normals of one mesh raises", False)
    except ValueError as error:
        # The panel shows it as it is: a missing target, not a non-polygonal mesh.
        check(
            "transfer_normals of one mesh asks for a source and a target",
            str(error) == "Transfer needs a source mesh and one or more target meshes.",
        )
    try:
        Components.transfer_normals([src, tgt], space="uv")
        check("transfer_normals of an unknown space raises", False)
    except ValueError:
        check("transfer_normals of an unknown space raises", True)

    # ---- transfer_mesh_data: Data Transfer from the first mesh (None: the active one)
    reset()
    src, tgt = cube(), cube(x=4.0)
    probe = src.vertex_groups.new(name="TransferProbe")
    probe.add([v.index for v in src.data.vertices], 1.0, "REPLACE")
    btk.CoreUtils.select([src, tgt])  # replace: the first one (src) is active
    targets = Components.transfer_mesh_data(
        None,
        "VGROUP_WEIGHTS",
        vert_mapping="NEAREST",
        layers_select_src="ALL",
        layers_select_dst="NAME",
    )
    check(
        "transfer_mesh_data(None): the active mesh is the source, the rest the targets",
        targets == [tgt] and "TransferProbe" in tgt.vertex_groups,
        f"{targets}",
    )
    btk.CoreUtils.select([])
    check(
        "transfer_mesh_data(None) with nothing selected is []",
        Components.transfer_mesh_data(None, "VGROUP_WEIGHTS") == [],
    )
    try:
        Components.transfer_mesh_data([src], "UV")
        check("transfer_mesh_data of one mesh raises", False)
    except ValueError as error:
        check(
            "transfer_mesh_data of one mesh raises",
            str(error) == "Transfer needs a source mesh and one or more target meshes.",
        )
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = src  # active, NOT selected
    try:
        Components.transfer_mesh_data(None, "UV")
        check("transfer_mesh_data: an unselected active mesh is never the source", False)
    except ValueError as error:
        check(
            "transfer_mesh_data: an unselected active mesh is never the source",
            str(error) == "Select target mesh(es) with the source mesh active.",
        )

    # ---- crease_edges / transfer_creased_edges: mayatk's names (tentacle's crease panel)
    def creases(o):
        attr = o.data.attributes.get("crease_edge")
        return [round(d.value, 3) for d in attr.data] if attr else []

    reset()
    o = cube()
    btk.CoreUtils.select([o])
    got = Components.crease_edges(None, amount=5)
    check(
        "crease_edges(None): every edge of the selected mesh, on Maya's 0-10 scale",
        got == [o] and creases(o) == [0.5] * 12,
        f"{creases(o)}",
    )
    Components.crease_edges([o], angle=0)
    check(
        "crease_edges: amount=None leaves the crease, angle=0 hardens every edge",
        creases(o) == [0.5] * 12 and all(e.use_edge_sharp for e in o.data.edges),
        f"{creases(o)}",
    )
    btk.CoreUtils.select([])
    check(
        "crease_edges(None) with nothing selected is []",
        Components.crease_edges(None, amount=5) == [],
    )

    reset()
    src, tgt = cube(), cube(x=4.0)
    Components.crease_edges([src], amount=10)
    btk.CoreUtils.select([src, tgt])  # replace: the first one (src) is active
    targets = Components.transfer_creased_edges(None)
    check(
        "transfer_creased_edges(None): the active mesh's creases reach the others",
        targets == [tgt] and creases(tgt) == [1.0] * 12,
        f"{targets} {creases(tgt)}",
    )
    reset()
    src, tgt = cube(), cube(x=4.0)
    Components.crease_edges([src], amount=10)
    check(
        "transfer_creased_edges(frm, to): explicit meshes",
        Components.transfer_creased_edges(src, [tgt]) == [tgt]
        and creases(tgt) == [1.0] * 12,
    )
    try:
        Components.transfer_creased_edges(src, [])
        check("transfer_creased_edges with no target raises ValueError", False)
    except ValueError:
        check("transfer_creased_edges with no target raises ValueError", True)
    btk.CoreUtils.select([])
    check(
        "transfer_creased_edges(None) with nothing selected is []",
        Components.transfer_creased_edges(None) == [],
    )

    # ---- transfer: the shared Edit panel's Transfer menu (active = source)
    check(
        "get_transfer_types: Blender's Data Transfer layers and Material Slots",
        list(Components.get_transfer_types())
        == ["UVs", "Vertex Colors", "Vertex Group Weights", "Custom Normals", "Material Slots"],
    )
    reset()
    src, tgt = cube(), cube()
    for loop in src.data.uv_layers.active.data:
        loop.uv = (0.25, 0.75)
    btk.CoreUtils.select([src, tgt])  # replace: the first (src) is active
    got = Components.transfer(None, "UVs")
    check(
        "transfer(None, 'UVs'): [source, *targets], the UVs copied",
        got == [src, tgt]
        and all(abs(lp.uv[0] - 0.25) < 1e-4 for lp in tgt.data.uv_layers.active.data),
    )
    reset()
    src, tgt = cube(), cube(x=4.0)
    src.data.materials.append(bpy.data.materials.new("XferMat"))
    Components.transfer([src, tgt], "Material Slots")
    check(
        "transfer 'Material Slots': the source's slots reach the target",
        list(tgt.data.materials) == list(src.data.materials),
    )
    btk.CoreUtils.select([])
    check("transfer(None) with nothing selected is []", Components.transfer(None, "UVs") == [])
    try:
        Components.transfer(None, "Maps")
        check("transfer refuses a type Blender lacks", False)
    except ValueError:
        check("transfer refuses a type Blender lacks", True)

    # ---- polygon operations (tentacle's polygons panel): mayatk's names
    def edit(o, faces=(), mode="FACE"):
        """*o* active in Edit Mode with only *faces* (indices) selected."""
        import bmesh

        btk.CoreUtils.select([o])
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type=mode)
        bpy.ops.mesh.select_all(action="DESELECT")
        bm = bmesh.from_edit_mesh(o.data)
        bm.faces.ensure_lookup_table()
        for i in faces:
            bm.faces[i].select = True
        bm.select_flush_mode()
        bmesh.update_edit_mesh(o.data)

    def leave(o):
        bpy.ops.object.mode_set(mode="OBJECT")
        return len(o.data.polygons), len(o.data.vertices)

    reset()
    o = cube()
    btk.CoreUtils.select([o])
    check(
        "an object outside Edit Mode has no components: []",
        Components.poke_faces(None) == [] and Components.inset_faces(None) == [],
    )
    check(
        "collapse_components with nothing in Edit Mode is ([], [])",
        Components.collapse_components(None) == ([], []),
    )

    reset()
    o = cube()
    edit(o, [0])
    Components.poke_faces(None)
    check("poke_faces fans the face into 4 triangles", leave(o)[0] == 9)

    reset()
    o = cube()
    edit(o, [0])
    Components.extrude(None, divisions=3)
    check("extrude with divisions stacks 3 extrusions", leave(o)[0] == 6 + 4 * 3)

    reset()
    o = cube()
    edit(o, [0])
    Components.inset_faces(None, offset=0.2)
    check("inset_faces rings the face (4 new faces)", leave(o)[0] == 10)

    reset()
    o = cube()
    edit(o, [0])
    Components.divide_faces(None)
    check("divide_faces both ways: 4 quads from 1", leave(o)[0] == 6 + 3)

    reset()
    o = cube()
    edit(o, [0])
    Components.divide_faces(None, cuts=2)
    faces = leave(o)[0]
    check("divide_faces with 2 cuts: a 3x3 grid from 1", faces == 6 + 8, f"{faces}")

    reset()
    o = cube()
    edit(o, [0, 1])
    collapsed, skipped = Components.collapse_components(None)
    check("collapse_components collapses the faces", collapsed == [o] and skipped == [])
    leave(o)

    reset()
    o = cube()
    edit(o, [0])
    try:
        Components.circularize(None)
        has = True
    except RuntimeError as error:  # factory startup: no LoopTools
        has = "LoopTools" in str(error)
    check("circularize names LoopTools when it is absent", has)
    leave(o)

    reset()
    o = cube()
    edit(o, [], mode="VERT")
    import bmesh as _bm

    bm = _bm.from_edit_mesh(o.data)
    bm.verts.ensure_lookup_table()
    bm.verts[0].select = bm.verts[1].select = True
    _bm.update_edit_mesh(o.data)
    gap = (bm.verts[0].co - bm.verts[1].co).length
    got = Components.adjusted_distance_between_vertices(
        None, None, adjust=0.1, as_percentage=True
    )
    check(
        "adjusted_distance_between_vertices(None): the two selected verts +0.1%",
        got is not None and abs(got - gap * 1.001) < 1e-6,
        f"{got} vs {gap}",
    )
    bm.verts[1].select = False
    _bm.update_edit_mesh(o.data)
    check(
        "adjusted_distance_between_vertices(None) needs exactly two vertices",
        Components.adjusted_distance_between_vertices(None, None) is None,
    )
    leave(o)

    # ---- get_standoff_distances: mayatk's Components name (re-homed from EditUtils)
    check(
        "Components carries get_standoff_distances; EditUtils no longer does",
        Components.STANDOFF_SAMPLES == 300
        and not hasattr(btk.EditUtils, "get_standoff_distances"),
    )

    # get_standoff_distances: what sizes the Marmoset bake cage. The cage has
    # to reach a source's FURTHEST point, and a source standing off an interior
    # target surface is invisible to every bounding-box measure.
    reset()
    bpy.ops.mesh.primitive_plane_add(size=20)
    plane = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 6))  # spans z 5..7
    slab = bpy.context.active_object
    try:
        d = btk.Components.get_standoff_distances([slab], [plane], sample_limit=0)
        got = next(iter(d.values()), None)
        check(
            "standoff: reports the furthest point, not the nearest",
            got is not None and abs(got - 7.0) < 1e-4,
            f"{d}",
        )
    except Exception as exc:
        check("standoff: reports the furthest point, not the nearest", False, repr(exc))

    # A fixture inside a room shell -- the ROOM_ENV case. Its bounding box is
    # wholly inside the target's, so a bounds-derived estimate reads zero.
    reset()
    bpy.ops.mesh.primitive_cube_add(size=100, location=(0, 0, 0))
    room = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 39))  # z 38..40
    fixture = bpy.context.active_object
    try:
        d = btk.Components.get_standoff_distances([fixture], [room], sample_limit=0)
        got = next(iter(d.values()), None)
        # Ceiling at z=50; the fixture's underside at z=38 is 12 from the shell.
        check(
            "standoff: sees a source inside the target's box",
            got is not None and abs(got - 12.0) < 1e-4,
            f"{d}",
        )
    except Exception as exc:
        check("standoff: sees a source inside the target's box", False, repr(exc))

    try:
        check(
            "standoff: empty when either side has no mesh",
            btk.Components.get_standoff_distances([], [room]) == {}
            and btk.Components.get_standoff_distances([room], []) == {},
        )
    except Exception as exc:
        check("standoff: empty when either side has no mesh", False, repr(exc))

    # Modifiers are the norm here and the FBX export bakes them, so measuring
    # obj.data would size the cage for a mesh that is not the one being baked.
    reset()
    bpy.ops.mesh.primitive_plane_add(size=20)
    plane = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 6))  # base spans z 5..7
    slab = bpy.context.active_object
    mod = slab.modifiers.new(name="lift", type="DISPLACE")
    mod.direction = "Z"
    mod.mid_level = 0.0
    mod.strength = 10.0  # evaluated mesh now spans z 15..17
    try:
        d = btk.Components.get_standoff_distances([slab], [plane], sample_limit=0)
        got = next(iter(d.values()), None)
        check(
            "standoff: measures the evaluated mesh, not the base data",
            got is not None and abs(got - 17.0) < 1e-3,
            f"{d} (base-data answer would be 7.0)",
        )
    except Exception as exc:
        check("standoff: measures the evaluated mesh, not the base data", False, repr(exc))

    # ---- get_surface_points / get_surface_distances: what a measure between two
    # surfaces is built from (a LOD level against its LOD0) -- mirror of mayatk's.
    import math

    reset()
    bpy.ops.mesh.primitive_plane_add(size=20)
    floor = bpy.context.active_object
    try:
        got = btk.Components.get_surface_distances(
            [(0, 0, 5), (3, 3, -2), (15, 0, 0), (13, 10, 4), (0, 0, 0)], [floor]
        )
        # Over it, under it, off an edge, off an edge and up, on it.
        check("surface distances: each point to the closest point of the surface",
              [round(d, 4) for d in got] == [5.0, 2.0, 5.0, 5.0, 0.0], got)
        bpy.ops.object.empty_add()
        nothing = bpy.context.active_object
        check("surface distances: none when the target holds no mesh, or for no point",
              btk.Components.get_surface_distances([(0, 0, 0)], [nothing]) == []
              and btk.Components.get_surface_distances([], [floor]) == []
              and btk.Components.get_surface_points([nothing], 10) == [])
    except Exception as exc:
        check("surface distances: each point to the closest point of the surface", False, repr(exc))

    # The closest point in a mesh's own space is not the closest in the world
    # once its transform scales one axis more than another.
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=160, ring_count=160, radius=1)
    ball = bpy.context.active_object
    ball.scale = (1, 1, 3)
    bpy.ops.mesh.primitive_cube_add(size=0.001, location=(2, 0, 3))
    probe = bpy.context.active_object
    expected = min(
        math.hypot(2 - math.cos(step * math.pi / 20000), 3 - 3 * math.sin(step * math.pi / 20000))
        for step in range(10001)
    )
    try:
        got = btk.Components.get_surface_distances([(2, 0, 3)], [ball])
        check("surface distances: true in the world under a scale that is not uniform",
              len(got) == 1 and abs(got[0] - expected) < 0.003, (got, expected))
        d = btk.Components.get_standoff_distances([probe], [ball], sample_limit=0)
        check("standoff: true under a scale that is not uniform",
              abs(next(iter(d.values())) - expected) < 0.003, (d, expected))
    except Exception as exc:
        check("surface distances: true in the world under a scale that is not uniform", False, repr(exc))

    # A big plain face holds its share of the points; a small part cut fine holds
    # only its own, however many vertices it has.
    reset()
    bpy.ops.object.empty_add(location=(0, 0, 3))
    holder = bpy.context.active_object
    holder.scale = (2, 2, 2)
    bpy.ops.mesh.primitive_plane_add(size=10)
    big = bpy.context.active_object
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=1, location=(50, 0, 0))
    fine = bpy.context.active_object
    big.parent = fine.parent = holder
    try:
        points = btk.Components.get_surface_points([big, fine], 4000)
        on_fine = sum(1 for x, _, _ in points if x > 50)
        check("surface points: spread by area, in the world",
              len(points) == 4000 and all(abs(z - 3.0) < 1e-4 for _, _, z in points)
              and abs(on_fine / 4000.0 - 1.0 / 101.0) < 0.006
              and all(-10.001 <= x <= 10.001 or 98.999 <= x <= 101.001 for x, _, _ in points),
              (len(points), on_fine, points[:2]))
        check("surface points: the same draw each time",
              points == btk.Components.get_surface_points([big, fine], 4000))
    except Exception as exc:
        check("surface points: spread by area, in the world", False, repr(exc))

    # ---- get_world_triangles, and the triangle get_surface_distances names: a
    # mesh as plain arrays in the world, and which triangle of it a point stands
    # nearest (what a per-part measure is built from) -- mirror of mayatk's.
    import pythontk as ptk

    reset()
    bpy.ops.mesh.primitive_cube_add(size=2, location=(10, 0, 0))
    box = bpy.context.active_object
    box.scale = (1, 3, 1)
    bpy.ops.mesh.primitive_cube_add(size=2, location=(5, 0, 0))
    other = bpy.context.active_object
    bpy.ops.object.empty_add()
    nothing = bpy.context.active_object
    try:
        points, triangles, faces = btk.Components.get_world_triangles([box])
        check("world triangles: a mesh as its triangles in the world",
              points.shape == (8, 3) and triangles.shape == (12, 3)
              and faces.tolist() == [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
              and abs(points[:, 0].min() - 9.0) < 1e-4 and abs(points[:, 1].max() - 3.0) < 1e-4,
              (points.shape, triangles.shape, faces.tolist()))
        points, triangles, faces = btk.Components.get_world_triangles([box, other])
        check("world triangles: several meshes read as one, numbered on",
              (len(points), len(triangles)) == (16, 24)
              and (int(triangles[:12].max()), int(triangles[12:].min())) == (7, 8)
              and (int(faces[:12].max()), int(faces[12:].min())) == (5, 6),
              (len(points), len(triangles)))
        points, triangles, faces = btk.Components.get_world_triangles([nothing])
        check("world triangles: none for no mesh",
              (points.shape, triangles.shape, faces.shape) == ((0, 3), (0, 3), (0,)),
              (points.shape, triangles.shape, faces.shape))
    except Exception as exc:
        check("world triangles: a mesh as its triangles in the world", False, repr(exc))

    # Quads and pole fans, under a scale that is not uniform: the triangle named
    # is the one the point lies on.
    reset()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=2, location=(3, 1, 0))
    ball = bpy.context.active_object
    ball.scale = (1, 2, 1)
    try:
        points, triangles, faces = btk.Components.get_world_triangles([ball])
        spread, drawn = ptk.MathUtils.sample_triangles(points, triangles, 300, faces=True)
        distances, hits = btk.Components.get_surface_distances(spread, [ball], triangles=True)
        on_it = max(
            float(ptk.MathUtils.nearest_triangles(spread[row : row + 1], points, triangles[hit : hit + 1])[0][0])
            for row, hit in enumerate(hits)
        )
        check("surface distances: the triangle each point is nearest comes with it when asked",
              max(distances) < 1e-4 and on_it < 1e-4 and faces[list(hits)].tolist() == faces[drawn].tolist(),
              (max(distances), on_it))
    except Exception as exc:
        check("surface distances: the triangle each point is nearest comes with it when asked", False, repr(exc))

    reset()
    bpy.ops.mesh.primitive_plane_add(size=20)
    low = bpy.context.active_object
    bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, 10))
    high = bpy.context.active_object
    bpy.ops.object.empty_add()
    nothing = bpy.context.active_object
    try:
        distances, hits = btk.Components.get_surface_distances([(1, 1, 3), (1, 1, 8)], [low, high], triangles=True)
        check("surface distances: the triangle named counts on through several targets",
              [round(d, 4) for d in distances] == [3.0, 2.0] and int(hits[0]) in (0, 1) and int(hits[1]) in (2, 3),
              (list(distances), list(hits)))
        distances, hits = btk.Components.get_surface_distances([(0, 0, 0)], [nothing], triangles=True)
        check("surface distances: no target names no triangle", (list(distances), list(hits)) == ([], []))
    except Exception as exc:
        check("surface distances: the triangle named counts on through several targets", False, repr(exc))

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(l.startswith("OK") for l in lines) and lines
print(
    f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})"
)
