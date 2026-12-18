"""blendertk.edit_utils headless test — decimate/dissolve (modifier) + triangulate/quads/subdivide
(bmesh) + subsurf levels. Run: blender --background --factory-startup --python blendertk/tests/test_edit_utils.py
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
    import bmesh
    import blendertk as btk

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def faces(o):
        return len(o.data.polygons)

    # decimate: ico sphere -> ~half faces, modifier applied (no modifier left)
    reset()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3)
    o = bpy.context.active_object
    n0 = faces(o)
    btk.decimate(o, target=50.0)
    check("decimate ~50% reduces faces", faces(o) < n0, f"{n0}->{faces(o)}")
    check(
        "decimate applied (no modifier left)",
        len(o.modifiers) == 0,
        f"mods={len(o.modifiers)}",
    )

    # decimate apply=False keeps the modifier live
    reset()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2)
    o = bpy.context.active_object
    btk.decimate(o, target=70.0, apply=False)
    check(
        "decimate apply=False keeps modifier",
        any(m.type == "DECIMATE" for m in o.modifiers),
    )

    # decimate symmetry: an object axis (the modifier's, in object space); True is the former X
    def decimate_mod(o):
        return next((m for m in o.modifiers if m.type == "DECIMATE"), None)

    for asked, axis in (("y", "Y"), ("Z", "Z")):
        reset()
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2)
        o = bpy.context.active_object
        btk.decimate(o, target=70.0, symmetry=asked, apply=False)
        mod = decimate_mod(o)
        check(
            f"decimate symmetry={asked!r} holds the modifier about {axis}",
            mod is not None and mod.use_symmetry and mod.symmetry_axis == axis,
            f"{mod and (mod.use_symmetry, mod.symmetry_axis)}",
        )
    reset()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2)
    o = bpy.context.active_object
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        btk.decimate(o, target=70.0, symmetry=True, apply=False)
    mod = decimate_mod(o)
    check(
        "decimate symmetry=True is the former switch: about X, with a notice",
        mod is not None and mod.use_symmetry and mod.symmetry_axis == "X"
        and any("symmetry" in str(w.message) for w in caught),
        f"{mod and (mod.use_symmetry, mod.symmetry_axis)} {[str(w.message) for w in caught]}",
    )
    reset()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2)
    o = bpy.context.active_object
    n0 = faces(o)
    try:
        btk.decimate(o, target=50.0, symmetry="w")
        refused = ""
    except ValueError as error:
        refused = str(error)
    check(
        "decimate refuses a symmetry that is no object axis, before anything changes",
        "object axis" in refused and faces(o) == n0 and not o.modifiers,
        refused,
    )

    def mirrored_sphere(axis, seed=1):
        """A UV sphere whose every point is moved at random, each move mirrored
        across the plane normal to *axis*: symmetric about that object axis alone."""
        import random

        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=24)
        o = bpy.context.active_object
        points = [tuple(v.co) for v in o.data.vertices]
        index = {tuple(round(c, 4) for c in p): i for i, p in enumerate(points)}
        rng = random.Random(seed)
        moved = list(points)
        for i, point in enumerate(points):
            if point[axis] < -1e-5:
                continue
            step = [rng.uniform(-0.12, 0.12) for _ in range(3)]
            if abs(point[axis]) <= 1e-5:
                step[axis] = 0.0
            moved[i] = tuple(c + s for c, s in zip(point, step))
            if point[axis] > 1e-5:
                twin = list(point)
                twin[axis] = -twin[axis]
                step[axis] = -step[axis]
                moved[index[tuple(round(c, 4) for c in twin)]] = tuple(c + s for c, s in zip(twin, step))
        for i, point in enumerate(moved):
            o.data.vertices[i].co = point
        o.rotation_euler = (0.17, 0.35, 0.52)  # turned and moved: the axis stays the object's
        o.location = (3.0, 2.0, 1.0)
        return o

    def mirrored_share(o, axis, tolerance=0.01):
        cell = lambda p: tuple(round(c / tolerance) for c in p)
        points = [tuple(v.co) for v in o.data.vertices]
        cells = {cell(p) for p in points}
        near = [(0, 0, 0), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]

        def mirrored(point):
            twin = list(point)
            twin[axis] = -twin[axis]
            at = cell(twin)
            return any(tuple(a + b for a, b in zip(at, step)) in cells for step in near)

        return sum(mirrored(p) for p in points) / len(points)

    for axis, name in enumerate("xyz"):
        reset()
        held, loose = mirrored_sphere(axis), mirrored_sphere(axis)
        btk.decimate(held, target=40.0, symmetry=name)
        btk.decimate(loose, target=40.0)
        share, without = mirrored_share(held, axis), mirrored_share(loose, axis)
        check(
            f"decimate symmetry={name!r} keeps a mesh symmetric about its own {name.upper()}",
            share > 0.9 and share > without,
            f"{share:.3f} mirrored, {without:.3f} without",
        )

    # dissolve_coplanar: a flat subdivided grid collapses coplanar faces -> fewer faces
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    btk.subdivide_mesh(o, cuts=3)  # 16 coplanar faces
    n1 = faces(o)
    btk.dissolve_coplanar(o, angle_tolerance=1.0)
    check("dissolve_coplanar merges coplanar faces", faces(o) < n1, f"{n1}->{faces(o)}")

    # triangulate: cube 6 quads -> 12 tris
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.triangulate(o)
    check("triangulate cube -> 12 tris", faces(o) == 12, f"n={faces(o)}")
    check("triangulate -> all tris", all(len(p.vertices) == 3 for p in o.data.polygons))

    # tris_to_quads: re-merge -> back to 6 quads
    btk.tris_to_quads(o, angle=40.0)
    check("tris_to_quads -> back to 6 quads", faces(o) == 6, f"n={faces(o)}")

    # subdivide_mesh: cube 6 -> 24 faces (1 cut)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.subdivide_mesh(o, cuts=1)
    check("subdivide_mesh cube 6 -> 24", faces(o) == 24, f"n={faces(o)}")

    # set_subdivision: ensures subsurf + sets viewport/render levels (live, not applied)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.set_subdivision(o, viewport_levels=2, render_levels=3)
    sm = next((m for m in o.modifiers if m.type == "SUBSURF"), None)
    check("set_subdivision adds subsurf", sm is not None)
    check(
        "set_subdivision viewport/render levels",
        sm and sm.levels == 2 and sm.render_levels == 3,
        f"v={sm.levels if sm else '?'} r={sm.render_levels if sm else '?'}",
    )
    check(
        "set_subdivision keeps base mesh (live, 6 faces)",
        faces(o) == 6,
        f"n={faces(o)}",
    )
    # second call updates the SAME modifier (no duplicate)
    btk.set_subdivision(o, viewport_levels=1)
    subsurfs = [m for m in o.modifiers if m.type == "SUBSURF"]
    check(
        "set_subdivision reuses modifier",
        len(subsurfs) == 1 and subsurfs[0].levels == 1,
        f"n_subsurf={len(subsurfs)}",
    )

    # ensure=False on a mesh with no subsurf -> no-op
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.set_subdivision(o, viewport_levels=2, ensure=False)
    check("set_subdivision ensure=False -> no modifier added", len(o.modifiers) == 0)

    # set_shading: flat -> all faces use_smooth False; smooth -> True
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.set_shading(o, smooth=False)
    check(
        "set_shading flat -> faces not smooth",
        all(not p.use_smooth for p in o.data.polygons),
    )
    btk.set_shading(o, smooth=True)
    check(
        "set_shading smooth -> faces smooth", all(p.use_smooth for p in o.data.polygons)
    )

    # average_normals: softens all faces + edges (smooth, not sharp)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    for e in o.data.edges:
        e.use_edge_sharp = True  # start all-hard so averaging must clear them
    btk.average_normals(o)
    check(
        "average_normals -> all faces smooth",
        all(p.use_smooth for p in o.data.polygons),
    )
    check(
        "average_normals -> all edges soft (not sharp)",
        all(not e.use_edge_sharp for e in o.data.edges),
    )

    # average_normals by_uv_shell: a cylinder smart-unwraps to a multi-face side island (interior
    # edges UV-continuous -> stay soft) plus seams at the cut + cap boundaries (-> sharp). Assert
    # SOME edges are sharp (UV-island boundaries) and SOME stay soft (interior of the side island).
    reset()
    bpy.ops.mesh.primitive_cylinder_add()
    o = bpy.context.active_object
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project()
    bpy.ops.object.mode_set(mode="OBJECT")
    btk.average_normals(o, by_uv_shell=True)
    sharp = sum(1 for e in o.data.edges if e.use_edge_sharp)
    check(
        "average_normals by_uv_shell -> some UV-seam edges sharp",
        sharp > 0,
        f"sharp={sharp}",
    )
    check(
        "average_normals by_uv_shell -> not ALL edges sharp (interior stays soft)",
        sharp < len(o.data.edges),
        f"sharp={sharp}/{len(o.data.edges)}",
    )
    check(
        "average_normals by_uv_shell -> faces still smooth",
        all(p.use_smooth for p in o.data.polygons),
    )

    # set_edge_hardness: cube 90-degree edges -> angle 30 marks all sharp; angle 120 marks none
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.set_edge_hardness(o, angle=30.0)
    check(
        "set_edge_hardness 30 -> all 12 edges sharp",
        sum(1 for e in o.data.edges if e.use_edge_sharp) == 12,
        f"sharp={sum(1 for e in o.data.edges if e.use_edge_sharp)}",
    )
    check(
        "set_edge_hardness -> faces smooth-shaded",
        all(p.use_smooth for p in o.data.polygons),
    )
    btk.set_edge_hardness(o, angle=120.0)
    check(
        "set_edge_hardness 120 -> no edges sharp",
        sum(1 for e in o.data.edges if e.use_edge_sharp) == 0,
        f"sharp={sum(1 for e in o.data.edges if e.use_edge_sharp)}",
    )

    # set_edge_hardness inverted (upper=soft, lower=hard): cube 90-degree edges all >= 30 -> soft
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.set_edge_hardness(o, angle=30.0, upper_hardness=180, lower_hardness=0)
    check(
        "set_edge_hardness upper=180 -> 0 sharp (above-threshold softened)",
        sum(1 for e in o.data.edges if e.use_edge_sharp) == 0,
        f"sharp={sum(1 for e in o.data.edges if e.use_edge_sharp)}",
    )

    # set_edge_hardness upper=None (-1 disable): the above-threshold bucket is left as-is
    btk.set_edge_hardness(o, angle=30.0)  # mark all 12 sharp first
    btk.set_edge_hardness(o, angle=30.0, upper_hardness=None, lower_hardness=180)
    check(
        "set_edge_hardness upper=None leaves above-threshold edges as-is (still 12 sharp)",
        sum(1 for e in o.data.edges if e.use_edge_sharp) == 12,
        f"sharp={sum(1 for e in o.data.edges if e.use_edge_sharp)}",
    )

    # select_edges_by_angle: cube edges are all 90 degrees -> in [70,160] all 12; outside -> none
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="EDGE")
    n_in = btk.select_edges_by_angle(o, low_angle=70, high_angle=160)
    check(
        "select_edges_by_angle range covering 90 -> all 12 edges",
        n_in == 12,
        f"n={n_in}",
    )
    n_low = btk.select_edges_by_angle(o, low_angle=0, high_angle=45)
    check("select_edges_by_angle range below 90 -> none", n_low == 0, f"n={n_low}")
    n_high = btk.select_edges_by_angle(o, low_angle=95, high_angle=160)
    check("select_edges_by_angle range above 90 -> none", n_high == 0, f"n={n_high}")
    bpy.ops.object.mode_set(mode="OBJECT")

    # flip_normals: a face normal is reversed
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    o.data.calc_loop_triangles()
    n_before = o.data.polygons[0].normal.copy()
    btk.flip_normals(o)
    n_after = o.data.polygons[0].normal
    check(
        "flip_normals reverses normal",
        (n_before + n_after).length < 1e-4,
        f"{tuple(round(v, 2) for v in n_before)}->{tuple(round(v, 2) for v in n_after)}",
    )

    # recalculate_normals inside: cube normals point toward center (dot with outward < 0)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.recalculate_normals(o, inside=True)
    p = o.data.polygons[0]
    check(
        "recalculate inside -> normal points inward",
        p.normal.dot(p.center) < 0,
        f"dot={p.normal.dot(p.center):.2f}",
    )
    btk.recalculate_normals(o, inside=False)
    p = o.data.polygons[0]
    check(
        "recalculate outside -> normal points outward",
        p.normal.dot(p.center) > 0,
        f"dot={p.normal.dot(p.center):.2f}",
    )

    # propagate_normals (Maya polyNormal Propagate): shell adopts the SELECTED face's
    # orientation. Cube flipped inward except one outward seed face -> whole cube outward.
    def _outward(o):
        return sum(1 for p in o.data.polygons if p.normal.dot(p.center) > 0)

    def _select_faces(o, indices):
        # primitive_*_add leaves the WHOLE mesh selected — clear all flags first so
        # selected_only ops see exactly the requested faces.
        for d in (o.data.vertices, o.data.edges, o.data.polygons):
            for el in d:
                el.select = False
        for i in indices:
            o.data.polygons[i].select = True

    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.recalculate_normals(o, inside=True)
    _select_faces(o, [0])
    btk.flip_normals(o, selected_only=True)  # seed face back outward
    _select_faces(o, [0])
    btk.propagate_normals(o)
    check("propagate -> shell follows outward seed", _outward(o) == 6, f"outward={_outward(o)}/6")
    _select_faces(o, [0])
    btk.propagate_normals(o, reverse=True)
    check(
        "propagate reverse -> shell flips against seed",
        _outward(o) == 0,
        f"outward={_outward(o)}/6",
    )

    # conform_normals (Maya polyNormal Conform): consistency, original majority wins.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    _select_faces(o, [0, 1])  # minority (2/6) flipped inward
    btk.flip_normals(o, selected_only=True)
    btk.conform_normals(o)
    check("conform, outward majority -> all outward", _outward(o) == 6, f"outward={_outward(o)}/6")
    _select_faces(o, [0, 1, 2, 3])  # now flip a 4/6 MAJORITY inward
    btk.flip_normals(o, selected_only=True)
    btk.conform_normals(o)
    check("conform, inward majority -> all inward", _outward(o) == 0, f"outward={_outward(o)}/6")

    # uninstance=True (default) protects linked-duplicate siblings from combine/separate —
    # both hazards verified real: join builds into the active's shared datablock, separate
    # deletes the separated faces from every sibling.
    def _linked_pair(name):
        bpy.ops.mesh.primitive_cube_add()
        src = bpy.context.active_object
        src.name = name
        sib = bpy.data.objects.new(name + "_sib", src.data)
        bpy.context.collection.objects.link(sib)
        return src, sib

    reset()
    a, a_sib = _linked_pair("CombA")
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    b = bpy.context.active_object
    btk.combine_objects([a, b])
    check(
        "combine uninstance protects linked sibling",
        len(a_sib.data.polygons) == 6,
        f"sibling faces={len(a_sib.data.polygons)}",
    )

    def _two_shell_pair(name):
        # two disjoint cubes in ONE mesh (12 faces, 2 loose shells) + a linked sibling
        me = bpy.data.meshes.new(name + "_m")
        bm2 = bmesh.new()
        bmesh.ops.create_cube(bm2, size=1.0)
        r = bmesh.ops.create_cube(bm2, size=1.0)
        bmesh.ops.translate(bm2, verts=r["verts"], vec=(5, 0, 0))
        bm2.to_mesh(me)
        bm2.free()
        src = bpy.data.objects.new(name, me)
        sib = bpy.data.objects.new(name + "_sib", me)
        bpy.context.collection.objects.link(src)
        bpy.context.collection.objects.link(sib)
        return src, sib

    reset()
    c, c_sib = _two_shell_pair("SepC")
    btk.separate_objects(c)  # LOOSE: source splits, sibling must keep both shells
    check(
        "separate uninstance protects linked sibling",
        len(c_sib.data.polygons) == 12,
        f"sibling faces={len(c_sib.data.polygons)}",
    )
    reset()
    d, d_sib = _two_shell_pair("SepD")
    btk.separate_objects(d, uninstance=False)
    check(
        "separate uninstance=False edits the shared datablock (documented hazard)",
        len(d_sib.data.polygons) < 12,
        f"sibling faces={len(d_sib.data.polygons)}",
    )

    # extract_reversed_faces (Maya polyNormal Reverse and Extract): reversed duplicate.
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    _select_faces(o, [0])
    btk.extract_reversed_faces(o)
    ns = [p.normal.copy() for p in o.data.polygons]
    check(
        "extract_reversed duplicates + reverses",
        len(ns) == 2 and (ns[0] + ns[1]).length < 1e-4,
        f"faces={len(ns)}",
    )

    # _object_mode guard restores the CALLER's active object + mode (regression — the helper
    # re-activates its target, and mode restore acts on the active object).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    a = bpy.context.active_object
    a.name = "EditA"
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    b = bpy.context.active_object
    b.name = "TargetB"
    bpy.ops.object.select_all(action="DESELECT")
    a.select_set(True)
    bpy.context.view_layer.objects.active = a
    bpy.ops.object.mode_set(mode="EDIT")  # caller edits A...
    btk.decimate(b, target=50.0)  # ...helper activates/selects B internally
    check(
        "_object_mode restores caller's active",
        bpy.context.view_layer.objects.active is a,
        f"active={getattr(bpy.context.view_layer.objects.active, 'name', None)}",
    )
    check(
        "_object_mode restores caller's EDIT mode on A",
        a.mode == "EDIT",
        f"mode={a.mode}",
    )
    bpy.ops.object.mode_set(mode="OBJECT")

    # crease_edges OBJECT mode: creases ALL edges (amount 10 -> 1.0)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.crease_edges(o, amount=10.0)
    cl = o.data.attributes.get("crease_edge")
    check(
        "crease_edges object-mode -> all edges 1.0",
        cl is not None and all(abs(d.value - 1.0) < 1e-4 for d in cl.data),
        "via crease_edge attr",
    )

    # crease_edges EDIT mode: creases only SELECTED edges (amount 5 -> 0.5)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(o.data)
    for i, e in enumerate(bm.edges):
        e.select = i < 3  # select first 3 edges
    bmesh.update_edit_mesh(o.data)
    btk.crease_edges(o, amount=5.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    cl = o.data.attributes.get("crease_edge")
    vals = sorted(round(d.value, 3) for d in cl.data) if cl else []
    n_half = sum(1 for d in (cl.data if cl else []) if abs(d.value - 0.5) < 1e-4)
    check(
        "crease_edges edit-mode -> only 3 selected edges 0.5",
        n_half == 3,
        f"n_0.5={n_half}",
    )

    # edit-mode guard: bmesh helper invoked from EDIT mode still applies + restores mode
    # (to_mesh while in edit mode would otherwise be clobbered on mode exit).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    btk.triangulate(o)
    restored = o.mode
    bpy.ops.object.mode_set(mode="OBJECT")
    check("triangulate from EDIT -> 12 tris applied", faces(o) == 12, f"n={faces(o)}")
    check(
        "triangulate from EDIT restores EDIT mode",
        restored == "EDIT",
        f"mode={restored}",
    )

    # boolean_op: cube minus overlapping cube — modifier applied, geometry changed
    reset()
    bpy.ops.mesh.primitive_cube_add()
    base = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(1.0, 1.0, 1.0))
    cutter = bpy.context.active_object
    out = btk.boolean_op([base, cutter], operation="DIFFERENCE")
    check(
        "boolean_op returns base, modifier applied",
        out is base and len(base.modifiers) == 0,
    )
    check(
        "boolean_op changed geometry",
        len(base.data.vertices) != 8,
        f"v={len(base.data.vertices)}",
    )

    # crease_edges angle=0: hardens every edge (Maya polySoftEdge angle=0) AND still creases
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.crease_edges(o, amount=10.0, angle=0)
    check(
        "crease_edges angle=0 -> all edges hard",
        all(e.use_edge_sharp for e in o.data.edges),
        f"sharp={sum(1 for e in o.data.edges if e.use_edge_sharp)}",
    )
    cl = o.data.attributes.get("crease_edge")
    check(
        "crease_edges angle=0 still creases",
        cl is not None and all(abs(d.value - 1.0) < 1e-4 for d in cl.data),
    )

    # crease_edges angle threshold vs the cube's real 90-deg dihedral: 45 -> hard, 135 -> soft
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.crease_edges(o, amount=10.0, angle=45)
    check(
        "crease_edges angle=45 (< 90deg) -> edges hard",
        all(e.use_edge_sharp for e in o.data.edges),
    )
    btk.crease_edges(o, amount=10.0, angle=135)
    check(
        "crease_edges angle=135 (> 90deg) -> edges soft",
        not any(e.use_edge_sharp for e in o.data.edges),
    )

    # crease_edges angle=None: leaves edge softness untouched (only creases)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    for e in o.data.edges:
        e.use_edge_sharp = True
    btk.crease_edges(o, amount=10.0)  # angle defaults to None
    check(
        "crease_edges angle=None leaves softness untouched",
        all(e.use_edge_sharp for e in o.data.edges),
    )

    # dissolve_coplanar delimit: SHARP preserves a marked-sharp ridge across a flat grid
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4)
    o = bpy.context.active_object
    # mark a middle edge loop sharp so a delimited planar dissolve must keep it
    for e in o.data.edges:
        v0, v1 = (o.data.vertices[i].co for i in e.vertices)
        if abs(v0.x) < 1e-5 and abs(v1.x) < 1e-5:
            e.use_edge_sharp = True
    n_before = len(o.data.polygons)
    btk.dissolve_coplanar(o, angle_tolerance=1.0, delimit={"SHARP"})
    check(
        "dissolve_coplanar delimit=SHARP keeps a split (more than 1 face)",
        len(o.data.polygons) > 1,
        f"faces={len(o.data.polygons)} (was {n_before})",
    )

    # dissolve_coplanar preserve_borders: a flat grid's outer boundary verts survive (more verts
    # kept) than when boundaries are dissolved too. Capture each count BEFORE the next reset() —
    # reset() deletes all objects, so the earlier object's RNA would be stale.
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=5, y_subdivisions=5)
    keepb = bpy.context.active_object
    btk.dissolve_coplanar(keepb, angle_tolerance=1.0, preserve_borders=True)
    keep_count = len(keepb.data.vertices)
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=5, y_subdivisions=5)
    dropb = bpy.context.active_object
    btk.dissolve_coplanar(dropb, angle_tolerance=1.0, preserve_borders=False)
    drop_count = len(dropb.data.vertices)
    check(
        "dissolve_coplanar preserve_borders keeps more boundary verts",
        keep_count > drop_count,
        f"keep={keep_count} drop={drop_count}",
    )

    # ---- component-scoped decimate / dissolve (EDIT mode = act on the selection) ----
    def _select_where(obj, pred):
        """Select the verts of ``obj`` passing ``pred(co)`` (edges/faces flush from them), as an
        Edit-Mode user selection would leave the mesh data."""
        me = obj.data
        for v in me.vertices:
            v.select = pred(v.co)
        for e in me.edges:
            e.select = all(me.vertices[i].select for i in e.vertices)
        for f in me.polygons:
            f.select = all(me.vertices[i].select for i in f.vertices)

    def _positions(obj, pred):
        return {tuple(round(c, 5) for c in v.co) for v in obj.data.vertices if pred(v.co)}

    # decimate in EDIT mode: only the selected half of a grid collapses; the other half keeps every
    # vertex position; the reduction is ~half the SELECTED faces (Blender's own edit-mode Decimate
    # semantics), not half the mesh; nothing (modifier / vertex group) is left behind; the caller's
    # Edit Mode is restored.
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=2)
    o = bpy.context.active_object
    _select_where(o, lambda co: co.x > 0.0)
    n_tot = len(o.data.polygons)
    n_sel = sum(p.select for p in o.data.polygons)
    left_before = _positions(o, lambda co: co.x < -1e-6)
    bpy.ops.object.mode_set(mode="EDIT")
    result = btk.decimate(o, target=50.0)
    check("decimate (edit) restores Edit Mode", o.mode == "EDIT", f"mode={o.mode}")
    bpy.ops.object.mode_set(mode="OBJECT")
    n_after = len(o.data.polygons)
    check(
        "decimate (edit) removes ~half the SELECTED faces only",
        n_tot - n_sel < n_after < n_tot - 0.25 * n_sel,
        f"{n_tot}->{n_after} (sel={n_sel}, target~{n_tot - 0.5 * n_sel:.0f})",
    )
    check(
        "decimate (edit) leaves the unselected half untouched",
        left_before <= _positions(o, lambda co: co.x < -1e-6),
    )
    check("decimate (edit) leaves no modifier", len(o.modifiers) == 0, f"mods={len(o.modifiers)}")
    check(
        "decimate (edit) leaves no temp vertex group",
        len(o.vertex_groups) == 0,
        f"vgroups={[g.name for g in o.vertex_groups]}",
    )
    check("decimate (edit) returns the processed object", result == [o], f"{result!r}")

    # decimate in EDIT mode with preserve_quads=False: the pre-triangulation is scoped to the
    # selection too — the unselected half stays quads.
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=2)
    o = bpy.context.active_object
    _select_where(o, lambda co: co.x > 0.0)
    bpy.ops.object.mode_set(mode="EDIT")
    btk.decimate(o, target=50.0, preserve_quads=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    left_faces = [
        f for f in o.data.polygons if all(o.data.vertices[i].co.x < -1e-6 for i in f.vertices)
    ]
    check(
        "decimate (edit, preserve_quads=False) triangulates only the selection",
        left_faces and all(len(f.vertices) == 4 for f in left_faces),
        f"left faces={len(left_faces)} quads={sum(len(f.vertices) == 4 for f in left_faces)}",
    )

    # decimate in EDIT mode with NOTHING selected is a no-op (Blender's own semantics), not a
    # silent whole-mesh reduce.
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=10, y_subdivisions=10, size=2)
    o = bpy.context.active_object
    _select_where(o, lambda co: False)
    n_tot = len(o.data.polygons)
    bpy.ops.object.mode_set(mode="EDIT")
    result = btk.decimate(o, target=50.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "decimate (edit, empty selection) is a no-op",
        len(o.data.polygons) == n_tot and result == [],
        f"{n_tot}->{len(o.data.polygons)} result={result!r}",
    )

    # decimate in OBJECT mode ignores stale mesh-data selection flags: whole mesh reduces.
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=2)
    o = bpy.context.active_object
    _select_where(o, lambda co: co.x > 0.0)
    n_tot = len(o.data.polygons)
    left_before = _positions(o, lambda co: co.x < -1e-6)
    result = btk.decimate(o, target=50.0)
    check(
        "decimate (object) reduces the WHOLE mesh despite selection flags",
        len(o.data.polygons) < 0.6 * n_tot
        and not (left_before <= _positions(o, lambda co: co.x < -1e-6)),
        f"{n_tot}->{len(o.data.polygons)}",
    )
    check("decimate (object) returns the processed object", result == [o], f"{result!r}")

    # dissolve_coplanar in EDIT mode: only the selected top of a subdivided cube collapses:
    # 6 sides x 25 quads -> that side becomes 1 face, the other 125 stay.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.subdivide_mesh(o, cuts=4)
    _select_where(o, lambda co: co.z > 0.999)
    bpy.ops.object.mode_set(mode="EDIT")
    result = btk.dissolve_coplanar(o, angle_tolerance=1.0)
    check("dissolve_coplanar (edit) restores Edit Mode", o.mode == "EDIT", f"mode={o.mode}")
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "dissolve_coplanar (edit) collapses only the selected side (150 -> 126)",
        len(o.data.polygons) == 126,
        f"faces={len(o.data.polygons)}",
    )
    check("dissolve_coplanar (edit) leaves no modifier", len(o.modifiers) == 0)
    check("dissolve_coplanar (edit) returns the processed object", result == [o], f"{result!r}")

    # dissolve_coplanar in EDIT mode: two adjacent sides selected — each collapses to one face but
    # the 90-degree edge between them survives (150 -> 102).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.subdivide_mesh(o, cuts=4)
    _select_where(o, lambda co: co.z > 0.999 or co.x > 0.999)
    bpy.ops.object.mode_set(mode="EDIT")
    btk.dissolve_coplanar(o, angle_tolerance=1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "dissolve_coplanar (edit) keeps the corner between two selected sides (150 -> 102)",
        len(o.data.polygons) == 102,
        f"faces={len(o.data.polygons)}",
    )

    # custom split normals = Blender's normal lock. add/clear/has back the Un/Lock Normals toggle,
    # so the COUNTS must be honest: the add/clear operators return {'CANCELLED'} (they do NOT raise)
    # for a mesh already in the target state, so a mesh-count loop reports untouched meshes as changed.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add()
    b = bpy.context.active_object

    check(
        "has_custom_split_normals: no meshes -> False",
        btk.has_custom_split_normals([]) is False,
    )
    check(
        "has_custom_split_normals: fresh meshes -> False",
        btk.has_custom_split_normals([a, b]) is False,
    )

    check(
        "add_custom_split_normals locks both", btk.add_custom_split_normals([a, b]) == 2
    )
    check(
        "add_custom_split_normals -> custom_split data",
        a.data.has_custom_normals and b.data.has_custom_normals,
    )
    check(
        "has_custom_split_normals: both locked -> True",
        btk.has_custom_split_normals([a, b]) is True,
    )
    check(
        "add_custom_split_normals: already locked -> 0",
        btk.add_custom_split_normals([a, b]) == 0,
    )

    check(
        "clear_custom_split_normals unlocks both",
        btk.clear_custom_split_normals([a, b]) == 2,
    )
    check(
        "clear_custom_split_normals -> no custom_split data",
        not a.data.has_custom_normals and not b.data.has_custom_normals,
    )
    check(
        "clear_custom_split_normals: nothing locked -> 0",
        btk.clear_custom_split_normals([a, b]) == 0,
    )

    # Mixed selection reads unlocked (Maya's all() lock-state semantics), so a toggle locks it whole.
    btk.add_custom_split_normals([a])
    check(
        "has_custom_split_normals: mixed -> False",
        btk.has_custom_split_normals([a, b]) is False,
    )
    check(
        "add_custom_split_normals: mixed -> only the unlocked one counts",
        btk.add_custom_split_normals([a, b]) == 1,
    )

    # The lock state is read/written from Edit Mode too (the toggle's _object_mode guard). The
    # helpers re-activate each mesh they touch, so pin the active object first: _object_mode
    # restores the mode of the object that was active on entry, not of whichever it processed last.
    bpy.context.view_layer.objects.active = a
    bpy.ops.object.mode_set(mode="EDIT")
    check(
        "has_custom_split_normals from Edit Mode",
        btk.has_custom_split_normals([a, b]) is True,
    )
    check(
        "clear_custom_split_normals from Edit Mode",
        btk.clear_custom_split_normals([a, b]) == 2,
    )
    check("Edit Mode restored for the caller", a.mode == "EDIT", a.mode)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Non-mesh objects are skipped, not crashed on.
    reset()
    bpy.ops.object.empty_add()
    e = bpy.context.active_object
    check(
        "has_custom_split_normals: non-mesh -> False",
        btk.has_custom_split_normals([e]) is False,
    )
    check(
        "add_custom_split_normals: non-mesh -> 0",
        btk.add_custom_split_normals([e]) == 0,
    )

    # find_problem_geometry: clean cube reports no problems for any criterion
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    c = btk.Diagnostics.find_problem_geometry(
        o,
        ngons=True,
        concave=True,
        nonplanar=True,
        interior=True,
        nonmanifold=True,
        loose=True,
        select=False,
    )
    check(
        "find_problem clean cube -> all zero",
        all(
            c[k] == 0
            for k in (
                "ngons",
                "concave",
                "nonplanar",
                "interior",
                "nonmanifold",
                "loose",
            )
        ),
        f"{ {k: c[k] for k in c if not k.startswith('_')} }",
    )

    # ngons: an n-gon circle fill (one >4-sided face)
    reset()
    bpy.ops.mesh.primitive_circle_add(vertices=8, fill_type="NGON")
    o = bpy.context.active_object
    c = btk.Diagnostics.find_problem_geometry(o, ngons=True, select=True)
    check("find_problem detects 1 ngon", c["ngons"] == 1, f"ngons={c['ngons']}")
    check("find_problem ngon mode=FACE", c["_mode"] == "FACE", c["_mode"])
    check("find_problem ngon flagged selected", any(p.select for p in o.data.polygons))

    # find_problem from EDIT mode: select flags must survive the round-trip (regression for the
    # missing @_object_mode guard — a live edit bmesh would otherwise clobber bm.to_mesh writes).
    reset()
    bpy.ops.mesh.primitive_circle_add(vertices=8, fill_type="NGON")
    o = bpy.context.active_object
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    btk.Diagnostics.find_problem_geometry(o, ngons=True, select=True)
    check(
        "find_problem from EDIT restores EDIT mode", o.mode == "EDIT", f"mode={o.mode}"
    )
    bpy.ops.object.mode_set(mode="OBJECT")  # flush -> select flags must still be there
    check(
        "find_problem from EDIT keeps the ngon selected",
        any(p.select for p in o.data.polygons),
    )

    # nonplanar: a quad with one vertex lifted off the plane is non-planar; a flat plane is planar
    reset()
    bm = bmesh.new()
    vs = [bm.verts.new(co) for co in ((0, 0, 0), (1, 0, 0), (1, 1, 0.5), (0, 1, 0))]
    bm.faces.new(vs)
    me = bpy.data.meshes.new("NP")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("NP", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, nonplanar=True, select=False)
    check(
        "find_problem detects non-planar quad",
        c["nonplanar"] == 1,
        f"nonplanar={c['nonplanar']}",
    )
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    c = btk.Diagnostics.find_problem_geometry(o, nonplanar=True, select=False)
    check(
        "find_problem flat plane -> planar",
        c["nonplanar"] == 0,
        f"nonplanar={c['nonplanar']}",
    )

    # nonmanifold: a cube with one face deleted -> 4 boundary (1-face) edges
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.faces.ensure_lookup_table()
    bm.faces.remove(bm.faces[0])
    me = bpy.data.meshes.new("Open")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Open", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, nonmanifold=True, select=False)
    check(
        "find_problem detects 4 nonmanifold (boundary) edges",
        c["nonmanifold"] == 4,
        f"nonmanifold={c['nonmanifold']}",
    )
    check("find_problem nonmanifold mode=EDGE", c["_mode"] == "EDGE", c["_mode"])

    # concave: a dart-shaped quad (one reflex vertex) is concave; a square plane is convex
    reset()
    bm = bmesh.new()
    vs = [bm.verts.new(co) for co in ((0, 0, 0), (2, 0, 0), (0.5, 0.5, 0), (0, 2, 0))]
    bm.faces.new(vs)
    me = bpy.data.meshes.new("Dart")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Dart", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, concave=True, select=False)
    check(
        "find_problem detects concave dart quad",
        c["concave"] == 1,
        f"concave={c['concave']}",
    )
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    c = btk.Diagnostics.find_problem_geometry(o, concave=True, select=False)
    check(
        "find_problem square plane -> not concave",
        c["concave"] == 0,
        f"concave={c['concave']}",
    )

    # interior: a face whose every edge is shared by >2 faces (a partition face inside a box).
    # Build two cubes sharing the middle wall, then add a duplicate of that shared wall.
    reset()
    bm = bmesh.new()
    # 6 verts of one quad wall shared by faces on both sides -> make the wall edges 3-face
    # Simplest reliable construction: a "fin" — a quad whose 4 edges each also border two
    # other faces. Use bmesh create_grid won't do it; instead fan three faces around one edge.
    v = [
        bm.verts.new(co)
        for co in (
            (0, 0, 0),
            (1, 0, 0),
            (1, 1, 0),
            (0, 1, 0),  # base quad 0-3
            (1, 0, 1),
            (1, 1, 1),  # +Z wall pts 4-5
            (1, 0, -1),
            (1, 1, -1),  # -Z wall pts 6-7
        )
    ]
    bm.faces.new((v[0], v[1], v[2], v[3]))  # base
    bm.faces.new((v[1], v[4], v[5], v[2]))  # +Z, shares edge v1-v2
    bm.faces.new(
        (v[1], v[6], v[7], v[2])
    )  # -Z, shares edge v1-v2  -> edge v1-v2 has 3 faces
    me = bpy.data.meshes.new("Fin")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Fin", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, nonmanifold=True, select=False)
    check(
        "find_problem detects nonmanifold shared edge",
        c["nonmanifold"] >= 1,
        f"nonmanifold={c['nonmanifold']}",
    )

    # loose: a cube plus an unconnected vertex + a wire edge
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    a = bm.verts.new((5, 5, 5))
    b = bm.verts.new((6, 5, 5))
    bm.edges.new((a, b))  # wire edge
    bm.verts.new((9, 9, 9))  # loose vert
    me = bpy.data.meshes.new("Loose")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Loose", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, loose=True, select=False)
    check(
        "find_problem detects loose (1 wire edge + 1 vert)",
        c["loose"] == 2,
        f"loose={c['loose']}",
    )

    # quads: a default cube is 6 quad faces (Maya "Quads")
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    c = btk.Diagnostics.find_problem_geometry(o, quads=True, select=True)
    check(
        "find_problem detects 6 quads on a cube", c["quads"] == 6, f"quads={c['quads']}"
    )
    check("find_problem quads mode=FACE", c["_mode"] == "FACE", c["_mode"])
    check("find_problem quads flagged selected", all(p.select for p in o.data.polygons))

    # zero_area_faces: a collinear triangle has ~0 area; a clean plane does not (Maya "Zero Face Area")
    reset()
    bm = bmesh.new()
    vs = [bm.verts.new(co) for co in ((0, 0, 0), (1, 0, 0), (2, 0, 0))]
    bm.faces.new(vs)
    me = bpy.data.meshes.new("ZA")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("ZA", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, zero_area_faces=True, select=False)
    check(
        "find_problem detects 1 zero-area face",
        c["zero_area_faces"] == 1,
        f"za={c['zero_area_faces']}",
    )
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    c = btk.Diagnostics.find_problem_geometry(o, zero_area_faces=True, select=False)
    check(
        "find_problem flat plane -> no zero-area face",
        c["zero_area_faces"] == 0,
        f"za={c['zero_area_faces']}",
    )

    # zero_length_edges: an edge between two coincident verts (Maya "Zero Length Edges")
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    a = bm.verts.new((3, 3, 3))
    b = bm.verts.new((3, 3, 3))
    bm.edges.new((a, b))  # coincident
    me = bpy.data.meshes.new("ZL")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("ZL", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, zero_length_edges=True, select=False)
    check(
        "find_problem detects 1 zero-length edge",
        c["zero_length_edges"] == 1,
        f"zl={c['zero_length_edges']}",
    )
    check("find_problem zero-length mode=EDGE", c["_mode"] == "EDGE", c["_mode"])

    # zero_uv_area: a cube UV-mapped with one face collapsed to a point (Maya "Zero UV Face Area")
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    uv = bm.loops.layers.uv.new("UVMap")
    square = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for fi, face in enumerate(bm.faces):
        for li, loop in enumerate(face.loops):
            loop[uv].uv = (0.0, 0.0) if fi == 0 else square[li]
    me = bpy.data.meshes.new("ZUV")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("ZUV", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, zero_uv_area=True, select=False)
    check(
        "find_problem detects 1 zero-UV-area face",
        c["zero_uv_area"] == 1,
        f"zuv={c['zero_uv_area']}",
    )
    # no UV layer -> contributes nothing
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    me = bpy.data.meshes.new("NoUV")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("NoUV", me)
    bpy.context.collection.objects.link(o)
    c = btk.Diagnostics.find_problem_geometry(o, zero_uv_area=True, select=False)
    check(
        "find_problem zero-UV with no UV layer -> 0",
        c["zero_uv_area"] == 0,
        f"zuv={c['zero_uv_area']}",
    )

    # get_overlapping_faces: two coincident faces on distinct vert sets -> 1 overlap
    reset()
    bm = bmesh.new()
    quad = ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))
    bm.faces.new([bm.verts.new(co) for co in quad])
    bm.faces.new([bm.verts.new(co) for co in quad])  # coincident, separate verts
    me = bpy.data.meshes.new("OV")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("OV", me)
    bpy.context.collection.objects.link(o)
    check(
        "get_overlapping_faces detects 1 coincident face",
        btk.get_overlapping_faces(o, select=True) == 1,
    )
    n2 = btk.get_overlapping_faces(o, delete=True)
    check(
        "get_overlapping_faces delete removes the dupe",
        n2 == 1 and len(o.data.polygons) == 1,
        f"n={n2} faces={len(o.data.polygons)}",
    )
    reset()
    bpy.ops.mesh.primitive_plane_add()
    o = bpy.context.active_object
    check("get_overlapping_faces clean plane -> 0", btk.get_overlapping_faces(o) == 0)

    # get_overlapping_duplicates: two cubes at the same spot -> 1 duplicate (a sphere is not)
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    b = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 0))
    dupes = btk.get_overlapping_duplicates()
    check(
        "get_overlapping_duplicates finds 1 coincident cube (not the sphere)",
        len(dupes) == 1 and dupes[0] in (a, b),
        f"{[d.name for d in dupes]}",
    )
    named = btk.get_overlapping_duplicates(objects=[a.name, b.name, "Nope"])
    check(
        "get_overlapping_duplicates takes object names (an operation's arguments)",
        [d.name for d in named] == [d.name for d in dupes],
        f"{[d.name for d in named]}",
    )
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    check(
        "get_overlapping_duplicates spaced cubes -> 0",
        btk.get_overlapping_duplicates() == [],
    )
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    keep = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    twin = bpy.context.active_object
    check(
        "get_overlapping_duplicates retain keeps the given, reports the twin",
        btk.get_overlapping_duplicates(retain=[keep]) == [twin],
    )

    # get_similar_mesh: two identical cubes match by face count; a sphere does not
    reset()
    bpy.ops.mesh.primitive_cube_add()
    c1 = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    c2 = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(location=(6, 0, 0))
    sp = bpy.context.active_object
    res = btk.get_similar_mesh([c1], face=True, select=True)
    check(
        "get_similar_mesh matches the twin cube, not the sphere",
        c2 in res and sp not in res,
        f"{[o.name for o in res]}",
    )
    check(
        "get_similar_mesh selected the match only",
        c2.select_get() and not sp.select_get(),
    )
    check("get_similar_mesh excludes the reference by default", c1 not in res)
    check(
        "get_similar_mesh inc_orig includes the reference",
        c1 in btk.get_similar_mesh([c1], face=True, inc_orig=True),
    )
    check("get_similar_mesh with no criteria -> []", btk.get_similar_mesh([c1]) == [])

    # bounding_box: same-size cubes match; a 3x cube does not (tight tolerance)
    reset()
    bpy.ops.mesh.primitive_cube_add(size=2)
    a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=2, location=(5, 0, 0))
    b = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=6, location=(12, 0, 0))
    big = bpy.context.active_object
    res = btk.get_similar_mesh([a], bounding_box=True, tolerance=0.01)
    check(
        "get_similar_mesh bbox matches same-size, excludes 3x",
        b in res and big not in res,
        f"{[o.name for o in res]}",
    )

    # shell: two 2-shell objects match each other; a 1-shell cube does not
    reset()
    bpy.ops.mesh.primitive_cube_add()
    one = bpy.context.active_object  # 1 shell

    def _two_shell(loc):
        bpy.ops.mesh.primitive_cube_add(location=loc)
        p = bpy.context.active_object
        bpy.ops.mesh.primitive_cube_add(location=(loc[0], loc[1], loc[2] + 5))
        q = bpy.context.active_object
        bpy.ops.object.select_all(action="DESELECT")
        p.select_set(True)
        q.select_set(True)
        bpy.context.view_layer.objects.active = p
        bpy.ops.object.join()
        return p

    ta = _two_shell((4, 0, 0))
    tb = _two_shell((8, 0, 0))
    res = btk.get_similar_mesh([ta], shell=True, tolerance=0)
    check(
        "get_similar_mesh shell: 2-shell matches 2-shell, not 1-shell",
        tb in res and one not in res,
        f"{[o.name for o in res]}",
    )

    # regression: an object in another scene is in bpy.data.objects but NOT the active view layer —
    # it must be ignored (matching it + select_set would otherwise raise).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    main_cube = bpy.context.active_object
    other = bpy.data.scenes.new("Other")
    ob = bpy.data.meshes.new("OtherCube")
    _b = bmesh.new()
    bmesh.ops.create_cube(_b, size=2.0)
    _b.to_mesh(ob)
    _b.free()
    oc = bpy.data.objects.new("OtherCube", ob)
    other.collection.objects.link(oc)
    res = btk.get_similar_mesh([main_cube], face=True, select=True)
    check(
        "get_similar_mesh ignores other-scene objects (no crash, not matched)",
        oc not in res,
        f"{[o.name for o in res]}",
    )
    bpy.data.scenes.remove(other)

    # separate_objects by_material: a 2-material cube splits into 2; rename names the parts
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    o.name = "Split"
    o.data.materials.append(bpy.data.materials.new("M1"))
    o.data.materials.append(bpy.data.materials.new("M2"))
    for i, p in enumerate(o.data.polygons):
        p.material_index = i % 2
    new = btk.separate_objects([o], by_material=True, rename=True)
    check(
        "separate_objects by_material -> 1 new part", len(new) == 1, f"new={len(new)}"
    )
    check(
        "separate_objects rename -> base + _part01",
        sorted(x.name for x in [o] + new) == ["Split", "Split_part01"],
        f"{sorted(x.name for x in [o] + new)}",
    )

    # separate_objects loose: a mesh with two disjoint shells -> 1 new object
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    r = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.translate(bm, verts=r["verts"], vec=(5, 0, 0))
    me = bpy.data.meshes.new("Two")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("Two", me)
    bpy.context.collection.objects.link(ob)
    new = btk.separate_objects([ob], by_material=False)
    check(
        "separate_objects loose -> 1 new part from 2 shells",
        len(new) == 1,
        f"new={len(new)}",
    )

    # combine_objects plain: two cubes -> one mesh (12 faces), named after the first
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    a = bpy.context.active_object
    a.name = "CombA"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    b = bpy.context.active_object
    b.name = "CombB"
    res = btk.combine_objects([a, b])
    check(
        "combine_objects plain -> single object",
        res is not None and res.name == "CombA",
        f"res={getattr(res, 'name', res)}",
    )
    check(
        "combine_objects plain -> 12 faces (6+6)",
        res is not None and faces(res) == 12,
        f"n={faces(res) if res else '?'}",
    )
    check(
        "combine_objects plain -> only one object left",
        len(bpy.data.objects) == 1,
        f"objs={len(bpy.data.objects)}",
    )

    # combine_objects: a differently named UV map joins the first object's map by index.
    # Bug: join merges UV maps BY NAME, so CombB's "UVChannel_1" stayed a separate map
    # and the primary map held only CombA's UVs. Fixed: 2026-10-02.
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    b = bpy.context.active_object
    b.data.uv_layers[0].name = "UVChannel_1"
    primary = a.data.uv_layers[0].name
    res = btk.combine_objects([a, b])
    layers = res.data.uv_layers if res is not None else []
    mapped = [sum(1 for d in uv.data if d.uv.length > 1e-6) for uv in layers]
    check(
        "combine_objects aligns differently named UV maps by index",
        [uv.name for uv in layers] == [primary] and mapped == [48],
        f"maps={[uv.name for uv in layers]} mapped={mapped}",
    )

    # ...but a map already named like one of the first object's maps (at another
    # index) stays put: index alignment must not steal it from the by-name merge.
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    a = bpy.context.active_object
    primary = a.data.uv_layers[0].name
    a.data.uv_layers.new(name="lightmap")
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    b = bpy.context.active_object
    b.data.uv_layers[0].name = "UVChannel_1"
    b.data.uv_layers.new(name=primary)
    res = btk.combine_objects([a, b])
    uv = res.data.uv_layers.get(primary) if res is not None else None
    mapped = sum(1 for d in uv.data if d.uv.length > 1e-6) if uv else 0
    check(
        "combine_objects keeps a map already paired by name",
        mapped == 48,
        f"maps={[m.name for m in res.data.uv_layers] if res else res} mapped={mapped}",
    )

    # combine_objects fewer than 2 meshes -> None (no-op)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    only = bpy.context.active_object
    check("combine_objects <2 meshes -> None", btk.combine_objects([only]) is None)

    # combine_objects group_by_material: 4 cubes, 2 share matX, 2 share matY -> 2 combined meshes
    reset()
    matX = bpy.data.materials.new("MatX")
    matY = bpy.data.materials.new("MatY")
    cubes = []
    for i, mat in enumerate((matX, matX, matY, matY)):
        bpy.ops.mesh.primitive_cube_add(location=(i * 3, 0, 0))
        c = bpy.context.active_object
        c.data.materials.append(mat)
        cubes.append(c)
    res = btk.combine_objects(cubes, group_by_material=True)
    check(
        "combine_objects group_by_material -> 2 meshes",
        isinstance(res, list) and len(res) == 2,
        f"res={[o.name for o in res] if isinstance(res, list) else res}",
    )
    check(
        "combine_objects group_by_material -> each 12 faces",
        isinstance(res, list) and all(faces(o) == 12 for o in res),
        f"faces={[faces(o) for o in res] if isinstance(res, list) else '?'}",
    )

    # combine_objects cluster_by_distance: 4 same-material cubes in 2 far-apart pairs -> 2 meshes
    reset()
    matZ = bpy.data.materials.new("MatZ")
    cubes = []
    for loc in ((0, 0, 0), (2, 0, 0), (100, 0, 0), (102, 0, 0)):
        bpy.ops.mesh.primitive_cube_add(location=loc)
        c = bpy.context.active_object
        c.data.materials.append(matZ)
        cubes.append(c)
    res = btk.combine_objects(
        cubes, group_by_material=True, cluster_by_distance=True, threshold=10.0
    )
    check(
        "combine_objects cluster_by_distance -> 2 clusters",
        isinstance(res, list) and len(res) == 2,
        f"res={[o.name for o in res] if isinstance(res, list) else res}",
    )
    # Without clustering the same set collapses to one mesh (shared material).
    reset()
    cubes = []
    for loc in ((0, 0, 0), (2, 0, 0), (100, 0, 0), (102, 0, 0)):
        bpy.ops.mesh.primitive_cube_add(location=loc)
        c = bpy.context.active_object
        c.data.materials.append(matZ)
        cubes.append(c)
    res = btk.combine_objects(cubes, group_by_material=True, cluster_by_distance=False)
    check(
        "combine_objects no-cluster -> 1 mesh for shared material",
        isinstance(res, list) and len(res) == 1,
        f"res={[o.name for o in res] if isinstance(res, list) else res}",
    )

    # loft: bridge 3 stacked profile curves -> a mesh with (rings-1)*(n-1) quads
    reset()

    def _poly_curve(name, pts):
        cu = bpy.data.curves.new(name, "CURVE")
        cu.dimensions = "3D"
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for i, p in enumerate(pts):
            sp.points[i].co = (p[0], p[1], p[2], 1.0)
        ob = bpy.data.objects.new(name, cu)
        bpy.context.collection.objects.link(ob)
        return ob

    profs = [
        _poly_curve(f"P{z}", [(0, 0, z), (1, 0, z), (2, 0, z), (3, 0, z)])
        for z in (0, 1, 2)
    ]
    lofted = (btk.NurbsUtils.loft(profs, close=False, sectionSpans=1) or [None])[0]
    check(
        "loft -> a new mesh object",
        lofted is not None and lofted.type == "MESH",
        f"{getattr(lofted, 'type', lofted)}",
    )
    check(
        "loft -> (3 rings-1)*(4 pts-1) = 6 quads",
        lofted is not None and len(lofted.data.polygons) == 6,
        f"faces={len(lofted.data.polygons) if lofted else '?'}",
    )

    # loft section_spans=2 doubles the ring gaps: (2*2 rings-1)*(4-1) -> 5 ring-gaps * 3 = ... ->
    # 3 profiles + 1 interp each gap = 5 rings -> 4*3 = 12 quads
    reset()
    profs = [
        _poly_curve(f"Q{z}", [(0, 0, z), (1, 0, z), (2, 0, z), (3, 0, z)])
        for z in (0, 1, 2)
    ]
    lofted = (btk.NurbsUtils.loft(profs, sectionSpans=2) or [None])[0]
    check(
        "loft section_spans=2 -> 12 quads",
        lofted is not None and len(lofted.data.polygons) == 12,
        f"faces={len(lofted.data.polygons) if lofted else '?'}",
    )

    # loft close=True bridges last->first: 3 profiles -> 4 ring-gaps -> 3*3 = 9 quads
    reset()
    profs = [
        _poly_curve(f"R{z}", [(0, 0, z), (1, 0, z), (2, 0, z), (3, 0, z)])
        for z in (0, 1, 2)
    ]
    lofted = (btk.NurbsUtils.loft(profs, close=True) or [None])[0]
    check(
        "loft close=True -> 9 quads (periodic)",
        lofted is not None and len(lofted.data.polygons) == 9,
        f"faces={len(lofted.data.polygons) if lofted else '?'}",
    )

    # loft with <2 profiles -> None
    reset()
    one = _poly_curve("Solo", [(0, 0, 0), (1, 0, 0)])
    check("loft <2 profiles -> []", btk.NurbsUtils.loft([one]) == [])

    # detach_components: select 2 faces of a cube in edit mode, then detach
    def select_faces(o, idxs):
        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bm = bmesh.from_edit_mesh(o.data)
        bm.faces.ensure_lookup_table()
        for f in bm.faces:
            f.select = False
        for i in idxs:
            bm.faces[i].select = True
        bmesh.update_edit_mesh(o.data)

    # separate only: 2 faces -> 1 new object (2 faces); original loses them (4 faces)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0, 1])
    new = btk.detach_components(duplicate=False, separate=True, separate_each=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components separate -> 1 new object", len(new) == 1, f"new={len(new)}"
    )
    check(
        "detach_components separate -> new has 2 faces",
        new and faces(new[0]) == 2,
        f"n={faces(new[0]) if new else '?'}",
    )
    check(
        "detach_components separate -> original has 4 faces",
        faces(o) == 4,
        f"n={faces(o)}",
    )

    # duplicate + separate: original keeps all 6 faces, new object gets the 2-face copy
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0, 1])
    new = btk.detach_components(duplicate=True, separate=True, separate_each=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components duplicate keeps original intact (6 faces)",
        faces(o) == 6,
        f"n={faces(o)}",
    )
    check(
        "detach_components duplicate -> new copy has 2 faces",
        new and faces(new[0]) == 2,
        f"n={faces(new[0]) if new else '?'}",
    )

    # separate_each: 2 selected faces -> 2 separate single-face objects
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0, 1])
    new = btk.detach_components(duplicate=False, separate=True, separate_each=True)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components separate_each -> 2 objects", len(new) == 2, f"new={len(new)}"
    )
    check(
        "detach_components separate_each -> each has 1 face",
        all(faces(n) == 1 for n in new),
        f"faces={[faces(n) for n in new]}",
    )

    # separate=False: split in place -> no new object, original stays one object (still 6 faces)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0, 1])
    before_n = len(bpy.data.objects)
    new = btk.detach_components(duplicate=False, separate=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components separate=False -> no new object",
        new == [] and len(bpy.data.objects) == before_n,
        f"new={len(new)} objs={len(bpy.data.objects)}",
    )
    check(
        "detach_components separate=False -> original keeps all 6 faces",
        faces(o) == 6,
        f"n={faces(o)}",
    )

    def islands(o):
        """Number of connected vertex islands in ``o``'s mesh (loose parts)."""
        bm = bmesh.new()
        bm.from_mesh(o.data)
        seen, count = set(), 0
        for v in bm.verts:
            if v in seen:
                continue
            count += 1
            stack, seen = [v], seen | {v}
            while stack:
                for e in stack.pop().link_edges:
                    for w in (e.verts[0], e.verts[1]):
                        if w not in seen:
                            seen.add(w)
                            stack.append(w)
        bm.free()
        return count

    def select_adjacent_pair(o):
        """Select face 0 plus a face sharing an edge with it (so 'kept together' and 'per
        face' give different island counts — an opposite pair is already 2 islands)."""
        bpy.ops.object.mode_set(mode="OBJECT")
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()
        neighbor = next(
            f.index
            for e in bm.faces[0].edges
            for f in e.link_faces
            if f.index != bm.faces[0].index
        )
        bm.free()
        select_faces(o, [0, neighbor])

    # separate=False + separate_each: mirrors Maya's keepFacesTogether=False — the faces are
    # chipped apart from EACH OTHER in place (one loose island per face), not just split off
    # as a single connected patch. Regression: this path returned early from mesh.split and
    # ignored separate_each entirely, so the checkbox silently did nothing.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_adjacent_pair(o)
    btk.detach_components(duplicate=False, separate=False, separate_each=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components in place, faces together -> body + 1 patch",
        islands(o) == 2,
        f"islands={islands(o)}",
    )

    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_adjacent_pair(o)
    new = btk.detach_components(duplicate=False, separate=False, separate_each=True)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components in place, separate_each -> body + one island per face",
        islands(o) == 3,
        f"islands={islands(o)}",
    )
    check(
        "detach_components in place, separate_each -> still one object, 6 faces",
        new == [] and faces(o) == 6,
        f"new={len(new)} n={faces(o)}",
    )

    # center_pivot (default): each detached object's origin lands on its own bbox center,
    # not the source cube's origin at world (0,0,0).
    from blendertk.xform_utils._xform_utils import XformUtils

    def origin_at_bbox_center(o):
        mn, mx = XformUtils.get_world_bbox(o)
        center = (mn + mx) / 2.0
        return (o.matrix_world.translation - center).length < 1e-4

    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0, 1])
    new = btk.detach_components(duplicate=False, separate=True, separate_each=True)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components center_pivot -> each object centered separately",
        new and all(origin_at_bbox_center(n) for n in new),
        f"offsets={[round((XformUtils.get_world_bbox(n)[0] + XformUtils.get_world_bbox(n)[1]).length, 4) for n in new] if new else '?'}",
    )

    # center_pivot=False: origin left where the source had it (world origin), NOT recentered.
    # Single face so it's a real contrast: center_pivot=True would move the origin to (-1,0,0);
    # =False must leave it at (0,0,0).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0])
    new = btk.detach_components(
        duplicate=False, separate=True, separate_each=False, center_pivot=False
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components center_pivot=False -> origin left at source (0,0,0)",
        new and new[0].matrix_world.translation.length < 1e-4,
        f"loc={tuple(round(v, 4) for v in new[0].matrix_world.translation) if new else '?'}",
    )

    # plain separate (separate_each=False, center_pivot default on): the single new object's
    # origin recenters on its OWN bbox. Use a single face so its bbox center is off world origin
    # (faces [0,1] are opposite -> symmetric extract centered at 0,0,0, which can't tell centered
    # from uncentered apart).
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    select_faces(o, [0])
    new = btk.detach_components(duplicate=False, separate=True, separate_each=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "detach_components separate center_pivot -> new object centered on its own bbox",
        new
        and origin_at_bbox_center(new[0])
        and new[0].matrix_world.translation.length > 1e-4,
        f"loc={tuple(round(v, 4) for v in new[0].matrix_world.translation) if new else '?'}",
    )

    # detach_components requires edit mode (object mode -> no-op, returns [])
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    check(
        "detach_components in object mode -> [] (no crash)",
        btk.detach_components(separate=True) == [],
    )

    # non-mesh objects are ignored (empty)
    reset()
    bpy.ops.object.empty_add()
    e = bpy.context.active_object
    btk.triangulate(e)
    btk.decimate(e)
    btk.set_subdivision(e)
    btk.Diagnostics.find_problem_geometry(e, ngons=True)
    check("non-mesh ignored (no crash)", True)

    # ungroup_objects: the same group passed twice must not crash. The Maya twin
    # guards this explicitly (`if not cmds.objExists(grp): continue`); without it
    # the second remove() hits a freed StructRNA, the caller gets a
    # ReferenceError, and every later group in the list is skipped.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    child = bpy.context.active_object
    grp = bpy.data.objects.new("grp_dup", None)
    bpy.context.scene.collection.objects.link(grp)
    child.parent = grp
    try:
        freed = btk.EditUtils.ungroup_objects([grp, grp])
        check("ungroup: duplicate group in input is tolerated", freed == [child],
              f"freed={[o.name for o in freed]}")
    except Exception as exc:
        check("ungroup: duplicate group in input is tolerated", False, repr(exc))

    # ---- detach_components separate_each: the explode must return exactly what the
    # pre-optimization nested per-iteration diff returned. The loop now takes ONE
    # bpy.data.objects snapshot before it and ONE difference after, instead of a
    # set() + full RNA walk per source object.

    def _reference_explode():
        """Replay of the ORIGINAL nested-diff algorithm, for equivalence pinning."""
        _before = set(bpy.data.objects)
        bpy.ops.mesh.separate(type="SELECTED")
        _new = [o for o in bpy.data.objects if o not in _before]
        bpy.ops.object.mode_set(mode="OBJECT")
        _exploded = []
        for _obj in _new:
            bpy.ops.object.select_all(action="DESELECT")
            _obj.select_set(True)
            bpy.context.view_layer.objects.active = _obj
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.edge_split()
            _b2 = set(bpy.data.objects)
            try:
                bpy.ops.mesh.separate(type="LOOSE")
            except RuntimeError:
                pass
            bpy.ops.object.mode_set(mode="OBJECT")
            _exploded.extend([o for o in bpy.data.objects if o not in _b2])
        return [o.name for o in _new + _exploded]

    def _build_explode_fixture(n_sources, subdiv, filler=0):
        """``n_sources`` grid meshes all in EDIT mode with every face selected."""
        reset()
        objs = []
        for i in range(n_sources):
            bpy.ops.mesh.primitive_grid_add(
                x_subdivisions=subdiv, y_subdivisions=subdiv, location=(i * 5, 0, 0)
            )
            objs.append(bpy.context.view_layer.objects.active)
        for i in range(filler):
            bpy.ops.object.empty_add(location=(0, i * 2, 0))
        bpy.ops.object.select_all(action="DESELECT")
        for o in objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = objs[0]
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        return objs

    # --- single source (the shape the production slot drives): list-identical.
    _build_explode_fixture(1, 6)
    ref_names = _reference_explode()
    bpy.ops.object.mode_set(mode="OBJECT")

    _build_explode_fixture(1, 6)
    got = btk.detach_components(duplicate=False, separate=True, separate_each=True,
                                center_pivot=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    got_names = [o.name for o in got]
    check("detach separate_each: same object LIST as the nested-diff original",
          got_names == ref_names, f"{len(got_names)} vs {len(ref_names)}")
    check("detach separate_each: one object per face of the source grid",
          len(got_names) == 36 and all(faces(o) == 1 for o in got),
          f"n={len(got_names)}")

    # --- several sources in edit mode at once (the case that was nested): the loop
    # only ADDS objects, so the single post-loop difference is the same SET. Order
    # within the exploded tail becomes global name order rather than per-source
    # grouping -- no caller reads it (tentacle's polygons.tb005 discards the return,
    # and _centered/center_pivot is per-object).
    _build_explode_fixture(4, 6)
    ref_names = sorted(_reference_explode())
    bpy.ops.object.mode_set(mode="OBJECT")

    _build_explode_fixture(4, 6)
    got = btk.detach_components(duplicate=False, separate=True, separate_each=True,
                                center_pivot=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    check("detach separate_each (4 sources): same object SET as the nested original",
          sorted(o.name for o in got) == ref_names,
          f"{len(got)} vs {len(ref_names)}")
    check("detach separate_each (4 sources): no duplicates in the result",
          len(set(got)) == len(got), f"n={len(got)}")
    check("detach separate_each (4 sources): every result is a single-face object",
          all(faces(o) == 1 for o in got))


    # ---- get_symmetry / set_symmetry: mayatk's names (tentacle's symmetry panel) -------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    sym_a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(4, 0, 0))
    sym_b = bpy.context.active_object
    btk.CoreUtils.select([sym_a, sym_b])  # replace: sym_a is active
    state = btk.EditUtils.set_symmetry(axis="x", state=True)
    check(
        "set_symmetry: the axis on every selected mesh, the active mesh's state back",
        sym_a.data.use_mirror_x
        and sym_b.data.use_mirror_x
        and state == {"enabled": True, "axes": ["x"], "space": "object", "by_axis": True},
        f"{state}",
    )
    btk.EditUtils.set_symmetry(axis="Y", state=True)
    state = btk.EditUtils.set_symmetry(axis="x", state=False)
    check("set_symmetry: each axis is its own flag", state["axes"] == ["y"], f"{state}")
    state = btk.EditUtils.set_symmetry(space="topo")
    check(
        "set_symmetry space='topo' matches by topology",
        sym_b.data.use_mirror_topology and state["space"] == "topo",
        f"{state}",
    )
    state = btk.EditUtils.set_symmetry(space="object")
    check(
        "set_symmetry space='object' matches by position",
        not sym_a.data.use_mirror_topology and state["space"] == "object",
        f"{state}",
    )
    try:
        btk.EditUtils.set_symmetry(space="world")
        check("set_symmetry: a space Blender lacks raises ValueError", False)
    except ValueError:
        check("set_symmetry: a space Blender lacks raises ValueError", True)
    btk.CoreUtils.select([])
    try:
        btk.EditUtils.set_symmetry(axis="z", state=True)
        check("set_symmetry with no mesh selected raises ValueError", False)
    except ValueError:
        check(
            "set_symmetry with no mesh selected raises ValueError",
            not sym_a.data.use_mirror_z,
        )
    check(
        "get_symmetry with no active mesh: no space, nothing enabled",
        btk.EditUtils.get_symmetry()
        == {"enabled": False, "axes": [], "space": None, "by_axis": True},
    )

    # ---- the shared Edit panel's Create / Convert / Delete
    def _clear():
        if bpy.context.view_layer.objects.active and bpy.context.view_layer.objects.active.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for _o in list(bpy.data.objects):
            bpy.data.objects.remove(_o, do_unlink=True)

    _clear()
    _types = btk.Primitives.get_primitive_types()
    check(
        "Primitives.get_primitive_types: Maya's categories, Blender's items",
        list(_types) == ["Polygon", "NURBS", "Curve", "Helper", "Light"]
        and "Monkey" in _types["Polygon"] and "Directional" in _types["Light"],
        f"{list(_types)}",
    )
    _missing = []
    for _cat, _names in _types.items():
        for _name in _names:
            _clear()
            try:
                _made = btk.Primitives.create(_cat, _name)
            except Exception as _e:  # noqa: BLE001 - a raise is the failure reported
                _missing.append(f"{_cat}/{_name}: {_e}")
                continue
            if _made is None:
                _missing.append(f"{_cat}/{_name}: nothing made")
    check("Primitives.create makes every listed item", _missing == [], f"{_missing}")

    _clear()
    btk.Primitives.create("Helper", "Null Group")
    _null = bpy.context.view_layer.objects.active
    check(
        "Primitives.create Helper/Null Group: a typed group Empty, its arrows kept",
        _null is not None and _null.get("maya_node_type") == "group"
        and _null.empty_display_type == "ARROWS",
    )
    _clear()
    bpy.ops.mesh.primitive_plane_add()
    _plane = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT")
    btk.Primitives.create("Polygon", "Cube")
    _plane.update_from_editmode()
    check(
        "Primitives.create from Edit Mode makes a new object (Object Mode first)",
        len(bpy.data.objects) == 2 and len(_plane.data.vertices) == 4
        and _plane.mode == "OBJECT",
        f"objects={len(bpy.data.objects)} plane verts={len(_plane.data.vertices)}",
    )
    try:
        btk.Primitives.create("Polygon", "Teapot")
        check("Primitives.create refuses an unknown item", False)
    except ValueError:
        check("Primitives.create refuses an unknown item", True)

    _clear()
    _ctrl = btk.Controls.create("circle", name="SelCtrl", select=True)
    check(
        "Controls.create(select=True): the control alone selected and active",
        btk.CoreUtils.selected_objects() == [_ctrl]
        and btk.CoreUtils.active_object() is _ctrl,
    )

    _clear()
    bpy.ops.curve.primitive_bezier_circle_add()
    _crv = bpy.context.active_object
    btk.EditUtils.convert_objects(None, "Mesh")
    check("convert_objects(None, 'Mesh'): curve -> MESH", _crv.type == "MESH", _crv.type)
    btk.CoreUtils.select([])
    check(
        "convert_objects with nothing selected is []",
        btk.EditUtils.convert_objects(None, "Mesh") == [],
    )
    _clear()
    bpy.ops.mesh.primitive_cube_add()
    _src = bpy.context.active_object
    bpy.ops.object.duplicate_move_linked()
    _dup = bpy.context.active_object
    btk.CoreUtils.select([_dup])
    btk.EditUtils.convert_objects(None, "Instance to Object")
    check(
        "convert_objects 'Instance to Object': the linked duplicate takes its own data",
        _dup.data != _src.data,
    )

    _clear()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=3, y_subdivisions=3)
    _grid = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    _bm = bmesh.from_edit_mesh(_grid.data)
    _bm.faces.ensure_lookup_table()
    min(_bm.faces, key=lambda f: f.calc_center_median().length).select_set(True)
    bmesh.update_edit_mesh(_grid.data)
    btk.EditUtils.delete_selected()
    bpy.ops.object.mode_set(mode="OBJECT")
    check(
        "delete_selected in face mode keeps the neighbours (9 -> 8 faces)",
        len(_grid.data.polygons) == 8,
        len(_grid.data.polygons),
    )
    btk.CoreUtils.select([_grid])
    btk.EditUtils.delete_selected()
    check("delete_selected in Object Mode deletes the object", len(bpy.data.objects) == 0)

    # ---- the polygons panel's object operations: mayatk's names and signatures
    def _cubes_touching():
        bpy.ops.object.select_all(action="DESELECT")
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
        a = bpy.context.active_object
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1, 0, 0))
        b = bpy.context.active_object
        both = btk.combine_objects([a, b], uninstance=False)
        return both if not isinstance(both, list) else both[0]

    both = _cubes_touching()
    btk.CoreUtils.select([both])
    check(
        "merge_vertices(None) in Object Mode welds every coincident vertex",
        btk.EditUtils.merge_vertices(None, tolerance=0.001) == [both]
        and len(both.data.vertices) == 12,
        f"{len(both.data.vertices)}",
    )
    btk.CoreUtils.select([])
    check("merge_vertices(None) with nothing selected is []", btk.EditUtils.merge_vertices(None) == [])

    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    base = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1, 1, 1))
    cutter = bpy.context.active_object
    btk.CoreUtils.select([cutter, base])
    bpy.context.view_layer.objects.active = base
    out = btk.EditUtils.boolean_objects(None, operation="difference", interactive=True)
    check(
        "boolean_objects(None): the active mesh is the base; interactive keeps the modifier",
        out == [base] and any(m.type == "BOOLEAN" for m in base.modifiers),
    )
    try:
        btk.EditUtils.boolean_objects([base, cutter], operation="xor")
        check("boolean_objects rejects an unknown operation", False)
    except ValueError:
        check("boolean_objects rejects an unknown operation", True)
    check("boolean_objects needs two meshes", btk.EditUtils.boolean_objects([base]) == [])

    both = _cubes_touching()
    parts = btk.EditUtils.separate_objects([both], group_by_material=True, select=True)
    check(
        "separate_objects(group_by_material): one Empty per material, selected",
        len(parts) == 1
        and parts[0].type == "EMPTY"
        and len(parts[0].children) == 2
        and btk.CoreUtils.selected_objects() == parts,
        f"{[(p.name, p.type) for p in parts]}",
    )

    # ---- subdivision ops (tentacle's composed SubdivisionSlots) -------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    sub_cube = bpy.context.active_object
    btk.CoreUtils.select([sub_cube])
    check("triangulate(None) acts on the selection",
          btk.EditUtils.triangulate(None) == [sub_cube] and faces(sub_cube) == 12,
          f"faces={faces(sub_cube)}")
    check("quadrangulate merges the triangles back",
          btk.EditUtils.quadrangulate(None) == [sub_cube] and faces(sub_cube) == 6,
          f"faces={faces(sub_cube)}")
    check("subdivide_mesh(None) adds faces",
          btk.EditUtils.subdivide_mesh(None) == [sub_cube] and faces(sub_cube) > 6)
    btk.CoreUtils.select([])
    for op in ("triangulate", "quadrangulate", "subdivide_mesh", "apply_subdivision",
               "decimate", "dissolve_coplanar"):
        check(f"{op}(None) with nothing selected -> [] (nothing runs)",
              getattr(btk.EditUtils, op)(None) == [])
    reset()
    bpy.ops.mesh.primitive_cube_add()
    sub_cube = bpy.context.active_object
    btk.EditUtils.set_subdivision([sub_cube], viewport_levels=1)
    check("apply_subdivision(None) applies the selection's Subsurf",
          btk.EditUtils.apply_subdivision(None) == [sub_cube]
          and not sub_cube.modifiers and faces(sub_cube) == 24)
    check("decimate takes Maya's delete_history (ignored)",
          btk.EditUtils.decimate([sub_cube], target=90.0, delete_history=False)
          == [sub_cube])
    # ---- decimate: a target and a max deviation (``ptk.MeshReduction``), mayatk's twin ----
    import warnings as _warnings

    def _triangles(o):
        return btk.LodUtils.triangles(o)

    def _ball(subdivisions=4):
        reset()
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdivisions)
        return bpy.context.active_object

    def _twin(o):
        twin = o.copy()
        twin.data = o.data.copy()
        bpy.context.scene.collection.objects.link(twin)
        return twin

    ball = _ball()
    n0 = _triangles(ball)
    btk.EditUtils.decimate([ball], target=25.0)
    check("decimate target is the percent of triangles kept",
          abs(_triangles(ball) - n0 * 0.25) <= n0 * 0.03, f"{n0}->{_triangles(ball)}")
    ball = _ball()
    btk.EditUtils.decimate([ball], target=400, unit="triangles", preserve_quads=False)
    check("decimate target as a triangle count", abs(_triangles(ball) - 400) <= 40, f"{_triangles(ball)}")
    ball = _ball()
    with _warnings.catch_warnings(record=True) as _caught:
        _warnings.simplefilter("always")
        btk.EditUtils.decimate([ball], percentage=75.0)
    check("decimate percentage still names the share removed",
          abs(_triangles(ball) - n0 * 0.25) <= n0 * 0.03
          and any("percentage" in str(w.message) for w in _caught), f"{_triangles(ball)}")
    ball = _ball()
    btk.EditUtils.decimate([ball], target=100.0)
    check("decimate target 100 leaves the mesh as it is",
          _triangles(ball) == n0 and not ball.modifiers)

    # held: 5% of a sphere strays far past 0.2% of its size -> the lightest that holds, and said
    ball = _ball()
    pristine = _twin(ball)
    said = []
    result = btk.EditUtils.decimate([ball], target=5.0, deviation=0.2, preserve_quads=False, note=said.append)
    held = _triangles(ball)
    strays = btk.Components.get_surface_deviation(ball, pristine)
    check("decimate held to a deviation stops where the shape would break",
          result == [ball] and n0 * 0.05 * 1.5 < held < n0 and strays <= 0.2 + 0.02,
          f"{n0}->{held}, strays {strays}")
    check("decimate held says the count it kept",
          len(said) == 1 and "fewer strays past 0.2% of its size" in said[0], said)
    check("decimate held leaves no trial and no modifier",
          {o.name for o in bpy.data.objects} == {ball.name, pristine.name} and not ball.modifiers,
          sorted(o.name for o in bpy.data.objects))

    # no target: the lightest within the deviation; a tighter one keeps more
    ball = _ball()
    pristine = _twin(ball)
    tight = _twin(ball)
    said = []
    btk.EditUtils.decimate([ball], target=None, deviation=1.0, preserve_quads=False, note=said.append)
    loose_count = _triangles(ball)
    strays = btk.Components.get_surface_deviation(ball, pristine)
    check("decimate to the lightest within a deviation",
          loose_count < n0 * 0.5 and strays <= 1.0 + 0.05 and said == [], f"{n0}->{loose_count}, strays {strays}, {said}")
    btk.EditUtils.decimate([tight], target=None, deviation=0.1, preserve_quads=False, note=said.append)
    check("a tighter deviation keeps more", _triangles(tight) > loose_count, f"{_triangles(tight)} vs {loose_count}")

    # held, the modifier kept live: the count that holds is the modifier's ratio
    ball = _ball()
    btk.EditUtils.decimate([ball], target=None, deviation=1.0, preserve_quads=False, apply=False,
                           note=lambda sentence: None)
    check("decimate held with apply=False keeps one live modifier at the count that holds",
          [m.type for m in ball.modifiers] == ["DECIMATE"] and len(ball.data.polygons) == n0
          and _triangles(ball) < n0 * 0.5, f"{[m.type for m in ball.modifiers]}, {_triangles(ball)}")

    # refused before anything changes
    ball = _ball(2)
    n_small = _triangles(ball)
    for wrong in ({"target": None}, {"target": 0}, {"target": 50, "unit": "vertices"},
                  {"target": 2, "unit": "triangles"}, {"deviation": 0}):
        try:
            btk.EditUtils.decimate([ball], **wrong)
            refused = False
        except ValueError:
            refused = True
        check(f"decimate refuses {wrong}", refused and _triangles(ball) == n_small)
    bpy.context.view_layer.objects.active = ball
    ball.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    for wrong in ({"deviation": 1.0}, {"target": 40, "unit": "triangles"}):
        try:
            btk.EditUtils.decimate([ball], **wrong)
            refused = ""
        except ValueError as error:
            refused = str(error)
        check(f"decimate (edit) refuses {wrong}: asked of a whole mesh", "whole mesh" in refused, refused)
    bpy.ops.object.mode_set(mode="OBJECT")
    check("decimate (edit) refusals changed nothing", _triangles(ball) == n_small)
    said = []
    reset()
    bpy.ops.mesh.primitive_cube_add()
    box = bpy.context.active_object
    btk.EditUtils.decimate([box], target=500, unit="triangles", note=said.append)
    check("decimate says when a mesh is as light as asked",
          len(said) == 1 and "its 12 triangles are no more than the 500 asked" in said[0], said)

    import inspect as _inspect

    for algorithm, op in (("reduce", btk.EditUtils.decimate),
                          ("planar", btk.EditUtils.dissolve_coplanar)):
        params = _inspect.signature(op).parameters
        check(f"DECIMATE_OPTIONS[{algorithm!r}] are the op's keywords",
              all(o in params for o in btk.EditUtils.DECIMATE_OPTIONS[algorithm]))
    # dissolve_coplanar's preserve_hard_edges keeps a sharp edge between coplanar faces
    reset()
    bpy.ops.mesh.primitive_plane_add(size=2.0)
    grid = bpy.context.active_object
    btk.EditUtils.subdivide_mesh([grid], cuts=1)  # 4 coplanar quads
    for e in grid.data.edges:
        mid = (grid.data.vertices[e.vertices[0]].co + grid.data.vertices[e.vertices[1]].co) / 2
        e.use_edge_sharp = abs(mid.x) < 1e-6 and abs(mid.y) > 1e-6  # the inner Y-running pair
    btk.EditUtils.dissolve_coplanar([grid], angle_tolerance=1.0, preserve_hard_edges=True)
    check("dissolve_coplanar preserve_hard_edges keeps the sharp seam (2 faces, not 1)",
          faces(grid) == 2, f"faces={faces(grid)}")

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(ln.startswith("OK") for ln in lines)
print("\n===EDIT-UTILS===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
