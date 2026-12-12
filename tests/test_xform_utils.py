"""blendertk.xform_utils headless test — object-transform helpers (no viewport needed).
Run: blender --background --factory-startup --python blendertk/tests/test_xform_utils.py
"""
import sys, os, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)            # blendertk/
MONO = os.path.dirname(REPO)           # _scripts/
for p in (REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

def approx(a, b, tol=1e-3):
    return abs(a - b) <= tol

try:
    import bpy
    import blendertk as btk

    def reset():
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)

    # 1. drop_to_grid: a 2m cube centered at z=5 (bbox z [4,6]) -> Min sits at z=0
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 5))
    c = bpy.context.active_object
    btk.drop_to_grid(c, align="Min")
    mn, mx = btk.get_world_bbox(c)
    check("drop_to_grid Min -> bbox min.z == 0", approx(mn.z, 0.0), f"min.z={mn.z:.3f}")

    # 1b. drop_to_grid center_pivot=True routes through center_pivot() -> origin at geo bbox
    #     center (verifies the refactored branch + forward XformUtils ref resolves).
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(2, 0, 5)); c = bpy.context.active_object
    for v in c.data.vertices:
        v.co.x += 4.0  # geo center world x=6
    bpy.context.view_layer.update()
    btk.drop_to_grid(c, align="Min", center_pivot=True)
    mn, mx = btk.get_world_bbox(c)
    check("drop_to_grid center_pivot -> origin.x == geo center 6", approx(c.location.x, 6.0),
          f"x={c.location.x:.3f}")
    check("drop_to_grid center_pivot -> still grounded min.z == 0", approx(mn.z, 0.0),
          f"min.z={mn.z:.3f}")

    # 2. match_scale: A (size 2) rescaled to B (scale 2 -> size 4)
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); A = bpy.context.active_object; A.name = "A"
    bpy.ops.mesh.primitive_cube_add(location=(10, 0, 0)); B = bpy.context.active_object; B.name = "B"
    B.scale = (2, 2, 2); bpy.context.view_layer.update()
    btk.match_scale(A, B); bpy.context.view_layer.update()
    a_sz = (btk.get_world_bbox(A)[1] - btk.get_world_bbox(A)[0]).x
    b_sz = (btk.get_world_bbox(B)[1] - btk.get_world_bbox(B)[0]).x
    check("match_scale -> A size == B size", approx(a_sz, b_sz, 1e-2), f"A={a_sz:.2f} B={b_sz:.2f}")

    # 3. move_to center: A center -> B center (origin)
    A.scale = (1, 1, 1); A.location = (5, 0, 0); B.location = (0, 0, 0); bpy.context.view_layer.update()
    btk.move_to(A, B, "center"); bpy.context.view_layer.update()
    check("move_to center -> A center.x == 0", approx(A.matrix_world.translation.x, 0.0),
          f"x={A.matrix_world.translation.x:.3f}")

    # 4. freeze_transforms: bake location + scale -> reset to 0 / 1
    A.location = (3, 0, 0); A.scale = (2, 2, 2); bpy.context.view_layer.update()
    btk.freeze_transforms(A, location=True, rotation=False, scale=True)
    check("freeze -> location.x == 0", approx(A.location.x, 0.0), f"x={A.location.x:.3f}")
    check("freeze -> scale.x == 1", approx(A.scale.x, 1.0), f"s={A.scale.x:.3f}")

    # 4b. multi-user (linked) data: transform_apply aborts the WHOLE batch over one such
    # object, so freeze must skip it by default -- and still bake the rest of the batch.
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    src = bpy.context.active_object; src.name = "src"
    linked = btk.mirror_instance(src, axis="x", pivot=(3.0, 0.0, 0.0))[0]
    bpy.ops.mesh.primitive_cube_add(location=(0, 6, 0))
    solo = bpy.context.active_object; solo.name = "solo"
    solo.scale = (2, 2, 2); bpy.context.view_layer.update()
    src_x_before = round(min((src.matrix_world @ v.co).x for v in src.data.vertices), 4)

    btk.freeze_transforms([linked, solo], location=False, rotation=False, scale=True)
    check("freeze skips multi-user data (scale kept)", abs(abs(linked.scale.x) - 1.0) < 1e-4,
          f"scale={tuple(round(v, 3) for v in linked.scale)}")
    check("freeze leaves the shared source geometry alone",
          approx(min((src.matrix_world @ v.co).x for v in src.data.vertices), src_x_before))
    check("freeze still bakes the rest of the batch (solo)", approx(solo.scale.x, 1.0),
          f"s={solo.scale.x:.3f}")
    check("freeze skip keeps the data shared", linked.data is src.data)

    # 4c. uninstance(freeze=True) breaks the link AND bakes in one step -> engine-safe
    # geometry (positive scale, own mesh) with both halves still in place. Breaking the
    # link alone leaves the negative scale on the transform, which is the whole problem.
    linked_min_before = round(min((linked.matrix_world @ v.co).x for v in linked.data.vertices), 3)
    linked_max_before = round(max((linked.matrix_world @ v.co).x for v in linked.data.vertices), 3)
    check("uninstance alone leaves the transform untouched", min(linked.scale) < 0,
          f"scale={tuple(round(v, 3) for v in linked.scale)}")
    btk.uninstance(linked, freeze=True)
    bpy.context.view_layer.update()
    check("uninstance(freeze=True) forks the data", linked.data is not src.data)
    check("uninstance(freeze=True) bakes the scale away",
          all(approx(v, 1.0) for v in linked.scale), f"scale={tuple(round(v, 3) for v in linked.scale)}")
    check("uninstance(freeze=True) keeps the geometry in place",
          approx(min((linked.matrix_world @ v.co).x for v in linked.data.vertices), linked_min_before)
          and approx(max((linked.matrix_world @ v.co).x for v in linked.data.vertices), linked_max_before),
          f"x={min((linked.matrix_world @ v.co).x for v in linked.data.vertices):.3f}.."
          f"{max((linked.matrix_world @ v.co).x for v in linked.data.vertices):.3f}")
    check("uninstance(freeze=True) leaves the source geometry alone",
          approx(min((src.matrix_world @ v.co).x for v in src.data.vertices), src_x_before))

    # already-unique object: the bake must still run (the caller asked for it)
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    solo = bpy.context.active_object
    solo.scale = (2, 2, 2); bpy.context.view_layer.update()
    btk.uninstance(solo, freeze=True)
    check("uninstance(freeze=True) bakes an already-unique object too",
          all(approx(v, 1.0) for v in solo.scale), f"scale={tuple(round(v, 3) for v in solo.scale)}")

    # 4d. BOTH siblings of a linked pair in one batch: forking each in turn would copy
    # the shared datablock twice and leave the original at zero users (an orphan mesh).
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    a = bpy.context.active_object; a.name = "pair_a"
    b = btk.mirror_instance(a, axis="x", pivot=(3.0, 0.0, 0.0))[0]
    shared_data = a.data
    meshes_before = len(bpy.data.meshes)
    bpy.context.view_layer.update()

    btk.uninstance([a, b], freeze=True)
    bpy.context.view_layer.update()
    check("uninstance(freeze=True) on both siblings -> data no longer shared",
          a.data is not b.data)
    check("uninstance(freeze=True) on both siblings -> no orphaned datablock",
          len(bpy.data.meshes) == meshes_before + 1 and shared_data.users > 0,
          f"meshes={len(bpy.data.meshes)} (was {meshes_before}), orig users={shared_data.users}")
    check("uninstance(freeze=True) on both siblings -> both baked",
          all(approx(v, 1.0) for v in a.scale) and all(approx(v, 1.0) for v in b.scale),
          f"a={tuple(round(v,3) for v in a.scale)} b={tuple(round(v,3) for v in b.scale)}")

    # 4e. instance_strategy on freeze (mirror of mtk.freeze_transforms):
    # "preserve" keeps the link + world geometry; "uninstance" breaks + bakes all;
    # a bogus value raises.
    def linked_pair(prefix):
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
        p = bpy.context.active_object; p.name = f"{prefix}_p"
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
        q = bpy.context.active_object; q.name = f"{prefix}_q"
        q.data = p.data
        p.location, q.location = (3, 1, 0), (6, 2, 0)
        p.scale = q.scale = (1.5, 1.5, 1.5)
        bpy.context.view_layer.update()
        return p, q

    def wverts(o):
        return [(o.matrix_world @ v.co).copy() for v in o.data.vertices]

    reset()
    p, q = linked_pair("fis")
    pre_p, pre_q = wverts(p), wverts(q)
    btk.freeze_transforms([p, q], location=True, rotation=False, scale=True,
                          instance_strategy="preserve")
    bpy.context.view_layer.update()
    check("freeze preserve -> data still shared", p.data is q.data)
    check("freeze preserve -> master baked",
          approx(p.location.x, 0.0) and approx(p.scale.x, 1.0),
          f"loc={p.location.x:.3f} scale={p.scale.x:.3f}")
    check("freeze preserve -> world geometry preserved",
          all((x - y).length < 1e-4 for x, y in zip(pre_p, wverts(p)))
          and all((x - y).length < 1e-4 for x, y in zip(pre_q, wverts(q))))

    reset()
    p, q = linked_pair("fiu")
    pre_q = wverts(q)
    btk.freeze_transforms([p, q], location=True, rotation=False, scale=True,
                          instance_strategy="uninstance")
    bpy.context.view_layer.update()
    check("freeze uninstance -> data forked", p.data is not q.data)
    check("freeze uninstance -> both baked",
          approx(p.scale.x, 1.0) and approx(q.scale.x, 1.0)
          and approx(p.location.x, 0.0) and approx(q.location.x, 0.0))
    check("freeze uninstance -> world geometry preserved",
          all((x - y).length < 1e-4 for x, y in zip(pre_q, wverts(q))))

    try:
        btk.freeze_transforms([p], instance_strategy="bogus")
        check("freeze bogus instance_strategy raises", False)
    except ValueError:
        check("freeze bogus instance_strategy raises", True)

    # 4f. a freeze keeps a MIRRORED mesh's look (mirror of mayatk's
    # TestMirroredFreezeKeepsTheLook): every corner normal points the same way in
    # world space, the custom normals stay custom, the sharp edges are the same and
    # every face fronts the way it did. transform_apply reverses the winding of a
    # mirrored mesh itself, but its custom normals came out turned (24 of 80 corners,
    # up to 37 degrees on a plain scaleX -1; 40 up to 55 with a non-uniform scale).
    # Fixed: 2026-10-31. (Auto normals follow the geometry: a non-uniform scale bake
    # re-weights them, mirrored or not, so the unlocked case stays uniform.)
    import math as _math
    from mathutils import Vector as _Vector

    def mirrored_cylinder(variant, name, scale):
        bpy.ops.mesh.primitive_cylinder_add(vertices=8, depth=2, end_fill_type="TRIFAN")
        o = bpy.context.active_object; o.name = name
        me = o.data
        me.shade_smooth()
        me.set_sharp_from_angle(angle=_math.radians(50))  # soft sides, sharp caps
        if variant == "custom":
            normals = [tuple(c.vector) for c in me.corner_normals]
            custom = tuple(_Vector((0.3, 0.9, 0.1)).normalized())
            for i, loop in enumerate(me.loops):
                if loop.vertex_index < 4:
                    normals[i] = custom
            me.normals_split_custom_set(normals)
        o.location = (3, 1, -2)
        o.rotation_euler = tuple(_math.radians(a) for a in (30, 45, 10))
        o.scale = scale
        bpy.context.view_layer.update()
        return o

    def look(o):
        me = o.data
        nm = o.matrix_world.to_3x3().inverted().transposed()
        corners = me.corner_normals
        normals = {
            (p.index, me.loops[li].vertex_index): (nm @ _Vector(corners[li].vector)).normalized()
            for p in me.polygons for li in p.loop_indices
        }
        fronts = {p.index: (nm @ p.normal).normalized() for p in me.polygons}
        sharp = me.attributes.get("sharp_edge")
        sharp_edges = {
            frozenset(e.vertices) for e in me.edges if sharp and sharp.data[e.index].value
        }
        return normals, fronts, sharp_edges, me.has_custom_normals

    def same_look(before, after):
        b_n, b_f, b_s, b_c = before
        a_n, a_f, a_s, a_c = after
        turned = [round(_math.degrees(b_n[k].angle(a_n[k], 0.0)), 2) for k in b_n]
        turned = [t for t in turned if t > 0.01]
        flipped = [f for f in b_f if b_f[f].dot(a_f[f]) < 0.999]
        ok = not turned and not flipped and a_s == b_s and a_c == b_c
        return ok, (f"{len(turned)} turned (max {max(turned, default=0)}), "
                    f"{len(flipped)} fronts flipped, sharp same={a_s == b_s}, "
                    f"custom {b_c}->{a_c}")

    for variant, scale in (
        ("unlocked", (-1, 1, 1)), ("custom", (-1, 1, 1)), ("custom", (-1, 2, 0.5))
    ):
        variant = f"{variant} {scale}"
        reset()
        o = mirrored_cylinder(variant.split()[0], f"mir_{variant}", scale)
        before = look(o)
        btk.freeze_transforms(o, location=True, rotation=True, scale=True, store=False)
        bpy.context.view_layer.update()
        ok, detail = same_look(before, look(o))
        check(f"freeze keeps a mirrored {variant} mesh's look",
              ok and all(approx(s, 1.0) for s in o.scale), detail)

        reset()
        o = mirrored_cylinder(variant.split()[0], f"mirp_{variant}", scale)
        sib = o.copy(); bpy.context.collection.objects.link(sib)
        sib.location.x += 8
        bpy.context.view_layer.update()
        before = {"master": look(o), "sibling": look(sib)}
        btk.freeze_transforms(o, location=True, rotation=True, scale=True, store=False,
                              instance_strategy="preserve")
        bpy.context.view_layer.update()
        for label, obj in (("master", o), ("sibling", sib)):
            ok, detail = same_look(before[label], look(obj))
            check(f"freeze preserve keeps a mirrored {variant} {label}'s look",
                  ok and o.data is sib.data, detail)

    # 5. center_pivot: origin at (5,0,0), mesh shifted +3 -> object-mode origin -> bbox center x=8
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0)); c = bpy.context.active_object
    for v in c.data.vertices:
        v.co.x += 3.0
    bpy.context.view_layer.update()
    btk.center_pivot(c, mode="object")
    check("center_pivot object -> origin.x == 8", approx(c.location.x, 8.0), f"x={c.location.x:.3f}")
    btk.center_pivot(c, mode="world")
    check("center_pivot world -> origin.x == 0", approx(c.location.x, 0.0), f"x={c.location.x:.3f}")

    # 6. object-mode guard: invoke from EDIT mode (Component pivot workflow) -> still works,
    #    and the caller's edit mode is restored (origin_set would otherwise raise in edit mode).
    bpy.ops.object.select_all(action="DESELECT")
    c.select_set(True); bpy.context.view_layer.objects.active = c
    bpy.ops.object.mode_set(mode="EDIT")
    btk.center_pivot(c, mode="object")  # geometry world bbox center is still x=8
    check("center_pivot from EDIT -> origin.x == 8 (no raise)", approx(c.location.x, 8.0),
          f"x={c.location.x:.3f}")
    check("center_pivot restores EDIT mode", c.mode == "EDIT", f"mode={c.mode}")
    bpy.ops.object.mode_set(mode="OBJECT")

    # 7. freeze stamps bakes; restore_transforms un-freezes with world position preserved
    reset()
    import math
    from mathutils import Vector
    bpy.ops.mesh.primitive_cube_add(location=(3, 2, 1))
    c = bpy.context.active_object
    c.rotation_euler = (0.0, 0.0, math.radians(90))
    c.scale = (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    world_before = [(c.matrix_world @ v.co).copy() for v in c.data.vertices]
    btk.freeze_transforms(c, location=True, rotation=True, scale=True)
    check("freeze zeroes the transform",
          approx(c.location.length, 0) and approx(c.scale.x, 1.0))
    check("freeze stamps bakes", "btk_T_bake" in c and "btk_R_bake" in c and "btk_S_bake" in c)
    restored = btk.restore_transforms(c)
    check("restore returns the object", restored and restored[0] is c)
    check("restore brings the channels back",
          approx(c.location.x, 3.0) and approx(c.scale.x, 2.0)
          and approx(math.degrees(c.rotation_euler.z), 90.0),
          f"loc={tuple(round(v,3) for v in c.location)} s={c.scale.x:.3f}")
    world_after = [(c.matrix_world @ v.co) for v in c.data.vertices]
    drift = max((a - b).length for a, b in zip(world_after, world_before))
    check("restore preserves world position", drift < 1e-4, f"drift={drift:.6f}")
    check("restore consumes the bakes", "btk_T_bake" not in c)

    # 7b. cumulative contract: freeze, move, freeze again -> one restore returns the sum
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(1, 0, 0)); c = bpy.context.active_object
    btk.freeze_transforms(c, location=True, rotation=False, scale=False)
    c.location = (2, 0, 0)
    bpy.context.view_layer.update()
    btk.freeze_transforms(c, location=True, rotation=False, scale=False)
    btk.restore_transforms(c)
    check("cumulative freeze composes (1+2=3)", approx(c.location.x, 3.0), f"x={c.location.x:.3f}")

    # 7c. restore with nothing stored is a no-op
    reset()
    bpy.ops.mesh.primitive_cube_add(); c = bpy.context.active_object
    check("restore without bakes returns []", btk.restore_transforms(c) == [])

    # 7d. center_pivot drops the stale location bake (origin is the translate reference) so a
    # later un-freeze won't double-apply translation; the scale bake stays valid.
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0)); c = bpy.context.active_object
    c.scale = (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    btk.freeze_transforms(c, location=True, rotation=False, scale=True)  # stamps T + S bakes
    btk.center_pivot(c, mode="object")  # moves the origin -> the T bake is now stale
    check("center_pivot drops the stale location bake", "btk_T_bake" not in c)
    check("center_pivot keeps the scale bake", "btk_S_bake" in c)
    world_before = [(c.matrix_world @ v.co).copy() for v in c.data.vertices]
    btk.restore_transforms(c)
    world_after = [(c.matrix_world @ v.co) for v in c.data.vertices]
    drift = max((a - b).length for a, b in zip(world_after, world_before))
    check("un-freeze after center_pivot preserves world position (no double-translate)",
          drift < 1e-4, f"drift={drift:.6f}")

    # 7e. channels subset: restore only rotation; the translation bake must survive
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(4, 0, 0)); c = bpy.context.active_object
    c.rotation_euler = (0.0, 0.0, math.radians(45))
    bpy.context.view_layer.update()
    btk.freeze_transforms(c, location=True, rotation=True, scale=False)
    btk.restore_transforms(c, channels=["rotate"])
    check("channels=['rotate'] restores rotation only",
          approx(math.degrees(c.rotation_euler.z), 45.0) and approx(c.location.x, 0.0),
          f"rz={math.degrees(c.rotation_euler.z):.2f} x={c.location.x:.3f}")
    check("unrestored translate bake survives", "btk_T_bake" in c and "btk_R_bake" not in c)
    btk.restore_transforms(c, channels=["translate"])
    check("second restore consumes the translate bake",
          approx(c.location.x, 4.0) and "btk_T_bake" not in c, f"x={c.location.x:.3f}")

    # 7f. traverse: one call on the parent restores the whole chain, parents first
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(2, 0, 0)); p = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(2, 3, 0)); ch = bpy.context.active_object
    ch.parent = p; ch.matrix_parent_inverse = p.matrix_world.inverted()
    bpy.context.view_layer.update()
    btk.freeze_transforms([p, ch], location=True, rotation=False, scale=False)
    restored = btk.restore_transforms(p, traverse=True)
    check("traverse restores parent and child", len(restored) == 2, f"n={len(restored)}")
    check("traverse consumes bakes on the chain",
          "btk_T_bake" not in p and "btk_T_bake" not in ch)
    check("traverse child world position holds",
          approx(ch.matrix_world.translation.x, 2.0)
          and approx(ch.matrix_world.translation.y, 3.0),
          f"xy=({ch.matrix_world.translation.x:.3f}, {ch.matrix_world.translation.y:.3f})")

    # 7g. traverse under a ROTATED parent: child world position must still hold
    # (guards against double-applying the parent transform through
    # matrix_parent_inverse on restore).
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(2, 0, 0)); p = bpy.context.active_object
    p.rotation_euler = (0.0, 0.0, math.radians(45))
    bpy.context.view_layer.update()
    bpy.ops.mesh.primitive_cube_add(location=(2, 3, 0)); ch = bpy.context.active_object
    ch.parent = p; ch.matrix_parent_inverse = p.matrix_world.inverted()
    bpy.context.view_layer.update()
    ch_world_before = ch.matrix_world.translation.copy()
    ch_verts_before = [(ch.matrix_world @ v.co).copy() for v in ch.data.vertices]
    btk.freeze_transforms([p, ch], location=True, rotation=True, scale=False)
    btk.restore_transforms(p, traverse=True)
    drift_t = (ch.matrix_world.translation - ch_world_before).length
    drift_v = max(
        ((ch.matrix_world @ v.co) - w).length
        for v, w in zip(ch.data.vertices, ch_verts_before)
    )
    check("traverse rotated-parent child world holds", drift_t < 1e-4,
          f"drift={drift_t:.6f}")
    check("traverse rotated-parent child verts hold", drift_v < 1e-4,
          f"drift={drift_v:.6f}")
    # 7h. restore must NOT write a datablock shared with another object.
    # freeze_transforms already refuses a multi-user object (:239); restore
    # wrote obj.data.transform(...) unguarded, so undoing p's freeze dragged
    # every linked duplicate's world geometry by p's delta. Mirrors mayatk's
    # restore-side guard (mayatk/xform_utils/_xform_utils.py:2740, 2026-08-01).
    # 7h-1: Alt+D route -- freeze while single-user, THEN link a sibling.
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(3, 1, 0))
    p = bpy.context.active_object
    p.name = "mu_p"
    p.scale = (1.5, 1.5, 1.5)
    bpy.context.view_layer.update()
    btk.freeze_transforms(p, location=True, rotation=False, scale=True)
    bpy.ops.mesh.primitive_cube_add(location=(9, 4, 0))
    q = bpy.context.active_object
    q.name = "mu_q"
    q.data = p.data
    bpy.context.view_layer.update()
    q_before = wverts(q)
    restored = btk.restore_transforms(p)
    q_drift = max(((q.matrix_world @ v.co) - w).length
                  for v, w in zip(q.data.vertices, q_before))
    check("restore skips a multi-user object (Alt+D)", restored == [],
          f"restored={[o.name for o in restored]}")
    check("restore leaves the linked sibling's geometry put (Alt+D)",
          q_drift < 1e-4, f"drift={q_drift:.6f}")
    check("restore retains bake history on the skipped object (Alt+D)",
          "btk_T_bake" in p and "btk_S_bake" in p,
          f"keys={[k for k in p.keys() if 'bake' in k]}")

    # 7h-2: the shipped route -- freeze(instance_strategy="preserve") leaves a
    # baked master whose data is still shared (pinned at 4e).
    reset()
    p, q = linked_pair("rsp")
    btk.freeze_transforms([p, q], location=True, scale=True,
                          instance_strategy="preserve")
    bpy.context.view_layer.update()
    q_before = wverts(q)
    restored = btk.restore_transforms(p)
    q_drift = max(((q.matrix_world @ v.co) - w).length
                  for v, w in zip(q.data.vertices, q_before))
    check("restore skips a multi-user object (preserve)", restored == [],
          f"restored={[o.name for o in restored]}")
    check("restore leaves the linked sibling's geometry put (preserve)",
          q_drift < 1e-4, f"drift={q_drift:.6f}")

    # 7h-3: the identity escape -- a bake that is a no-op writes nothing, so it
    # may still be consumed on shared data. Without it a cube frozen at
    # identity channels keeps an un-consumable bake once linked, leaving
    # Un-Freeze permanently enabled and silently inert.
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    p = bpy.context.active_object
    p.name = "id_p"
    bpy.context.view_layer.update()
    btk.freeze_transforms(p, location=True, rotation=False, scale=True)
    bpy.ops.mesh.primitive_cube_add(location=(7, 0, 0))
    q = bpy.context.active_object
    q.name = "id_q"
    q.data = p.data
    bpy.context.view_layer.update()
    q_before = wverts(q)
    restored = btk.restore_transforms(p)
    q_drift = max(((q.matrix_world @ v.co) - w).length
                  for v, w in zip(q.data.vertices, q_before))
    check("identity bake still restores on shared data", restored == [p],
          f"restored={[o.name for o in restored]}")
    check("identity restore moves no sibling", q_drift < 1e-4,
          f"drift={q_drift:.6f}")


    # 8. scale_connected_edges: two separate selected edge loops each scale about their own center
    reset()
    bpy.ops.mesh.primitive_cube_add(size=2.0); c = bpy.context.active_object
    import bmesh
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(c.data)
    for e in bm.edges:
        e.select = False
    # select the top face's edge ring (z=+1) and the bottom's (z=-1) -> 2 connected sets
    for e in bm.edges:
        if all(approx(v.co.z, 1.0) for v in e.verts) or all(approx(v.co.z, -1.0) for v in e.verts):
            e.select = True
    bmesh.update_edit_mesh(c.data)
    n_sets = btk.scale_connected_edges(c, scale_factor=2.0)
    check("scale_connected_edges finds 2 sets", n_sets == 2, f"sets={n_sets}")
    bm = bmesh.from_edit_mesh(c.data)
    top = [v for v in bm.verts if approx(v.co.z, 1.0)]
    check("top loop scaled about its own center (x = +/-2)",
          all(approx(abs(v.co.x), 2.0) and approx(abs(v.co.y), 2.0) for v in top),
          f"{[round(v.co.x,2) for v in top]}")
    check("z untouched (uniform in-plane set keeps its plane)",
          all(approx(abs(v.co.z), 1.0) for v in bm.verts))
    bpy.ops.object.mode_set(mode="OBJECT")

    # 8b. object mode / no selection -> 0 sets
    check("scale_connected_edges object mode -> 0", btk.scale_connected_edges(c) == 0)

    # 9. transfer_pivot — origin moves onto the source's origin, geometry stays put
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(location=(7, 0, 0)); src = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); tgt = bpy.context.active_object
    v_before = tuple(tgt.matrix_world @ tgt.data.vertices[0].co)
    btk.transfer_pivot([src, tgt], translate=True)
    drift = max(abs(p - q) for p, q in zip(v_before, tuple(tgt.matrix_world @ tgt.data.vertices[0].co)))
    check("transfer_pivot moves origin to source", approx(tgt.matrix_world.translation.x, 7.0),
          f"x={round(tgt.matrix_world.translation.x, 2)}")
    check("transfer_pivot preserves geometry", drift < 1e-5, f"drift={drift:.2e}")
    check("transfer_pivot needs 2+ objects (no-op)", btk.transfer_pivot([src]) == [])

    # mirror="x" reflects the transferred origin across the world YZ plane (src at x=7 -> -7)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(location=(0, 3, 0)); tgt2 = bpy.context.active_object
    v_before = tuple(tgt2.matrix_world @ tgt2.data.vertices[0].co)
    btk.transfer_pivot([src, tgt2], translate=True, mirror="x")
    drift = max(abs(p - q) for p, q in zip(v_before, tuple(tgt2.matrix_world @ tgt2.data.vertices[0].co)))
    check("transfer_pivot mirror=x reflects origin", approx(tgt2.matrix_world.translation.x, -7.0),
          f"x={round(tgt2.matrix_world.translation.x, 2)}")
    check("transfer_pivot mirror preserves geometry", drift < 1e-5, f"drift={drift:.2e}")

    # 10. spatial queries: get_bounding_box / get_center_point / get_distance /
    #     order_by_distance / aim_object_at_point
    import math

    reset()
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 0)); c0 = bpy.context.active_object
    bb = btk.get_bounding_box(c0)
    check("get_bounding_box dict (2m cube)",
          approx(bb["sizex"], 2.0) and approx(bb["volume"], 8.0)
          and tuple(round(v, 3) for v in bb["center"]) == (0.0, 0.0, 0.0), f"{bb}")
    check("get_bounding_box single value key", approx(btk.get_bounding_box(c0, "sizez"), 2.0))
    check("get_center_point", tuple(round(v, 3) for v in btk.get_center_point(c0)) == (0, 0, 0))
    bpy.ops.mesh.primitive_cube_add(size=2, location=(4, 0, 0)); c1 = bpy.context.active_object
    combined = btk.get_bounding_box([c0, c1])
    check("get_bounding_box combined spans both",
          approx(combined["xmin"], -1.0) and approx(combined["xmax"], 5.0), f"{combined}")
    check("get_distance between objects", approx(btk.get_distance(c0, c1), 4.0))
    check("get_distance between vectors", approx(btk.get_distance((0, 0, 0), (0, 3, 4)), 5.0))
    check("order_by_distance (origin)", btk.order_by_distance([c1, c0]) == [c0, c1])
    check("order_by_distance reverse", btk.order_by_distance([c0, c1], reverse=True) == [c1, c0])
    aimed = btk.aim_object_at_point(c0, (0, 0, 10), aim_vect=(0, 0, 1), up_vect=(0, 1, 0))
    zdir = (c0.matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized()
    check("aim_object_at_point points the aim axis at the target",
          aimed == [c0] and approx(zdir.z, 1.0, 0.01),
          f"zdir={tuple(round(v, 2) for v in zdir)}")

    # ---------------------------------------------------------------- bake-history reader
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(1, 2, 3)); g = bpy.context.active_object
    g.scale = (2, 3, 4); bpy.context.view_layer.update()
    check("get_stored_transforms is None when unstamped",
          btk.XformUtils.get_stored_transforms(g) is None)
    btk.freeze_transforms(g, location=True, rotation=False, scale=True)
    stored = btk.XformUtils.get_stored_transforms(g)
    check("get_stored_transforms reads the pre-freeze channels",
          stored is not None and approx(stored["translate"].x, 1.0)
          and approx(stored["scale"].y, 3.0), f"{stored}")
    check("get_stored_transforms fills absent channels with identity",
          stored is not None and approx(stored["rotate"].angle, 0.0),
          f"rot={None if stored is None else tuple(round(v, 3) for v in stored['rotate'])}")

    # public store_transforms + prefix isolation (the auto-instancer contract)
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0)); p = bpy.context.active_object
    btk.XformUtils.store_transforms(p, prefix="canonical")
    check("store_transforms(prefix) stamps only that prefix",
          btk.XformUtils.get_stored_transforms(p, "canonical") is not None
          and btk.XformUtils.get_stored_transforms(p) is None)

    # ---------------------------------------------------------------- 'original' pivot mode
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); r = bpy.context.active_object
    r.rotation_euler = (0.0, 0.0, math.radians(90)); bpy.context.view_layer.update()
    authored = btk.XformUtils.get_operation_axis_matrix(r, "object").copy()
    check("'original' falls back to 'object' when unstamped",
          (btk.XformUtils.get_operation_axis_matrix(r, "original").to_quaternion().rotation_difference(
              authored.to_quaternion()).angle) < 1e-4)
    btk.freeze_transforms(r, location=False, rotation=True, scale=False)
    bpy.context.view_layer.update()
    live_q = btk.XformUtils.get_operation_axis_matrix(r, "object").to_quaternion()
    orig_q = btk.XformUtils.get_operation_axis_matrix(r, "original").to_quaternion()
    check("freeze flattens 'object' to world",
          live_q.rotation_difference(authored.to_quaternion()).angle > 1e-3)
    check("'original' rebuilds the pre-freeze frame",
          orig_q.rotation_difference(authored.to_quaternion()).angle < 1e-3,
          f"delta={orig_q.rotation_difference(authored.to_quaternion()).angle:.5f}")

    # ------------------------------------------------- origin moves invalidate the T bake
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); o = bpy.context.active_object
    btk.freeze_transforms(o, location=True, rotation=False, scale=False)
    check("freeze(location) stamps a T bake",
          btk.XformUtils.get_stored_transforms(o) is not None)
    btk.center_pivot(o, mode="object")
    stored_after = btk.XformUtils.get_stored_transforms(o)
    check("center_pivot drops the stale T bake",
          stored_after is None or approx(stored_after["translate"].length, 0.0),
          f"{stored_after}")

    # cursor mode (Maya's Bake Pivot) goes through the same invalidation
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(2, 0, 0)); cu = bpy.context.active_object
    btk.freeze_transforms(cu, location=True, rotation=False, scale=False)
    bpy.context.scene.cursor.location = (7.0, 0.0, 0.0)
    btk.center_pivot(cu, mode="cursor")
    check("center_pivot('cursor') moves the origin to the 3D cursor",
          approx(cu.location.x, 7.0), f"x={cu.location.x:.3f}")
    check("center_pivot('cursor') drops the stale T bake",
          btk.XformUtils.get_stored_transforms(cu) is None)
    bpy.context.scene.cursor.location = (0.0, 0.0, 0.0)

    # separate_objects(center_pivots=True) must route through center_pivot, not a raw op.
    # Needs a genuinely multi-shell mesh: a one-shell object separates into nothing and
    # the post-process is deliberately skipped ("a no-op shouldn't mutate").
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(4, 0, 0)); s0 = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(9, 0, 0)); s1 = bpy.context.active_object
    bpy.ops.object.select_all(action="DESELECT")
    s0.select_set(True); s1.select_set(True)
    bpy.context.view_layer.objects.active = s0
    bpy.ops.object.join()  # one object, two loose shells
    bpy.context.view_layer.update()
    btk.freeze_transforms(s0, location=True, rotation=False, scale=False)
    check("joined shell carries a T bake before separating",
          btk.XformUtils.get_stored_transforms(s0) is not None)
    parts = btk.EditUtils.separate_objects(s0, center_pivots=True)
    check("separate_objects actually split the shells", len(parts) == 1, f"parts={len(parts)}")
    check("separate_objects(center_pivots) drops the stale T bake",
          btk.XformUtils.get_stored_transforms(s0) is None,
          f"{btk.XformUtils.get_stored_transforms(s0)}")

    # ---------------------------------------------------------------- rotate order
    # mayatk's SOCKET_WRENCH: lifted 98 on X, then turned 60 about its OWN Y. "auto"
    # finds a Y-first order from the keys, keeps every key's pose, and the turn keys ry alone.
    import math
    from mathutils import Euler, Matrix

    reset()
    bpy.ops.mesh.primitive_cube_add(); wr = bpy.context.active_object
    wr.rotation_mode = "XYZ"
    _lift = Euler((math.radians(98.3), math.radians(-6.4), math.radians(-0.15)), "XYZ")
    _turn = (_lift.to_matrix() @ Matrix.Rotation(math.radians(60), 3, "Y")).to_euler("XYZ", _lift)
    for _f, _e in ((1, Euler((0, 0, 0), "XYZ")), (10, _lift), (20, _turn)):
        wr.rotation_euler = _e
        wr.keyframe_insert("rotation_euler", frame=_f)

    def _rot_at(o, f):
        bpy.context.scene.frame_set(f)
        return o.matrix_world.to_3x3().copy()

    def _max_diff(a, b):
        return max(abs(x - y) for ra, rb in zip(a, b) for x, y in zip(ra, rb))

    _before = {f: _rot_at(wr, f) for f in (1, 10, 20)}
    _changed = btk.XformUtils.set_rotate_order(wr, "auto")
    check("set_rotate_order(auto): a Y turn gets a Y-first order",
          len(_changed) == 1 and wr.rotation_mode[0] == "Y", wr.rotation_mode)
    check("set_rotate_order(auto): every key keeps its pose",
          all(_max_diff(_rot_at(wr, f), m) < 1e-4 for f, m in _before.items()))
    bpy.context.scene.frame_set(10); _r10 = tuple(wr.rotation_euler)
    bpy.context.scene.frame_set(20); _r20 = tuple(wr.rotation_euler)
    check("set_rotate_order(auto): the turn moves one channel",
          [abs(b - a) > 1e-4 for a, b in zip(_r10, _r20)].count(True) == 1, f"{_r10} -> {_r20}")
    reset()
    bpy.ops.mesh.primitive_cube_add(); hinge = bpy.context.active_object
    for _f, _y in ((1, 0.0), (10, 1.2)):
        hinge.rotation_euler = (0.0, _y, 0.0)
        hinge.keyframe_insert("rotation_euler", frame=_f)
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0)); still = bpy.context.active_object
    still.rotation_euler = (0.3, 0.6, 0.9)
    check("set_rotate_order(auto): a hinge and an unkeyed object are left alone",
          btk.XformUtils.set_rotate_order([hinge, still], "auto") == []
          and hinge.rotation_mode == "XYZ" and still.rotation_mode == "XYZ")
    # matrix_world is stale until an evaluation, on BOTH sides of the change: read
    # before one, the baseline is the cube's creation pose, not (0.3, 0.6, 0.9).
    bpy.context.view_layer.update()
    _m = still.matrix_world.copy()
    btk.XformUtils.set_rotate_order(still, "zyx")
    bpy.context.view_layer.update()
    check("set_rotate_order: an unkeyed object keeps its pose in the new order",
          still.rotation_mode == "ZYX" and _max_diff(still.matrix_world, _m) < 1e-5)

    # ---- the pivot menu's operations (mayatk's names): None is the selection,
    # [] with nothing selected -- what tentacle's shared Pivot panel calls
    reset()
    check(
        "pivot ops: nothing selected -> [] for each",
        btk.XformUtils.center_pivot(None) == []
        and btk.XformUtils.reset_pivot() == []
        and btk.XformUtils.bake_pivot(None, position=True) == []
        and btk.XformUtils.transfer_pivot(None) == [],
    )
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); pv_src = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(4, 0, 0)); pv_tgt = bpy.context.active_object
    for v in pv_tgt.data.vertices:
        v.co.x += 2.0  # geometry center at world x=6, origin at 4
    bpy.context.view_layer.update()
    btk.CoreUtils.select([pv_tgt])
    got = btk.XformUtils.reset_pivot()
    check("reset_pivot: the origin returns to the bounding-box center",
          got == [pv_tgt] and approx(pv_tgt.location.x, 6.0), f"x={pv_tgt.location.x:.3f}")
    btk.CoreUtils.select([pv_tgt])
    got = btk.XformUtils.center_pivot(None, mode="world")
    check("center_pivot(None, 'world'): the selection's origin to 0",
          got == [pv_tgt] and approx(pv_tgt.location.x, 0.0), f"x={pv_tgt.location.x:.3f}")
    pv_src.location.x = 1.0
    bpy.context.view_layer.update()
    btk.CoreUtils.select([pv_src, pv_tgt])  # replace: the first one (pv_src) is active
    got = btk.XformUtils.transfer_pivot(None, bake=False)
    check("transfer_pivot(None): the active object is the source",
          got == [pv_tgt] and approx(pv_tgt.location.x, 1.0), f"x={pv_tgt.location.x:.3f}")
    btk.CoreUtils.select([pv_tgt])
    bpy.context.view_layer.objects.active = pv_src  # active, NOT selected
    try:
        btk.XformUtils.transfer_pivot(None)
        check("transfer_pivot(None): an unselected active object raises", False)
    except ValueError as error:
        check("transfer_pivot(None): an unselected active object raises",
              "active" in str(error), str(error))
    pv_src.rotation_euler = (0.0, 0.0, 0.5)
    bpy.context.view_layer.update()
    btk.CoreUtils.select([pv_src])
    check(
        "world_align_pivot(manip): Global orientation, True",
        btk.XformUtils.world_align_pivot(None, pivot_type="manip") is True
        and bpy.context.scene.transform_orientation_slots[0].type == "GLOBAL",
    )
    done = btk.XformUtils.world_align_pivot(None, pivot_type="object")
    check(
        "world_align_pivot(object): the rotation is baked, the selection kept",
        done is True and abs(pv_src.rotation_euler.z) < 1e-6 and pv_src.select_get(),
        f"done={done} rz={pv_src.rotation_euler.z:.3f}",
    )
    bpy.ops.object.empty_add(location=(0, 0, 3)); pv_empty = bpy.context.active_object
    btk.CoreUtils.select([pv_empty])
    check(
        "world_align_pivot(object): no object with data -> False",
        btk.XformUtils.world_align_pivot(None, pivot_type="object") is False,
    )
    bpy.context.scene.cursor.location = (2.0, 0.0, 0.0)
    btk.CoreUtils.select([pv_tgt])
    got = btk.XformUtils.bake_pivot(None, position=True, orientation=True)
    bpy.context.scene.cursor.location = (0.0, 0.0, 0.0)
    check("bake_pivot: the 3D cursor becomes the origin",
          got == [pv_tgt] and approx(pv_tgt.location.x, 2.0), f"x={pv_tgt.location.x:.3f}")

    # ---- transform panel ops (tentacle's composed TransformSlots) ----------------------
    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    tA = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(6, 0, 0))
    tB = bpy.context.active_object
    moved = btk.XformUtils.move_to_target([tA, tB], pivot="center")
    bpy.context.view_layer.update()
    check("move_to_target: all but the last move onto it",
          moved == [tA] and approx(tA.location.x, 6.0), f"x={tA.location.x:.3f}")
    tA.location.x = 0.0
    bpy.context.view_layer.update()  # matrix_world (what move_to reads) follows location
    btk.CoreUtils.select([tA, tB])
    bpy.context.view_layer.objects.active = tB
    btk.XformUtils.move_to_target(None, all_to_last=False)
    bpy.context.view_layer.update()
    check("move_to_target(None, all_to_last=False): the active moves to the others",
          approx(tB.location.x, 0.0), f"x={tB.location.x:.3f}")
    btk.CoreUtils.select([tA])
    check("move_to_target with one object -> []", btk.XformUtils.move_to_target(None) == [])

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    sA = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
    sB = bpy.context.active_object
    sB.scale = (3, 3, 3)
    bpy.context.view_layer.update()
    btk.CoreUtils.select([sB, sA])  # sA active: the one rescaled
    bpy.context.view_layer.objects.active = sA
    check("match_scale(None, None): the active is rescaled to the others",
          btk.XformUtils.match_scale(None, None) == [sA] and approx(sA.scale.x, 3.0),
          f"scale={tuple(sA.scale)}")
    btk.CoreUtils.select([sA])
    check("match_scale(None, None) with one object -> []",
          btk.XformUtils.match_scale(None, None) == [])

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 5))
    dg = bpy.context.active_object
    btk.CoreUtils.select([dg])
    got = btk.XformUtils.drop_to_grid(None, align="Min", freeze_transforms=True)
    bpy.context.view_layer.update()
    mn, mx = btk.get_world_bbox(dg)
    check("drop_to_grid(None): drops the selection, freezes its location, keeps it selected",
          got == [dg] and approx(mn.z, 0.0) and approx(dg.location.z, 0.0)
          and dg.select_get(), f"min.z={mn.z:.3f} loc.z={dg.location.z:.3f}")
    btk.CoreUtils.select([])
    check("drop_to_grid(None) with nothing selected -> []",
          btk.XformUtils.drop_to_grid(None) == [])

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
    aA = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(4, 2, 1))
    aB = bpy.context.active_object
    aA.location = (-3, 5, 7)
    bpy.context.view_layer.update()
    btk.XformUtils.align_to("Align X to Active", [aA, aB])
    bpy.context.view_layer.update()
    check("align_to X: the center's X goes to the target's, Y kept",
          approx(aA.location.x, 4.0) and approx(aA.location.y, 5.0),
          f"loc={tuple(aA.location)}")
    for bad, label in ((("Nowhere", [aA, aB]), "unknown mode"), (("Align X to Active", [aA]), "one object")):
        try:
            btk.XformUtils.align_to(*bad)
            check(f"align_to refuses {label}", False)
        except ValueError:
            check(f"align_to refuses {label}", True)

    ts = bpy.context.scene.tool_settings
    ts.use_snap, ts.use_snap_translate, ts.use_snap_rotate, ts.use_snap_scale = False, True, False, False
    state = btk.XformUtils.set_transform_snap("rotate", True, increment=15.0)
    snap = btk.XformUtils.get_transform_snap()
    check("set_transform_snap rotate: rotate on at 15 degrees, move stays off",
          state["enabled"] and approx(state["increment"], 15.0)
          and not snap["move"]["enabled"] and snap["move"]["increment"] is None, str(snap))
    btk.XformUtils.set_transform_snap("rotate", False)
    check("set_transform_snap off: snapping off with no kind left", not ts.use_snap)

    check("set_transform_constraint edge",
          btk.XformUtils.set_transform_constraint("edge", True)
          == {"edge": True, "surface": False, "live": False})
    check("set_transform_constraint live replaces edge",
          btk.XformUtils.set_transform_constraint("live", True)
          == {"edge": False, "surface": False, "live": True})
    check("set_transform_constraint off turns snapping off",
          btk.XformUtils.set_transform_constraint("live", False)
          == {"edge": False, "surface": False, "live": False} and not ts.use_snap)

    reset()
    bpy.ops.mesh.primitive_cube_add(location=(2, 0, 0))
    parent = bpy.context.active_object
    bpy.ops.mesh.primitive_cube_add(location=(0, 3, 0))
    child = bpy.context.active_object
    child.parent = parent
    bpy.context.view_layer.update()
    baked = btk.RigUtils.freeze_and_reanchor(
        [parent], reanchor=True, translate=True, rotate=False, scale=False,
        freeze_children=True, center_pivot=1, force=False, delete_history=True,
        connection_strategy="delete", from_channel_box=True,
    )
    check("freeze_and_reanchor: Maya's keywords taken, children frozen, pivot centered",
          parent in baked and child in baked and approx(parent.location.x, 2.0),
          f"baked={[o.name for o in baked]} x={parent.location.x:.3f}")
    btk.CoreUtils.select([])
    check("freeze_and_reanchor with nothing selected -> []",
          btk.RigUtils.freeze_and_reanchor(None) == [])

    # ---- get_rotate_order (mirror of mayatk's) ----
    bpy.ops.mesh.primitive_cube_add(); ro_cube = bpy.context.active_object
    ro_cube.rotation_mode = "ZYX"
    check("get_rotate_order: Maya-spelled, by object",
          btk.XformUtils.get_rotate_order([ro_cube]) == {ro_cube: "zyx"})
    btk.CoreUtils.select([ro_cube])
    check("get_rotate_order(None) is the selection",
          btk.XformUtils.get_rotate_order() == {ro_cube: "zyx"})
    btk.CoreUtils.select([])
    check("get_rotate_order(None), nothing selected -> {}",
          btk.XformUtils.get_rotate_order() == {})

    # --- What the animation moves (btk.XformUtils.moving: what a lightmap bake leaves out), and the rest pose
    # (btk.XformUtils.at_rest: what a bake and an export read). Mirror of mayatk's TestMovingAndAtRest.
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 48
    door = bpy.data.objects.new("mv_door", None)
    scene.collection.objects.link(door)
    door.rotation_euler = (0.0, 0.0, 0.0)
    door.keyframe_insert("rotation_euler", index=2, frame=1)
    door.rotation_euler = (0.0, 0.0, -1.2)
    door.keyframe_insert("rotation_euler", index=2, frame=24)

    def mv_cube(name, parent=None):
        bpy.ops.mesh.primitive_cube_add()
        made = bpy.context.active_object
        made.name = name
        made.parent = parent
        return made

    panel = mv_cube("mv_panel", door)
    wall = mv_cube("mv_wall")
    flat = mv_cube("mv_flat")
    flat.location.x = 2.0
    flat.keyframe_insert("location", index=0, frame=1)
    flat.keyframe_insert("location", index=0, frame=24)  # keyed, but holds one value
    follower = mv_cube("mv_follower")
    follower.constraints.new("COPY_LOCATION").target = panel
    found = btk.XformUtils.moving([panel, wall, flat, follower])
    check(
        "moving: what a keyed parent carries and what a constraint drives, not a static or single-valued mesh",
        sorted(found) == ["mv_follower", "mv_panel"],
        f"{found}",
    )
    scene.frame_set(20)
    with btk.XformUtils.at_rest():
        inside = scene.frame_current
    check("at_rest: the first frame inside, the frame put back after", (inside, scene.frame_current) == (1, 20),
          f"{inside} {scene.frame_current}")

    # at_rest: a subframe put back, and the frame put back when the block raises (Added: 2026-11-26).
    scene.frame_set(20, subframe=0.25)
    raised = False
    try:
        with btk.XformUtils.at_rest():
            inside = (scene.frame_current, scene.frame_subframe)
            raise ValueError("the block failed")
    except ValueError:
        raised = True
    check("at_rest: the subframe it stood at put back, the block's error passed on",
          raised and inside == (1, 0.0) and (scene.frame_current, round(scene.frame_subframe, 6)) == (20, 0.25),
          f"{raised} {inside} {scene.frame_current} {scene.frame_subframe}")
    scene.frame_set(1)

    # moving: what an ArticulatedRig moves -- each part hangs on a deform bone (parent_type BONE) the armature
    # drives from its control (pose.bones["..."] drivers). REGRESSION: bone parents were never read, so a rigged
    # door was baked shut (Added: 2026-11-26).
    from blendertk.rig_utils.articulated_rig import ArticulatedRig

    rig_base = mv_cube("mv_rig_base")
    rig_base.scale = (1.0, 1.0, 0.1)
    rig_door = mv_cube("mv_rig_door")
    rig_door.location = (0.0, 0.0, 1.2)
    rig_door.scale = (1.0, 0.1, 1.0)
    bpy.context.view_layer.update()
    rigged = ArticulatedRig.create(
        [[rig_base], [rig_door]],
        [{"link": 1, "parent": 0, "type": "hinge", "position": [0.0, 0.0, 0.1], "aim": [0.0, 0.0, 1.0],
          "normal": [1.0, 0.0, 0.0], "limits": {}, "weights": {}, "size": 1.0}],
        name="mv_rig", end_control=False,
    )
    check("moving: a part on a rig's driven deform bone moves; the rig's root link does not",
          rig_door.parent_type == "BONE" and btk.XformUtils.moving([rig_base, rig_door]) == ["mv_rig_door"],
          f"{rig_door.parent_type} {btk.XformUtils.moving([rig_base, rig_door])}")

    # A bone-parented part on a plain armature: its bone keyed, a bone it hangs under keyed, a constraint on its bone.
    def mv_armature(name, bones):
        data = bpy.data.armatures.new(name)
        arm = bpy.data.objects.new(name, data)
        scene.collection.objects.link(arm)
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        made = {}
        for bone, parent in bones:
            eb = data.edit_bones.new(bone)
            eb.head, eb.tail = (0.0, 0.0, len(made)), (0.0, 0.0, len(made) + 1.0)
            eb.parent = made.get(parent)
            made[bone] = eb
        bpy.ops.object.mode_set(mode="OBJECT")
        return arm

    def on_bone(name, arm, bone):
        part = mv_cube(name)
        part.parent, part.parent_type, part.parent_bone = arm, "BONE", bone
        return part

    keyed_arm = mv_armature("mv_keyed_arm", [("upper", None), ("lower", "upper")])
    upper = keyed_arm.pose.bones["upper"]
    upper.rotation_mode = "XYZ"
    upper.keyframe_insert("rotation_euler", index=0, frame=1)
    upper.rotation_euler.x = 0.8
    upper.keyframe_insert("rotation_euler", index=0, frame=24)
    static_arm = mv_armature("mv_static_arm", [("held", None), ("pinned", None)])
    static_arm.pose.bones["pinned"].constraints.new("COPY_ROTATION").target = door
    on_upper, on_lower = on_bone("mv_on_upper", keyed_arm, "upper"), on_bone("mv_on_lower", keyed_arm, "lower")
    on_held, on_pinned = on_bone("mv_on_held", static_arm, "held"), on_bone("mv_on_pinned", static_arm, "pinned")
    found = btk.XformUtils.moving([on_upper, on_lower, on_held, on_pinned])
    check("moving: a part on a keyed bone, on a bone under it, on a constrained bone; not one on a still bone",
          sorted(found) == ["mv_on_lower", "mv_on_pinned", "mv_on_upper"], f"{found}")

    # The kernel's reader (CoreUtils.animating_fcurves): an action in the NLA alone still plays; one assigned
    # without a slot of its own plays nothing. A driver moves as a Maya expression does (Added: 2026-11-26).
    pushed = mv_cube("mv_nla")
    pushed.keyframe_insert("location", index=2, frame=1)
    pushed.location.z = 3.0
    pushed.keyframe_insert("location", index=2, frame=24)
    action = pushed.animation_data.action
    strip_slot = getattr(pushed.animation_data, "action_slot", None)
    strip = pushed.animation_data.nla_tracks.new().strips.new("mv_nla", 1, action)
    if strip_slot is not None and hasattr(strip, "action_slot"):
        strip.action_slot = strip_slot
    pushed.animation_data.action = None
    borrower = mv_cube("mv_borrower")
    borrower.animation_data_create()
    borrower.animation_data.action = action  # its one slot is the NLA cube's
    driven_cube = mv_cube("mv_driven")
    driven_cube.driver_add("location", 0).driver.expression = "frame * 0.1"
    found = btk.XformUtils.moving([pushed, borrower, driven_cube])
    check("moving: an NLA-only action and a driver move; an action with no slot of this object's does not",
          sorted(found) == ["mv_driven", "mv_nla"],
          f"{found} slot={getattr(borrower.animation_data, 'action_slot', None)}")

    # Deformed under a still transform (mirror of mayatk's deformers): keyed shape keys, a keyed modifier
    # property, a lattice whose object moves; a shape key and a lattice at rest move nothing (Added: 2026-11-26).
    keyed_keys = mv_cube("mv_shape_keys")
    keyed_keys.shape_key_add(name="Basis")
    smile = keyed_keys.shape_key_add(name="Smile")
    smile.value = 0.0
    smile.keyframe_insert("value", frame=1)
    smile.value = 1.0
    smile.keyframe_insert("value", frame=24)
    still_keys = mv_cube("mv_still_keys")
    still_keys.shape_key_add(name="Basis")
    still_keys.shape_key_add(name="Held").value = 0.5
    bent = mv_cube("mv_bent")
    bend = bent.modifiers.new("Bend", "SIMPLE_DEFORM")
    bend.angle = 0.0
    bent.keyframe_insert('modifiers["Bend"].angle', frame=1)
    bend.angle = 1.0
    bent.keyframe_insert('modifiers["Bend"].angle', frame=24)

    def mv_lattice(name, keyed):
        lat = bpy.data.objects.new(name, bpy.data.lattices.new(name))
        scene.collection.objects.link(lat)
        if keyed:
            lat.keyframe_insert("rotation_euler", index=2, frame=1)
            lat.rotation_euler.z = 0.5
            lat.keyframe_insert("rotation_euler", index=2, frame=24)
        return lat

    latticed, still_latticed = mv_cube("mv_latticed"), mv_cube("mv_still_latticed")
    latticed.modifiers.new("Lattice", "LATTICE").object = mv_lattice("mv_lattice", True)
    still_latticed.modifiers.new("Lattice", "LATTICE").object = mv_lattice("mv_still_lattice", False)
    found = btk.XformUtils.moving([keyed_keys, still_keys, bent, latticed, still_latticed])
    check("moving: keyed shape keys, a keyed modifier, a moving lattice; not still ones",
          sorted(found) == ["mv_bent", "mv_latticed", "mv_shape_keys"], f"{found}")

    # freeze_transforms names its channels as mayatk's twin does (makeIdentity's rule;
    # mayatk/tests/test_xform_utils.py TestFreezeNamesItsChannels holds the same cases):
    # none named freezes all three, and a named one excludes the others. Measured
    # 2026-11-29: a bare call froze location and scale only, and a lone rotate froze
    # location and scale too.
    def posed(name):
        reset()
        bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0)); o = bpy.context.active_object
        o.name = name
        o.rotation_euler = (0.0, 0.5, 0.0); o.scale = (2, 2, 2)
        bpy.context.view_layer.update()
        return o

    def frozen(o):
        """(location, rotation, scale) frozen?"""
        return (approx(o.location.x, 0.0), approx(o.rotation_euler.y, 0.0), approx(o.scale.x, 1.0))

    for label, kwargs, want in (
        ("bare -> location, rotation and scale", {}, (True, True, True)),
        ("rotate alone -> rotation only", {"rotate": True}, (False, True, False)),
        ("rotation alone (Blender's name) -> rotation only", {"rotation": True}, (False, True, False)),
        ("translate and scale -> those two", {"translate": True, "scale": True}, (True, False, True)),
        ("a lone False names a channel: nothing", {"translate": False}, (False, False, False)),
        ("all three named -> all three", {"translate": True, "rotate": True, "scale": True}, (True, True, True)),
    ):
        o = posed("fz_named")
        btk.freeze_transforms(o, **kwargs)
        check(f"freeze_transforms {label}", frozen(o) == want, f"{frozen(o)}")
except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(l.startswith("OK") for l in lines)
print("\n===XFORM-SMOKE===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
