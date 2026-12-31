"""blendertk diagnostics feature test — Diagnostics aggregator + fix_non_orthogonal_axes
(mirror of mayatk's ``core_utils.diagnostics``). find_problem_geometry detection is covered by
``test_edit_utils.py``; this exercises the re-homed resolution + the transform (shear) diag,
and ``clean_geometry`` (re-homed from ``EditUtils``).

Run: blender --background --factory-startup --python blendertk/tests/test_diagnostics.py
"""

import sys
import os
import math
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
    from scene_states import put_away
    from mathutils import Euler
    import blendertk as btk
    from blendertk.core_utils.diagnostics.mesh_diag import MeshDiagnostics
    from blendertk.core_utils.diagnostics.transform_diag import TransformDiagnostics

    # ---- re-home + aggregator resolution ------------------------------------
    check(
        "btk.MeshDiagnostics exposed class-only (submodule, not flat)",
        btk.MeshDiagnostics is MeshDiagnostics
        and not hasattr(btk, "find_problem_geometry"),
    )
    check(
        "btk.Diagnostics aggregates find_problem_geometry",
        btk.Diagnostics.find_problem_geometry is MeshDiagnostics.find_problem_geometry,
    )
    check(
        "btk.Diagnostics aggregates fix_non_orthogonal_axes",
        btk.Diagnostics.fix_non_orthogonal_axes
        is TransformDiagnostics.fix_non_orthogonal_axes,
    )
    check(
        "EditUtils no longer carries find_problem_geometry",
        not hasattr(btk.EditUtils, "find_problem_geometry"),
    )

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    # ---- _has_shear: orthogonal (incl. non-uniform scale) is NOT shear ------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    clean = bpy.context.active_object
    clean.scale = (3.0, 1.0, 0.5)  # non-uniform scale keeps axes orthogonal
    bpy.context.view_layer.update()
    check(
        "non-uniform scale is not flagged as shear",
        not TransformDiagnostics._has_shear(clean.matrix_world.to_3x3()),
    )

    # ---- build a genuinely sheared child via a non-uniform rotated parent ----
    reset()
    parent = bpy.data.objects.new("ShearParent", None)  # empty
    bpy.context.scene.collection.objects.link(parent)
    parent.scale = (2.0, 1.0, 0.5)
    parent.rotation_euler = Euler((0.0, 0.0, math.radians(45)), "XYZ")

    bpy.ops.mesh.primitive_cube_add()
    child = bpy.context.active_object
    child.name = "ShearChild"
    child.parent = parent
    child.rotation_euler = Euler(
        (0.0, 0.0, math.radians(30)), "XYZ"
    )  # rotated vs parent -> shear
    bpy.context.view_layer.update()

    check(
        "constructed child world matrix is sheared (precondition)",
        TransformDiagnostics._has_shear(child.matrix_world.to_3x3()),
        f"{tuple(child.matrix_world.to_3x3().col[0])}",
    )

    # ---- get_non_orthogonal: the public detection primitive (mtk mirror) -----
    check(
        "get_non_orthogonal flags the sheared child",
        TransformDiagnostics.get_non_orthogonal([child, parent]) == [child],
    )
    check(
        "get_non_orthogonal takes names and a None tolerance (its default)",
        TransformDiagnostics.get_non_orthogonal([child.name, parent.name], tolerance=None)
        == [child],
    )
    detail = TransformDiagnostics.get_non_orthogonal([child], detailed=True)
    check(
        "detailed reports skew + inherited cause",
        detail[child]["cause"] == "inherited" and detail[child]["skew"] > 0.0,
        f"{detail.get(child)}",
    )
    check(
        "get_non_orthogonal accepts object names",
        TransformDiagnostics.get_non_orthogonal([child.name]) == [child],
    )

    # ---- dry_run reports without changing -----------------------------------
    would = TransformDiagnostics.fix_non_orthogonal_axes([child], dry_run=True)
    check("dry_run flags the sheared child", child in would)
    check("dry_run does not change parenting", child.parent is parent)
    check(
        "dry_run leaves the shear in place",
        TransformDiagnostics._has_shear(child.matrix_world.to_3x3()),
    )

    # ---- real fix removes shear ---------------------------------------------
    fixed = TransformDiagnostics.fix_non_orthogonal_axes([child])
    bpy.context.view_layer.update()
    check("fix returns the child", child in fixed)
    check("fix clears the parent (keep-transform)", child.parent is None)
    check(
        "fix removes the shear",
        not TransformDiagnostics._has_shear(child.matrix_world.to_3x3()),
        f"{tuple(child.matrix_world.to_3x3().col[0])}",
    )

    # ---- @_object_mode guard: callable from EDIT mode without raising -------
    reset()
    parent2 = bpy.data.objects.new("ShearParent2", None)
    bpy.context.scene.collection.objects.link(parent2)
    parent2.scale = (2.0, 1.0, 0.5)
    parent2.rotation_euler = Euler((0.0, 0.0, math.radians(45)), "XYZ")
    bpy.ops.mesh.primitive_cube_add()
    child2 = bpy.context.active_object
    child2.parent = parent2
    child2.rotation_euler = Euler((0.0, 0.0, math.radians(30)), "XYZ")
    bpy.ops.mesh.primitive_cube_add()  # a separate mesh to host EDIT mode
    editor = bpy.context.active_object
    bpy.context.view_layer.objects.active = editor
    bpy.ops.object.mode_set(mode="EDIT")
    edit_fixed = TransformDiagnostics.fix_non_orthogonal_axes(
        [child2]
    )  # would raise unguarded from EDIT mode
    check(
        "fix_non_orthogonal_axes succeeds when called from EDIT mode",
        child2 in edit_fixed,
    )
    check("guard restores the caller's EDIT mode", editor.mode == "EDIT")
    bpy.ops.object.mode_set(mode="OBJECT")

    # ---- no-shear input -> no-op --------------------------------------------
    reset()
    bpy.ops.mesh.primitive_cube_add()
    ortho = bpy.context.active_object
    ortho.scale = (2.0, 0.5, 1.0)
    bpy.context.view_layer.update()
    check(
        "fix on a clean (orthogonal) object is a no-op",
        TransformDiagnostics.fix_non_orthogonal_axes([ortho]) == [],
    )

    # ---- driven transforms: skipped by default, fixed with break_connections
    def sheared_driven(name):
        p = bpy.data.objects.new(f"{name}Parent", None)
        bpy.context.scene.collection.objects.link(p)
        p.scale = (2.0, 1.0, 0.5)
        p.rotation_euler = Euler((0.0, 0.0, math.radians(45)), "XYZ")
        bpy.ops.mesh.primitive_cube_add()
        c = bpy.context.active_object
        c.name = name
        c.parent = p
        c.rotation_euler = Euler((0.0, 0.0, math.radians(30)), "XYZ")
        drv = c.driver_add("rotation_euler", 2).driver  # driver on rot z
        drv.expression = "0.5236"  # 30 degrees, static
        bpy.context.view_layer.update()
        return c

    reset()
    driven = sheared_driven("DrivenChild")
    detail = TransformDiagnostics.get_non_orthogonal([driven], detailed=True)
    check(
        "detailed reports the transform driver",
        detail[driven]["driven"] == ["driver:rotation_euler"],
        f"{detail[driven].get('driven')}",
    )
    check(
        "driven object skipped by default",
        TransformDiagnostics.fix_non_orthogonal_axes([driven]) == [],
    )
    check("driver survives the skip", bool(driven.animation_data.drivers))
    check(
        "dry_run excludes driven too",
        TransformDiagnostics.fix_non_orthogonal_axes([driven], dry_run=True) == [],
    )
    broke = TransformDiagnostics.fix_non_orthogonal_axes(
        [driven], break_connections=True
    )
    bpy.context.view_layer.update()
    check("break_connections fixes the driven object", driven in broke)
    check(
        "break_connections removed the driver",
        not (driven.animation_data and list(driven.animation_data.drivers)),
    )
    check(
        "skew gone after break-fix",
        TransformDiagnostics.get_non_orthogonal([driven]) == [],
    )

    # constraints count as driven too (they re-compose over the baked values)
    reset()
    bpy.ops.mesh.primitive_cube_add()
    tgt = bpy.context.active_object
    con_parent = bpy.data.objects.new("ConParent", None)
    bpy.context.scene.collection.objects.link(con_parent)
    con_parent.scale = (2.0, 1.0, 0.5)
    con_parent.rotation_euler = Euler((0.0, 0.0, math.radians(45)), "XYZ")
    bpy.ops.mesh.primitive_cube_add()
    constrained = bpy.context.active_object
    constrained.parent = con_parent
    constrained.rotation_euler = Euler((0.0, 0.0, math.radians(30)), "XYZ")
    con = constrained.constraints.new("COPY_LOCATION")
    con.target = tgt
    bpy.context.view_layer.update()
    d2 = TransformDiagnostics.get_non_orthogonal([constrained], detailed=True)
    check(
        "constraint reported as driven",
        d2[constrained]["driven"] == [f"constraint:{con.name}"],
        f"{d2[constrained].get('driven')}",
    )
    check(
        "constrained object skipped by default",
        TransformDiagnostics.fix_non_orthogonal_axes([constrained]) == [],
    )
    broke2 = TransformDiagnostics.fix_non_orthogonal_axes(
        [constrained], break_connections=True
    )
    check("break_connections fixes constrained object", constrained in broke2)
    check("constraint removed", len(constrained.constraints) == 0)

    # ---- the fix must stamp bake history (mayatk parity: its twin stores too).
    # parent_clear / visual_transform_apply rewrite the local transform without
    # going through freeze_transforms, so without an explicit stamp an axis fix
    # is irreversible.
    import blendertk as btk

    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.object.empty_add(location=(0, 0, 0))
    parent = bpy.context.active_object
    parent.scale = (2.0, 1.0, 1.0)
    parent.rotation_euler = (0.0, 0.0, 0.7)
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    child = bpy.context.active_object
    child.parent = parent
    child.rotation_euler = (0.0, 0.0, 0.4)
    bpy.context.view_layer.update()

    check(
        "sheared child detected",
        child in TransformDiagnostics.get_non_orthogonal([child]),
    )
    TransformDiagnostics.fix_non_orthogonal_axes([child])
    check(
        "axis fix stamps bake history",
        btk.XformUtils.get_stored_transforms(child) is not None,
        "un-freeze cannot reverse an unstamped axis fix",
    )

    # ---- keyed channels: an action has no flat fcurves ----------------------
    # Both helpers below reached for them, so EVERY animated object raised
    # AttributeError -- in the check that decides whether a freeze would be
    # silently overwritten. The existing break_connections cases above cover the
    # DRIVER branch only, which is why this survived.
    reset()
    bpy.ops.mesh.primitive_cube_add()
    keyed = bpy.context.active_object
    keyed.location = (1.0, 2.0, 3.0)
    keyed.keyframe_insert("location", frame=1)
    keyed.keyframe_insert("scale", frame=1)

    driving = TransformDiagnostics._driving_connections(keyed)
    check(
        "keyed transform channels report as driving",
        sorted(driving) == ["anim:location", "anim:scale"],
        f"got {sorted(driving)}",
    )
    TransformDiagnostics._break_driving_connections(keyed)
    check(
        "breaking the connection actually REMOVES the curves",
        btk.AnimUtils.get_fcurves(keyed) == [],
        "a no-op removal leaves the bake inaccurate, which is what it was for",
    )

    # ---- cleanup_meshes: Mesh Cleanup's one call (the shared Edit panel words it)
    for _o in list(bpy.data.objects):
        bpy.data.objects.remove(_o, do_unlink=True)
    bpy.ops.mesh.primitive_circle_add(vertices=6, fill_type="NGON")
    _ngon = bpy.context.active_object
    btk.CoreUtils.select([_ngon])
    _rep = btk.Diagnostics.cleanup_meshes("selected", checks=["ngons", "lamina"])
    check(
        "cleanup_meshes select: runs Blender's checks, counts them, shows Edit Mode",
        _rep["checks"] == ["ngons"] and _rep["problems"] == {"ngons": 1}
        and _rep["selected"] == 1 and _ngon.mode == "EDIT",
        f"{_rep['checks']} {_rep['problems']} mode={_ngon.mode}",
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    _rep = btk.Diagnostics.cleanup_meshes("selected", checks=["holed"])
    check(
        "cleanup_meshes select with no Blender check does nothing",
        _rep["checks"] == [] and _ngon.mode == "OBJECT",
        f"{_rep['checks']}",
    )
    btk.CoreUtils.select([])
    check(
        "cleanup_meshes: nothing in scope, no objects",
        btk.Diagnostics.cleanup_meshes("selected", checks=["ngons"])["objects"] == [],
    )
    import bmesh as _bmesh

    _bm = _bmesh.new()
    _bmesh.ops.create_cube(_bm, size=2.0)
    _bm.verts.ensure_lookup_table()
    _bm.verts.new(_bm.verts[0].co.copy())  # a loose double
    _me = bpy.data.meshes.new("CleanM")
    _bm.to_mesh(_me)
    _bm.free()
    _clean = bpy.data.objects.new("Clean", _me)
    bpy.context.collection.objects.link(_clean)
    btk.CoreUtils.select([_clean])
    _rep = btk.Diagnostics.cleanup_meshes(
        "selected", True, merge_vertices=True, merge_distance=0.001, delete_loose=True
    )
    check(
        "cleanup_meshes repair: merges the double and reports the passes",
        _rep["vertices"] == (9, 8)
        and _rep["repairs"] == ["merge vertices", "delete loose"],
        f"{_rep['vertices']} {_rep['repairs']}",
    )

    # ---- the Scene panel's host half: transforms_in_scope, a quiet fix, Fix Color Spaces
    import contextlib as _contextlib
    import io as _io

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    _a = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    _b = bpy.context.active_object
    btk.CoreUtils.select([_a])
    check(
        "transforms_in_scope: the selection, and the whole scene",
        TransformDiagnostics.transforms_in_scope("selection") == [_a]
        and set(TransformDiagnostics.transforms_in_scope("all")) == {_a, _b},
    )
    try:
        TransformDiagnostics.transforms_in_scope("visible")
        _raised = False
    except ValueError:
        _raised = True
    check("transforms_in_scope: an unknown scope is a ValueError", _raised)

    bpy.ops.object.empty_add()
    _skew_parent = bpy.context.active_object
    _skew_parent.scale = (1.0, 3.0, 1.0)
    _b.parent = _skew_parent
    _b.rotation_euler = (0.0, 0.0, 0.7)
    bpy.context.view_layer.update()
    _out = _io.StringIO()
    with _contextlib.redirect_stdout(_out):
        _would = TransformDiagnostics.fix_non_orthogonal_axes(
            [_b], dry_run=True, quiet=True
        )
    check(
        "fix_non_orthogonal_axes(quiet=True): mayatk's flag, nothing printed",
        _would == [_b] and not _out.getvalue(),
        _out.getvalue(),
    )

    _img = bpy.data.images.new("scene_rock_nrm", 4, 4)
    _img.source = "FILE"
    _img.filepath = "//tex/rock_Normal.png"
    _img.colorspace_settings.name = "sRGB"
    _report = btk.Diagnostics.fix_missing_color_spaces(
        images=[_img], force_update=True, verbose=False
    )
    check(
        "Diagnostics.fix_missing_color_spaces: mayatk's report of the real changes",
        _img.colorspace_settings.name == "Non-Color"
        and _report["fixed_count"] == len(_report["changes"]) == 1
        and _report["changes"][0]["node"] == _img.name
        and (_report["changes"][0]["from"], _report["changes"][0]["to"])
        == ("sRGB", "Non-Color"),
        f"{_report}",
    )

    # ---- clean_geometry: mayatk's MeshDiagnostics name (re-homed from EditUtils)
    import bmesh

    check(
        "btk.Diagnostics aggregates clean_geometry; EditUtils no longer carries it",
        btk.Diagnostics.clean_geometry is MeshDiagnostics.clean_geometry
        and not hasattr(btk.EditUtils, "clean_geometry"),
    )

    # clean_geometry: merge doubles + remove loose vert
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.verts.ensure_lookup_table()
    # add a duplicate (doubled) vertex at an existing corner + a loose vertex
    corner = bm.verts[0].co.copy()
    bm.verts.new(corner)  # exact double -> should merge
    bm.verts.new((10.0, 10.0, 10.0))  # loose vertex -> should be deleted
    me = bpy.data.meshes.new("M")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Clean", me)
    bpy.context.collection.objects.link(o)
    v0 = len(o.data.vertices)
    btk.Diagnostics.clean_geometry(o, merge_distance=0.001)
    v1 = len(o.data.vertices)
    check("clean_geometry removes double + loose vert", v1 == v0 - 2, f"{v0}->{v1}")

    # clean_geometry recalculate makes normals outward
    reset()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    btk.flip_normals(o)  # make them inward first
    btk.Diagnostics.clean_geometry(o, merge=False, recalculate=True)
    p = o.data.polygons[0]
    check(
        "clean_geometry recalc -> outward normals",
        p.normal.dot(p.center) > 0,
        f"dot={p.normal.dot(p.center):.2f}",
    )

    # clean_geometry: degenerate dissolve must work with merge OFF (regression — the degenerate
    # threshold was coupled to the merge distance, so merge-off silently disabled it).
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.verts.ensure_lookup_table()
    v1 = bm.verts[0]
    bm.edges.new((bm.verts.new(v1.co.copy()), v1))  # zero-length edge -> degenerate
    me = bpy.data.meshes.new("Degen")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("Degen", me)
    bpy.context.collection.objects.link(o)
    e0 = len(o.data.edges)
    btk.Diagnostics.clean_geometry(o, merge=False, delete_loose=False, degenerate=True)
    check(
        "clean_geometry degenerate works with merge off",
        len(o.data.edges) < e0,
        f"{e0}->{len(o.data.edges)}",
    )

    # clean_geometry: merge=False leaves exact-double verts in place (merge really is off)
    reset()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.verts.ensure_lookup_table()
    bm.verts.new(bm.verts[0].co.copy())  # exact double (loose)
    me = bpy.data.meshes.new("NoMerge")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("NoMerge", me)
    bpy.context.collection.objects.link(o)
    v0 = len(o.data.vertices)
    btk.Diagnostics.clean_geometry(o, merge=False, delete_loose=False, degenerate=False)
    check(
        "clean_geometry merge=False keeps doubles",
        len(o.data.vertices) == v0,
        f"{v0}->{len(o.data.vertices)}",
    )

    # ---- an object in an excluded collection is straightened as the rest is
    reset()
    turned = bpy.data.objects.new("turned", None)
    turned.scale, turned.rotation_euler.z = (1, 3, 1), 0.6
    bpy.context.scene.collection.objects.link(turned)
    bpy.ops.mesh.primitive_cube_add()
    sheared = bpy.context.view_layer.objects.active
    sheared.parent, sheared.rotation_euler.z = turned, 0.5
    bpy.context.view_layer.update()
    put_away(sheared)
    try:
        TransformDiagnostics.fix_non_orthogonal_axes([sheared])
        got = sheared.parent
    except Exception as e:
        got = f"raised {type(e).__name__}: {e}"
    check("fix_non_orthogonal_axes: an object in an excluded collection", got is None, got)

except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
