"""blendertk mirror / cut_along_axis headless test — plane frames, merge modes, delete/mirror
sides. Run: blender --background --factory-startup --python blendertk/tests/test_mirror_cut.py
"""
import sys, os, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (HERE, REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

try:
    import bpy
    import blendertk as btk
    from scene_states import PLAYS_ABOUT_ITS_ORIGIN, PLAYS_OTHERWISE, linked, tried

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    def cube_at(x=0.0, y=0.0, z=0.0, size=2.0):
        bpy.ops.mesh.primitive_cube_add(size=size, location=(x, y, z))
        return bpy.context.active_object

    def world_xs(o):
        return [(o.matrix_world @ v.co).x for v in o.data.vertices]

    def world_bbox_center(o):
        from mathutils import Vector
        cs = [o.matrix_world @ Vector(c) for c in o.bound_box]
        mn = Vector((min(c.x for c in cs), min(c.y for c in cs), min(c.z for c in cs)))
        mx = Vector((max(c.x for c in cs), max(c.y for c in cs), max(c.z for c in cs)))
        return (mn + mx) / 2.0

    # ---- mirror mergeMode=-1 (separate object) about world plane
    reset()
    o = cube_at(x=2.0)  # spans x 1..3
    n_objs = len(bpy.data.objects)
    created = btk.mirror(o, axis="x", pivot="world", mergeMode=-1)
    check("mirror -1 creates one new object", len(bpy.data.objects) == n_objs + 1)
    m = created[0]
    check("mirror -1 names it _mirror", m.name.endswith("_mirror"), m.name)
    xs = world_xs(m)
    check("mirror -1 reflected across world X (x in -3..-1)",
          max(xs) <= -0.99 and min(xs) >= -3.01, f"x range {min(xs):.2f}..{max(xs):.2f}")
    check("mirror -1 source untouched", abs(min(world_xs(o)) - 1.0) < 1e-5)
    # winding: reflected cube face normals point away from the mesh center (outward)
    m.data.update()
    center = sum((v.co for v in m.data.vertices), m.data.vertices[0].co * 0) / len(m.data.vertices)
    outward = all(p.normal.dot(p.center - center) > 0 for p in m.data.polygons)
    check("mirror -1 winding fixed (normals outward)", outward)

    # ---- mirror -1 delete_original: the copy takes the source's place, and its name
    reset()
    o = cube_at(x=2.0)
    name = o.name
    m = btk.mirror(o, axis="x", pivot="world", mergeMode=-1, delete_original=True)[0]
    check("mirror -1 delete_original replaces the source", [m] == list(bpy.data.objects) and m.name == name
          and max(world_xs(m)) <= -0.99)

    # ---- mirror mergeMode=0 (same mesh, unwelded): face/vert counts double
    reset()
    o = cube_at(x=2.0)
    btk.mirror(o, axis="x", pivot="world", mergeMode=0)
    check("mirror 0 doubles geometry in-mesh",
          len(o.data.polygons) == 12 and len(o.data.vertices) == 16,
          f"f={len(o.data.polygons)} v={len(o.data.vertices)}")

    # ---- mirror mergeMode=1 about the object's own min face (border pivot): welds seam
    reset()
    o = cube_at(x=2.0)  # spans 1..3; xmin face at x=1
    btk.mirror(o, axis="x", pivot="xmin", mergeMode=1)
    xs = world_xs(o)
    check("mirror 1 xmin spans -1..3", abs(min(xs) + 1.0) < 1e-4 and abs(max(xs) - 3.0) < 1e-4,
          f"{min(xs):.2f}..{max(xs):.2f}")
    check("mirror 1 welds seam verts (12 not 16)", len(o.data.vertices) == 12,
          f"v={len(o.data.vertices)}")

    # ---- mirror about object pivot follows the object's LOCAL axis when rotated
    reset()
    o = cube_at(x=2.0)
    o.rotation_euler = (0.0, 0.0, 1.5708)  # local X now points along world Y
    bpy.context.view_layer.update()
    btk.mirror(o, axis="x", pivot="object", mergeMode=0)
    ys = [(o.matrix_world @ v.co).y for v in o.data.vertices]
    # local-X mirror through the origin of an object at (2,0,0) rotated 90°: spans both sides in Y
    check("mirror object-pivot uses local axis", min(ys) < -0.9 and max(ys) > 0.9,
          f"y {min(ys):.2f}..{max(ys):.2f}")

    # ---- "manip" is an OBJECT-frame pivot, exactly like mayatk's OBJECT_FRAME_PIVOTS.
    # It used to return the manip POINT with a WORLD axis, so mirror(pivot="manip")
    # on a rotated object tilted the plane in Maya but stayed world-aligned here --
    # the twins produced different geometry from the same call. Decision 2026-08-21:
    # "manip" means point + the OBJECT's axes; blendertk adapts to mayatk.
    # Asserted on _plane_frame itself: the geometry-level assertions that first
    # suggested themselves were vacuous, since Blender's default cube already
    # spans +/-1 in every axis, so a span check passes without any mirror at all.
    from blendertk.edit_utils._edit_utils import _EditUtilsInternal as _EI
    from mathutils import Vector

    reset()
    o = cube_at(x=2.0)
    o.rotation_euler = (0.0, 0.0, 1.5708)  # local X now points along world Y
    bpy.context.view_layer.update()
    mp, mn_ = _EI._plane_frame(o, "x", "manip")
    op, on_ = _EI._plane_frame(o, "x", "object")
    check("manip plane normal follows the object's axes when rotated",
          abs(mn_.y) > 0.99 and abs(mn_.x) < 1e-3,
          f"normal=({mn_.x:.3f},{mn_.y:.3f},{mn_.z:.3f})")
    check("manip and object normals agree (both object-frame)",
          (mn_ - on_).length < 1e-6,
          f"manip={tuple(round(v,3) for v in mn_)} object={tuple(round(v,3) for v in on_)}")

    # The POINT must still come from the manip setting, not become the object
    # origin -- only the AXES changed. CURSOR resolves somewhere else entirely.
    _prev_pivot = bpy.context.scene.tool_settings.transform_pivot_point
    _prev_cursor = bpy.context.scene.cursor.location.copy()
    bpy.context.scene.cursor.location = (7.0, -3.0, 1.0)
    bpy.context.scene.tool_settings.transform_pivot_point = "CURSOR"
    cp, cn = _EI._plane_frame(o, "x", "manip")
    check("manip plane point still honors the pivot setting (cursor)",
          (cp - Vector((7.0, -3.0, 1.0))).length < 1e-6, f"point={tuple(round(v,2) for v in cp)}")
    check("manip cursor-pivot keeps the object's axes",
          abs(cn.y) > 0.99, f"normal=({cn.x:.3f},{cn.y:.3f},{cn.z:.3f})")
    # Restore what was there, not a hardcoded default: reset() clears objects
    # only, so tool settings and the 3D cursor leak into every later check.
    bpy.context.scene.tool_settings.transform_pivot_point = _prev_pivot
    bpy.context.scene.cursor.location = _prev_cursor

    # Counterweight: an UNROTATED object is unaffected (object axes == world axes),
    # which is every existing caller.
    reset()
    o = cube_at(x=2.0)
    bpy.context.view_layer.update()
    up, un = _EI._plane_frame(o, "x", "manip")
    check("manip plane normal unchanged for an unrotated object",
          abs(un.x) > 0.99 and abs(un.y) < 1e-3,
          f"normal=({un.x:.3f},{un.y:.3f},{un.z:.3f})")
    # ---- axis_frame names the frame outright, mirroring mtk.EditUtils. Until
    # 2026-08-21 there was no way to keep an object-frame pivot's POINT while
    # forcing WORLD axes: pivot="world" also moves the point to the origin, so
    # it was never an equivalent escape. The frame picks the AXES and the pivot
    # picks the POSITION -- independently, so no combination leaves either
    # parameter with nothing to say.
    reset()
    o = cube_at(x=2.0)
    o.rotation_euler = (0.0, 0.0, 1.5708)  # local X now points along world Y
    bpy.context.view_layer.update()

    wp, wn = _EI._plane_frame(o, "x", "object", axis_frame="world")
    check("axis_frame='world' forces world axes on an object-frame pivot",
          abs(wn.x) > 0.99 and abs(wn.y) < 1e-3,
          f"normal=({wn.x:.3f},{wn.y:.3f},{wn.z:.3f})")
    check("axis_frame='world' keeps the pivot's own point (not the origin)",
          (wp - o.matrix_world.translation).length < 1e-6,
          f"point={tuple(round(v,2) for v in wp)}")

    tp, tn = _EI._plane_frame(o, "x", (5.0, 1.0, 0.0), axis_frame="object")
    check("axis_frame='object' tilts the plane for a world TUPLE pivot",
          abs(tn.y) > 0.99 and abs(tn.x) < 1e-3,
          f"normal=({tn.x:.3f},{tn.y:.3f},{tn.z:.3f})")
    check("axis_frame='object' leaves the tuple point exactly where it was",
          (tp - Vector((5.0, 1.0, 0.0))).length < 1e-6,
          f"point={tuple(round(v,2) for v in tp)}")

    _ap, an = _EI._plane_frame(o, "x", (5.0, 1.0, 0.0))
    check("a tuple pivot still means world axes when the frame is left to auto",
          abs(an.x) > 0.99, f"normal=({an.x:.3f},{an.y:.3f},{an.z:.3f})")

    try:
        _EI._plane_frame(o, "x", "object", axis_frame="local")
        _rejected = False
    except ValueError:
        _rejected = True
    check("an unknown axis_frame is rejected, not silently world-aligned", _rejected)

    # It reaches the public entry point, not just the internal resolver: the
    # same call cuts a different half depending on the frame.
    reset()
    o = cube_at(x=2.0)
    o.rotation_euler = (0.0, 0.0, 1.5708)
    bpy.context.view_layer.update()
    btk.cut_along_axis(
        o, axis="x", pivot="object", amount=1, delete=True, axis_frame="world"
    )
    xs = world_xs(o)
    check("cut_along_axis axis_frame='world' clears the world +X half",
          max(xs) <= 2.001 and min(xs) >= 0.999,
          f"x range {min(xs):.2f}..{max(xs):.2f}")

    reset()
    o = cube_at(x=2.0)
    o.rotation_euler = (0.0, 0.0, 1.5708)
    bpy.context.view_layer.update()
    btk.cut_along_axis(o, axis="x", pivot="object", amount=1, delete=True)
    ys = [(o.matrix_world @ v.co).y for v in o.data.vertices]
    check("cut_along_axis left to auto still clears the OBJECT +X half (world +Y)",
          max(ys) <= 0.001, f"y max {max(ys):.2f}")

    # ---- mirroring a LINKED object: separate mode copies the data explicitly, so the
    # sibling survives untouched (Maya's polySeparate consumed both — see its changelog);
    # merge modes edit the shared data in place, so every linked duplicate updates together.
    reset()
    o = cube_at(x=2.0)
    sib = o.copy()  # linked duplicate: shares o.data
    for coll in o.users_collection:
        coll.objects.link(sib)
    sib.location.x += 10.0
    bpy.context.view_layer.update()
    sib_verts_before = len(sib.data.vertices)

    created = btk.mirror(o, axis="x", pivot="object", mergeMode=-1)
    check("mirror -1 on a linked object keeps the sibling", sib.name in bpy.data.objects)
    check("mirror -1 on a linked object leaves the sibling's geometry alone",
          len(sib.data.vertices) == sib_verts_before,
          f"verts {len(sib.data.vertices)} (was {sib_verts_before})")
    check("mirror -1 gives the new half its own data",
          created and created[0].data is not sib.data)

    # merge mode: the link is broken first, so the sibling is NOT rewritten in place
    reset()
    o = cube_at(x=2.0)
    sib = o.copy()
    for coll in o.users_collection:
        coll.objects.link(sib)
    sib.location.x += 10.0
    bpy.context.view_layer.update()
    sib_verts_before = len(sib.data.vertices)
    btk.mirror(o, axis="x", pivot="object", mergeMode=0)
    check("mirror merge breaks the link instead of rewriting the sibling",
          sib.data is not o.data and len(sib.data.vertices) == sib_verts_before,
          f"verts={len(sib.data.vertices)} (was {sib_verts_before}) shared={sib.data is o.data}")
    check("mirror merge still doubled the mirrored object", len(o.data.vertices) > sib_verts_before,
          f"verts={len(o.data.vertices)}")

    # ---- mirror_instance: LINKED duplicate (shared mesh data) reflected across the plane
    reset()
    o = cube_at(x=2.0)  # spans x 1..3
    n_objs = len(bpy.data.objects)
    created = btk.mirror_instance(o, axis="x", pivot="world")
    check("mirror_instance creates one new object", len(bpy.data.objects) == n_objs + 1)
    m = created[0]
    check("mirror_instance shares the source mesh data", m.data is o.data)
    check("mirror_instance names it _mirror", m.name.endswith("_mirror"), m.name)
    xs = world_xs(m)
    check("mirror_instance reflected across world X (x in -3..-1)",
          max(xs) <= -0.99 and min(xs) >= -3.01, f"x range {min(xs):.2f}..{max(xs):.2f}")
    check("mirror_instance is mirrored (negative determinant)",
          m.matrix_world.determinant() < 0, f"det={m.matrix_world.determinant():.3f}")
    check("mirror_instance leaves the source unmirrored",
          o.matrix_world.determinant() > 0)
    check("mirror_instance source geometry untouched", abs(min(world_xs(o)) - 1.0) < 1e-5)
    # editing the shared data must move BOTH halves — that's the point of instancing
    o.data.vertices[0].co.x += 5.0
    bpy.context.view_layer.update()
    check("mirror_instance halves stay linked (edit propagates)",
          abs(max(world_xs(m)) - (-1.0)) > 1e-3 or abs(min(world_xs(m)) + 3.0) > 1e-3,
          f"x range {min(world_xs(m)):.2f}..{max(world_xs(m)):.2f}")

    # ---- mirror_instance about the object pivot follows the object's LOCAL axis
    reset()
    o = cube_at(x=2.0)
    o.rotation_euler = (0.0, 0.0, 1.5708)  # local X now points along world Y
    bpy.context.view_layer.update()
    m = btk.mirror_instance(o, axis="x", pivot="object")[0]
    check("mirror_instance object-pivot keeps the copy on the object",
          (m.matrix_world.translation - o.matrix_world.translation).length < 1e-4,
          f"delta={(m.matrix_world.translation - o.matrix_world.translation).length:.4f}")
    check("mirror_instance object-pivot still mirrors", m.matrix_world.determinant() < 0)

    # ---- cut_along_axis: amount=2 adds two slices (cube 6 faces -> 6 + 2*4 = 14)
    reset()
    o = cube_at()
    btk.cut_along_axis(o, axis="x", pivot="center", amount=2)
    check("cut amount=2 slices the cube", len(o.data.polygons) == 14, f"f={len(o.data.polygons)}")

    def cut_xs(o, **kwargs):
        """Distinct x positions the cuts landed at (new verts vs a plain cube's ±1)."""
        btk.cut_along_axis(o, axis="x", pivot="center", **kwargs)
        return sorted({round(x, 4) for x in world_xs(o)} - {-1.0, 1.0})

    # legacy default preserved: 3 linear cuts even-fill the axis (span L*(n-1)/(n+1) = 1
    # for a 2-unit cube -> cuts at -0.5, 0, +0.5) — identical to the old spacing math
    reset()
    xs = cut_xs(cube_at(), amount=3)
    check("cut linear default = legacy even-fill", xs == [-0.5, 0.0, 0.5], str(xs))

    # spacing>0 fixes the per-cut gap: 3 cuts, spacing 0.25 -> -0.25, 0, +0.25
    reset()
    xs = cut_xs(cube_at(), amount=3, spacing=0.25)
    check("cut spacing fixes the gap", xs == [-0.25, 0.0, 0.25], str(xs))

    # non-linear distribution: ease_in keeps endpoints, biases the middle cut off-center
    reset()
    xs = cut_xs(cube_at(), amount=3, spacing=0.5, distribution="ease_in")
    mid = [x for x in xs if abs(x) < 0.49]
    check(
        "cut ease_in biases interior cuts (endpoints fixed)",
        len(xs) == 3 and abs(min(xs) + 0.5) < 1e-3 and abs(max(xs) - 0.5) < 1e-3
        and mid and mid[0] != 0.0,
        str(xs),
    )

    # ---- cut delete=True: 'x' deletes the +X half (Maya convention)
    reset()
    o = cube_at()
    btk.cut_along_axis(o, axis="x", pivot="center", amount=1, delete=True)
    xs = world_xs(o)
    check("cut delete 'x' removes +X half", max(xs) < 1e-4 and min(xs) < -0.9,
          f"x {min(xs):.2f}..{max(xs):.2f}")

    # ---- cut delete '-x' removes the -X half
    reset()
    o = cube_at()
    btk.cut_along_axis(o, axis="-x", pivot="center", amount=1, delete=True)
    xs = world_xs(o)
    check("cut delete '-x' removes -X half", min(xs) > -1e-4 and max(xs) > 0.9,
          f"x {min(xs):.2f}..{max(xs):.2f}")

    # ---- invert flips the convention (the Mirror panel's center-symmetrize path)
    reset()
    o = cube_at()
    btk.cut_along_axis(o, axis="x", pivot="center", amount=1, invert=True, delete=True)
    xs = world_xs(o)
    check("cut invert 'x' keeps +X half", min(xs) > -1e-4, f"x {min(xs):.2f}..{max(xs):.2f}")

    # ---- delete+mirror = symmetrize: keep one half, reflect it back, weld the seam
    reset()
    o = cube_at()
    v0, f0 = len(o.data.vertices), len(o.data.polygons)
    btk.cut_along_axis(o, axis="x", pivot="center", amount=1, invert=True, delete=True, mirror=True)
    xs = world_xs(o)
    check("symmetrize restores the full span", abs(min(xs) + 1.0) < 1e-4 and abs(max(xs) - 1.0) < 1e-4,
          f"x {min(xs):.2f}..{max(xs):.2f}")
    check("symmetrize welds the seam (no doubled plane verts)",
          len(o.data.vertices) == 12, f"v={len(o.data.vertices)}")  # cube cut at 0: 12 verts after weld

    # ---- offset shifts the cut plane
    reset()
    o = cube_at()
    btk.cut_along_axis(o, axis="x", pivot="center", amount=1, offset=0.5, delete=True)
    xs = world_xs(o)
    check("cut offset moves the plane (+0.5)", abs(max(xs) - 0.5) < 1e-4,
          f"max x {max(xs):.2f}")

    # ---- PIVOT CENTERING ---------------------------------------------------------
    # merge combines into the source object; its old origin is now off the doubled
    # result, so it re-centers on the combined bbox (cube 1..3 mirror world -> -3..3).
    reset()
    o = cube_at(x=2.0)
    btk.mirror(o, axis="x", pivot="world", mergeMode=1)
    ox = o.matrix_world.translation.x
    check("merge re-centers origin on combined bbox (x~0)", abs(ox) < 1e-4, f"origin x {ox:.3f}")

    # center_pivot=False keeps the pre-mirror origin (opt-out escape hatch)
    reset()
    o = cube_at(x=2.0)
    btk.mirror(o, axis="x", pivot="world", mergeMode=1, center_pivot=False)
    ox = o.matrix_world.translation.x
    check("merge center_pivot=False keeps origin (x~2)", abs(ox - 2.0) < 1e-4, f"origin x {ox:.3f}")

    # separate: the NEW half's origin is the image of its source's (test_mirrored_copies); the SOURCE's stays
    reset()
    o = cube_at(x=2.0)  # origin at x=2
    src_x = o.matrix_world.translation.x
    created = btk.mirror(o, axis="x", pivot="world", mergeMode=-1)  # new spans -3..-1
    m = created[0]
    mx = m.matrix_world.translation.x
    check("separate mirrors the origin (x~-2)", abs(mx + 2.0) < 1e-4, f"new origin x {mx:.3f}")
    check("separate leaves source origin untouched (x~2)",
          abs(o.matrix_world.translation.x - src_x) < 1e-4, f"src origin x {o.matrix_world.translation.x:.3f}")

    # symmetrize (cut mirror+delete) combines into the object -> re-center. Offset the mesh
    # off its origin first so a no-op would be visible (origin 0, geometry world 2..4).
    reset()
    o = cube_at()
    for v in o.data.vertices:
        v.co.x += 3.0
    o.data.update()
    bpy.context.view_layer.update()
    btk.cut_along_axis(o, axis="x", pivot="center", amount=1, invert=True, delete=True, mirror=True)
    c = world_bbox_center(o)
    otr = o.matrix_world.translation
    check("symmetrize re-centers origin on result bbox", (otr - c).length < 1e-4,
          f"origin {tuple(round(v,2) for v in otr)} vs center {tuple(round(v,2) for v in c)}")
    check("symmetrize actually moved the origin off 0", abs(otr.x) > 0.5, f"origin x {otr.x:.2f}")

    # a plain cut (no mirror) is not a combine -> origin left alone
    reset()
    o = cube_at()
    for v in o.data.vertices:
        v.co.x += 3.0
    o.data.update()
    bpy.context.view_layer.update()
    btk.cut_along_axis(o, axis="x", pivot="center", amount=1, delete=True)  # trims a half
    check("plain cut leaves origin untouched (x~0)", abs(o.matrix_world.translation.x) < 1e-4,
          f"origin x {o.matrix_world.translation.x:.3f}")


    # ---- an instance keeps both its halves when its twin is made symmetric
    reset()
    o = cube_at()
    twin = bpy.data.objects.new("twin", o.data)
    bpy.context.scene.collection.objects.link(twin)
    twin.location.x = 9
    for v in o.data.vertices:
        v.co.x += 3.0 if v.co.x > 0 else 0.0  # -1..4: the kept half is -1..1.5
    bpy.context.view_layer.update()
    btk.cut_along_axis(o, axis="x", pivot="object", amount=1, delete=True, mirror=True)
    xs = [v.co.x for v in twin.data.vertices]
    check("symmetrize: the instance beside it stays whole", len(xs) == 8 and abs(max(xs) - 4.0) < 1e-4, xs)

    # ---- mirrored where no view shows it: Blender does not evaluate it, so where it stands is worked out
    def excluded_cube():
        reset()
        o = cube_at(x=3.0)
        bpy.context.view_layer.update()
        o.location.x = 5.0  # moved since it was last evaluated
        away = bpy.data.collections.new("away")
        bpy.context.scene.collection.children.link(away)
        for home in list(o.users_collection):
            home.objects.unlink(o)
        away.objects.link(o)
        bpy.context.view_layer.layer_collection.children[away.name].exclude = True
        return o, away

    for label, tool in (
        ("mirror", lambda o: btk.mirror(o, axis="x", pivot="world")),
        ("mirror_instance", lambda o: btk.EditUtils.mirror_instance(o, axis="x", pivot="world")),
    ):
        o, away = excluded_cube()
        try:
            new = tool([o])[0]
            xs = [(new.matrix_basis @ v.co).x for v in new.data.vertices]
            got = (round(min(xs), 3), round(max(xs), 3), [c.name for c in new.users_collection])
        except Exception as e:
            got = f"raised {type(e).__name__}: {e}"
        check(f"{label}: an object in an excluded collection", got == (-6.0, -4.0, [away.name]), got)

    # ---- a cut and a symmetrize give as many vertices however large the units are: a scene in
    # centimeters holds numbers a hundred times as large, and their rounding with them
    from mathutils import Euler, Matrix

    def halved(size, **options):
        """The vertices left of a turned, off-pivot box of 3 x 3 x 3 faces a side, *size* units to a meter."""
        reset()
        o = cube_at()
        btk.EditUtils.subdivide_mesh([o], cuts=2)
        o.data.transform(Matrix.Diagonal((size, size / 2, 1.5 * size, 1)))
        o.data.transform(Matrix.Translation((-3.1 * size, 0.7 * size, 2.3 * size)))
        o.matrix_world = Euler((0.17, 0.35, 0.5)).to_matrix().to_4x4() @ Matrix.Diagonal((2, 1, 1, 1))
        bpy.context.view_layer.update()
        btk.cut_along_axis(o, delete=True, **options)
        return len(o.data.vertices)

    for options in ({}, {"mirror": True}, {"axis": "-z", "mirror": True}):
        got = [halved(size, **options) for size in (1, 100)]
        check(f"cut and delete {options}: the same in centimeters", got[0] == got[1], got)

    # ---- each shape of a mesh is mirrored as the mesh is
    def shaped(x):
        """A 2 m cube around *x* with a shape 1 m wider on its +X side."""
        o = cube_at(x=x)
        o.shape_key_add(name="Basis")
        widen = o.shape_key_add(name="widen", from_mix=False)
        for point in widen.data:
            point.co.x += point.co.x > 0
        widen.value, o.active_shape_key_index = 0.0, 1
        return o

    def spans(o, name):
        return sorted({round((o.matrix_world @ p.co).x, 3) for p in o.data.shape_keys.key_blocks[name].data})

    for label, tool, basis, widen in (
        ("mirror, separate", lambda o: btk.mirror(o, axis="x", pivot="world")[0], [-4, -2], [-5, -2]),
        ("mirror, merged", lambda o: btk.mirror(o, axis="x", pivot="world", mergeMode=0)[0], [-4, -2, 2, 4], [-5, -2, 2, 5]),
        ("symmetrize", lambda o: btk.cut_along_axis(o, axis="-x", pivot="center", delete=True, mirror=True) or o, [2, 3, 4], [1, 3, 5]),
    ):
        reset()
        o = shaped(3.0)
        try:
            made = tool(o)
            bpy.context.view_layer.update()
            got = [spans(made, name) for name in ("Basis", "widen")]
        except Exception as e:
            got = f"raised {type(e).__name__}: {e}"
        check(f"{label}: a shape is mirrored with the mesh", got == [basis, widen], got)

    # ---- the custom normals of a mesh are mirrored with it, and stay as they are on the half that was
    import numpy as np

    def normals_off(place, tool):
        """How far, in degrees, the worst normal of what *tool* made of a sphere in *place* points from
        where it did, or from its mirror image where the mesh is."""
        reset()
        bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8)
        o = bpy.context.active_object
        o.matrix_world = place
        bpy.context.view_layer.update()

        def pointing(at):
            """The normals the sphere is given, none its faces', at world points *at* of it."""
            local = (at - np.array(place)[:3, 3]) @ np.linalg.inv(np.array(place)[:3, :3]).T
            normals = (local * (1, 1, 3)) @ np.linalg.inv(np.array(place)[:3, :3])
            return normals / np.linalg.norm(normals, axis=1, keepdims=True)

        def corners(obj, name):
            values = np.empty(len(obj.data.loops) * 3, dtype=np.float32)
            if name == "normal":
                obj.data.corner_normals.foreach_get("vector", values)
                normals = values.reshape(-1, 3) @ np.linalg.inv(np.array(obj.matrix_world)[:3, :3])
                return normals / np.linalg.norm(normals, axis=1, keepdims=True)
            at = [obj.matrix_world @ obj.data.vertices[loop.vertex_index].co for loop in obj.data.loops]
            return np.array(at, dtype=float)

        local = pointing(corners(o, "at")) @ np.array(place)[:3, :3]
        o.data.normals_split_custom_set((local / np.linalg.norm(local, axis=1, keepdims=True)).tolist())
        made = tool(o)
        bpy.context.view_layer.update()
        at, now = corners(made, "at"), corners(made, "normal")
        flip = np.where((at[:, :1] < 0) & (np.array(place)[0, 3] > 3), -1, 1) * [[1, 0, 0]] + [[0, 1, 1]]
        dots = (now * pointing(at * flip) * flip).sum(axis=1).clip(-1, 1)
        return round(float(np.degrees(np.arccos(dots.min()))), 2)

    turned = Matrix.Translation((1, 2, 3)) @ Euler((0.3, 0.2, 0.7)).to_matrix().to_4x4() @ Matrix.Diagonal((2, 1, 1.5, 1))
    away = Matrix.Translation((4, 0, 0)) @ Euler((0.3, 0.2, 0.7)).to_matrix().to_4x4()
    for label, place, tool in (
        ("symmetrize", turned, lambda o: btk.cut_along_axis(o, axis="x", axis_frame="object", delete=True, mirror=True) or o),
        ("mirror, merged", away, lambda o: btk.mirror(o, axis="x", pivot="world", mergeMode=0)[0]),
        ("mirror, welded", away, lambda o: btk.mirror(o, axis="x", pivot="world", mergeMode=1)[0]),
        ("mirror, separate", away, lambda o: btk.mirror(o, axis="x", pivot="world")[0]),
        ("mirror_instance", away, lambda o: btk.mirror_instance(o, axis="x", pivot="world")[0]),
    ):
        off = normals_off(place, tool)
        check(f"{label}: custom normals are mirrored with the mesh", off < 0.1, f"{off} degrees off")

    # ---- a mirrored copy has no animation: its source's would put it back on its source
    reset()
    o = cube_at(x=2.0)
    for frame, x in ((1, 2.0), (10, 4.0)):
        o.location.x = x
        o.keyframe_insert("location", frame=frame)
    holder = bpy.data.objects.new("holder", None)
    holder.location.x = 3.0
    bpy.context.scene.collection.objects.link(holder)
    held = cube_at(x=7.0, y=10)
    held.constraints.new("COPY_LOCATION").target = holder
    bpy.context.scene.frame_set(1)
    for label, tool in (("mirror_instance", btk.mirror_instance), ("mirror, separate", btk.mirror)):
        copies = tool([o, held], axis="x", pivot="world")
        for frame in (5, 1):
            bpy.context.scene.frame_set(frame)
        got = [round(sum((c.matrix_world @ v.co).x for v in c.data.vertices) / 8, 3) for c in copies]
        check(f"{label}: the copies stay mirrored as time goes on", got == [-2, -3], got)
        check(f"{label}: and have no animation of their own", not any(c.animation_data and c.animation_data.action for c in copies))

    # ---- the origin of a result is centered, but where something plays about it: the result would move
    for label, tool in (
        ("mirror, merged", lambda o: btk.mirror(o, axis="x", pivot="world", mergeMode=0)),
        ("symmetrize", lambda o: btk.cut_along_axis(o, axis="x", delete=True, mirror=True)),
    ):
        for playing, hold in {**PLAYS_ABOUT_ITS_ORIGIN, **PLAYS_OTHERWISE}.items():
            reset()
            o = cube_at(x=2.0)
            o.data.transform(Matrix.Translation((0.5, 0, 0)))
            hold(o)
            bpy.context.scene.frame_set(1)
            was = tuple(o.location)
            tool(o)
            left = tuple(o.location) == was
            check(f"{label}: the origin of one with {playing} stays: {playing in PLAYS_ABOUT_ITS_ORIGIN}",
                  left == (playing in PLAYS_ABOUT_ITS_ORIGIN), tuple(o.location))

    # ---- a full copy plays none of its source's shape keys, and shares no action with it
    reset()
    o = cube_at(x=2.0)
    o.shape_key_add(name="Basis")
    raised = o.shape_key_add(name="raised")
    raised.value = 0.5
    raised.keyframe_insert("value", frame=1)
    copy = btk.mirror(o, axis="x", pivot="world")[0]
    check("mirror -1: the copy has the shape keys, without their animation",
          copy.data.shape_keys.animation_data is None and copy.data.shape_keys.key_blocks["raised"].value == 0.5)
    check("mirror -1: the source keeps its own", o.data.shape_keys.animation_data.action is not None)

    # ---- an object flattened to nothing has no way back to its own points: it is left out, and named
    for label, tool in (
        ("mirror", lambda pair: btk.mirror(pair, axis="x", pivot="world")),
        ("mirror, merged", lambda pair: btk.mirror(pair, axis="x", pivot="world", mergeMode=1)),
        ("cut_along_axis", lambda pair: btk.cut_along_axis(pair, axis="x")),
        ("symmetrize", lambda pair: btk.cut_along_axis(pair, axis="x", delete=True, mirror=True)),
    ):
        reset()
        flat, rest = cube_at(x=0), cube_at(x=6)
        flat.name, flat.scale.z = "flat", 0
        twin = flat.copy()
        bpy.context.scene.collection.objects.link(twin)
        bpy.context.view_layer.update()
        said = tried(tool, [flat, rest])
        check(f"{label}: a flattened object is left out, its link kept, and named",
              flat.data == twin.data and len(flat.data.vertices) == 8 and "flat" in said and "raised" not in said, said)
        check(f"{label}: the rest is done", len(rest.data.vertices) > 8 or len(bpy.data.objects) == 4)

    # ---- what a library holds is no result of a merge, and keeps its mesh
    reset()
    theirs, ours = cube_at(x=2.0), cube_at(x=6.0)
    theirs.name = "theirs"
    theirs = linked(theirs)
    got = []
    said = tried(lambda: got.extend(btk.mirror([theirs, ours], axis="x", pivot="world", mergeMode=1)))
    check("mirror, merged: a linked object is left out of what comes back, and named",
          got == [ours] and "theirs" in said and "raised" not in said, (got, said))

    # ---- nor is the origin of a mesh centered where a linked duplicate would move
    reset()
    o = cube_at(x=2.0)
    twin = o.copy()
    bpy.context.scene.collection.objects.link(twin)
    PLAYS_ABOUT_ITS_ORIGIN["a Copy Location"](twin)
    from blendertk.xform_utils._xform_utils import XformUtils
    o.data.transform(Matrix.Translation((0.5, 0, 0)))
    bpy.context.view_layer.update()
    was = tuple(o.location), world_xs(twin)
    XformUtils._center_if_still([o])
    check("centered: not the mesh a held linked duplicate draws too", (tuple(o.location), world_xs(twin)) == was)

    # ---- each is one undo step, as its mayatk twin is
    from blendertk.core_utils._core_utils import CoreUtils, _CoreUtilsInternal

    steps, real_push = [], CoreUtils.__dict__["undo_push"]
    # What is pushed inside an open chunk is no step: the real one's rule.
    CoreUtils.undo_push = staticmethod(lambda message="": _CoreUtilsInternal._undo_chunks or steps.append(message))
    for label, tool in (
        ("mirror", lambda o: btk.mirror(o, axis="x", pivot="world")),
        ("mirror_instance", lambda o: btk.mirror_instance(o, axis="x", pivot="world")),
        ("cut_along_axis", lambda o: btk.cut_along_axis(o, axis="x", delete=True, mirror=True)),
    ):
        reset()
        o = cube_at(x=3.0)
        del steps[:]
        tool(o)
        check(f"{label}: is one undo step", steps == [label], steps)
    CoreUtils.undo_push = real_push

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(l.startswith("OK") for l in lines) and lines
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})")
