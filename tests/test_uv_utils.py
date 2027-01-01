"""blendertk.uv_utils headless test — UV translate + UV-set cleanup (mesh UV data, no editor).
Run: blender --background --factory-startup --python blendertk/tests/test_uv_utils.py
"""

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
    from scene_states import linked, put_away, tried
    import bmesh
    import pythontk as ptk
    import blendertk as btk

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def uv_bounds(o):
        bm = bmesh.new()
        bm.from_mesh(o.data)
        uvl = bm.loops.layers.uv.active
        us = [loop[uvl].uv.x for f in bm.faces for loop in f.loops]
        vs = [loop[uvl].uv.y for f in bm.faces for loop in f.loops]
        bm.free()
        return min(us), max(us), min(vs), max(vs)

    # move_uvs object mode: +1 in u
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object  # default UV 0..1
    u0 = uv_bounds(o)[0]
    btk.move_uvs(o, du=1.0)
    check(
        "move_uvs du=+1 -> u shifted +1",
        abs(uv_bounds(o)[0] - (u0 + 1.0)) < 1e-4,
        f"minu {u0:.2f}->{uv_bounds(o)[0]:.2f}",
    )
    btk.move_uvs(o, dv=-2.0)
    check(
        "move_uvs dv=-2 -> v shifted -2",
        abs(uv_bounds(o)[2] - (-2.0)) < 1e-4,
        f"minv={uv_bounds(o)[2]:.2f}",
    )

    # get_uv_bounds: agrees with the local probe, in (u_min, v_min, u_max, v_max)
    # order (mirrors mayatk). The Shell Xform snap mode leans on this pairing —
    # the bounds must describe exactly what move_uvs then shifts.
    min_u, max_u, min_v, max_v = uv_bounds(o)
    bounds = btk.get_uv_bounds(o)
    check(
        "get_uv_bounds -> (u_min, v_min, u_max, v_max)",
        bounds is not None
        and max(abs(a - b) for a, b in zip(bounds, (min_u, min_v, max_u, max_v)))
        < 1e-4,
        f"{bounds} vs {(min_u, min_v, max_u, max_v)}",
    )
    before = btk.get_uv_bounds(o)
    btk.move_uvs(o, du=0.25, dv=-0.75)
    after = btk.get_uv_bounds(o)
    check(
        "get_uv_bounds tracks a move exactly",
        abs(after[0] - (before[0] + 0.25)) < 1e-4
        and abs(after[1] - (before[1] - 0.75)) < 1e-4,
        f"{before} -> {after}",
    )

    # No mesh / no UVs -> None, not a crash (the panel shows a message box).
    check("get_uv_bounds on an empty selection -> None", btk.get_uv_bounds([]) is None)

    # get_neighbor_shell_bounds: shells sharing the input's UV space, minus its own.
    # Backs the move pad's "snap to shell" mode.
    reset()
    bpy.ops.mesh.primitive_plane_add()
    near = bpy.context.active_object  # UVs 0..1
    bpy.ops.mesh.primitive_plane_add()
    far = bpy.context.active_object
    btk.move_uvs(far, du=3.0)  # UVs 3..4

    near_sees = btk.get_neighbor_shell_bounds(near)
    check(
        "get_neighbor_shell_bounds -> only the other mesh",
        len(near_sees) == 1 and abs(near_sees[0][0] - 3.0) < 1e-4,
        f"{near_sees}",
    )
    far_sees = btk.get_neighbor_shell_bounds(far)
    check(
        "and symmetrically from the other side",
        len(far_sees) == 1 and abs(far_sees[0][0]) < 1e-4,
        f"{far_sees}",
    )
    check(
        "a mesh alone in its UV layer has no neighbours",
        btk.get_neighbor_shell_bounds([near, far]) == [],
    )
    # UV-layer scoping: a different active layer name is a different UV space.
    far.data.uv_layers.active.name = "lightmap"
    check(
        "a differently-named active UV layer is not a neighbour",
        btk.get_neighbor_shell_bounds(near) == [],
        f"{btk.get_neighbor_shell_bounds(near)}",
    )
    far.data.uv_layers.active.name = "UVMap"
    check(
        "renamed back onto the shared layer, it counts again",
        len(btk.get_neighbor_shell_bounds(near)) == 1,
    )
    check(
        "get_neighbor_shell_bounds on an empty selection -> []",
        btk.get_neighbor_shell_bounds([]) == [],
    )

    # scale_uvs: half-U about the origin -> 0..1 map becomes 0..0.5 in u, v untouched
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    btk.scale_uvs(o, su=0.5)
    bmin_u, bmax_u, bmin_v, bmax_v = uv_bounds(o)
    check(
        "scale_uvs su=0.5 about origin -> u 0..0.5, v 0..1",
        abs(bmax_u - 0.5) < 1e-4 and abs(bmax_v - 1.0) < 1e-4,
        f"u max={bmax_u:.3f} v max={bmax_v:.3f}",
    )
    # scale_uvs about a non-origin pivot: quarter coverage anchored at tile corner (2,3)
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    btk.move_uvs(o, du=2.0, dv=3.0)  # map now 2..3 / 3..4 (tile 2,3)
    btk.scale_uvs(o, su=0.5, sv=0.5, pivot=(2.0, 3.0))
    bmin_u, bmax_u, bmin_v, bmax_v = uv_bounds(o)
    check(
        "scale_uvs quarter about tile corner -> anchored at (2,3), half extents",
        abs(bmin_u - 2.0) < 1e-4
        and abs(bmax_u - 2.5) < 1e-4
        and abs(bmax_v - 3.5) < 1e-4,
        f"u {bmin_u:.3f}..{bmax_u:.3f} v {bmin_v:.3f}..{bmax_v:.3f}",
    )

    # transfer_uvs_to_similar: fan the source's UVs to look-alike meshes; linked
    # duplicates of the source skipped, dissimilar meshes rejected by tolerance.
    reset()
    bpy.ops.mesh.primitive_plane_add()
    src = bpy.context.active_object
    src.name = "uvsrc"
    btk.move_uvs(src, du=3.0)  # distinctive source UVs (u 3..4)
    bpy.ops.mesh.primitive_plane_add(location=(3, 0, 0))
    twin = bpy.context.active_object  # similar (same plane) -> receives
    duplicate = bpy.data.objects.new(
        "uvsrc_linked", src.data
    )  # shares datablock -> skipped
    bpy.context.collection.objects.link(duplicate)
    bpy.ops.mesh.primitive_ico_sphere_add(location=(9, 9, 9))  # dissimilar -> rejected
    ball = bpy.context.active_object
    targets = btk.transfer_uvs_to_similar(src, tolerance=0.9)
    check(
        "transfer_uvs_to_similar picks the twin only",
        targets == [twin],
        f"targets={[t.name for t in targets]}",
    )
    check(
        "transfer_uvs_to_similar copied the UVs",
        abs(uv_bounds(twin)[0] - 3.0) < 1e-4,
        f"twin min_u={uv_bounds(twin)[0]:.3f}",
    )
    check(
        "transfer_uvs_to_similar left the dissimilar mesh alone",
        uv_bounds(ball)[0] < 1.0,
    )
    # explicit candidate pool (Similar in Selection scope)
    targets2 = btk.transfer_uvs_to_similar(src, [ball], tolerance=0.9)
    check("explicit pool rejects dissimilar candidate", targets2 == [], str(targets2))

    # move_uvs edit mode: live bmesh update
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    btk.move_uvs(o, du=1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "move_uvs in EDIT mode -> u shifted +1",
        abs(uv_bounds(o)[0] - 1.0) < 1e-4,
        f"minu={uv_bounds(o)[0]:.2f}",
    )

    # delete_extra_uv_sets: 3 -> 1 (keeps first)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    first = o.data.uv_layers[0].name
    o.data.uv_layers.new(name="extra1")
    o.data.uv_layers.new(name="extra2")
    btk.delete_extra_uv_sets(o)
    check(
        "delete_extra_uv_sets -> 1 layer left",
        len(o.data.uv_layers) == 1,
        f"n={len(o.data.uv_layers)}",
    )
    check(
        "delete_extra_uv_sets -> kept the first",
        o.data.uv_layers[0].name == first,
        f"kept={o.data.uv_layers[0].name}",
    )

    # no UV layer -> move_uvs verify() creates one, no crash
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    while o.data.uv_layers:
        o.data.uv_layers.remove(o.data.uv_layers[0])
    btk.move_uvs(o, du=1.0)
    check(
        "move_uvs with no UV layer -> creates one (no crash)",
        len(o.data.uv_layers) >= 1,
    )

    # non-mesh ignored
    reset()
    bpy.ops.object.empty_add()
    e = bpy.context.active_object
    btk.move_uvs(e, du=1.0)
    btk.delete_extra_uv_sets(e)
    check("non-mesh ignored (no crash)", True)

    # transform_uvs: flip_u about the bbox center keeps the bounds, mirrors the coords
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    btk.move_uvs(o, du=1.0)  # offset 1..2 so a flip about 0.5 would show
    before = uv_bounds(o)
    btk.transform_uvs(o, flip_u=True)
    check(
        "transform_uvs flip_u keeps bbox (mirror about center)",
        all(abs(a - b) < 1e-4 for a, b in zip(before, uv_bounds(o))),
        f"{before} -> {uv_bounds(o)}",
    )
    btk.transform_uvs(o, angle=90.0)
    check(
        "transform_uvs rotate 90 keeps square bbox",
        all(abs(a - b) < 1e-4 for a, b in zip(before, uv_bounds(o))),
        f"{uv_bounds(o)}",
    )

    # transform_uvs per_shell=True: each island flips about its OWN center, not one shared
    # pivot -- two disconnected squares must each keep their own center after flip_u.
    reset()

    def two_square_islands(name):
        bm = bmesh.new()
        uvl = bm.loops.layers.uv.new("UVMap")
        for n, (u0, v0, u1, v1) in enumerate(
            ((0.0, 0.0, 0.2, 0.2), (0.6, 0.6, 0.8, 0.8))
        ):
            x = n * 3.0
            verts = [
                bm.verts.new((x + dx, dy, 0.0))
                for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))
            ]
            face = bm.faces.new(verts)
            for loop, (lu, lv) in zip(
                face.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
            ):
                loop[uvl].uv = (lu, lv)
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        obj = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        return obj

    def island_centers(obj):
        from blendertk.uv_utils._uv_utils import UvUtils

        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uvl = bm.loops.layers.uv.active
        centers = sorted(
            tuple(round(c, 4) for c in UvUtils._island_bbox_center(isl, uvl))
            for isl in UvUtils._uv_islands(bm, uvl)
        )
        bm.free()
        return centers

    o = two_square_islands("PerShellFlip")
    btk.transform_uvs(o, flip_u=True, per_shell=True)
    check(
        "transform_uvs per_shell keeps each island's own center",
        island_centers(o) == [(0.1, 0.1), (0.7, 0.7)],
        f"{island_centers(o)}",
    )

    # transform_uvs per_shell=False (default) uses ONE shared pivot -- the same flip on the
    # same layout must move at least one island's center (they swap toward the combined center).
    o2 = two_square_islands("SharedPivotFlip")
    btk.transform_uvs(o2, flip_u=True, per_shell=False)
    check(
        "transform_uvs per_shell=False moves islands off their own centers",
        island_centers(o2) != [(0.1, 0.1), (0.7, 0.7)],
        f"{island_centers(o2)}",
    )

    # mirror_uvs preserve_position=True: the exact UV point set survives a mirror on an
    # asymmetric (trapezoid) single-face island -- only the assignment permutes, not the set.
    reset()

    def uv_point_set(obj):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uvl = bm.loops.layers.uv.active
        pts = sorted(
            (round(loop[uvl].uv.x, 4), round(loop[uvl].uv.y, 4))
            for f in bm.faces
            for loop in f.loops
        )
        bm.free()
        return pts

    bm = bmesh.new()
    uvl = bm.loops.layers.uv.new("UVMap")
    verts = [bm.verts.new((dx, dy, 0.0)) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
    face = bm.faces.new(verts)
    trapezoid = [(0.0, 0.0), (0.3, 0.0), (0.3, 0.2), (0.0, 0.1)]  # asymmetric quad
    for loop, uv in zip(face.loops, trapezoid):
        loop[uvl].uv = uv
    me = bpy.data.meshes.new("Trapezoid")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Trapezoid", me)
    bpy.context.collection.objects.link(o)
    o.select_set(True)
    bpy.context.view_layer.objects.active = o

    before = uv_point_set(o)
    btk.mirror_uvs(o, axis="u", per_shell=True, preserve_position=True)
    after = uv_point_set(o)
    check(
        "mirror_uvs preserve_position keeps the exact UV point set",
        before == after,
        f"{before} vs {after}",
    )

    btk.mirror_uvs(o, axis="u", per_shell=True, preserve_position=False)
    after_geo = uv_point_set(o)
    check(
        "mirror_uvs preserve_position=False (geometric flip) changes the point set",
        after_geo != before,
        f"{after_geo}",
    )

    # Bug: the mirror matched every loop against every loop, n x n, and Blender
    # ships no scipy, so the solve ran in pure Python (1.19 s for 1,600 loops,
    # measured). A symmetric island's points each have their mirror partner, so
    # they pair outright. Added: 2026-12-03
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8, size=1.0)
    grid = bpy.context.active_object
    before = uv_point_set(grid)
    _loops_before = [tuple(d.uv) for d in grid.data.uv_layers.active.data]
    _sizes = []
    _real = ptk.MathUtils.linear_sum_assignment

    def _spy(cost, *args, **kwargs):
        _sizes.append(len(cost))
        return _real(cost, *args, **kwargs)

    from unittest import mock

    with mock.patch.object(ptk.MathUtils, "linear_sum_assignment", side_effect=_spy):
        btk.mirror_uvs(grid, axis="u", per_shell=True, preserve_position=True)
    check(
        "mirror_uvs pairs a symmetric island without the full assignment",
        _sizes == [],
        f"cost matrices of {_sizes} rows",
    )
    check(
        "mirror_uvs keeps a symmetric island's footprint",
        uv_point_set(grid) == before,
        f"{uv_point_set(grid)[:4]} vs {before[:4]}",
    )
    # The island's distinct points are matched, so every loop of one point lands
    # on one point, its mirror (the CHANGELOG's claim, untested until now).
    _loops_after = [tuple(d.uv) for d in grid.data.uv_layers.active.data]
    _mid = sum(f(u for u, _ in _loops_before) for f in (min, max)) / 2.0
    _strays = [
        (round(u0, 4), round(v0, 4), round(u1, 4), round(v1, 4))
        for (u0, v0), (u1, v1) in zip(_loops_before, _loops_after)
        if abs(u1 - (2.0 * _mid - u0)) > 1e-6 or abs(v1 - v0) > 1e-6
    ]
    check(
        "mirror_uvs moves every loop of a UV point onto that point's mirror",
        len(_loops_after) == len(_loops_before) and not _strays,
        _strays[:4],
    )

    # mirror_uvs per_shell=False on a multi-island object: still preserves the combined
    # footprint across islands (no crash / no dropped points when grouping spans islands).
    reset()
    o = two_square_islands("MirrorTwoIslands")
    before = uv_point_set(o)
    btk.mirror_uvs(o, axis="u", per_shell=False, preserve_position=True)
    check(
        "mirror_uvs per_shell=False preserves the combined footprint across islands",
        uv_point_set(o) == before,
        f"{uv_point_set(o)} vs {before}",
    )

    # mirror_uvs axis="v" mirrors the other axis
    reset()
    o = two_square_islands("MirrorAxisV")
    before = uv_point_set(o)
    btk.mirror_uvs(o, axis="v", per_shell=True, preserve_position=True)
    check("mirror_uvs axis=v preserves the footprint too", uv_point_set(o) == before)

    # gather_to_udim: strays come back to the tile keeping their sub-tile position, inset
    # by the shared border margin; residents don't move. Mirror of mayatk's twin.
    margin = ptk.MathUtils.uv_tile_margin(4096)

    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    before = uv_bounds(o)
    btk.move_uvs(o, du=3.0, dv=2.0)
    moved = btk.gather_to_udim(o, udim=1001)
    check(
        "gather_to_udim pulls a stray island back, sub-tile position kept",
        moved == 1 and all(abs(a - b) < 1e-4 for a, b in zip(before, uv_bounds(o))),
        f"moved={moved} {before} -> {uv_bounds(o)}",
    )

    resident = uv_bounds(o)
    moved = btk.gather_to_udim(o, udim=1001)
    check(
        "gather_to_udim leaves a resident island alone",
        moved == 0 and all(abs(a - b) < 1e-4 for a, b in zip(resident, uv_bounds(o))),
        f"moved={moved} {uv_bounds(o)}",
    )

    btk.gather_to_udim(o, udim=1013)  # tile (2, 1)
    min_u, max_u, min_v, max_v = uv_bounds(o)
    check(
        "gather_to_udim targets an explicit UDIM",
        2.0 <= min_u and max_u <= 3.0 and 1.0 <= min_v and max_v <= 2.0,
        f"u {min_u:.3f}..{max_u:.3f} v {min_v:.3f}..{max_v:.3f}",
    )

    # An island overhanging the tile is pulled in to the PADDED border, not the border.
    # Half-scale first: an island spanning the tile exactly is oversize for the inset
    # tile and gets centered instead (see fit_into_tile), which is a different rule.
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    btk.scale_uvs(o, su=0.5, sv=0.5)
    b = uv_bounds(o)
    btk.move_uvs(o, du=1.0 - b[1] + 0.05, dv=1.0 - b[3] + 0.05)  # overhang top-right
    btk.gather_to_udim(o, udim=1001)
    min_u, max_u, min_v, max_v = uv_bounds(o)
    check(
        "gather_to_udim clamps to the padded tile border",
        abs(max_u - (1.0 - margin)) < 1e-5 and abs(max_v - (1.0 - margin)) < 1e-5,
        f"max_u={max_u:.6f} max_v={max_v:.6f} margin={margin:.6f}",
    )

    # No explicit UDIM -> the tile most islands already occupy wins; the majority stays put.
    reset()
    residents = []
    for _ in range(2):
        bpy.ops.mesh.primitive_plane_add()
        r = bpy.context.active_object
        btk.move_uvs(r, du=1.0)  # tile (1, 0)
        residents.append(r)
    bpy.ops.mesh.primitive_plane_add()
    stray = bpy.context.active_object
    btk.move_uvs(stray, du=4.0, dv=3.0)
    resident_before = [uv_bounds(r) for r in residents]
    moved = btk.gather_to_udim(residents + [stray])
    min_u, max_u, min_v, max_v = uv_bounds(stray)
    check(
        "gather_to_udim votes for the majority tile",
        moved == 1
        and 1.0 <= min_u
        and max_u <= 2.0
        and max_v <= 1.0
        and all(
            abs(a - b) < 1e-4
            for before_r, r in zip(resident_before, residents)
            for a, b in zip(before_r, uv_bounds(r))
        ),
        f"moved={moved} stray u {min_u:.3f}..{max_u:.3f} v {min_v:.3f}..{max_v:.3f}",
    )

    check(
        "gather_to_udim on an empty selection -> None", btk.gather_to_udim([]) is None
    )

    # A partial selection moves the WHOLE island, never a fragment of it (the Maya twin
    # had to opt into `whole_shells=True` for this; here `_target_islands` gives it).
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4)
    o = bpy.context.active_object
    btk.move_uvs(o, du=3.0, dv=2.0)
    before = uv_bounds(o)
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    o.data.polygons[0].select = True  # one face of a single-island grid
    bpy.ops.object.mode_set(mode="EDIT")
    btk.gather_to_udim(o, udim=1001)
    bpy.ops.object.mode_set(mode="OBJECT")
    after = uv_bounds(o)
    check(
        "gather_to_udim moves the whole island from a partial selection",
        abs((after[1] - after[0]) - (before[1] - before[0])) < 1e-4
        and abs((after[3] - after[2]) - (before[3] - before[2])) < 1e-4,
        f"extent {before[1] - before[0]:.3f} -> {after[1] - after[0]:.3f}",
    )

    # pin_uvs: object mode pins all; unpin clears
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object

    def pin_count(obj):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uvl = bm.loops.layers.uv.active
        n = sum(1 for f in bm.faces for loop in f.loops if loop[uvl].pin_uv)
        bm.free()
        return n

    btk.pin_uvs(o, pin=True, selected_only=False)
    check("pin_uvs pins all loops", pin_count(o) == 4, f"pinned={pin_count(o)}")
    btk.pin_uvs(o, pin=False, selected_only=False)
    check("pin_uvs unpins", pin_count(o) == 0, f"pinned={pin_count(o)}")

    # texel density: default plane = 2x2 world (area 4), UV 0..1 (area 1)
    # -> density = sqrt(1/4) * map = map/2; on a unit-scaled plane of size 1 it equals map.
    reset()
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    o = bpy.context.active_object
    d = btk.get_texel_density(o, 1024)
    check(
        "get_texel_density unit plane == map size", abs(d - 1024.0) < 1e-3, f"d={d:.3f}"
    )
    btk.set_texel_density(o, density=512.0, map_size=1024)
    d2 = btk.get_texel_density(o, 1024)
    check("set_texel_density rescales to target", abs(d2 - 512.0) < 1e-3, f"d={d2:.3f}")
    # bbox center preserved by the scale
    b = uv_bounds(o)
    center = ((b[0] + b[1]) / 2.0, (b[2] + b[3]) / 2.0)
    check(
        "set_texel_density scales about the UV bbox center",
        abs(center[0] - 0.5) < 1e-4 and abs(center[1] - 0.5) < 1e-4,
        f"center={center}",
    )
    check("get_texel_density empty -> 0", btk.get_texel_density([], 1024) == 0)
    # reads must not create a UV layer on a layerless mesh
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    while o.data.uv_layers:
        o.data.uv_layers.remove(o.data.uv_layers[0])
    check(
        "get_texel_density layerless -> 0, creates no layer",
        btk.get_texel_density(o, 1024) == 0 and len(o.data.uv_layers) == 0,
        f"layers={len(o.data.uv_layers)}",
    )

    # ---- cmb009 Pre-Scale "Preserve 3D" mechanism (Pack UVs tool) -- added 2026-07-11 ----
    # The tentacle Blender "Pack UVs" tool's Pre-Scale=Preserve 3D runs
    # bpy.ops.uv.average_islands_scale() before pack_islands. Verify that op genuinely equalizes
    # texel density (grows an under-scaled island toward its equal-3D-area neighbor), i.e. it is
    # NOT a no-op — two disjoint unit quads (same 3D area) with islands seeded at different UV
    # scales must end at ~equal UV area.
    reset()
    m = bpy.data.meshes.new("TwoIsl")
    m.from_pydata(
        [
            (0, 0, 0),
            (1, 0, 0),
            (1, 1, 0),
            (0, 1, 0),
            (2, 0, 0),
            (3, 0, 0),
            (3, 1, 0),
            (2, 1, 0),
        ],
        [],
        [(0, 1, 2, 3), (4, 5, 6, 7)],
    )
    m.update()
    m.uv_layers.new(name="UVMap")
    o = bpy.data.objects.new("TwoIsl", m)
    bpy.context.collection.objects.link(o)
    bpy.context.view_layer.objects.active = o
    o.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(m)
    bm.faces.ensure_lookup_table()
    uvl = bm.loops.layers.uv.active
    for k, loop in enumerate(bm.faces[0].loops):  # island A: full unit square
        loop[uvl].uv = [(0, 0), (1, 0), (1, 1), (0, 1)][k]
    for k, loop in enumerate(bm.faces[1].loops):  # island B: half-scale (under-dense)
        loop[uvl].uv = [(0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)][k]
    bmesh.update_edit_mesh(m)

    def face_uv_area(fi):
        b = bmesh.from_edit_mesh(m)
        b.faces.ensure_lookup_table()
        u = b.loops.layers.uv.active
        us = [lp[u].uv.x for lp in b.faces[fi].loops]
        vs = [lp[u].uv.y for lp in b.faces[fi].loops]
        return (max(us) - min(us)) * (max(vs) - min(vs))

    b_before = face_uv_area(1)
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.average_islands_scale()
    a_after, b_after = face_uv_area(0), face_uv_area(1)
    check(
        "average_islands_scale grows the under-scaled island (Preserve-3D is not a no-op)",
        b_after > b_before + 1e-6,
        f"islandB area {b_before:.3f}->{b_after:.3f}",
    )
    check(
        "average_islands_scale equalizes two equal-3D-area islands to ~equal UV area",
        abs(a_after - b_after) < 0.05,
        f"A={a_after:.3f} B={b_after:.3f}",
    )
    bpy.ops.object.mode_set(mode="OBJECT")

    # ---- shell_xform Align / Orient / Gather / Randomize ops (Phase 1c, 2026-07-11) --------
    # Every op was probed live in Blender 5.1 before building; these lock in the behavior so a
    # future regression is caught headlessly.
    import math as _math
    import mathutils as _mu

    def one_quad(uvs, name="Q"):
        """A single selected+active quad whose 4 loop UVs are ``uvs`` (object mode)."""
        b = bmesh.new()
        u = b.loops.layers.uv.new("UVMap")
        vv = [b.verts.new((dx, dy, 0.0)) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
        fc = b.faces.new(vv)
        for loop, uv in zip(fc.loops, uvs):
            loop[u].uv = uv
        me = bpy.data.meshes.new(name)
        b.to_mesh(me)
        b.free()
        obj = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        return obj

    def all_us(obj):
        b = bmesh.new()
        b.from_mesh(obj.data)
        u = b.loops.layers.uv.active
        r = [lp[u].uv.x for f in b.faces for lp in f.loops]
        b.free()
        return r

    def all_vs(obj):
        b = bmesh.new()
        b.from_mesh(obj.data)
        u = b.loops.layers.uv.active
        r = [lp[u].uv.y for f in b.faces for lp in f.loops]
        b.free()
        return r

    def rotate_uv_map(obj, deg):
        """Rotate an object's whole UV map ``deg`` degrees about its centroid — synthesizes a
        mis-oriented shell for the Orient tests."""
        b = bmesh.new()
        b.from_mesh(obj.data)
        u = b.loops.layers.uv.active
        loops = [lp for f in b.faces for lp in f.loops]
        cu = sum(lp[u].uv.x for lp in loops) / len(loops)
        cv = sum(lp[u].uv.y for lp in loops) / len(loops)
        rot = _mu.Matrix.Rotation(_math.radians(deg), 2)
        for lp in loops:
            d = rot @ (lp[u].uv - _mu.Vector((cu, cv)))
            lp[u].uv = (cu + d.x, cv + d.y)
        b.to_mesh(obj.data)
        b.free()

    # align_uvs min / max / avg (object mode = whole map). U loops of this quad = [.2,.6,.6,.2].
    reset()
    o = one_quad([(0.2, 0.5), (0.6, 0.5), (0.6, 0.9), (0.2, 0.9)])
    btk.align_uvs(o, axis="u", mode="min")
    check(
        "align_uvs u min -> all U == 0.2",
        all(abs(u - 0.2) < 1e-5 for u in all_us(o)),
        f"{set(round(u, 3) for u in all_us(o))}",
    )
    reset()
    o = one_quad([(0.2, 0.5), (0.6, 0.5), (0.6, 0.9), (0.2, 0.9)])
    btk.align_uvs(o, axis="u", mode="max")
    check(
        "align_uvs u max -> all U == 0.6", all(abs(u - 0.6) < 1e-5 for u in all_us(o))
    )
    reset()
    o = one_quad([(0.2, 0.5), (0.6, 0.5), (0.6, 0.9), (0.2, 0.9)])
    btk.align_uvs(o, axis="u", mode="avg")
    check(
        "align_uvs u avg -> all U == arithmetic mean 0.4 (Maya avgU, not bbox center)",
        all(abs(u - 0.4) < 1e-5 for u in all_us(o)),
        f"{set(round(u, 3) for u in all_us(o))}",
    )
    reset()
    o = one_quad([(0.5, 0.2), (0.5, 0.6), (0.9, 0.6), (0.9, 0.2)])
    btk.align_uvs(o, axis="v", mode="max")
    check(
        "align_uvs v max -> all V == 0.6", all(abs(v - 0.6) < 1e-5 for v in all_vs(o))
    )

    # align_uvs linear: a zig-zag row becomes collinear (max cross-product ~ 0)
    reset()
    o = one_quad([(0.0, 0.0), (0.4, 0.3), (0.8, 0.0), (1.2, -0.3)])
    btk.align_uvs(o, mode="linear")
    pts = list(zip(all_us(o), all_vs(o)))
    x0, y0 = pts[0]
    xn, yn = pts[-1]
    bx, by = xn - x0, yn - y0
    maxcross = max(abs((x - x0) * by - (y - y0) * bx) for x, y in pts)
    check(
        "align_uvs linear -> selected UVs collinear",
        maxcross < 1e-5,
        f"maxcross={maxcross:.2e}",
    )

    # align_uvs edit-mode selection scoping: ONLY the selected island collapses, the other is
    # untouched (Maya aligns the selected UVs, not the whole map).
    reset()
    o = two_square_islands(
        "AlignPartial"
    )  # island A center (0.1,0.1), island B center (0.7,0.7)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.scene.tool_settings.use_uv_select_sync = True
    bpy.ops.mesh.select_all(action="DESELECT")
    bm = bmesh.from_edit_mesh(o.data)
    bm.faces.ensure_lookup_table()
    for v in bm.faces[0].verts:
        v.select = True
    bm.select_flush(True)
    bmesh.update_edit_mesh(o.data)
    btk.align_uvs(o, axis="u", mode="min")
    bpy.ops.object.mode_set(mode="OBJECT")
    centers = island_centers(o)
    check(
        "align_uvs edit-mode aligns only the selected island (B untouched, A moved)",
        (0.7, 0.7) in centers and (0.1, 0.1) not in centers,
        f"{centers}",
    )

    # gather_uv_shells: two shells in tiles (0,0) and (1,1) both return to the 0-1 tile
    reset()
    bm = bmesh.new()
    uvl = bm.loops.layers.uv.new("UVMap")
    for n, (u0, v0, u1, v1) in enumerate(((0.1, 0.1, 0.4, 0.4), (1.2, 1.1, 1.5, 1.5))):
        x = n * 3.0
        vv = [
            bm.verts.new((x + dx, dy, 0.0))
            for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))
        ]
        fc = bm.faces.new(vv)
        for loop, (lu, lv) in zip(fc.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
            loop[uvl].uv = (lu, lv)
    me = bpy.data.meshes.new("Gather")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Gather", me)
    bpy.context.collection.objects.link(o)
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    moved = btk.gather_uv_shells(o)
    cs = island_centers(o)
    check(
        "gather_uv_shells pulls both shells into the 0-1 tile",
        moved == 1 and all(0 <= c[0] < 1 and 0 <= c[1] < 1 for c in cs),
        f"moved={moved} centers={cs}",
    )

    # orient_uv_shells AUTO: a 30deg-rotated 0.4x0.2 shell is re-squared (bbox aspect -> ~2.0)
    reset()
    o = one_quad([(0.0, 0.0), (0.4, 0.0), (0.4, 0.2), (0.0, 0.2)])
    rotate_uv_map(o, 30)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.scene.tool_settings.use_uv_select_sync = True
    bpy.ops.mesh.select_all(action="SELECT")
    ran = btk.orient_uv_shells(o)
    bpy.ops.object.mode_set(mode="OBJECT")
    us, vs = all_us(o), all_vs(o)
    aspect = (max(us) - min(us)) / (max(vs) - min(vs))
    check(
        "orient_uv_shells AUTO re-squares a rotated shell",
        ran == 1 and aspect > 1.7,
        f"ran={ran} aspect={aspect:.2f}",
    )

    # orient_uv_shells(to_edge=True): EDGE method orients the shell to a selected UV edge, so the
    # rotated shell snaps back axis-aligned — bbox aspect leaves the rotated ~1.2 for an extreme
    # (~2.0 or ~0.5 depending which edge is picked, so accept either).
    reset()
    o = one_quad([(0.0, 0.0), (0.4, 0.0), (0.4, 0.2), (0.0, 0.2)])
    rotate_uv_map(o, 30)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.scene.tool_settings.use_uv_select_sync = True
    bpy.ops.mesh.select_mode(type="EDGE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bm = bmesh.from_edit_mesh(o.data)
    bm.edges.ensure_lookup_table()
    bm.edges[0].select = True
    bmesh.update_edit_mesh(o.data)
    ran_e = btk.orient_uv_shells(o, to_edge=True)
    bpy.ops.object.mode_set(mode="OBJECT")
    us, vs = all_us(o), all_vs(o)
    aspect_e = (max(us) - min(us)) / (max(vs) - min(vs))
    check(
        "orient_uv_shells(to_edge) orients the shell to its selected edge (axis-aligned)",
        ran_e == 1 and (aspect_e > 1.7 or aspect_e < 0.6),
        f"ran={ran_e} aspect={aspect_e:.2f}",
    )

    # orient_uv_shells needs EDIT mode: object mode is a no-op (returns 0)
    reset()
    o = one_quad([(0.0, 0.0), (0.4, 0.0), (0.4, 0.2), (0.0, 0.2)])
    check("orient_uv_shells in object mode -> no-op (0)", btk.orient_uv_shells(o) == 0)

    # randomize_uv_shells: seeded => deterministic; a per-shell offset is actually applied
    def rand_center(seed):
        reset()
        oo = one_quad([(0.1, 0.1), (0.4, 0.1), (0.4, 0.4), (0.1, 0.4)])
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.context.scene.tool_settings.use_uv_select_sync = True
        bpy.ops.mesh.select_all(action="SELECT")
        btk.randomize_uv_shells(oo, seed=seed)
        bpy.ops.object.mode_set(mode="OBJECT")
        uu, vv = all_us(oo), all_vs(oo)
        return sum(uu) / len(uu), sum(vv) / len(vv)

    c1, c2, c3 = rand_center(7), rand_center(7), rand_center(99)
    check(
        "randomize_uv_shells seeded is deterministic (same seed twice)",
        abs(c1[0] - c2[0]) < 1e-6 and abs(c1[1] - c2[1]) < 1e-6,
        f"{c1} == {c2}",
    )
    check(
        "randomize_uv_shells applies an offset that varies by seed",
        (abs(c1[0] - 0.25) + abs(c1[1] - 0.25)) > 1e-4 and c1 != c3,
        f"seed7={tuple(round(x, 3) for x in c1)} seed99={tuple(round(x, 3) for x in c3)}",
    )

    # ---------------------------------------------------------------- transfer_uvs
    reset()
    bpy.ops.mesh.primitive_cube_add()
    src = bpy.context.active_object
    src.name = "xfer_src"
    btk.move_uvs(src, du=0.3)
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    dst = bpy.context.active_object
    dst.name = "xfer_dst"
    btk.UvUtils.transfer_uvs(src, dst, match_by_similarity=False)
    check(
        "transfer_uvs copies UVs exactly when topology matches",
        abs(uv_bounds(dst)[0] - uv_bounds(src)[0]) < 1e-5,
        f"src minu={uv_bounds(src)[0]:.3f} dst minu={uv_bounds(dst)[0]:.3f}",
    )

    # ---------------------------------------------------------- _fit_uvs_to_tile
    reset()
    bpy.ops.mesh.primitive_cube_add()
    big = bpy.context.active_object
    btk.scale_uvs(big, su=1.8, sv=1.8)
    check("fit precondition: UVs overrun the tile", uv_bounds(big)[1] > 1.0)
    btk.UvUtils._fit_uvs_to_tile(big)
    b = uv_bounds(big)
    check(
        "_fit_uvs_to_tile scales UVs back inside 0-1",
        b[0] >= -1e-4 and b[1] <= 1.0001 and b[2] >= -1e-4 and b[3] <= 1.0001,
        f"bounds={tuple(round(x, 3) for x in b)}",
    )

    # ------------------------------------------------------------------ auto_unwrap
    from blendertk.uv_utils import _auto_unwrap

    def stub_engine(obj_in, engine_key, **params):
        """Stand in for Ministry of Flat / BFF: shift every UV by a known amount."""
        obj_out = obj_in.replace(".obj", "_out.obj")
        with (
            open(obj_in, encoding="utf-8") as f_in,
            open(obj_out, "w", encoding="utf-8") as f_out,
        ):
            for line in f_in:
                if line.startswith("vt "):
                    _, u, v = line.split()[:3]
                    line = f"vt {float(u) + 0.25:.6f} {float(v):.6f}" + chr(10)
                f_out.write(line)
        stub_engine.seen = dict(engine=engine_key, params=params)
        return obj_out

    _auto_unwrap._AutoUnwrapInternal._engine_unwrap = staticmethod(stub_engine)
    _auto_unwrap._AutoUnwrapInternal._check_engine = staticmethod(
        lambda key: "stub.exe"
    )

    reset()
    bpy.ops.mesh.primitive_cube_add()
    target = bpy.context.active_object
    target.name = "auto_cube"
    before = uv_bounds(target)
    result = btk.UvUtils.auto_unwrap(target, method="hard", pack=False)
    check(
        "auto_unwrap applies the engine's UVs to the original",
        bool(result) and abs(uv_bounds(target)[0] - (before[0] + 0.25)) < 1e-4,
        f"{before[0]:.3f} -> {uv_bounds(target)[0]:.3f} failed={result.failed}",
    )
    check(
        "auto_unwrap 'hard' selects Ministry of Flat",
        stub_engine.seen["engine"] == "mof",
    )
    check(
        "auto_unwrap forwards map_size as the MoF resolution",
        stub_engine.seen["params"].get("resolution") == 4096,
        str(stub_engine.seen["params"]),
    )
    check(
        "auto_unwrap leaves no imported objects behind",
        len([o for o in bpy.data.objects]) == 1,
        f"objects={[o.name for o in bpy.data.objects]}",
    )
    check(
        "auto_unwrap preserves topology (no triangulation)",
        len(target.data.polygons) == 6,
        f"faces={len(target.data.polygons)}",
    )

    reset()
    bpy.ops.mesh.primitive_uv_sphere_add()
    organic = bpy.context.active_object
    btk.UvUtils.auto_unwrap(organic, method="organic", pack=False)
    check("auto_unwrap 'organic' selects BFF", stub_engine.seen["engine"] == "bff")

    # engine missing -> raises before the scene is touched
    def missing(_key):
        raise FileNotFoundError("Ministry of Flat not found: https://example/download")

    _auto_unwrap._AutoUnwrapInternal._check_engine = staticmethod(missing)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    untouched = bpy.context.active_object
    pristine = uv_bounds(untouched)
    raised = ""
    try:
        btk.UvUtils.auto_unwrap(untouched, method="hard")
    except FileNotFoundError as err:
        raised = str(err)
    check(
        "auto_unwrap raises with a download URL when the engine is missing",
        "https://" in raised and uv_bounds(untouched) == pristine,
        raised[:60],
    )

    # per-object failure is isolated and rolled back
    def flaky(obj_in, engine_key, **params):
        verts = sum(
            1 for line in open(obj_in, encoding="utf-8") if line.startswith("v ")
        )
        if verts > 8:
            raise RuntimeError("engine exploded")
        return stub_engine(obj_in, engine_key, **params)

    _auto_unwrap._AutoUnwrapInternal._engine_unwrap = staticmethod(flaky)
    _auto_unwrap._AutoUnwrapInternal._check_engine = staticmethod(
        lambda key: "stub.exe"
    )
    reset()
    bpy.ops.mesh.primitive_cube_add()
    good = bpy.context.active_object
    good.name = "good_cube"
    bpy.ops.mesh.primitive_uv_sphere_add(location=(5, 0, 0))
    doomed = bpy.context.active_object
    doomed.name = "doomed_sphere"
    doomed_before = uv_bounds(doomed)
    res = btk.UvUtils.auto_unwrap([good, doomed], method="hard", pack=False)
    check(
        "auto_unwrap isolates a per-object failure",
        len(res.succeeded) == 1 and len(res.failed) == 1,
        f"ok={res.succeeded} failed={[f[0] for f in res.failed]}",
    )
    check(
        "auto_unwrap restores the failed mesh's UVs",
        all(abs(a - b) < 1e-4 for a, b in zip(uv_bounds(doomed), doomed_before)),
        f"{tuple(round(x, 3) for x in doomed_before)} -> {tuple(round(x, 3) for x in uv_bounds(doomed))}",
    )

    # ---- export_uv_layout: the wire format the Maya lightmap round trip rides on.
    # Blender owns the whole lightmap job and hands the finished layout back, so this
    # payload IS the guarantee that Maya's meshes sample the bake through the right UVs.
    import array
    import base64

    from blendertk.uv_utils._uv_utils import UvUtils as _UvUtils

    reset()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    _UvUtils.create_lightmap_uvs([cube], quiet=True)
    lm = _UvUtils.find_lightmap_uv_set(cube)
    check("export: cube has a lightmap set", bool(lm), str(lm))

    payload = _UvUtils.export_uv_layout([cube])
    entry = payload.get(cube.name, {})
    check("export: keyed by object name", bool(entry), str(list(payload)))
    check(
        "export: carries a topology fingerprint",
        entry.get("poly_counts") == [len(p.vertices) for p in cube.data.polygons]
        and entry.get("num_verts") == len(cube.data.vertices),
        f"{entry.get('num_verts')} verts",
    )

    buf = array.array("f")
    buf.frombytes(base64.b64decode(entry["uvs"]))
    loops = len(cube.data.uv_layers[lm].data)
    check(
        "export: two float32 per LOOP, not per vertex",
        len(buf) == loops * 2,
        f"{len(buf)} floats vs {loops} loops",
    )

    src = [0.0] * (loops * 2)
    cube.data.uv_layers[lm].data.foreach_get("uv", src)
    check(
        "export: values survive the encode exactly",
        all(abs(a - b) < 1e-6 for a, b in zip(buf, src)),
        f"max {max((abs(a - b) for a, b in zip(buf, src)), default=0):.3g}",
    )

    check(
        "export: skips a mesh with no such set",
        _UvUtils.export_uv_layout([cube], uv_set="no_such_set") == {},
    )

    # ---- create_lightmap_uvs reuses a bakeable layout, as mayatk's twin does.
    # Regenerating it on every bake replaced an artist's layout -- and, through the
    # Maya bridge (which writes the baked layout back), the Maya scene's own lightmap
    # set -- with a Smart UV Project one each time.
    from blendertk.core_utils.diagnostics.uv_diag import UvDiagnostics

    check(
        "lightmap: Diagnostics.find_lightmap_uv_set answers mayatk's call",
        btk.Diagnostics.find_lightmap_uv_set(cube) == lm,
        str(lm),
    )
    layer = cube.data.uv_layers[lm]
    kept = [0.0] * (loops * 2)
    layer.data.foreach_get("uv", kept)
    shrunk = [v * 0.5 for v in kept]  # still clean, recognisably not smart_project's
    layer.data.foreach_set("uv", shrunk)
    check(
        "lightmap: a clean layout is bakeable",
        UvDiagnostics.is_bakeable_lightmap(cube, lm),
    )
    _UvUtils.create_lightmap_uvs([cube], quiet=True)
    now = [0.0] * (loops * 2)
    layer.data.foreach_get("uv", now)
    check(
        "lightmap: a bakeable layout is reused, not regenerated",
        all(abs(a - b) < 1e-6 for a, b in zip(now, shrunk)),
        f"max {max((abs(a - b) for a, b in zip(now, shrunk)), default=0):.3g}",
    )
    _UvUtils.create_lightmap_uvs([cube], quiet=True, force=True)
    # Edit mode rebuilds the layer: a reference held across an unwrap goes stale.
    layer = cube.data.uv_layers[lm]
    layer.data.foreach_get("uv", now)
    check(
        "lightmap: force regenerates it",
        any(abs(a - b) > 1e-3 for a, b in zip(now, shrunk)),
    )
    layer.data.foreach_set("uv", [0.25] * (loops * 2))  # every face on one point
    check(
        "lightmap: a collapsed layout is not bakeable",
        not UvDiagnostics.is_bakeable_lightmap(cube, lm),
    )
    stacked = [v * 0.5 for v in kept]
    for i in range(0, loops, 4):  # every face laid over the first face's UVs
        stacked[i * 2 : i * 2 + 8] = stacked[0:8]
    layer.data.foreach_set("uv", stacked)
    check(
        "lightmap: stacked faces are not bakeable",
        not UvDiagnostics.is_bakeable_lightmap(cube, lm),
    )
    _UvUtils.create_lightmap_uvs([cube], quiet=True)
    check(
        "lightmap: an unbakeable layout is regenerated",
        UvDiagnostics.is_bakeable_lightmap(cube, lm),
    )

    # ---- lightmaps v3 (2026-11-07): every map is read through the second UV
    # map, so a lightmap layer elsewhere was refused at publish by a fix naming
    # create_lightmap_uvs (mirror of mayatk's). Blender offers no move -- the
    # UV Maps panel has add and remove alone, and the API no method (measured
    # 5.1.2) -- so reorder_uv_sets rebuilds the layers behind the slot, each
    # one's UVs, name and render flag kept.
    me = cube.data
    first = me.uv_layers[0].name
    me.uv_layers.new(name="filler")
    _UvUtils.reorder_uv_sets(cube, [first, "filler", lm])
    check(
        "lightmap: reorder_uv_sets puts the layers in the order given",
        [layer.name for layer in me.uv_layers] == [first, "filler", lm],
        [layer.name for layer in me.uv_layers],
    )
    before = [0.0] * (loops * 2)
    me.uv_layers[lm].data.foreach_get("uv", before)
    render = next(layer.name for layer in me.uv_layers if layer.active_render)
    _UvUtils.create_lightmap_uvs([cube], quiet=True)
    after = [0.0] * (loops * 2)
    me.uv_layers[lm].data.foreach_get("uv", after)
    check(
        "lightmap: a reused layer moves to the second UV map, its UVs kept",
        [layer.name for layer in me.uv_layers] == [first, lm, "filler"]
        and all(abs(a - b) < 1e-6 for a, b in zip(after, before))
        and me.uv_layers.active.name == lm
        and next(layer.name for layer in me.uv_layers if layer.active_render) == render,
        [layer.name for layer in me.uv_layers],
    )
    try:
        _UvUtils.reorder_uv_sets(cube, [first, lm])
        refused = False
    except ValueError:
        refused = True
    check("lightmap: an order naming other layers is refused, as mayatk's", refused)
    bpy.ops.mesh.primitive_cube_add()
    detailed = bpy.context.object
    detailed.data.uv_layers.new(name="Detail")
    _UvUtils.create_lightmap_uvs([detailed], quiet=True)
    check(
        "lightmap: a new layer lands on the second UV map, the others after it",
        [layer.name for layer in detailed.data.uv_layers] == ["UVMap", "Lightmap", "Detail"],
        [layer.name for layer in detailed.data.uv_layers],
    )

    # ---- a mesh whose unwrap fails is skipped and the batch goes on, the mesh
    # holding no layer made for it (mirror of mayatk's: rejections are per
    # object). Bugs: the layers made for it stayed, the lightmap one empty
    # under the lightmap's name, where the next bake and every export read it;
    # and the call raised, so every mesh after it went without lightmap UVs.
    # Fixed: 2026-12-03. The unwrap's own entry stands in for any failure past
    # the layers' creation (bpy.ops cannot be patched: each access builds a new
    # operator object).
    from unittest import mock
    from blendertk.core_utils._core_utils import CoreUtils as _CoreUtils

    bpy.ops.mesh.primitive_cube_add()
    refused = bpy.context.object
    while refused.data.uv_layers:  # no layers: the base one is made too
        refused.data.uv_layers.remove(refused.data.uv_layers[0])
    bpy.ops.mesh.primitive_cube_add(location=(4.0, 0.0, 0.0))
    unwrapped = bpy.context.object
    _real_override = _CoreUtils.visible_override

    def _refuse_one(obj):
        if obj == refused:
            raise RuntimeError("refused")
        return _real_override(obj)

    _skipped = []
    with mock.patch.object(
        _CoreUtils, "visible_override", side_effect=_refuse_one
    ), mock.patch.object(
        _UvUtils.logger,
        "warning",
        side_effect=lambda msg, *a, **k: _skipped.append(str(msg)),
    ):
        try:
            _done = _UvUtils.create_lightmap_uvs([refused, unwrapped], quiet=True)
        except RuntimeError as error:
            _done = f"raised {error}"
    check(
        "lightmap: a failed unwrap skips its mesh alone and keeps no layer made for it",
        _done == [unwrapped.name]
        and len(refused.data.uv_layers) == 0
        and _UvUtils.find_lightmap_uv_set(unwrapped) is not None
        and any(f"{refused.name}: skipped (refused)" in w for w in _skipped),
        f"{_done} | {[layer.name for layer in refused.data.uv_layers]} | {_skipped}",
    )
    for _obj in (refused, unwrapped):
        bpy.data.objects.remove(_obj, do_unlink=True)

    # ---- the UV reads behind every lightmap bake take bpy's float32 path. A
    # float64 buffer makes foreach_get convert per element -- measured 3-4x
    # slower on 'uv' / 'co' (Blender 5.1), three passes per bake over every mesh.
    # A recording double around the real mesh sees each buffer's dtype.
    import numpy as np

    class _Seen:
        """A bpy collection whose foreach_get records the buffer's dtype."""

        def __init__(self, real, seen):
            self._real, self._seen = real, seen

        def __len__(self):
            return len(self._real)

        def foreach_get(self, attr, buf):
            self._seen[attr] = buf.dtype
            self._real.foreach_get(attr, buf)

    class _SeenLayer:
        def __init__(self, real, seen):
            self.data = _Seen(real.data, seen)

    class _SeenLayers:
        def __init__(self, real, seen):
            self._real, self._seen = real, seen

        def __len__(self):
            return len(self._real)

        def get(self, name):
            layer = self._real.get(name)
            return None if layer is None else _SeenLayer(layer, self._seen)

        @property
        def active(self):
            return _SeenLayer(self._real.active, self._seen)

    class _SeenMesh:
        def __init__(self, real, seen):
            self._real = real
            self.uv_layers = _SeenLayers(real.uv_layers, seen)
            self.loop_triangles = _Seen(real.loop_triangles, seen)
            self.vertices = _Seen(real.vertices, seen)
            self.loops, self.polygons = real.loops, real.polygons

        def calc_loop_triangles(self):
            self._real.calc_loop_triangles()

    seen = {}
    seen_cube = type(
        "_SeenObj", (), {"data": _SeenMesh(cube.data, seen), "matrix_world": cube.matrix_world}
    )()
    tris = _UvUtils.get_uv_triangles(seen_cube, lm)
    check(
        "get_uv_triangles: reads the UVs through a float32 buffer",
        seen.get("uv") == np.float32,
        str(seen),
    )
    want = _UvUtils.get_uv_triangles(cube, lm)
    check(
        "get_uv_triangles: the same float64 triangles either way",
        tris.dtype == np.float64 and tris.shape == want.shape and (tris == want).all(),
        f"{tris.dtype} {tris.shape} vs {want.shape}",
    )
    seen.clear()
    check(
        "is_bakeable_lightmap: reads positions and UVs through float32 buffers",
        _UvUtils._is_bakeable_lightmap(seen_cube, lm)
        and seen.get("co") == np.float32
        and seen.get("uv") == np.float32,
        str(seen),
    )

    # ---- apply_uv_layout: the receiving half (mirror of mtk.UvUtils.apply_uv_layout).
    # What export_uv_layout reads off one mesh replays onto another of the same
    # topology loop for loop -- how a texture transfer hands a target its source's
    # lightmap UVs -- and never onto another topology.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    donor = bpy.context.object
    donor.name = "layoutDonor"
    _UvUtils.create_lightmap_uvs([donor], quiet=True)
    donor_lm = _UvUtils.find_lightmap_uv_set(donor)
    bpy.ops.mesh.primitive_cube_add()
    twin_cube = bpy.context.object
    twin_cube.name = "layoutTwin"
    sent = _UvUtils.export_uv_layout([donor], uv_set=donor_lm)[donor.name]
    applied = _UvUtils.apply_uv_layout({twin_cube.name: sent}, quiet=True)
    check(
        "apply: writes the layout onto a twin, as the lightmap layer",
        applied == {twin_cube.name: donor_lm}
        and _UvUtils.find_lightmap_uv_set(twin_cube) == donor_lm,
        str(applied),
    )
    want = [0.0] * (len(donor.data.loops) * 2)
    donor.data.uv_layers[donor_lm].data.foreach_get("uv", want)
    got = [0.0] * (len(twin_cube.data.loops) * 2)
    if donor_lm in twin_cube.data.uv_layers:
        twin_cube.data.uv_layers[donor_lm].data.foreach_get("uv", got)
    check(
        "apply: loop for loop",
        all(abs(x - y) < 1e-6 for x, y in zip(got, want)),
        f"max {max((abs(x - y) for x, y in zip(got, want)), default=0):.3g}",
    )
    bpy.ops.mesh.primitive_uv_sphere_add()
    sphere = bpy.context.object
    sphere_layers = [uv.name for uv in sphere.data.uv_layers]
    check(
        "apply: rejects a layout from another topology",
        _UvUtils.apply_uv_layout({sphere.name: sent}, quiet=True) == {}
        and [uv.name for uv in sphere.data.uv_layers] == sphere_layers,
    )

    # ---- the operations tentacle's composed UV panel calls (slots/uv.py) ----
    import inspect as _inspect

    from blendertk.uv_utils._uv_utils import UvUtils as _Uv

    def _panel_cube(name, location=(0.0, 0.0, 0.0)):
        bpy.ops.mesh.primitive_cube_add(location=location)
        obj = bpy.context.active_object
        obj.name = name
        return obj

    def _seams(obj):
        return sum(1 for e in obj.data.edges if e.use_seam)

    def _pins(obj):
        return sum(1 for loop in obj.data.uv_layers.active.data if loop.pin_uv)

    reset()
    empties = {
        op.__name__: op()
        for op in (
            _Uv.cut_uvs, _Uv.sew_uvs, _Uv.cut_hard_edges, _Uv.pin_uvs, _Uv.stack_uv_shells,
            _Uv.unfold_uvs, _Uv.auto_project, _Uv.unwrap_cylinder, _Uv.pack_uvs,
        )
    }
    check(
        "panel ops: nothing selected -> []",
        all(v == [] for v in empties.values()),
        str(empties),
    )
    params = _inspect.signature(_Uv.pack_uvs).parameters
    check(
        "PACK_ENGINES names pack_uvs parameters",
        all(o in params for opts in _Uv.PACK_ENGINES.values() for o in opts),
    )

    # pack_uvs: into the UDIM tile, then the coverage
    reset()
    o = _panel_cube("PackMe")
    packed = _Uv.pack_uvs(None, udim=1012, margin=0.001)
    b = uv_bounds(o)
    check(
        "pack_uvs lands the map in UDIM 1012",
        packed.objects == ["PackMe"]
        and 1.0 - 1e-3 <= b[0] and b[1] <= 2.0 + 1e-3
        and 1.0 - 1e-3 <= b[2] and b[3] <= 2.0 + 1e-3,
        f"bounds={b} objects={packed.objects}",
    )
    _Uv.pack_uvs(o, udim=1001, coverage=(0.5, 1.0))
    b = uv_bounds(o)
    check("pack_uvs coverage Half (U) packs into u 0-0.5", b[1] <= 0.5 + 1e-3, f"bounds={b}")

    # pack_uvs: islands stacked on each other come apart; a fold stays its own
    # (the Maya twin's check, ptk.UvPack.island_overlaps; measured on production
    # layouts 2026-11-24: 4,885,969 stacked texels -> 0).
    import numpy as _np

    square = [(0.1, 0.1), (0.6, 0.1), (0.6, 0.6), (0.1, 0.6)]

    def _stack(obj):
        layer = obj.data.uv_layers.active
        for face in obj.data.polygons:  # every face its own island, one square
            for corner, loop in enumerate(face.loop_indices):
                layer.data[loop].uv = square[corner]
        # One face folded: a corner inside its first triangle.
        layer.data[obj.data.polygons[0].loop_indices[3]].uv = (0.4, 0.25)

    reset()
    o = _panel_cube("Stacked")
    _stack(o)

    def _islands_on_islands(obj):
        mesh = obj.data
        mesh.calc_loop_triangles()
        uv = _np.array([d.uv[:] for d in mesh.uv_layers.active.data], dtype=float)
        vert = _np.array([lp.vertex_index for lp in mesh.loops])
        key = _np.column_stack([vert, _np.round(uv * 1e6).astype(_np.int64)])
        _, first, ids = _np.unique(key, axis=0, return_index=True, return_inverse=True)
        tris = ids.reshape(-1)[_np.array([t.loops[:] for t in mesh.loop_triangles])]
        return ptk.UvPack.island_overlaps([(uv[first], tris)])

    stacked = _islands_on_islands(o)
    _Uv.pack_uvs(o, udim=1001)
    check(
        "pack_uvs leaves no island on another",
        stacked > 0 and _islands_on_islands(o) == 0,
        f"before {stacked} after {_islands_on_islands(o)}",
    )
    # The xatlas engine (mirror of mayatk's): the same stacked cube, packed into
    # a half tile of UDIM 1002, nothing on anything.
    if ptk.UvPack.available():
        _stack(o)
        packed = _Uv.pack_uvs(o, engine="xatlas", udim=1002, coverage=(0.5, 1.0))
        b = uv_bounds(o)
        check(
            "pack_uvs xatlas: every island apart, in its half of UDIM 1002",
            packed.engine == "xatlas"
            and packed.succeeded == [o.name]
            and _islands_on_islands(o) == 0
            and 1.0 - 1e-4 <= b[0] and b[1] <= 1.5 + 1e-4
            and -1e-4 <= b[2] and b[3] <= 1.0 + 1e-4,
            f"{packed} bounds={b} after {_islands_on_islands(o)}",
        )
    # From Edit Mode, where a mesh's UV layer reads empty: still judged.
    _stack(o)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    packed = _Uv.pack_uvs(o, udim=1001)
    mode = o.mode
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "pack_uvs from Edit Mode: judged, and the mode kept",
        bool(packed) and mode == "EDIT" and _islands_on_islands(o) == 0,
        f"{packed} mode={mode} after {_islands_on_islands(o)}",
    )
    # Linked duplicates share one mesh, so one layout: judged once. Read twice,
    # every footprint "failed" (its islands on their own copy) and the UVs were
    # put back.
    reset()
    o = _panel_cube("Linked")
    twin = o.copy()  # a linked duplicate: the same mesh
    bpy.context.scene.collection.objects.link(twin)
    check(
        "pack_uvs: linked duplicates are one layout to the check",
        _Uv._island_overlaps([o, twin]) == 0,
        _Uv._island_overlaps([o, twin]),
    )
    packed = _Uv.pack_uvs([o, twin], udim=1001)
    check(
        "pack_uvs: linked duplicates pack",
        sorted(packed.succeeded) == sorted([o.name, twin.name]) and not packed.failed,
        f"{packed}",
    )
    # Skip Instances has nothing to do here (linked duplicates always share
    # one map), so neither packer offers it.
    check(
        "pack_uvs offers no Skip Instances",
        all("skip_instances" not in options for options in _Uv.PACK_ENGINES.values()),
        _Uv.PACK_ENGINES,
    )

    # auto_project / unfold_uvs
    reset()
    o = _panel_cube("Projected")
    result = _Uv.auto_project(o, angle_limit=66.0)
    b = uv_bounds(o)
    check(
        "auto_project: Smart UV Project into 0-1",
        result.engine == "standard" and result.succeeded == ["Projected"]
        and -1e-3 <= b[0] and b[1] <= 1.0 + 1e-3,
        f"{result} bounds={b}",
    )
    result = _Uv.unfold_uvs(o, method="conformal")
    check("unfold_uvs unfolds the mesh", bool(result) and result.unfolded == ["Projected"], str(result))

    # cut_uvs / sew_uvs: Edit-Mode seams only
    reset()
    o = _panel_cube("Seams")
    try:
        _Uv.cut_uvs(o)
        refused = False
    except ValueError:
        refused = True
    check("cut_uvs in Object Mode refuses (ValueError)", refused)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    _Uv.cut_uvs()
    bpy.ops.object.mode_set(mode="OBJECT")
    check("cut_uvs seams the selected edges", _seams(o) == 12, f"seams={_seams(o)}")
    bpy.ops.object.mode_set(mode="EDIT")
    _Uv.sew_uvs()
    bpy.ops.object.mode_set(mode="OBJECT")
    check("sew_uvs clears them", _seams(o) == 0, f"seams={_seams(o)}")

    # cut_hard_edges / unwrap_cylinder(unfold=False)
    reset()
    o = _panel_cube("Hard")
    check("cut_hard_edges returns the meshes", _Uv.cut_hard_edges(o) == [o])
    check("cut_hard_edges seams the 12 cube edges", _seams(o) == 12, f"seams={_seams(o)}")
    reset()
    bpy.ops.mesh.primitive_cylinder_add()
    o = bpy.context.active_object
    check("unwrap_cylinder returns the meshes", _Uv.unwrap_cylinder(o, unfold=False) == [o])
    check("unwrap_cylinder unfold=False seams the crease edges", _seams(o) > 0, f"seams={_seams(o)}")

    # pin_uvs (the mode's scope), stack_uv_shells(pin=True) and set_uv_coords
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    _Uv.pin_uvs()
    check("pin_uvs: Object Mode pins the whole map", _pins(o) == 4, f"pins={_pins(o)}")
    _Uv.pin_uvs(pin=False)
    check("pin_uvs pin=False unpins", _pins(o) == 0, f"pins={_pins(o)}")
    bm = bmesh.new()
    uvl = bm.loops.layers.uv.new("UVMap")
    for n, (u0, v0, u1, v1) in enumerate(((0.0, 0.0, 0.2, 0.2), (0.6, 0.6, 0.8, 0.8))):
        verts = [bm.verts.new((n * 3.0 + dx, dy, 0.0)) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
        face = bm.faces.new(verts)
        for loop, uv in zip(face.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
            loop[uvl].uv = uv
    me = bpy.data.meshes.new("Quads")
    bm.to_mesh(me)
    bm.free()
    quads = bpy.data.objects.new("Quads", me)
    bpy.context.collection.objects.link(quads)
    snapshot = _Uv.get_uv_coords([quads], pins=True)
    moved = _Uv.stack_uv_shells([quads], pin=True)
    check("stack_uv_shells(pin=True) stacks and pins", moved == 1 and _pins(quads) == 8, f"moved={moved} pins={_pins(quads)}")
    _Uv.set_uv_coords([quads], snapshot)
    check("set_uv_coords restores positions and pins", _Uv.get_uv_coords([quads], pins=True) == snapshot)

    # uv_scope_key: the Edit-Mode vertex selection is part of the key
    reset()
    o = _panel_cube("Scope")
    key_object = _Uv.uv_scope_key()
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    key_all = _Uv.uv_scope_key()
    bpy.ops.mesh.select_all(action="DESELECT")
    key_none = _Uv.uv_scope_key()
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "uv_scope_key changes with the mode and the vertex selection",
        key_object == (("Scope", -1, 0),) and len({key_object, key_all, key_none}) == 3,
        f"{key_object} {key_all} {key_none}",
    )

    # Diagnostics.cleanup_uv_sets: mayatk's field names on the rows
    reset()
    o = _panel_cube("Sets")
    o.data.uv_layers.new(name="extra", do_init=False)
    rows = btk.Diagnostics.cleanup_uv_sets([o], keep_only_primary=True, dry_run=True)
    check(
        "Diagnostics.cleanup_uv_sets rows read shape / sets_to_delete",
        len(rows) == 1 and rows[0].shape == "Sets" and rows[0].sets_to_delete == rows[0].deleted
        and "extra" in rows[0].sets_to_delete,
        str(rows),
    )

    # export_uv_image refuses without an active mesh
    reset()
    try:
        _Uv.export_uv_image()
        refused = False
    except ValueError:
        refused = True
    check("export_uv_image without an active mesh refuses (ValueError)", refused)

    import tempfile

    _footprint_tmp = tempfile.mkdtemp(prefix="uv_footprint_test_")

    def _write(folder, name, data=b"DATA"):
        path = os.path.join(folder, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def _image(name, folder, file_name):
        img = bpy.data.images.new(name, 4, 4)
        img.source = "FILE"
        img.filepath_raw = os.path.join(folder, file_name)
        return img

    # ---- get_texture_footprint: the part of a map the selected mesh, or faces, read (the Color Swap's Limit to Selection)
    def _grid(name, u0, u1, material):
        """A 2 x 2 grid of quads whose UVs fill ``[u0, u1] x [0, 1]``, wearing *material*."""
        verts = [(x / 2.0, y / 2.0, 0.0) for y in range(3) for x in range(3)]
        quads = [(r * 3 + c, r * 3 + c + 1, r * 3 + c + 4, r * 3 + c + 3) for r in range(2) for c in range(2)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(verts, [], quads)
        layer = mesh.uv_layers.new(name="UVMap")
        for loop in mesh.loops:
            x, y, _z = verts[loop.vertex_index]
            layer.data[loop.index].uv = (u0 + x * (u1 - u0), y)
        mesh.materials.append(material)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def _footprint_scene(label):
        """Two meshes on one map, each on its own half of it, and a third on another map."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        folder = os.path.join(_footprint_tmp, label)
        os.makedirs(folder, exist_ok=True)
        source, _ = _write(folder, "tools_BaseColor.png"), _write(folder, "crate_BaseColor.png")
        tools, crate_mat = btk.create_mat("standard", name="tools_MAT"), btk.create_mat("standard", name="crate_MAT")
        node = tools.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = _image("tools_BaseColor.png", folder, "tools_BaseColor.png")
        crate_mat.node_tree.nodes.new("ShaderNodeTexImage").image = _image(
            "crate_BaseColor.png", folder, "crate_BaseColor.png"
        )
        left, right = _grid("fp_left", 0.0, 0.5, tools), _grid("fp_right", 0.5, 1.0, tools)
        crate = _grid("fp_crate", 0.0, 1.0, crate_mat)
        return source, tools, node, left, right, crate

    def _pick(*objects):
        for obj in bpy.data.objects:
            obj.select_set(obj in objects)
        bpy.context.view_layer.objects.active = objects[0] if objects else None

    def _footprint_of_the_selection():
        source, _tools, _node, left, right, crate = _footprint_scene("selection")
        _pick(left)
        part, rest = btk.UvUtils.get_texture_footprint(source)
        check(
            "get_texture_footprint: the selected mesh is the part, the other readers the rest",
            part.shape == (8, 3, 2) and rest.shape == (8, 3, 2)
            and float(part[..., 0].max()) <= 0.5 + 1e-6 and float(rest[..., 0].min()) >= 0.5 - 1e-6,
            f"{part.shape} {rest.shape}",
        )
        check(
            "readers: the images reading the file",
            btk.TexturePathEditor().readers(source) == ["tools_BaseColor.png"],
        )
        _pick(crate)
        part, rest = btk.UvUtils.get_texture_footprint(source)
        check("get_texture_footprint: a selection reading another map has no part", (part.shape, len(rest)) == ((0, 3, 2), 16))
        _pick()
        check("get_texture_footprint: nothing selected, no part", len(btk.UvUtils.get_texture_footprint(source)[0]) == 0)
        none, rest = btk.UvUtils.get_texture_footprint(os.path.join(_footprint_tmp, "unread.png"))
        check("get_texture_footprint: a map no image reads", (len(none), len(rest)) == (0, 0))
        named, rest = btk.UvUtils.get_texture_footprint(source, faces={"fp_right": [0, 1], left: None})
        check(
            "get_texture_footprint: faces named in code, by object or name",
            (len(named), len(rest)) == (12, 4),
            f"{len(named)} {len(rest)}",
        )
        whole = btk.UvUtils.get_uv_triangles(left)
        check(
            "get_uv_triangles: faces keeps their triangles alone",
            len(btk.UvUtils.get_uv_triangles(left, faces=[0])) == 2
            and len(btk.UvUtils.get_uv_triangles(left, faces=[])) == 0 and len(whole) == 8,
        )

    def _footprint_of_selected_faces():
        import bmesh

        source, tools, _node, left, right, _crate = _footprint_scene("faces")
        _pick(left)
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            edit = bmesh.from_edit_mesh(left.data)
            for face in edit.faces:
                face.select = face.index == 0
            bmesh.update_edit_mesh(left.data)
            part, rest = btk.UvUtils.get_texture_footprint(source)
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        check(
            "get_texture_footprint: in Edit Mode the selected faces are the part",
            (len(part), len(rest)) == (2, 14),
            f"{len(part)} {len(rest)}",
        )
        left.data.materials.append(btk.create_mat("standard", name="bare_MAT"))
        for polygon in left.data.polygons:
            polygon.material_index = 1 if polygon.index >= 2 else 0
        part, rest = btk.UvUtils.get_texture_footprint(source)
        check(
            "get_texture_footprint: only the faces wearing the material read the map",
            (len(part), len(rest)) == (4, 8),
            f"{len(part)} {len(rest)}",
        )

    def _footprint_is_the_selections_texels_of_the_file():
        """End to end with the engine that masks by it: V runs up in the layout and down in the file."""
        import numpy as np

        source, _tools, _node, left, _right, _crate = _footprint_scene("texels")
        layer = left.data.uv_layers["UVMap"]
        for loop in left.data.loops:
            u, v = layer.data[loop.index].uv
            layer.data[loop.index].uv = (u, v * 0.5)  # the lower left quarter of the layout
        _pick(left)
        part, rest = btk.UvUtils.get_texture_footprint(source)
        mask = ptk.ImgUtils.uv_region_mask(part, 8, rest, padding=0)
        expected = np.zeros((8, 8), dtype=bool)
        expected[4:, :4] = True
        check(
            "get_texture_footprint: its mask is the selected mesh's texels of the file",
            bool(np.array_equal(mask, expected)),
            mask.astype(int).tolist(),
        )
        grown = ptk.ImgUtils.uv_region_mask(part, 8, rest, padding=2)
        check(
            "get_texture_footprint: its padding grows where no face is, never over the other mesh",
            bool(grown[3, :3].all() and not grown[:, 4:].any()),
            grown.astype(int).tolist(),
        )

    def _footprint_reads_every_node_of_the_map():
        """Bug: only a material's first Image Texture node of the map was read, so a second one that repeated
        it, or read it through another UV map, was never seen. Fixed: 2026-12-13."""
        source, tools, node, left, _right, _crate = _footprint_scene("nodes")
        _pick(left)
        nodes, links = tools.node_tree.nodes, tools.node_tree.links
        second = nodes.new("ShaderNodeTexImage")
        second.image = node.image
        mapping, coords = nodes.new("ShaderNodeMapping"), nodes.new("ShaderNodeTexCoord")
        links.new(coords.outputs["UV"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], second.inputs["Vector"])
        mapping.inputs["Scale"].default_value = (4.0, 4.0, 1.0)
        try:
            btk.UvUtils.get_texture_footprint(source)
            refused = False
        except ValueError:
            refused = True
        check("get_texture_footprint: a second node that repeats the map is refused too", refused)
        alt = left.data.uv_layers.new(name="alt")
        for loop in left.data.loops:
            u, v = left.data.uv_layers["UVMap"].data[loop.index].uv
            alt.data[loop.index].uv = (u, v + 0.25)
        uv_node = nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = "alt"
        links.new(uv_node.outputs["UV"], second.inputs["Vector"])
        part, _rest = btk.UvUtils.get_texture_footprint(source)
        check(
            "get_texture_footprint: the faces are read in every UV map a node reads the map through",
            len(part) == 16 and abs(float(part[..., 1].max()) - 1.25) < 1e-5 and float(part[..., 1].min()) < 1e-6,
            f"{len(part)} {float(part[..., 1].max()) if len(part) else None}",
        )
        spare = btk.create_mat("standard", name="spare_MAT")
        far = spare.node_tree.nodes.new("ShaderNodeTexImage")
        far.image = node.image
        far.projection = "BOX"  # not read through a UV map: refused, were a face to wear it
        try:
            count = len(btk.UvUtils.get_texture_footprint(source)[0])
        except ValueError:
            count = -1
        check("get_texture_footprint: a material no face wears is not asked", count == 16, f"{count}")
        for polygon in left.data.polygons:
            polygon.material_index = 5  # past its one slot: Blender shows the last slot's material
        check(
            "get_texture_footprint: a face numbered past the slots wears the last one",
            len(btk.UvUtils.get_texture_footprint(source)[0]) == 16,
        )

    def _footprint_refuses_what_is_not_one_to_one():
        source, tools, node, left, _right, _crate = _footprint_scene("placement")
        _pick(left)
        nodes, links = tools.node_tree.nodes, tools.node_tree.links
        mapping, coords = nodes.new("ShaderNodeMapping"), nodes.new("ShaderNodeTexCoord")
        links.new(coords.outputs["UV"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], node.inputs["Vector"])
        check("get_texture_footprint: a plain mapping of the UVs is read", len(btk.UvUtils.get_texture_footprint(source)[0]) == 8)

        def refused():
            try:
                btk.UvUtils.get_texture_footprint(source)
            except ValueError:
                return True
            return False

        mapping.inputs["Scale"].default_value = (2.0, 1.0, 1.0)
        check("get_texture_footprint: a map repeated across its faces is refused", refused())
        mapping.inputs["Scale"].default_value = (1.0, 1.0, 1.0)
        links.new(coords.outputs["Object"], mapping.inputs["Vector"])
        check("get_texture_footprint: a map not read through a UV map is refused", refused())
        alt = left.data.uv_layers.new(name="alt")
        for loop in left.data.loops:
            u, v = left.data.uv_layers["UVMap"].data[loop.index].uv
            alt.data[loop.index].uv = (u, v + 0.25)
        left.data.uv_layers.active = alt  # the one shown in the editor; the render one is still UVMap
        links.new(coords.outputs["UV"], mapping.inputs["Vector"])
        check(
            "get_texture_footprint: with no UV Map node, the render UV map is read",
            float(btk.UvUtils.get_texture_footprint(source)[0][..., 1].max()) <= 1.0 + 1e-6,
        )
        uv_node = nodes.new("ShaderNodeUVMap")
        uv_node.uv_map = "alt"
        links.new(uv_node.outputs["UV"], node.inputs["Vector"])
        check(
            "get_texture_footprint: the UV map its node names is the one read",
            abs(float(btk.UvUtils.get_texture_footprint(source)[0][..., 1].max()) - 1.25) < 1e-5,
        )
        bpy.data.images["tools_BaseColor.png"].source = "TILED"
        still_read = bool(btk.TexturePathEditor().readers(source))
        check("get_texture_footprint: a tiled set is refused", still_read and refused(), f"still read: {still_read}")

    for _name, _body in (
        ("get_texture_footprint of the selection", _footprint_of_the_selection),
        ("get_texture_footprint of selected faces", _footprint_of_selected_faces),
        ("get_texture_footprint texels", _footprint_is_the_selections_texels_of_the_file),
        ("get_texture_footprint every node", _footprint_reads_every_node_of_the_map),
        ("get_texture_footprint refuses", _footprint_refuses_what_is_not_one_to_one),
    ):
        try:
            _body()
        except Exception as error:  # noqa: BLE001 -- one failed check, not the end of the run
            traceback.print_exc()
            check(f"{_name} raised", False, repr(error))
    import shutil

    shutil.rmtree(_footprint_tmp, ignore_errors=True)

    # ---- a mesh in an excluded collection takes the UVs of one of another topology
    reset()
    bpy.ops.mesh.primitive_plane_add(size=2)
    src = bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=3, y_subdivisions=3, size=2, calc_uvs=False)
    dst = bpy.context.view_layer.objects.active
    put_away(dst)
    try:
        btk.UvUtils.transfer_uvs(src, dst, match_by_similarity=False)
        got = len({tuple(round(v, 3) for v in uv.uv) for uv in dst.data.uv_layers.active.data})
    except Exception as e:
        got = f"raised {type(e).__name__}: {e}"
    check("transfer_uvs: onto a mesh in an excluded collection", got == 16, got)

    # ---- a library's mesh gives its UVs, and takes none: a change to it would be lost
    def flat(name, n):
        """A plane of *n* x *n* faces, every corner of its UVs at one point."""
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=n, y_subdivisions=n, size=2)
        o = bpy.context.view_layer.objects.active
        o.name = name
        return o

    def uvs(o):
        return [tuple(round(v, 3) for v in uv.uv) for uv in o.data.uv_layers.active.data]

    def collapsed(o):
        for uv in o.data.uv_layers.active.data:
            uv.uv = (0.5, 0.5)
        return o

    for n in (3, 5):  # as many corners as the source; more, which is another road
        reset()
        src, dst = linked(flat("theirs", 3)), collapsed(flat("ours", n))
        got = btk.UvUtils.transfer_uvs(src, dst, match_by_similarity=False)
        check(f"transfer_uvs: from a linked mesh, onto {n * n} faces", len(got) == 1 and len(set(uvs(dst))) == (n + 1) ** 2, got)

        reset()
        src, dst = flat("ours", 3), linked(collapsed(flat("theirs", n)))
        got = []
        said = tried(lambda: got.extend(btk.UvUtils.transfer_uvs(src, dst, match_by_similarity=False)))
        check(f"transfer_uvs: a linked mesh of {n * n} faces is left as it is, and said",
              not got and len(set(uvs(dst))) == 1 and "theirs" in said and "raised" not in said, (got, said))

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
print("\n===UV-UTILS===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
