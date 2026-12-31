"""blendertk.xform_utils headless test — object-transform helpers (no viewport needed).
Run: blender --background --factory-startup --python blendertk/tests/test_xform_utils.py
"""
import sys, os, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)            # blendertk/
MONO = os.path.dirname(REPO)           # _scripts/
for p in (HERE, REPO, os.path.join(MONO, "pythontk")):
    if p not in sys.path:
        sys.path.insert(0, p)

lines = []
def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}")

def approx(a, b, tol=1e-3):
    return abs(a - b) <= tol

try:
    import bpy
    from scene_states import linked, put_away, tried
    import blendertk as btk
    import pythontk as ptk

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
    duplicate = btk.mirror_instance(src, axis="x", pivot=(3.0, 0.0, 0.0))[0]
    bpy.ops.mesh.primitive_cube_add(location=(0, 6, 0))
    solo = bpy.context.active_object; solo.name = "solo"
    solo.scale = (2, 2, 2); bpy.context.view_layer.update()
    src_x_before = round(min((src.matrix_world @ v.co).x for v in src.data.vertices), 4)

    btk.freeze_transforms([duplicate, solo], location=False, rotation=False, scale=True)
    check("freeze skips multi-user data (scale kept)", abs(abs(duplicate.scale.x) - 1.0) < 1e-4,
          f"scale={tuple(round(v, 3) for v in duplicate.scale)}")
    check("freeze leaves the shared source geometry alone",
          approx(min((src.matrix_world @ v.co).x for v in src.data.vertices), src_x_before))
    check("freeze still bakes the rest of the batch (solo)", approx(solo.scale.x, 1.0),
          f"s={solo.scale.x:.3f}")
    check("freeze skip keeps the data shared", duplicate.data is src.data)

    # 4c. uninstance(freeze=True) breaks the link AND bakes in one step -> engine-safe
    # geometry (positive scale, own mesh) with both halves still in place. Breaking the
    # link alone leaves the negative scale on the transform, which is the whole problem.
    linked_min_before = round(min((duplicate.matrix_world @ v.co).x for v in duplicate.data.vertices), 3)
    linked_max_before = round(max((duplicate.matrix_world @ v.co).x for v in duplicate.data.vertices), 3)
    check("uninstance alone leaves the transform untouched", min(duplicate.scale) < 0,
          f"scale={tuple(round(v, 3) for v in duplicate.scale)}")
    btk.uninstance(duplicate, freeze=True)
    bpy.context.view_layer.update()
    check("uninstance(freeze=True) forks the data", duplicate.data is not src.data)
    check("uninstance(freeze=True) bakes the scale away",
          all(approx(v, 1.0) for v in duplicate.scale), f"scale={tuple(round(v, 3) for v in duplicate.scale)}")
    check("uninstance(freeze=True) keeps the geometry in place",
          approx(min((duplicate.matrix_world @ v.co).x for v in duplicate.data.vertices), linked_min_before)
          and approx(max((duplicate.matrix_world @ v.co).x for v in duplicate.data.vertices), linked_max_before),
          f"x={min((duplicate.matrix_world @ v.co).x for v in duplicate.data.vertices):.3f}.."
          f"{max((duplicate.matrix_world @ v.co).x for v in duplicate.data.vertices):.3f}")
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
        """What a freeze must keep: the surface, the side each face shows, whether its normals are its own."""
        read = btk.Components.get_surface_check, btk.Components.get_shape_check, btk.Components.get_world_triangles
        return [reader(o) for reader in read] + [o.data.has_custom_normals]

    def same_look(before, after):
        report = before[0].compare(after[0].reading, ptk.SurfaceLimits(normals=0.01))
        flipped = before[1].compare(*after[2]).turned
        ok = report.ok and report.matched == "number" and not flipped and after[3] == before[3]
        return ok, f"{report}\n{len(flipped)} fronts flipped, custom {before[3]}->{after[3]}"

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

    _before = btk.AnimUtils.get_motion_check(wr, frames=(1, 10, 20))
    _changed = btk.XformUtils.set_rotate_order(wr, "auto")
    check("set_rotate_order(auto): a Y turn gets a Y-first order",
          len(_changed) == 1 and wr.rotation_mode[0] == "Y", wr.rotation_mode)
    check("set_rotate_order(auto): every key keeps its pose",
          (_moved := btk.AnimUtils.compare_motion(None, _before)).ok, str(_moved))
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
    _before = btk.AnimUtils.get_motion_check(still, frames=(20,))
    btk.XformUtils.set_rotate_order(still, "zyx")
    check("set_rotate_order: an unkeyed object keeps its pose in the new order",
          still.rotation_mode == "ZYX" and btk.AnimUtils.compare_motion(None, _before, ptk.MotionLimits(stray=1e-3)).ok)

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
    pv_tgt.driver_add("location", 0).driver.expression = "2.0"
    got = btk.XformUtils.bake_pivot([pv_tgt, pv_src], position=True)
    check("bake_pivot: one that a driver places is left out of what it says it baked", got == [pv_src], str(got))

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

    # ---- what is hidden, or in a collection the view layer leaves out, is worked on as the rest is
    def off_center(name, x):
        """A 2 m cube around world x + 4 whose origin is at x."""
        bpy.ops.mesh.primitive_cube_add(size=2, location=(x, 0, 5))
        o = bpy.context.active_object
        o.name = name
        for v in o.data.vertices:
            v.co.x += 4
        return o

    def stands(o):
        """(origin x, middle of the geometry x) in the world: these have no parent."""
        xs = [(o.matrix_basis @ v.co).x for v in o.data.vertices]
        return round(o.location.x, 3), round((min(xs) + max(xs)) / 2, 3)

    for kind in ("hidden", "hide_viewport", "excluded", "not selectable"):
        for label, tool, want in (
            ("center_pivot", lambda pair: btk.center_pivot(pair), [(6.0, 6.0), (24.0, 24.0)]),
            ("freeze_transforms", lambda pair: btk.freeze_transforms(pair), [(0.0, 6.0), (0.0, 24.0)]),
            ("transfer_pivot", lambda pair: btk.transfer_pivot(pair[::-1]), [(20.0, 6.0), (20.0, 24.0)]),
        ):
            reset()
            pair = [off_center("away1", 2), off_center("seen", 20)]
            put_away(pair[0], kind)
            try:
                tool(pair)
                got = [stands(o) for o in pair]
            except Exception as e:
                got = f"raised {type(e).__name__}: {e}"
            check(f"{label}: an object put away ({kind}) and the one beside it", got == want, got)

        reset()
        o = off_center("away1", 0)
        put_away(o, kind)
        got = [p.name for p in btk.drop_to_grid([o])]
        low = min((o.matrix_basis @ v.co).z for v in o.data.vertices)
        check(f"drop_to_grid: an object put away ({kind})", got == ["away1"] and approx(low, 0.0), f"{got} {low}")

    reset()
    source, moved = off_center("source", 0), off_center("moved", 20)
    btk.freeze_transforms(moved)
    btk.transfer_pivot([source, moved])
    check(
        "transfer_pivot: the location kept for Un-Freeze goes, as with every move of an origin",
        "btk_T_bake" not in moved and "btk_R_bake" in moved,
        list(moved.keys()),
    )

    # ---- drop_to_grid leaves out what a lock holds, says so and does the rest (mayatk's _movable)
    import contextlib, io

    reset()
    held, free = off_center("held", 0), off_center("free", 20)
    held.lock_location[2] = True
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        got = btk.drop_to_grid([held, free])
    check(
        "drop_to_grid: a locked location holds, the rest is dropped",
        got == [free] and approx(held.location.z, 5.0) and approx(free.location.z, 1.0),
        f"{[o.name for o in got]} {held.location.z} {free.location.z}",
    )
    check("drop_to_grid: names what it left out", "held" in said.getvalue(), said.getvalue())
    check("drop_to_grid: selects what it dropped", btk.selected_objects() == [free])

    # ---- so it does with what a constraint or a driver places: it would be put back
    for how in ("constrained", "driven"):
        reset()
        held, free, goal = off_center("held", 0), off_center("free", 20), off_center("goal", 40)
        if how == "driven":
            held.driver_add("location", 2).driver.expression = "7"
        else:
            held.constraints.new("COPY_LOCATION").target = goal
        bpy.context.view_layer.update()
        stood = held.location.copy()
        said = tried(btk.drop_to_grid, [held, free])
        check(f"drop_to_grid: a location that is {how} holds, the rest is dropped",
              (held.location - stood).length < 1e-6 and approx(free.location.z, 1.0), f"{held.location} {free.location}")
        check(f"drop_to_grid: and names what is {how}", "held" in said and "raised" not in said, said)

    # ---- with nothing to work on, the selection stays
    reset()
    held, other = off_center("held", 0), off_center("other", 20)
    held.lock_location[2] = True
    for label, tool in (("center_pivot", btk.center_pivot), ("transfer_pivot", btk.transfer_pivot),
                        ("freeze_transforms", btk.freeze_transforms), ("drop_to_grid", btk.drop_to_grid)):
        btk.CoreUtils.select([other])
        tool([held] if tool is btk.drop_to_grid else [])
        check(f"{label}: with nothing to work on, the selection stays", btk.selected_objects() == [other],
              btk.selected_objects())

    # ---- world_align_pivot from Edit Mode leaves the person there
    reset()
    o = off_center("edited", 0)
    o.rotation_euler.z = 0.5
    bpy.ops.object.mode_set(mode="EDIT")
    btk.XformUtils.world_align_pivot([o])
    check(
        "world_align_pivot: from Edit Mode, the mode comes back",
        o.mode == "EDIT" and approx(o.rotation_euler.z, 0.0),
        f"{o.mode} {o.rotation_euler.z}",
    )
    bpy.ops.object.mode_set(mode="OBJECT")

    # ---- what a library holds is left as it is, and said: a change to it would be lost, and is not undone
    for label, tool in (
        ("freeze_transforms", lambda pair: btk.freeze_transforms(pair)),
        ("center_pivot", lambda pair: btk.center_pivot(pair)),
        ("drop_to_grid", lambda pair: btk.drop_to_grid(pair)),
        ("set_rotate_order", lambda pair: btk.XformUtils.set_rotate_order(pair, "zyx")),
    ):
        reset()
        pair = [linked(off_center("theirs", 2)), off_center("ours", 20)]

        def stand():
            return [(*o.location, o.rotation_mode, len(o.keys())) for o in pair]

        was = stand()
        said = tried(tool, pair)
        now = stand()
        check(f"{label}: a linked object is left as it is, the rest is done", now[0] == was[0] and now[1] != was[1], now)
        check(f"{label}: and is named", "theirs" in said and "raised" not in said, said)

    # --- keys, drivers and the NLA would put back what a freeze or a moved origin writes over them ---
    def key(o, path, values, frame):
        setattr(o, path, values)
        o.keyframe_insert(path, frame=frame)

    def travels(name, x):
        """One off its center, that travels from frame 1 to 10; the time is at 1."""
        o = off_center(name, x)
        key(o, "location", (x, 0, 5), 1)
        key(o, "location", (x + 4, 2, 5), 10)
        bpy.context.scene.frame_set(1)
        return o

    def played(o):
        """Where its points stand at three frames, the time back at 1."""
        found = []
        for frame in (4, 10, 1):
            bpy.context.scene.frame_set(frame)
            found += [c for v in o.data.vertices for c in o.matrix_world @ v.co]
        return found

    def same(a, b):
        return len(a) == len(b) and all(approx(x, y) for x, y in zip(a, b))

    for label, tool in (
        ("center_pivot", lambda objects: btk.center_pivot(objects)),
        ("reset_pivot", lambda objects: btk.XformUtils.reset_pivot(objects)),
        ("transfer_pivot", lambda objects: btk.transfer_pivot([off_center("source", 40), *objects])),
    ):
        reset()
        o = travels("travels", 0)
        twin = off_center("twin", 20)
        twin.animation_data_create().action = o.animation_data.action
        twin.animation_data.action_slot = o.animation_data.action_slot
        linked_twin = o.copy()  # of the same mesh, turned, with one under it
        linked_twin.rotation_euler = (0, 0, 1)
        bpy.context.scene.collection.objects.link(linked_twin)
        under = off_center("under", 30)
        under.parent = linked_twin
        was, theirs, origin = played(o), played(twin), o.location.copy()
        shared, hanging = played(linked_twin), played(under)
        tool([o])
        moved = (o.location - origin).length
        now = played(o)
        check(f"{label}: a keyed object plays as it did", same(was, now) and moved > 0.1, f"{moved} {was[:3]} {now[:3]}")
        check(f"{label}: nor does another that plays the same action move", same(theirs, played(twin)))
        check(f"{label}: a linked duplicate, keyed as well, plays as it did", same(shared, played(linked_twin)))
        check(f"{label}: and so does what is under it", same(hanging, played(under)))

        for how in ("driven", "in the NLA"):
            reset()
            o, free = travels("held", 0), off_center("free", 20)
            ad = o.animation_data
            if how == "driven":
                ad.action = None
                o.driver_add("location", 0).driver.expression = "frame * 0.5"
            else:
                ad.nla_tracks.new().strips.new("walk", 1, ad.action)
                ad.action = None
            bpy.context.scene.frame_set(1)
            was, stood = played(o), free.location.copy()
            said = tried(tool, [o, free])
            check(f"{label}: one whose location is {how} plays as it did", same(was, played(o)))
            check(f"{label}: and is named, the rest is done", "held" in said and "raised" not in said
                  and (free.location - stood).length > 0.1, said)

    for label, path, values, frozen, left_out in (
        ("a keyed location", "location", ((0, 0, 5), (4, 2, 5)), {}, True),
        ("a keyed turn that would swing", "rotation_euler", ((0, 0, 0), (1, 0, 0)), {"location": True}, True),
        ("a keyed size that would skew", "scale", ((1, 1, 1), (1, 2, 1)), {"rotation": True}, True),
        ("a keyed location outside of what is frozen", "location", ((0, 0, 5), (4, 2, 5)), {"scale": True}, False),
        ("a keyed turn outside of what is frozen", "rotation_euler", ((0, 0, 0), (0, 0, 1)), {"scale": True}, False),
    ):
        reset()
        o, free = off_center("held", 0), off_center("free", 20)
        for each in (o, free):
            each.rotation_euler, each.scale = (0.4, 0.2, 0), (2, 2, 2)
        for frame, at in zip((1, 10), values):
            key(o, path, at, frame)
        bpy.context.scene.frame_set(1)
        was = played(o)
        said = tried(lambda pair: btk.freeze_transforms(pair, **frozen), [o, free])
        check(f"freeze_transforms, {label}: plays as it did", same(was, played(o)))
        stamped = [any(k.endswith("_bake") for k in each.keys()) for each in (o, free)]
        check(f"freeze_transforms, {label}: left out {left_out}, the rest is done",
              stamped == [not left_out, True] and ("held" in said) == left_out and "raised" not in said, (stamped, said))

    # --- a live constraint goes on placing what a freeze writes into the mesh ---
    for kind, frozen, left_out in (
        ("COPY_LOCATION", {}, True),
        ("COPY_LOCATION", {"scale": True}, False),
        ("LIMIT_LOCATION", {"location": True}, True),
        ("COPY_ROTATION", {"rotation": True}, True),
        ("COPY_ROTATION", {"location": True}, True),
        ("COPY_ROTATION", {"scale": True}, False),
        ("DAMPED_TRACK", {}, True),
        ("COPY_SCALE", {"scale": True}, True),
        ("COPY_TRANSFORMS", {"scale": True}, True),
        ("CHILD_OF", {}, False),
        ("muted", {}, False),
    ):
        reset()
        goal, held, free = travels("goal", 40), off_center("held", 0), off_center("free", 20)
        for each in (held, free):
            each.rotation_euler, each.scale = (0.4, 0.2, 0), (2, 2, 2)
        con = held.constraints.new("COPY_LOCATION" if kind == "muted" else kind)
        con.mute = kind == "muted"
        if kind == "LIMIT_LOCATION":
            con.use_max_z, con.max_z = True, 2.0
        else:
            con.target = goal
        was = played(held)
        said = tried(lambda pair: btk.freeze_transforms(pair, **frozen), [held, free])
        label = f"freeze_transforms {frozen or 'all'}, constrained ({kind})"
        check(f"{label}: plays as it did", same(was, played(held)))
        stamped = [any(k.endswith("_bake") for k in each.keys()) for each in (held, free)]
        check(f"{label}: left out {left_out}, the rest is done",
              stamped == [not left_out, True] and ("held" in said) == left_out and "raised" not in said, (stamped, said))

    # --- the keys set_rotate_order re-solves are the object's own, another that plays them keeps its turn ---
    reset()
    o, twin = off_center("turned", 0), off_center("twin", 20)
    key(o, "rotation_euler", (0.3, 0.6, 0.9), 1)
    key(o, "rotation_euler", (0.9, 0.1, 0.4), 10)
    twin.animation_data_create().action = o.animation_data.action
    twin.animation_data.action_slot = o.animation_data.action_slot
    theirs = played(twin)
    btk.XformUtils.set_rotate_order([o], "zyx")
    check("set_rotate_order: another that plays the same action keeps its turn", same(theirs, played(twin)))

    # --- Blender plays no keys on what it does not show: the turn it stands in is written too ---
    reset()
    o = off_center("away1", 0)
    key(o, "rotation_euler", (0.3, 0.6, 0.9), 1)
    key(o, "rotation_euler", (0.9, 0.1, 0.4), 10)
    bpy.context.scene.frame_set(1)
    put_away(o)
    was = o.rotation_euler.to_matrix()
    btk.XformUtils.set_rotate_order([o], "zyx")
    off = max(abs(a - b) for one, other in zip(was, o.rotation_euler.to_matrix()) for a, b in zip(one, other))
    check("set_rotate_order: a keyed object in an excluded collection stands as it did", off < 1e-5, off)

    # --- muted keys pose nothing: the turn shown keeps, and the keys keep theirs for when they play again ---
    reset()
    o = off_center("muted", 0)
    key(o, "rotation_euler", (0.3, 0.6, 0.9), 1)
    key(o, "rotation_euler", (0.9, 0.1, 0.4), 10)
    playing = played(o)[:24]
    turns = btk.AnimUtils.get_fcurves(o)
    at_ten = Matrix.Identity(3)
    bpy.context.scene.frame_set(10)
    at_ten = o.matrix_world.to_3x3()
    for fc in turns:
        fc.mute = True
    o.rotation_euler = (0.9, 0.5, 0.2)
    bpy.context.view_layer.update()
    shown = o.matrix_world.to_3x3()

    def turned(one, other):
        return max(abs(a - b) for x, y in zip(one, other) for a, b in zip(x, y))

    check("set_rotate_order(auto): muted keys choose no order", btk.XformUtils.set_rotate_order([o], "auto") == [])
    btk.XformUtils.set_rotate_order([o], "zyx")
    bpy.context.view_layer.update()
    check("set_rotate_order: with its keys muted, an object stands as it did", o.rotation_mode == "ZYX"
          and turned(shown, o.matrix_world.to_3x3()) < 1e-5, tuple(o.rotation_euler))
    for fc in btk.AnimUtils.get_fcurves(o):
        fc.mute = False
    bpy.context.scene.frame_set(1)
    bpy.context.scene.frame_set(10)
    check("set_rotate_order: and its keys pose it as they did", turned(at_ten, o.matrix_world.to_3x3()) < 1e-5)
    btk.AnimUtils.get_fcurves(o)[1].mute = True
    said = tried(btk.XformUtils.set_rotate_order, [o], "xyz")
    check("set_rotate_order: one with some of its turn muted is left out, and named",
          o.rotation_mode == "ZYX" and "muted" in said, said)

    # --- a turn is put back into a mesh whose keys go on playing it as it was ---
    for path, values, restored in (
        ("location", ((0, 0, 0), (4, 2, 0)), True),
        ("rotation_euler", ((0, 0, 0), (0, 0, 1)), False),
        ("scale", ((1, 1, 1), (1, 2, 1)), False),
    ):
        reset()
        o, twin = off_center("held", 3), off_center("twin", 20)
        o.rotation_euler, o.scale = (0, 0, 0.5), (2, 1, 1)
        o.shape_key_add(name="Basis")
        raised = o.shape_key_add(name="raised")
        raised.value = 1.0
        for point in raised.data:
            point.co.z += 2
        btk.freeze_transforms([o])
        for frame, at in zip((1, 10), values):
            key(o, path, at, frame)
        twin.animation_data_create().action = o.animation_data.action
        twin.animation_data.action_slot = o.animation_data.action_slot
        bpy.context.scene.frame_set(1)

        def shape(o=o):
            found = []
            for frame in (4, 10, 1):
                bpy.context.scene.frame_set(frame)
                drawn = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
                found += [c for v in drawn.data.vertices for c in drawn.matrix_world @ v.co]
            return found

        was, theirs = shape(), played(twin)
        said = tried(btk.restore_transforms, [o])
        check(f"restore_transforms, a keyed {path}: plays as it did, its shape keys too", same(was, shape()),
              f"{was[:3]} {shape()[:3]} {said}")
        check(f"restore_transforms, a keyed {path}: restored {restored}",
              ("btk_T_bake" not in o) == restored and ("held" in said) == (not restored) and "raised" not in said, said)
        check(f"restore_transforms, a keyed {path}: another that plays the same action stays", same(theirs, played(twin)))
    for stored in (True, False):
        reset()
        o, other = off_center("flat", 0), off_center("solid", 5)
        o.scale.z = 0.0 if stored else 1.0
        btk.freeze_transforms([o, other], store=True)
        o.scale.z = 1.0 if stored else 0.0
        bpy.context.view_layer.update()
        was, kept = played(o) + played(other), {k: list(v) for k, v in o.items() if k.endswith("_bake")}
        said = tried(btk.restore_transforms, [o, other])
        check(f"restore_transforms: one with a scale of zero ({stored=}) is left as it is, and named; the rest is done",
              "raised" not in said and "flat" in said and same(was, played(o) + played(other)) and len(kept) == 3
              and approx(other.location.x, 5) and kept == {k: list(v) for k, v in o.items() if k.endswith("_bake")}, said)
    reset()
    o = off_center("theirs", 3)
    btk.freeze_transforms([o])
    o = linked(o)
    was = [tuple(v.co) for v in o.data.vertices]
    said = tried(btk.restore_transforms, [o])
    check("restore_transforms: what a library holds is left as it is, and named",
          [tuple(v.co) for v in o.data.vertices] == was and "theirs" in said and "raised" not in said, said)

    # --- linked duplicates keep their place, whichever comes first and whatever they hang under ---
    for flip in (False, True):
        reset()
        one, group = off_center("one", 0), bpy.data.objects.new("group", None)
        bpy.context.scene.collection.objects.link(group)
        group.location, group.rotation_euler = (1, 2, 3), (0, 0.3, 0.4)
        two = one.copy()
        bpy.context.scene.collection.objects.link(two)
        two.parent, two.location, two.rotation_euler = group, (10, 0, 0), (0, 0, 1)
        bpy.context.view_layer.update()
        was = played(one), played(two)
        got = btk.center_pivot([two, one] if flip else [one, two])
        now = played(one), played(two)
        check(f"center_pivot: linked duplicates, one under a turned group, stay ({flip=})",
              same(was[0], now[0]) and same(was[1], now[1]) and set(got) == {one, two} == set(btk.selected_objects()),
              f"{was[1][:3]} {now[1][:3]} {got}")

    # --- one not given, and held about its origin, moves with it: it is named ---
    reset()
    one, goal = off_center("one", 0), off_center("goal", 40)
    two, three = one.copy(), one.copy()
    two.name, three.name = "held", "free"
    for each in (two, three):
        bpy.context.scene.collection.objects.link(each)
    two.constraints.new("COPY_LOCATION").target = goal
    said = tried(btk.center_pivot, [one])
    check("center_pivot: a constrained linked duplicate that was not given is named",
          "held" in said and "free" not in said and "raised" not in said, said)
    check("center_pivot: one that is given is not", "held" not in tried(btk.center_pivot, [one, two]))

    # --- a size of zero cannot say where its linked duplicates go ---
    reset()
    flat, twin = off_center("flat", 0), off_center("solid", 20)
    twin.data = flat.data
    flat.scale.z = 0
    for v in flat.data.vertices:
        v.co.z += 3
    bpy.context.view_layer.update()
    was = played(twin)
    said = tried(btk.center_pivot, [flat])
    check("center_pivot: a flattened object with a linked duplicate is left out, and named",
          same(was, played(twin)) and "flat" in said and "raised" not in said, said)
    was += played(flat)
    btk.center_pivot([flat, twin])
    check("center_pivot: given with that duplicate, both stay and are centered",
          same(was, played(twin) + played(flat)) and approx(sum(v.co.z for v in flat.data.vertices), 0))

    # --- what is under an object whose origin moves stays where it was, sheared or keyed ---
    for keyed in (False, True):
        reset()
        uneven = bpy.data.objects.new("uneven", None)
        bpy.context.scene.collection.objects.link(uneven)
        uneven.rotation_euler.z, uneven.scale = 0.5, (2, 1, 1)
        o, kid = off_center("over", 0), off_center("under", 3)
        o.parent, kid.parent = uneven, o
        o.rotation_euler, kid.rotation_euler = (0.2, 0.3, 0), (0.4, 0, 0.6)
        if keyed:
            key(kid, "location", (3, 0, 0), 1)
            key(kid, "location", (3, 4, 0), 10)
        bpy.context.view_layer.update()
        was, over = played(kid), played(o)
        for given in ([o], [kid, o])[: 1 + (not keyed)]:  # keys are no part of a freeze
            o.rotation_euler, kid.rotation_euler = (0.2, 0.3, 0), (0.4, 0, 0.6)
            bpy.context.view_layer.update()
            stood, turn = played(kid), tuple(kid.rotation_euler)
            btk.XformUtils.freeze_transforms(given, location=True, rotation=True, scale=True, store=True)
            check(f"freeze_transforms: all it froze stays selected ({keyed=}, both frozen: {kid in given})",
                  set(btk.CoreUtils.selected_objects()) == set(given), f"{btk.CoreUtils.selected_objects()}")
            check(f"freeze_transforms: what is under it stays ({keyed=}, both frozen: {kid in given})",
                  same(stood, played(kid)), f"{stood[:3]} {played(kid)[:3]}")
            btk.XformUtils.restore_transforms(given)
            check(f"freeze_transforms: and is itself again when restored ({keyed=}, both frozen: {kid in given})",
                  same(stood, played(kid)) and all(approx(a, b) for a, b in zip(turn, kid.rotation_euler)),
                  f"{stood[:3]} {played(kid)[:3]} {turn} {tuple(kid.rotation_euler)}")
        was, over = played(kid), played(o)
        btk.XformUtils.center_pivot([o])
        check(f"center_pivot: what is under it stays ({keyed=})", same(was, played(kid)), f"{was[:3]} {played(kid)[:3]}")
        o.data.transform(Matrix.Translation((1, 2, 0)))
        o.location -= o.matrix_basis.to_3x3() @ Vector((1, 2, 0))
        kid.matrix_parent_inverse = Matrix.Translation((1, 2, 0)) @ kid.matrix_parent_inverse
        bpy.context.view_layer.update()
        last = off_center("last", 6)
        last.parent, last.rotation_euler = kid, (0, 0.7, 0)
        bpy.context.view_layer.update()
        stood = played(last)
        for given in ([kid, last, o], [o, kid, last]):
            btk.XformUtils.center_pivot(given)
            middles = [max(abs(sum(c) / 8) for c in zip(*(v.co for v in one.data.vertices))) for one in given]
            check(f"center_pivot: three under one another, all given, stay ({keyed=}, {given[0].name} first)",
                  same(was, played(kid)) and same(over, played(o)) and same(stood, played(last)) and max(middles) < 1e-3,
                  f"{middles} {was[:3]} {played(kid)[:3]}")
            for one in given:  # off its center again, in place
                one.data.transform(Matrix.Translation((1, 2, 0)))
                one.location -= one.matrix_basis.to_3x3() @ Vector((1, 2, 0))
                for under in one.children:
                    under.matrix_parent_inverse = Matrix.Translation((1, 2, 0)) @ under.matrix_parent_inverse
                for fc in btk.AnimUtils.get_fcurves(one):
                    fc.keyframe_points.foreach_set("co", [c for k in fc.keyframe_points for c in (
                        k.co.x, k.co.y - (one.matrix_basis.to_3x3() @ Vector((1, 2, 0)))[fc.array_index])])
                    fc.update()  # or the frames play as they were
            bpy.context.view_layer.update()
            was, over, stood = played(kid), played(o), played(last)

    # --- so does what hangs from a bone, a vertex, three of them or along a curve ---
    def holder(kind):
        if kind == "BONE":
            bpy.ops.object.armature_add(location=(3, 1, 2))
            o = bpy.context.active_object
            bone = o.pose.bones[0]
            bone.rotation_mode, bone.rotation_euler = "XYZ", (0.5, 0, 0.3)
        elif kind == "curve":
            bpy.ops.curve.primitive_bezier_curve_add(location=(3, 1, 2))
            o = bpy.context.active_object
            o.data.transform(Matrix.Translation((2, 1, 0)))
            key(o.data, "eval_time", 20, 1)
            key(o.data, "eval_time", 60, 10)
        else:
            o = off_center("over", 3)
        # A size that is uneven changes how a curve is walked along, and shears a bone.
        o.rotation_euler, o.scale = (0.2, 0.3, 0.6), (2, 2, 2) if kind in ("BONE", "curve") else (2, 1, 1)
        return o

    for kind in ("BONE", "VERTEX", "VERTEX_3", "curve"):
        for label, tool in (
            ("freeze_transforms", lambda o: btk.freeze_transforms([o])),
            ("center_pivot", lambda o: btk.center_pivot([o])),
            ("restore_transforms", lambda o: btk.restore_transforms([o])),
        ):
            reset()
            o, kid = holder(kind), off_center("under", 3)
            kid.parent, kid.parent_type = o, "OBJECT" if kind == "curve" else kind
            if kind == "BONE":
                kid.parent_bone = o.pose.bones[0].name
            kid.parent_vertices = (0, 3, 5)
            kid.rotation_euler = (0.4, 0, 0.6)
            key(kid, "location", (3, 0, 0), 1)
            key(kid, "location", (3, 4, 0), 10)
            bpy.context.scene.frame_set(1)
            if label == "restore_transforms":
                btk.freeze_transforms([o])
            was, count = played(kid), len(bpy.data.objects)
            before = o.matrix_basis.copy()
            said = tried(tool, o)
            check(f"{label}: what hangs from a parent by {kind} stays",
                  same(was, played(kid)) and o.matrix_basis != before and len(bpy.data.objects) == count,
                  f"{was[:3]} {played(kid)[:3]} {said}")
except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(l.startswith("OK") for l in lines)
print("\n===XFORM-SMOKE===")
print("\n".join(lines))
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
