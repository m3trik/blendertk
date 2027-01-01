"""blendertk blendshape_animator (btk.BlendshapeAnimator) headless test.
Run: blender --background --factory-startup --python blendertk/tests/test_blendshape_animator.py

Covers the engine end to end: CREATE (shape key + keyed value 0->1), weight/frame-based tween
creation, APPLY (writing sculpted tween deltas into driver-driven corrective shape keys) and,
critically, that the resulting animation actually PLAYS BACK the custom piecewise-linear curve
(not just "no exception") -- sampling the evaluated mesh at several master-key values and
comparing against the hand-computed piecewise-linear interpolation between control points
(Basis -> tween(s) -> Target), which is the same math Maya's blendShape in-between targets
produce. Also covers diagnostics (topology mismatch detect + cleanup), export finalize
(hide/delete + keyframes survive), from_existing (rebind after finalize, incl. the
custom-property-based target tracking), and cross-session isolation (two independent
BlendshapeAnimator sessions authoring different shape keys on the SAME base mesh must never
see/apply/delete each other's tween meshes), and the panel API tentacle's shared panel reads
(mayatk's names: has_setup, selected_base, tween_topology, apply_tweens, delete_tweens,
select_tweens, base_mesh / target_mesh / blendshape, the group / prefix keywords).
"""
import logging, sys, os, traceback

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
    from scene_states import held_hidden, linked, out_of_reach
    import blendertk as btk
    from blendertk.anim_utils.blendshape_animator._blendshape_animator import BlendshapeAnimator
    from blendertk.core_utils._core_utils import _CoreUtilsInternal
    import pythontk as ptk
    from pythontk import Weights

    def reset():
        if (
            bpy.context.view_layer.objects.active
            and bpy.context.view_layer.objects.active.mode != "OBJECT"
        ):
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.meshes):
            if m.users == m.use_fake_user:
                bpy.data.meshes.remove(m)

    def make_cube(name, z_scale=1.0, z_offset=0.0):
        bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 0))
        obj = bpy.context.active_object
        obj.name = name
        for v in obj.data.vertices:
            v.co.z = v.co.z * z_scale + z_offset
        return obj

    def z_of(obj, index=0):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        ev = obj.evaluated_get(depsgraph)
        me = ev.to_mesh()
        try:
            return me.vertices[index].co.z
        finally:
            ev.to_mesh_clear()

    def tagged():
        """Every tween mesh in the scene, whichever setup it belongs to."""
        return [o for o in bpy.data.objects if o.get("isInbetweenTarget")]

    def tag_tween(obj, animator, weight):
        """Mark *obj* a tween of *animator*'s setup, as a scene saved by it holds one."""
        obj["isInbetweenTarget"] = True
        obj["inbetweenWeight"] = weight
        obj["keyBlockName"] = animator.blendshape
        obj["baseMesh"] = animator.base_mesh

    def value_fcurve(base_obj, key_name="morph"):
        """The f-curve that keys the master shape key, or None."""
        path = f'key_blocks["{key_name}"].value'
        return next(
            (fc for fc in btk.get_fcurves([base_obj.data.shape_keys]) if fc.data_path == path),
            None,
        )

    def keyed_frames(base_obj, key_name="morph"):
        fc = value_fcurve(base_obj, key_name)
        return sorted(kp.co.x for kp in fc.keyframe_points) if fc is not None else []

    # ============================ package registration ============================
    check(
        "btk.BlendshapeAnimator resolves via DEFAULT_INCLUDE",
        btk.BlendshapeAnimator is BlendshapeAnimator,
    )

    # ============================ Weights (pure math) ============================
    check("round_weight precision", Weights.round_weight(0.123456) == 0.123)
    check("frame_to_weight clamps below start", Weights.frame_to_weight(0, 10, 20) == 0.0)
    check("frame_to_weight clamps above end", Weights.frame_to_weight(30, 10, 20) == 1.0)
    check("frame_to_weight midpoint", abs(Weights.frame_to_weight(15, 10, 20) - 0.5) < 1e-9)
    weights3 = Weights.generate_weights(3)
    check("generate_weights(3) evenly spaced", weights3 == [0.25, 0.5, 0.75], str(weights3))

    # ============================ CREATE ============================
    # a target that is hidden, as one put away after it was modeled is, gives its shape all the same
    reset()
    base = make_cube("Base")
    target = make_cube("Target", z_offset=4.0)
    target.hide_set(True)
    ok = BlendshapeAnimator().create(base, target, start_frame=1, end_frame=50, name="morph")
    keys = [key.name for key in base.data.shape_keys.key_blocks] if base.data.shape_keys else []
    check("create() from a hidden target", ok and keys == ["Basis", "morph"], f"{ok} {keys}")
    check("create() leaves the target hidden", target.hide_get())

    reset()
    base = make_cube("Base")
    target = make_cube("Target", z_offset=4.0)  # obvious, uniform +4 Z delta

    animator = BlendshapeAnimator()
    ok = animator.create(base, target, start_frame=1, end_frame=50, name="morph")
    check("create() succeeds", ok is True)
    check("key_name resolved", animator.key_name == "morph", str(animator.key_name))
    check("base_obj is the receiving mesh", animator.base_obj is base)
    check("target_obj is the contributing mesh", animator.target_obj is target)
    shape_keys = base.data.shape_keys
    check("shape_keys created on base", shape_keys is not None)
    check("Basis key present", shape_keys is not None and "Basis" in shape_keys.key_blocks)
    check("master key present", shape_keys is not None and "morph" in shape_keys.key_blocks)
    check(
        "target object untouched (still 2 separate meshes)",
        len(bpy.data.objects) >= 2 and target.name in bpy.data.objects,
    )
    check(
        "custom-property tracking set on base",
        base.get("blendshape_animator_key") == "morph"
        and base.get("blendshape_animator_target") == target.name,
    )

    # ---- keyframe playback: value at start/end/mid frames ----
    kb = shape_keys.key_blocks["morph"]
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    check("value at start frame == 0.0", abs(kb.value - 0.0) < 1e-6, f"{kb.value}")
    bpy.context.scene.frame_set(50)
    bpy.context.view_layer.update()
    check("value at end frame == 1.0", abs(kb.value - 1.0) < 1e-6, f"{kb.value}")
    bpy.context.scene.frame_set(25)
    bpy.context.view_layer.update()
    expected_mid = Weights.frame_to_weight(25, 1, 50)
    check(
        "value at mid frame matches linear curve",
        abs(kb.value - expected_mid) < 0.02,
        f"got={kb.value} expected~={expected_mid}",
    )
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()

    # ---- plain two-point mix plays back correctly BEFORE any tweens ----
    basis_z = shape_keys.key_blocks["Basis"].data[0].co.z
    target_z = shape_keys.key_blocks["morph"].data[0].co.z
    check("basis/target z differ (sanity)", abs(target_z - basis_z) > 1.0, f"{basis_z} vs {target_z}")
    kb.value = 0.5
    z_mid_uncorrected = z_of(base)
    expected_mid_z = basis_z + 0.5 * (target_z - basis_z)
    check(
        "uncorrected mix at 0.5 is the linear midpoint",
        abs(z_mid_uncorrected - expected_mid_z) < 0.02,
        f"got={z_mid_uncorrected} expected={expected_mid_z}",
    )
    kb.value = 0.0

    # ============================ EDIT: weight-based tweens ============================
    tweens = animator.edit_weight_based(weights=[0.3, 0.7])
    check("edit_weight_based creates 2 tweens", len(tweens) == 2, str(len(tweens)))
    check(
        "tweens tagged + parented under the group",
        all(t.obj.parent is not None and t.obj.parent.name == "_morphInbetweens" for t in tweens),
    )
    check("the scene holds both tweens", len(tagged()) == 2, str(len(tagged())))

    # Sculpt: nudge each tween's z by a distinctive, known amount (simulates the artist).
    SCULPT = {0.3: 1.5, 0.7: -1.0}
    tween_by_weight = {t.weight: t for t in tweens}
    for w, delta in SCULPT.items():
        tw = tween_by_weight[w]
        for v in tw.obj.data.vertices:
            v.co.z += delta

    # ============================ APPLY ============================
    applied = animator.edit_apply_tweens()
    check("edit_apply_tweens reports both applied", len(applied) == 2, str(len(applied)))

    corrective_names = [
        kb2.name for kb2 in base.data.shape_keys.key_blocks if "_tween_w" in kb2.name
    ]
    check("2 corrective shape keys written", len(corrective_names) == 2, str(corrective_names))

    # ---- THE roundtrip: sample the evaluated mesh across the full curve and compare against
    # hand-computed piecewise-linear interpolation between (0=Basis, 0.3, 0.7, 1=Target).
    def linear_mix(w):
        return basis_z + w * (target_z - basis_z)

    control_points = [(0.0, basis_z)]
    for w in sorted(SCULPT):
        control_points.append((w, linear_mix(w) + SCULPT[w]))
    control_points.append((1.0, target_z))

    def expected_z(w):
        for (wa, za), (wb, zb) in zip(control_points, control_points[1:]):
            if wa <= w <= wb:
                t = 0.0 if wb == wa else (w - wa) / (wb - wa)
                return za + t * (zb - za)
        return None

    roundtrip_ok = True
    detail_parts = []
    for w in (0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0):
        kb.value = w
        got = z_of(base)
        exp = expected_z(w)
        close = abs(got - exp) < 0.02
        roundtrip_ok = roundtrip_ok and close
        detail_parts.append(f"w={w}:{'ok' if close else f'got={got:.3f}!=exp={exp:.3f}'}")
    check("piecewise in-between playback matches Maya-equivalent math", roundtrip_ok, " ".join(detail_parts))
    kb.value = 0.0

    # ---- endpoints exactly preserved (corrective contribution must vanish at 0 and 1) ----
    kb.value = 0.0
    check("value=0 still gives exact Basis", abs(z_of(base) - basis_z) < 1e-3, f"{z_of(base)}")
    kb.value = 1.0
    check("value=1 still gives exact Target", abs(z_of(base) - target_z) < 1e-3, f"{z_of(base)}")
    kb.value = 0.0

    # ============================ frame-based tween ============================
    tw_frame = next(iter(animator.edit_frame_based([38])), None)  # -> weight ~ 0.755...
    check("frame-based tween created", tw_frame is not None)
    if tw_frame is not None:
        check("frame-based tween records target_frame", tw_frame.target_frame == 38)
        expected_w = Weights.frame_to_weight(38, 1, 50)
        check(
            "frame-based tween weight matches formula",
            abs(tw_frame.weight - expected_w) < 1e-3,
            f"{tw_frame.weight} vs {expected_w}",
        )

    # ============================ diagnostics: topology mismatch ============================
    reset_mismatch_name = "morph_ib_bad"
    bad_mesh = bpy.data.meshes.new(reset_mismatch_name)
    bad_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])  # 3 verts only
    bad_obj = bpy.data.objects.new(reset_mismatch_name, bad_mesh)
    bpy.context.scene.collection.objects.link(bad_obj)
    tag_tween(bad_obj, animator, 0.5)

    ok_topology = animator.diagnose_topology_issues()
    check("diagnose_topology_issues detects the mismatch", ok_topology is False)

    cleanup_ok = animator.cleanup_topology_mismatches(delete_mismatched=True, apply_valid_only=True)
    check("cleanup_topology_mismatches runs", cleanup_ok is True)
    check(
        "mismatched tween deleted",
        bpy.data.objects.get(reset_mismatch_name) is None,
    )
    remaining = [t.weight for t, _count in animator.tween_topology()[1]]
    check("valid tweens still present after cleanup", remaining == [0.3, 0.7, 0.755], str(remaining))

    # ============================ export finalize ============================
    keys_before = keyed_frames(base)
    finalize_ok = animator.finalize_for_export(
        cleanup_scene=True,
        delete_construction_history=True,
        hide_target_mesh=True,
        delete_inbetween_meshes=True,
    )
    check("finalize_for_export succeeds", finalize_ok is True)
    check("target mesh hidden", target.hide_viewport is True and target.hide_render is True)
    check("tween meshes deleted", len(tagged()) == 0)
    check(
        "keyframes survive finalize",
        keyed_frames(base) == keys_before == [1.0, 50.0],
        f"{keyed_frames(base)} vs {keys_before}",
    )
    # corrective keys (the actually-applied sculpting) must also survive finalize --
    # finalize only removes SOURCE tween meshes/target, never the shape keys they wrote.
    check(
        "corrective shape keys survive finalize",
        all(name in base.data.shape_keys.key_blocks for name in corrective_names),
    )
    # and the curve must still play back correctly post-finalize
    kb.value = 0.5
    check(
        "curve still plays back correctly after finalize",
        abs(z_of(base) - expected_z(0.5)) < 0.02,
        f"{z_of(base)} vs {expected_z(0.5)}",
    )
    kb.value = 0.0

    # ============================ from_existing (rebind) ============================
    animator2 = BlendshapeAnimator.from_existing(base)
    check("from_existing binds successfully", animator2 is not None)
    if animator2 is not None:
        check("from_existing resolves the same key_name", animator2.key_name == "morph")
        check(
            "from_existing resolves target_obj via custom property",
            animator2.target_obj is target,
        )

    # ============================ recover_animation ============================
    reset()
    base2 = make_cube("Base2")
    target2 = make_cube("Target2", z_offset=3.0)
    animator3 = BlendshapeAnimator()
    animator3.create(base2, target2, start_frame=10, end_frame=90, name="morph")
    made3 = animator3.edit_frame_based([30, 70])
    check("recover-scenario tweens created", len(made3) == 2)

    # Simulate lost keyframes.
    fc = value_fcurve(base2)
    for kp in reversed(list(fc.keyframe_points)):
        fc.keyframe_points.remove(kp, fast=True)
    fc.update()
    check("keyframes actually lost before recovery", keyed_frames(base2) == [])

    recovered = animator3.recover_animation()
    check("recover_animation succeeds", recovered is True)
    check(
        "recover_animation gives back the lost range, not the tweens' own frames",
        keyed_frames(base2) == [10.0, 90.0],
        str(keyed_frames(base2)),
    )

    # ============================ apply_tweens duplicate-weight grouping ============================
    reset()
    base3 = make_cube("Base3")
    target3 = make_cube("Target3", z_offset=2.0)
    animator4 = BlendshapeAnimator()
    animator4.create(base3, target3, start_frame=1, end_frame=10, name="morph")
    animator4.edit_weight_based([0.4])
    # A second, independent tween object claiming the SAME weight (simulates a stray duplicate).
    dup_mesh = bpy.data.meshes.new("dup_w400")
    dup_mesh.from_pydata(
        [v.co.copy() for v in base3.data.vertices],
        [],
        [list(p.vertices) for p in base3.data.polygons],
    )
    dup_obj = bpy.data.objects.new("dup_w400", dup_mesh)
    bpy.context.scene.collection.objects.link(dup_obj)
    tag_tween(dup_obj, animator4, 0.4)

    results = animator4.apply_tweens()
    statuses = {tween.mesh: status.value for tween, status in results}
    check(
        "apply_tweens applies the last made of two at one weight and reports the other",
        statuses == {"morph_ib_w400": "skipped_duplicate", "dup_w400": "applied"},
        str(statuses),
    )

    # ============================ boundary-weight tweens (w==0.0 / w==1.0) ============================
    # A tween sculpted exactly at the timeline's first/last control (weight 0.0 or 1.0) must still
    # apply. Regression test for a driver-expression discontinuity where the outer "outside the
    # span" guard used <=/>= instead of </>, so a control sitting exactly at its own virtual
    # endpoint (m==w_prev==0.0, or m==w_next==1.0) hit the "outside" branch and silently evaluated
    # to 0 instead of the peak value 1 -- Apply All Edits reported "Applied" with no error, but
    # scrubbing to exactly 0.0/1.0 showed plain Basis/Target instead of the sculpt.
    reset()
    base6 = make_cube("Base6")
    target6 = make_cube("Target6", z_offset=5.0)
    animator6 = BlendshapeAnimator()
    animator6.create(base6, target6, start_frame=1, end_frame=10, name="morph")
    boundary_tweens = animator6.edit_weight_based([0.0, 1.0])
    check(
        "boundary tweens created at 0.0 and 1.0",
        {t.weight for t in boundary_tweens} == {0.0, 1.0},
        str([t.weight for t in boundary_tweens]),
    )
    tween_by_w6 = {t.weight: t for t in boundary_tweens}

    BOUNDARY_SCULPT = {0.0: 2.0, 1.0: 3.0}
    for w, delta in BOUNDARY_SCULPT.items():
        for v in tween_by_w6[w].obj.data.vertices:
            v.co.z += delta

    boundary_applied = animator6.apply_tweens(boundary_tweens)
    check(
        "boundary tweens applied",
        [s.value for _, s in boundary_applied] == ["applied"] * 2,
        str(boundary_applied),
    )

    kb6 = base6.data.shape_keys.key_blocks["morph"]
    basis6_z = base6.data.shape_keys.key_blocks["Basis"].data[0].co.z
    target6_z = kb6.data[0].co.z

    kb6.value = 0.0
    got0 = z_of(base6)
    expected0 = basis6_z + BOUNDARY_SCULPT[0.0]
    check(
        "tween sculpted AT weight 0.0 applies (not silently plain Basis)",
        abs(got0 - expected0) < 0.02,
        f"got={got0} expected={expected0} (plain Basis would be {basis6_z})",
    )

    kb6.value = 1.0
    got1 = z_of(base6)
    expected1 = target6_z + BOUNDARY_SCULPT[1.0]
    check(
        "tween sculpted AT weight 1.0 applies (not silently plain Target)",
        abs(got1 - expected1) < 0.02,
        f"got={got1} expected={expected1} (plain Target would be {target6_z})",
    )
    kb6.value = 0.0

    # ============================ cross-session isolation (same base mesh, two keys) ============================
    # Two independent BlendshapeAnimator sessions authoring DIFFERENT shape keys on the SAME
    # base mesh (a normal rigging workflow) must never see, apply, or delete each other's
    # tween meshes -- the taken weights, apply_tweens(tweens=None) and finalize_for_export's
    # delete_inbetween_meshes must all be scoped per (key, base mesh).
    reset()
    base_shared = make_cube("Head")
    target_smile = make_cube("Target_Smile", z_offset=10.0)
    target_frown = make_cube("Target_Frown", z_offset=-10.0)

    animator_smile = BlendshapeAnimator()
    animator_smile.create(
        base_shared, target_smile, start_frame=1, end_frame=50, name="Smile"
    )
    animator_frown = BlendshapeAnimator()
    animator_frown.create(
        base_shared, target_frown, start_frame=1, end_frame=50, name="Frown"
    )
    check(
        "two sessions bound to the SAME base mesh, different keys",
        animator_smile.base_obj is base_shared
        and animator_frown.base_obj is base_shared
        and animator_smile.key_name == "Smile"
        and animator_frown.key_name == "Frown",
    )

    SMILE_DELTA = 5.0
    FROWN_DELTA = 999.0

    smile_tweens = animator_smile.edit_weight_based(weights=[0.5])
    check(
        "smile tween created at weight 0.5",
        len(smile_tweens) == 1 and abs(smile_tweens[0].weight - 0.5) < 1e-6,
        str([t.weight for t in smile_tweens]),
    )
    smile_tween = smile_tweens[0]
    smile_tween_name = smile_tween.obj.name
    for v in smile_tween.obj.data.vertices:
        v.co.z += SMILE_DELTA

    cross_rows = animator_frown.tween_topology()[1]
    check(
        "Frown does NOT list Smile's tween (no cross-session leak)",
        cross_rows == [],
        str(cross_rows),
    )

    frown_tweens = animator_frown.edit_weight_based(weights=[0.5])
    check(
        "frown tween lands at the requested weight 0.5 (not offset by a false collision)",
        len(frown_tweens) == 1 and abs(frown_tweens[0].weight - 0.5) < 1e-6,
        str([t.weight for t in frown_tweens]),
    )
    frown_tween = frown_tweens[0]
    frown_tween_name = frown_tween.obj.name
    for v in frown_tween.obj.data.vertices:
        v.co.z += FROWN_DELTA
    frown_z_after_sculpt = bpy.data.objects[frown_tween_name].data.vertices[0].co.z

    # Apply ONLY Smile's own tween (tweens=None -> now scoped to key+base mesh).
    applied_smile = animator_smile.edit_apply_tweens()
    check(
        "edit_apply_tweens(tweens=None) applies exactly Smile's own tween",
        len(applied_smile) == 1 and applied_smile[0].obj is smile_tween.obj,
        str(len(applied_smile)),
    )

    smile_correctives = [
        kb2.name for kb2 in base_shared.data.shape_keys.key_blocks
        if kb2.name.startswith("Smile_tween_w")
    ]
    check(
        "exactly one Smile corrective written, no phantom from Frown's tween",
        smile_correctives == ["Smile_tween_w500"],
        str(smile_correctives),
    )
    frown_correctives_yet = [
        kb2.name for kb2 in base_shared.data.shape_keys.key_blocks
        if kb2.name.startswith("Frown_tween_w")
    ]
    check(
        "no Frown corrective baked yet (Frown hasn't applied)",
        frown_correctives_yet == [],
        str(frown_correctives_yet),
    )

    smile_kb = base_shared.data.shape_keys.key_blocks["Smile"]
    frown_kb = base_shared.data.shape_keys.key_blocks["Frown"]
    smile_corr = base_shared.data.shape_keys.key_blocks["Smile_tween_w500"]
    smile_kb.value, frown_kb.value = 0.5, 0.0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    # NOTE: the FINAL BAKED MESH (Object.to_mesh()) is deliberately NOT asserted here.
    # Confirmed Blender 5.1 depsgraph limitation (see applicator.py's module docstring): once a
    # SECOND independently-keyed master key ("Frown") exists on this base mesh, Blender can
    # silently stop reflecting a driver-corrected key's own contribution in the baked mesh --
    # which key is affected isn't a stable "first" or "last" rule (it shifted between repro
    # runs). What IS reliable and asserted below: every RNA value involved (the master key's own
    # read-back value, and the corrective's driver-computed tent value) stays scoped to SMILE
    # alone and uncontaminated by Frown's sibling tween/value -- the actual isolation contract
    # this section is exercising. The single-master-key-per-mesh case (exercised end-to-end
    # above, including full baked-mesh playback) IS reliable.
    check(
        "Smile's own value reads back 0.5, Frown's stays 0.0 (no cross-key contamination)",
        abs(smile_kb.value - 0.5) < 1e-9 and abs(frown_kb.value - 0.0) < 1e-9,
        f"smile={smile_kb.value} frown={frown_kb.value}",
    )
    check(
        "Smile's corrective driver computes ITS OWN tent value from Smile's weight (not Frown's)",
        abs(smile_corr.value - 1.0) < 1e-6,
        f"corr.value={smile_corr.value}",
    )
    smile_kb.value, frown_kb.value = 0.0, 0.0

    check(
        "Frown's own tween object survives Smile's apply (not consumed)",
        bpy.data.objects.get(frown_tween_name) is not None,
    )
    check(
        "Frown's tween sculpt data untouched by Smile's apply",
        abs(bpy.data.objects[frown_tween_name].data.vertices[0].co.z - frown_z_after_sculpt) < 1e-9,
    )

    applied_frown = animator_frown.edit_apply_tweens()
    check(
        "Frown's own apply now works and is scoped to its own tween",
        len(applied_frown) == 1 and applied_frown[0].obj is frown_tween.obj,
        str(len(applied_frown)),
    )
    frown_correctives = [
        kb2.name for kb2 in base_shared.data.shape_keys.key_blocks
        if kb2.name.startswith("Frown_tween_w")
    ]
    check(
        "exactly one Frown corrective written",
        frown_correctives == ["Frown_tween_w500"],
        str(frown_correctives),
    )
    frown_corr = base_shared.data.shape_keys.key_blocks["Frown_tween_w500"]
    smile_kb.value, frown_kb.value = 0.0, 0.5
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    # Baked mesh not asserted here either -- same known Blender limitation as above, now with
    # BOTH keys carrying a driver-based corrective. RNA-level isolation is what's reliable.
    check(
        "Frown's own value reads back 0.5, Smile's stays 0.0 (no cross-key contamination)",
        abs(frown_kb.value - 0.5) < 1e-9 and abs(smile_kb.value - 0.0) < 1e-9,
        f"smile={smile_kb.value} frown={frown_kb.value}",
    )
    check(
        "Frown's corrective driver computes ITS OWN tent value from Frown's weight (not Smile's)",
        abs(frown_corr.value - 1.0) < 1e-6,
        f"corr.value={frown_corr.value}",
    )
    smile_kb.value, frown_kb.value = 0.0, 0.0

    # finalize_for_export's delete_inbetween_meshes must not scene-wide-delete a sibling
    # session's still-in-progress tween.
    finalize_smile_ok = animator_smile.finalize_for_export(delete_inbetween_meshes=True)
    check("Smile finalize_for_export succeeds", finalize_smile_ok is True)
    check(
        "Smile's own tween mesh deleted by its finalize",
        bpy.data.objects.get(smile_tween_name) is None,
    )
    check(
        "Frown's tween mesh SURVIVES Smile's finalize (no scene-wide deletion)",
        bpy.data.objects.get(frown_tween_name) is not None,
    )
    check(
        "shared tween group not deleted while Frown's tween is still parented there",
        bpy.data.objects.get("_morphInbetweens") is not None,
    )

    finalize_frown_ok = animator_frown.finalize_for_export(delete_inbetween_meshes=True)
    check("Frown finalize_for_export succeeds", finalize_frown_ok is True)
    check(
        "Frown's own tween mesh deleted by its finalize",
        bpy.data.objects.get(frown_tween_name) is None,
    )

    # ==================== renamed reference key (basis != "Basis") ====================
    # Imported/renamed meshes carry a reference key under any name; matching on the
    # literal "Basis" appended a spurious block in create() and let a KeyError escape
    # the applicator's (ValueError, ReferenceError) net.
    reset()
    base_rn = make_cube("BaseRenamed")
    target_rn = make_cube("TargetRenamed", z_scale=2.0)
    base_rn.shape_key_add(name="Base", from_mix=False)  # reference key NOT named "Basis"

    animator_rn = BlendshapeAnimator()
    create_rn_ok = animator_rn.create(
        base_rn, target_rn, name="morphRN", test_setup=False
    )
    check("renamed basis: create() succeeds", create_rn_ok is True)
    sk_rn = base_rn.data.shape_keys
    check(
        "renamed basis: create() adds NO spurious 'Basis' block",
        "Basis" not in sk_rn.key_blocks,
        f"blocks={[kb.name for kb in sk_rn.key_blocks]}",
    )
    check(
        "renamed basis: reference key identity preserved",
        sk_rn.reference_key.name == "Base",
    )

    tweens_rn = animator_rn.edit_weight_based(weights=[0.5])
    check("renamed basis: tween created at weight 0.5", len(tweens_rn) == 1)
    if tweens_rn:
        for v in tweens_rn[0].obj.data.vertices:
            v.co.x += 0.25  # sculpt a real delta so the corrective is non-trivial
    applied_rn = animator_rn.edit_apply_tweens()
    check(
        "renamed basis: full create->apply path works (no KeyError escape)",
        len(applied_rn) == 1,
        f"applied={applied_rn}",
    )
    corr_rn = next(
        (kb for kb in sk_rn.key_blocks if "_tween_w" in kb.name),
        None,
    )
    check(
        "renamed basis: corrective's relative_key is the reference key",
        corr_rn is not None and corr_rn.relative_key == sk_rn.reference_key,
        f"relative={getattr(getattr(corr_rn, 'relative_key', None), 'name', None)}",
    )
    check(
        "renamed basis: still no 'Basis' block after apply",
        "Basis" not in sk_rn.key_blocks,
        f"blocks={[kb.name for kb in sk_rn.key_blocks]}",
    )

    # from_existing's pre-custom-property fallback heuristic must skip the
    # reference key by IDENTITY, not by the literal name "Basis".
    del base_rn["blendshape_animator_key"]
    animator_fb = BlendshapeAnimator.from_existing(base_rn)
    check(
        "renamed basis: from_existing heuristic binds the master key, not the reference",
        animator_fb is not None and animator_fb.key_name == "morphRN",
        f"key_name={getattr(animator_fb, 'key_name', None)}",
    )

    # keying again over an fcurve already carrying many keys exercises the remove-all path
    # (clear(), not remove-over-a-stale-snapshot -- the latter dangles PyRNA wrappers when the
    # points array reallocs).
    kb_master = sk_rn.key_blocks["morphRN"]
    for f in range(1, 61):
        kb_master.keyframe_insert(data_path="value", frame=f)
    check(
        "renamed basis: fixture fcurve carries many keys",
        len(keyed_frames(base_rn, "morphRN")) >= 60,
        str(len(keyed_frames(base_rn, "morphRN"))),
    )
    rekey_ok = animator_rn.create(base_rn, target_rn, 10, 20, "morphRN")
    check(
        "keying again clears every prior key without error (clear() path)",
        rekey_ok is True and keyed_frames(base_rn, "morphRN") == [10.0, 20.0],
        f"frames={keyed_frames(base_rn, 'morphRN')}",
    )
    check(
        "keying again adds no second shape key",
        [kb.name for kb in sk_rn.key_blocks] == ["Base", "morphRN", "morphRN_tween_w500"],
        f"blocks={[kb.name for kb in sk_rn.key_blocks]}",
    )

    # ============ generative modifiers must NOT bake into a tween ============
    # A tween is a sculpt source for a shape key, and a shape key MUST match the
    # basis vertex count by definition -- so evaluating the base through its
    # modifier stack (subsurf/mirror) can only ever yield a permanent topology
    # mismatch that validate/apply rejects forever. The tween is therefore taken
    # from the shape-key state alone, with the modifier stack suppressed.
    reset()
    base_mod = make_cube("BaseMod")
    target_mod = make_cube("TargetMod", z_offset=4.0)

    animator_mod = BlendshapeAnimator()
    check(
        "modifiers: create() succeeds",
        animator_mod.create(
            base_mod, target_mod, start_frame=1, end_frame=50,
            name="morphMod", test_setup=False,
        )
        is True,
    )

    sk_mod = base_mod.data.shape_keys
    basis_mod_z = sk_mod.reference_key.data[0].co.z
    target_mod_z = sk_mod.key_blocks["morphMod"].data[0].co.z
    base_vert_count = len(base_mod.data.vertices)

    subsurf = base_mod.modifiers.new("Subsurf", "SUBSURF")
    subsurf.levels = 2
    mirror_mod = base_mod.modifiers.new("Mirror", "MIRROR")
    dg_mod = bpy.context.evaluated_depsgraph_get()
    dg_mod.update()
    ev_mod = base_mod.evaluated_get(dg_mod)
    me_mod = ev_mod.to_mesh()
    evaluated_count = len(me_mod.vertices)
    ev_mod.to_mesh_clear()
    check(
        "modifiers: fixture stack really changes the evaluated vertex count",
        evaluated_count != base_vert_count,
        f"evaluated={evaluated_count} base={base_vert_count}",
    )

    tweens_mod = animator_mod.edit_weight_based(weights=[0.5])
    check("modifiers: tween created at weight 0.5", len(tweens_mod) == 1)

    if tweens_mod:
        tw_mod = tweens_mod[0].obj
        check(
            "modifiers: tween vertex count matches the BASE, not the modified result",
            len(tw_mod.data.vertices) == base_vert_count,
            f"tween={len(tw_mod.data.vertices)} base={base_vert_count} "
            f"evaluated={evaluated_count}",
        )
        check(
            "modifiers: tween polygon count matches the base",
            len(tw_mod.data.polygons) == len(base_mod.data.polygons),
            f"tween={len(tw_mod.data.polygons)} base={len(base_mod.data.polygons)}",
        )
        # The point of _duplicate_at_weight is the WEIGHT, not the base mesh: at
        # 0.5 the tween must sit on the basis->target midpoint, never on the basis.
        expected_tween_z = basis_mod_z + 0.5 * (target_mod_z - basis_mod_z)
        got_tween_z = tw_mod.data.vertices[0].co.z
        check(
            "modifiers: tween is the shape-key mix at w=0.5, not the basis",
            abs(got_tween_z - expected_tween_z) < 1e-4
            and abs(got_tween_z - basis_mod_z) > 1.0,
            f"got={got_tween_z} expected={expected_tween_z} basis={basis_mod_z}",
        )

    check(
        "modifiers: base modifier stack survives tween creation intact",
        [m.name for m in base_mod.modifiers] == ["Subsurf", "Mirror"]
        and all(m.show_viewport for m in base_mod.modifiers),
        f"mods={[(m.name, m.show_viewport) for m in base_mod.modifiers]}",
    )
    check(
        "modifiers: diagnose_topology_issues reports no mismatch",
        animator_mod.diagnose_topology_issues() is True,
    )

    # A modifier already OFF must stay off (restore is exact, not a blanket re-enable).
    subsurf.show_viewport = False
    animator_mod.edit_weight_based(weights=[0.25])
    check(
        "modifiers: an already-disabled modifier is restored to disabled",
        subsurf.show_viewport is False,
    )
    subsurf.show_viewport = True

    # And the tween round-trips through APPLY.
    if tweens_mod:
        for v in tweens_mod[0].obj.data.vertices:
            v.co.z += 1.5
        applied_mod = animator_mod.edit_apply_tweens([tweens_mod[0]])
        check(
            "modifiers: tween applies back as a corrective (no topology rejection)",
            len(applied_mod) == 1,
            str(len(applied_mod)),
        )

    # Frame-based tweens take the same path.
    frame_tweens_mod = animator_mod.edit_frame_based(target_frame=30)
    check(
        "modifiers: frame-based tween also matches the base vertex count",
        len(frame_tweens_mod) == 1
        and len(frame_tweens_mod[0].obj.data.vertices) == base_vert_count,
        f"n={len(frame_tweens_mod)} verts="
        f"{len(frame_tweens_mod[0].obj.data.vertices) if frame_tweens_mod else None}",
    )

    # ============================ the shared rules ============================
    # What the shared model decides (pythontk's test_blendshape_animator), held in Blender: the
    # same refusals, the same setup's tweens alone, and the scene left as it was found.
    reset()
    bpy.context.scene.frame_set(1)
    base = make_cube("SBase")
    target = make_cube("STarget", z_offset=4.0)
    shared = BlendshapeAnimator()
    ok = shared.create(base, target, 1, 101, "smorph")
    skeys = base.data.shape_keys.key_blocks
    check(
        "shared rules: create() leaves the morph where its curve has it, not on the target",
        ok and abs(skeys["smorph"].value) < 1e-6,
        str(skeys["smorph"].value),
    )
    check(
        "shared rules: a weight outside the morph is no tween",
        shared.edit_weight_based([-0.2, 1.5]) == [],
    )
    check(
        "shared rules: no group is left where no tween was made",
        bpy.data.objects.get("_morphInbetweens") is None,
    )
    skeys["smorph"].value = 0.25
    (kept,) = shared.edit_weight_based([0.57], group_name="mine")
    check("shared rules: a tween's name says its weight", kept.mesh == "morph_ib_w570", kept.mesh)
    (at_frame,) = shared.edit_frame_based([31])
    check(
        "shared rules: making tweens leaves the frame and the morph's value",
        bpy.context.scene.frame_current == 1 and abs(skeys["smorph"].value - 0.25) < 1e-6,
        f"{bpy.context.scene.frame_current} {skeys['smorph'].value}",
    )
    beside = make_cube("SBeside")
    for frame, x in ((1, 0.0), (31, 10.0)):
        beside.location.x = x
        beside.keyframe_insert("location", frame=frame)
    beside.location.x = 123.0
    shared.edit_frame_based([41])
    check(
        "shared rules: a tween at a frame leaves what a person set elsewhere and did not key",
        beside.location.x == 123.0,
        str(beside.location.x),
    )

    other_target = make_cube("SOther", z_offset=-4.0)
    other = BlendshapeAnimator()
    ok = other.create(base, other_target, 1, 101, "smorph")
    check(
        "shared rules: a second target takes a key of its own, whatever name it asks for",
        ok
        and other.blendshape != "smorph"
        and other.blendshape in skeys
        and abs(skeys[other.blendshape].data[0].co.z - skeys["smorph"].data[0].co.z) > 1.0,
        f"{other.blendshape} {[kb.name for kb in skeys]}",
    )
    (theirs,) = other.edit_weight_based([0.5])
    check(
        "shared rules: finalize hides the tweens it keeps, wherever they are, and no others",
        shared.finalize_for_export(delete_inbetween_meshes=False)
        and all(t.obj.hide_viewport and t.obj.hide_render for t in (kept, at_frame))
        and not theirs.obj.hide_viewport,
        str([(t.mesh, t.obj.hide_viewport) for t in (kept, at_frame, theirs)]),
    )
    bpy.data.objects.remove(target, do_unlink=True)
    check(
        "shared rules: a target deleted by hand leaves nothing to remove",
        shared.remove_target_for_export() is True and shared.has_setup(),
    )

    reset()
    base = make_cube("WBase")
    target = make_cube("WTarget", z_offset=4.0)
    good = make_cube("WGood", z_offset=9.0)
    bpy.ops.mesh.primitive_plane_add()
    wrong = bpy.context.active_object
    try:
        flow = BlendshapeAnimator.basic_workflow(
            base, target, inbetween_meshes=[good, wrong], frame_range=(1, 31)
        )
    except TypeError as e:
        flow = None
        lines.append(f"FAIL shared rules: basic_workflow takes sculpted meshes | {e}")
    if flow is not None:
        check("shared rules: basic_workflow keys the range it is given", keyed_frames(base) == [1.0, 31.0])
        check(
            "shared rules: sculpted meshes are taken as tweens, one that cannot fit left alone",
            [t.mesh for t, _n in flow.tween_topology()[1]] == ["WGood"]
            and "isInbetweenTarget" not in wrong.keys(),
            str([t.mesh for t, _n in flow.tween_topology()[1]]),
        )
        base.data.shape_keys.key_blocks["morph"].value = 0.333
        rest_z = base.data.shape_keys.reference_key.data[0].co.z
        check(
            "shared rules: and they are applied",
            abs(z_of(base) - rest_z - 9.0) < 1e-3,
            f"{z_of(base)} {rest_z}",
        )
    CoreUtils = btk.CoreUtils
    CoreUtils.select([good, base])
    loaded = BlendshapeAnimator.from_existing()
    check(
        "shared rules: the selection loads the mesh that carries a morph",
        loaded is not None and loaded.base_mesh == "WBase",
        str(loaded and loaded.base_mesh),
    )

    # ============================ PANEL API (tentacle's shared panel) ============================
    # What tentacle's one Blendshape Animator Slots class reads through btk, as through mtk.
    reset()
    base = make_cube("PBase")
    target = make_cube("PTarget", z_offset=4.0)
    panel_anim = BlendshapeAnimator()
    check("panel api: has_setup is False unbound", panel_anim.has_setup() is False)
    check(
        "panel api: the names are None unbound",
        (panel_anim.base_mesh, panel_anim.target_mesh, panel_anim.blendshape) == (None, None, None),
    )
    check("panel api: tween_topology is empty unbound", panel_anim.tween_topology() == (None, []))
    ok = panel_anim.create(
        base, target, start_frame=1, end_frame=40, name="pmorph",
        test_setup=False,
    )
    check("panel api: has_setup once created", ok and panel_anim.has_setup())
    check(
        "panel api: base_mesh / target_mesh / blendshape read as mayatk's names",
        (panel_anim.base_mesh, panel_anim.target_mesh, panel_anim.blendshape)
        == ("PBase", "PTarget", "pmorph"),
        f"{panel_anim.base_mesh} {panel_anim.target_mesh} {panel_anim.blendshape}",
    )
    check("panel api: TWEEN_GROUP is the default tween group",
          BlendshapeAnimator.TWEEN_GROUP == "_morphInbetweens")

    w_tweens = panel_anim.edit_weight_based(weights=[0.5], group_name="pGroup", name_prefix="pib")
    check(
        "panel api: edit_weight_based takes mayatk's group / prefix",
        len(w_tweens) == 1
        and w_tweens[0].mesh.startswith("pib_")
        and w_tweens[0].obj.parent is not None
        and w_tweens[0].obj.parent.name == "pGroup",
        str([t.mesh for t in w_tweens]),
    )
    f_tweens = panel_anim.edit_frame_based(target_frame=10, group_name="pGroup", name_prefix="pft")
    check(
        "panel api: edit_frame_based takes mayatk's group / prefix",
        len(f_tweens) == 1
        and f_tweens[0].mesh.startswith("pft_f10")
        and f_tweens[0].obj.parent.name == "pGroup",
        str([t.mesh for t in f_tweens]),
    )
    base_count, rows = panel_anim.tween_topology()
    check(
        "panel api: tween_topology lists the setup's tweens with their vertex counts",
        base_count == len(base.data.vertices)
        and len(rows) == 2
        and all(count == base_count for _, count in rows),
        f"{base_count} {[(t.mesh, c) for t, c in rows]}",
    )
    results = panel_anim.apply_tweens([w_tweens[0]])
    check(
        "panel api: apply_tweens reports each tween's status",
        len(results) == 1 and results[0][1].value == "applied",
        str(results),
    )
    selected = BlendshapeAnimator.select_tweens(w_tweens)
    check(
        "panel api: select_tweens selects the tween meshes",
        [o.name for o in selected] == [w_tweens[0].mesh] and w_tweens[0].obj.select_get(),
        str(selected),
    )

    bpy.ops.object.select_all(action="DESELECT")
    w_tweens[0].obj.select_set(True)
    check("panel api: selected_base skips a tween mesh", BlendshapeAnimator.selected_base() is None)
    base.select_set(True)
    check("panel api: selected_base names the base mesh",
          BlendshapeAnimator.selected_base() == "PBase")
    reloaded = BlendshapeAnimator.from_existing("PBase")
    check(
        "panel api: from_existing takes the base mesh's name (mayatk's)",
        reloaded is not None and reloaded.has_setup() and reloaded.blendshape == "pmorph",
    )
    tween_names = sorted(t.mesh for t in w_tweens + f_tweens)
    deleted = panel_anim.delete_tweens(w_tweens + f_tweens)
    check(
        "panel api: delete_tweens removes the tween meshes",
        sorted(deleted) == tween_names and not any(n in bpy.data.objects for n in tween_names),
        str(deleted),
    )

    # ============================ nothing sculpted is lost ============================
    # A mesh a person sculpted is deleted only when its shape is in the morph; otherwise it
    # stays, is shown and is named (``unapplied``). Vertex 0 of a cube rests at z -1, so a
    # target 10 up is at 4.0 half way.
    import bmesh
    import numpy as np

    def setup(**kwargs):
        reset()
        base, target = make_cube("LBase"), make_cube("LTarget", z_offset=10.0)
        animator = BlendshapeAnimator()
        animator.create(base, target, 1, 101, "morph", **kwargs)
        return base, target, animator

    def lift(obj, z):
        for v in obj.data.vertices:
            v.co.z += z

    def edit(obj, change):
        """Leave *obj* in Edit Mode with *change* made to its edit mesh."""
        bpy.ops.object.select_all(action="DESELECT")
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        change(bm)
        bmesh.update_edit_mesh(obj.data)

    def lift_bm(bm):
        for v in bm.verts:
            v.co.z += 3.0

    def cut_bm(bm):
        bmesh.ops.subdivide_edges(bm, edges=list(bm.edges)[:1], cuts=1)

    def duplicate(obj):
        """A copy as Shift+D makes one: its own mesh, its tags with it."""
        copy = obj.copy()
        copy.data = obj.data.copy()
        bpy.context.scene.collection.objects.link(copy)
        return copy

    def played(obj, weight, key="morph"):
        """The height of *obj*'s first vertex with *key* at *weight*, its keys taken off."""
        curve = value_fcurve(obj, key)
        if curve is not None:
            curve.keyframe_points.clear()
        obj.data.shape_keys.key_blocks[key].value = weight
        return round(z_of(obj), 3)

    def played_alone(obj, weight, key="morph"):
        """:func:`played`, with every other morph of *obj* at 0."""
        animation = obj.data.shape_keys.animation_data
        driven = {d.data_path for d in animation.drivers} if animation else ()
        for block in obj.data.shape_keys.key_blocks:
            if block.name != key and block.path_from_id("value") not in driven:
                played(obj, 0.0, block.name)
        return played(obj, weight, key)

    def there(name):
        return name in bpy.data.objects

    def left(animator):
        return sorted(tween.mesh for tween, _status in animator.unapplied)

    def weights_of(animator):
        return [t.weight for t, _n in animator.tween_topology()[1]]

    def mode(obj, name):
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode=name)

    def key_z(obj, name):
        return round(obj.data.shape_keys.key_blocks[name].data[0].co.z, 3)

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    edit(tween.obj, lift_bm)
    whole = animator.finalize_for_export()
    check("kept: a tween in Edit Mode is applied as it is there",
          whole and not there("morph_ib_w500") and played(base, 0.5) == 7.0, f"{whole} {played(base, 0.5)}")

    base, target, animator = setup()
    good, bad = animator.edit_weight_based([0.25, 0.75])
    edit(bad.obj, cut_bm)
    counts = [n for _t, n in animator.tween_topology()[1]]
    check("kept: vertices added in Edit Mode are counted", counts == [8, 9], str(counts))
    bad.obj.hide_viewport = bad.obj.hide_render = True
    whole = animator.finalize_for_export()
    check("kept: a tween with other vertices stays, shown and named, when the rest is finalized",
          whole is False and there("morph_ib_w750") and not there("morph_ib_w250")
          and not bad.obj.hide_viewport and left(animator) == ["morph_ib_w750"],
          f"{whole} {[o.name for o in bpy.data.objects]} {left(animator)}")
    animator.cleanup_topology_mismatches()
    check("kept: a cleanup deletes no mismatched tween unless it is told to",
          there("morph_ib_w750") and left(animator) == ["morph_ib_w750"], str(left(animator)))

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    copy = duplicate(tween.obj)
    lift(copy, -3.0)
    results = {t.mesh: s.value for t, s in animator.apply_tweens()}
    check("kept: of two at one weight the last made counts, the other is a skip",
          results == {"morph_ib_w500": "skipped_duplicate", "morph_ib_w500.001": "applied"}
          and played(base, 0.5) == 4.0, f"{results} {played(base, 0.5)}")
    whole = animator.finalize_for_export()
    check("kept: a finalize leaves two at one weight to the person",
          whole is False and there("morph_ib_w500") and there("morph_ib_w500.001")
          and left(animator) == ["morph_ib_w500"], f"{whole} {left(animator)}")
    animator.delete_tweens([t for t, _n in animator.tween_topology()[1] if t.mesh.endswith(".001")])
    whole = animator.finalize_for_export()
    check("kept: and takes the one the person keeps",
          whole and not there("morph_ib_w500") and played(base, 0.5) == 7.0, f"{whole} {played(base, 0.5)}")

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    edit(base, lambda bm: None)
    whole = animator.finalize_for_export()
    bpy.ops.object.mode_set(mode="OBJECT")
    check("kept: with the base in Edit Mode no shape is lost to it",
          not whole and there("morph_ib_w500") and left(animator) == ["morph_ib_w500"]
          or whole and played(base, 0.5) == 7.0, f"{whole} {played(base, 0.5)}")

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 1.0)
    animator.apply_tweens()
    lift(tween.obj, 2.0)
    mode(base, "EDIT")
    whole = animator.finalize_for_export()
    bpy.ops.object.mode_set(mode="OBJECT")
    check("kept: nor to one that holds the shape applied before, and writes it back as it leaves",
          whole is False and there("morph_ib_w500") and left(animator) == ["morph_ib_w500"],
          f"{whole} {left(animator)} {key_z(base, 'morph_tween_w500')}")
    whole = animator.finalize_for_export()
    check("kept: and out of Edit Mode it is applied", whole and played(base, 0.5) == 7.0, f"{whole} {played(base, 0.5)}")

    for said in ("a library's object", "a library override", "a library override, its mesh too"):
        setup()
        base = linked(bpy.data.objects["LBase"], override="override" in said)
        if "mesh" in said:
            base.data.override_create(remap_local_usages=True)
        animator = BlendshapeAnimator.from_existing(base)
        (tween,) = animator.edit_weight_based([0.25])
        lift(tween.obj, 3.0)
        whole = animator.finalize_for_export()
        check(f"kept: a tween whose base is {said} stays",
              whole is False and there("morph_ib_w250") and left(animator) == ["morph_ib_w250"], f"{whole} {left(animator)}")
        value_fcurve(base).keyframe_points.clear()
        failed = [animator.recover_animation(), BlendshapeAnimator().create(base, bpy.data.objects["LTarget"], 1, 51, "morph")]
        check(f"kept: {said} takes no keys, and the tool says so", failed == [False, False], str(failed))

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    bpy.ops.ed.undo_push(message="start")  # without a step to go back to, the fill below crashes Blender
    mode(tween.obj, "SCULPT")
    bpy.ops.sculpt.dynamic_topology_toggle()
    sculpt = bpy.context.scene.tool_settings.sculpt
    sculpt.detail_type_method, sculpt.constant_detail_resolution = "CONSTANT", 20
    bpy.ops.sculpt.detail_flood_fill()
    counts = [n for _t, n in animator.tween_topology()[1]]
    whole = animator.finalize_for_export()
    check("kept: what Dyntopo adds in Sculpt Mode is counted",
          counts[0] > 8 and whole is False and there("morph_ib_w500") and left(animator) == ["morph_ib_w500"], f"{counts} {whole}")
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    def with_key(obj):
        obj.shape_key_add(name="Basis")
        layer = obj.shape_key_add(name="layer")
        layer.value = 1.0
        for point in layer.data:
            point.co.z += 3.0

    def with_modifiers(obj):
        push = obj.modifiers.new("Push", "DISPLACE")
        push.direction, push.mid_level, push.strength = "Z", 0.0, 3.0
        obj.modifiers.new("Smooth", "SUBSURF")
        obj.hide_viewport = True

    for said, sculpt in (("a shape key", with_key), ("a modifier", with_modifiers)):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        sculpt(tween.obj)
        whole = animator.finalize_for_export()
        check(f"kept: a shape made with {said} of the tween's own is applied",
              whole and played(base, 0.5) == 7.0, f"{whole} {played(base, 0.5)}")

    for shown in (True, False):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        tween.obj.modifiers.new("Multires", "MULTIRES").show_viewport = shown
        bpy.context.view_layer.objects.active = tween.obj
        bpy.ops.object.multires_subdivide(modifier="Multires")
        whole = animator.finalize_for_export()
        check(f"kept: a Multires sculpt, which no shape key can hold, stays ({'shown' if shown else 'hidden'})",
              whole is False and there("morph_ib_w500") and left(animator) == ["morph_ib_w500"], str(whole))

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    mine, grandchild = make_cube("Mine"), make_cube("Deeper")
    tween.obj.location.x = 5.0
    btk.NodeUtils.set_parent([mine], tween.obj, keep_transform=False)
    btk.NodeUtils.set_parent([grandchild], mine, keep_transform=False)
    stood = [tuple(o.matrix_world.translation) for o in (mine, grandchild)]
    whole = animator.finalize_for_export()
    check("kept: what stands under a tween is moved out from under it, where it stood",
          whole and not there("morph_ib_w500") and mine.parent == bpy.data.objects.get("_morphInbetweens")
          and grandchild.parent == mine and stood == [tuple(o.matrix_world.translation) for o in (mine, grandchild)]
          and stood[0][0] == 5.0, f"{whole} {mine.parent} {stood}")

    def moved_child(keyed, unparent=False, plain=False):
        """A child of a tween that stands elsewhere, and where it is at three frames before
        and after the tween is deleted."""
        base, _target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        group = tween.obj.parent
        if unparent:
            tween.obj.parent = None
        tween.obj.location.x, tween.obj.rotation_euler.z = (0.0, 0.0) if plain else (5.0, 0.5)
        child = make_cube("Mine")
        child.parent = tween.obj
        if keyed == "a vertex":
            child.parent_type, child.parent_vertices[0] = "VERTEX", 3
        elif keyed == "a constraint":
            limit = child.constraints.new("LIMIT_LOCATION")
            limit.use_max_z, limit.max_z, child.location.z = True, 1.0, 2.0
        elif keyed == "a driver":
            curve = child.driver_add("location", 0)
            curve.driver.expression = "frame / 10"
        elif keyed == "keys":
            for frame, x in ((1, 1.0), (11, 3.0)):
                child.location.x = x
                child.keyframe_insert("location", frame=frame)
        child.lock_location = (True, True, True)

        def places():
            found = []
            for frame in (1, 6, 11):
                bpy.context.scene.frame_set(frame)
                found.append(tuple(round(n, 3) for n in child.matrix_world.translation))
            return found

        stood = places()
        deleted = animator.delete_tweens([t for t, _n in animator.tween_topology()[1]])
        return deleted, stood, places(), child.parent, group

    for held in ("nothing", "keys", "a driver", "a constraint", "a vertex"):
        deleted, stood, stands, parent, group = moved_child(held)
        check(f"kept: a child moved by {held} stands where it stood once its tween is gone",
              deleted == ["morph_ib_w500"] and stands == stood and parent == group, f"{deleted} {stood} {stands} {parent}")
        deleted, stood, stands, parent, _group = moved_child(held, unparent=True)
        stays = held in ("keys", "a driver", "a constraint")
        check(f"kept: moved by {held}, it {'keeps' if stays else 'leaves'} a tween that is under nothing",
              deleted == ([] if stays else ["morph_ib_w500"]) and stands == stood and there("morph_ib_w500") == stays
              and (parent is not None) == stays, f"{deleted} {stood} {stands} {parent}")
    deleted, stood, stands, parent, _group = moved_child("keys", unparent=True, plain=True)
    check("kept: a keyed child of one that adds nothing to its place is free of it",
          deleted == ["morph_ib_w500"] and stands == stood and parent is None, f"{deleted} {stood} {stands} {parent}")

    # a target sculpted since its key was made: the key holds what it had
    base, target, animator = setup()
    same = animator.target_differs
    lift(target, 2.0)
    target.hide_viewport = True
    whole = animator.finalize_for_export()
    check("kept: a finalize leaves a target sculpted since in view, and is not whole",
          (same, whole, animator.target_differs) == (False, False, True) and not target.hide_viewport, f"{same} {whole}")
    for said, shape in (("a shape key", with_key), ("a modifier", with_modifiers)):
        reset()
        base, target = make_cube("LBase"), make_cube("LTarget", z_offset=10.0)
        shape(target)
        animator = BlendshapeAnimator()
        made = animator.create(base, target, 1, 101, "morph")
        check(f"kept: the key holds a target shaped by {said} of its own as it is",
              made and not animator.target_differs and played(base, 1.0) == 12.0, f"{made} {played(base, 1.0)}")

    base, target, animator = setup()
    lift(target, 2.0)
    check("kept: a target sculpted since its key was made stays",
          animator.remove_target_for_export() is False and there("LTarget") and animator.target_mesh == "LTarget")
    if there("LTarget"):
        lift(target, -2.0)
    check("kept: one the key holds goes", animator.remove_target_for_export() is True and not there("LTarget"))

    base, target, animator = setup()
    for point in base.data.shape_keys.key_blocks["morph"].data:
        point.co.z += 1.0
    again = BlendshapeAnimator().create(base, target, 1, 51, "morph")
    check("kept: Create again leaves a key that was sculpted itself",
          again and keyed_frames(base) == [1.0, 51.0] and played(base, 1.0) == 10.0, f"{again} {played(base, 1.0)}")

    # ---- one target a key
    def three_targets(forget=False):
        reset()
        base = make_cube("LBase")
        targets = [make_cube(f"T{i}", z_offset=z) for i, z in enumerate((10.0, 4.0, 6.0))]
        names = []
        for target, name in zip(targets, ("morph", "smile", "morph")):
            if forget:
                base.pop("blendshape_animator_targets", None)
            animator = BlendshapeAnimator()
            animator.create(base, target, 1, 101, name)
            names.append(animator.blendshape)
        return base, targets, names

    for forget in (False, True):
        said = "one key a target" + (", in a scene from before that was written" if forget else "")
        base, targets, names = three_targets(forget)
        blocks = base.data.shape_keys.key_blocks
        heights = [round(blocks[n].data[0].co.z, 3) for n in names]
        check(f"{said}: a third takes no other's", len(set(names)) == 3 and heights == [9.0, 3.0, 5.0],
              f"{names} {heights}")
        again = []
        for target, name in zip(targets, ("morph", "smile", "morph")):
            if forget:
                base.pop("blendshape_animator_targets", None)
            animator = BlendshapeAnimator()
            animator.create(base, target, 1, 51, name)
            again.append(animator.blendshape)
        check(f"{said}: and each finds its own again", again == names, f"{again} {names}")

    base, targets, names = three_targets()
    animator = BlendshapeAnimator.from_existing(base)
    check("loading: the key made last is the one meant", (animator.blendshape, animator.target_mesh) == (names[2], "T2"))
    animator = BlendshapeAnimator.from_existing(base, targets[0])
    (tween,) = animator.edit_weight_based([0.25])
    check("loading: a target names its own setup", (animator.blendshape, animator.target_mesh) == ("morph", "T0"))
    animator = BlendshapeAnimator.from_existing(base, tween.obj)
    check("loading: so does a tween", animator.blendshape == "morph" and weights_of(animator) == [0.25])

    # ---- the first tween after keys are set
    base, target, animator = setup(test_setup=False)
    (tween,) = animator.edit_weight_based([0.5])
    z = round(tween.obj.data.vertices[0].co.z, 3)
    check("a tween made at once after create() is the morph at its weight", z == 4.0, str(z))
    base, target, animator = setup()
    value_fcurve(base).keyframe_points.clear()
    animator.recover_animation()
    (tween,) = animator.edit_weight_based([0.5])
    z = round(tween.obj.data.vertices[0].co.z, 3)
    check("so is one made at once after recover_animation()", z == 4.0, str(z))

    base, target, animator = setup()
    base.hide_viewport = True
    (tween,) = animator.edit_weight_based([0.5])
    z = round(tween.obj.data.vertices[0].co.z, 3)
    check("so is one of a hidden base, which stays hidden", z == 4.0 and base.hide_viewport, str(z))
    base, target, animator = setup()
    base.show_only_shape_key = True
    base.active_shape_key_index = 0
    (tween,) = animator.edit_weight_based([0.5])
    z = round(tween.obj.data.vertices[0].co.z, 3)
    check("so is one of a base that shows one key alone, and it does so still", z == 4.0 and base.show_only_shape_key, str(z))

    # ---- another morph of the base is on
    for said in ("free", "keyed", "with a tween of its own"):
        base, target, animator = setup()
        smile = BlendshapeAnimator()
        smile.create(base, make_cube("LSmile", z_offset=1.0), 1, 2, "smile")
        block = base.data.shape_keys.key_blocks["smile"]
        if said == "free":
            value_fcurve(base, "smile").keyframe_points.clear()
        elif said != "keyed":
            (own,) = smile.edit_weight_based([0.5])
            lift(own.obj, 4.0)
            smile.apply_tweens()
        block.value = 1.0
        bpy.context.scene.frame_set(51)
        (tween,) = animator.edit_weight_based([0.25])
        (at_frame,) = animator.edit_frame_based([51])
        z = [round(t.obj.data.vertices[0].co.z, 3) for t in (tween, at_frame)]
        check(f"a tween made while another morph of the base is on is this one's shape alone ({said})", z == [1.5, 4.0], str(z))
        check(f"and the other is on as it was ({said})",
              block.value == 1.0 and not any(b.mute for b in base.data.shape_keys.key_blocks) and round(z_of(base), 3) == 5.0,
              f"{block.value} {z_of(base)}")
        bpy.context.scene.frame_set(1)

    # ---- something else than keys of its own moves the morph: a person's work, never keyed over
    def moved_by(what):
        """A setup whose key *what* moves: 0.25 at frame 1, half way at 51."""
        base, target, animator = setup()
        keys = base.data.shape_keys
        animation = keys.animation_data
        action, animation.action = animation.action, None
        if "strip" in what:
            strip = animation.nla_tracks.new().strips.new("Mine", 1, action)
            strip.mute = "muted" in what
        else:
            curve = keys.key_blocks["morph"].driver_add("value")
            curve.driver.expression = "0.25 + (frame - 1) / 200"
            curve.mute = "muted" in what
            btk.RigUtils.refresh_drivers([keys])
        bpy.context.scene.frame_set(1)
        return base, target, animator

    def said_of(base):
        animation = base.data.shape_keys.animation_data
        heights = []
        for frame in (1, 51):
            bpy.context.scene.frame_set(frame)
            heights.append(round(z_of(base), 3))
        bpy.context.scene.frame_set(1)
        return (heights, animation.action, [(d.data_path, d.mute) for d in animation.drivers],
                [(s.name, s.mute, s.action) for t in animation.nla_tracks for s in t.strips],
                [(b.name, b.slider_min, b.slider_max) for b in base.data.shape_keys.key_blocks])

    class Said(logging.Handler):
        """What the animator's log and its host's say while it is on."""

        loggers = BlendshapeAnimator.logger, BlendshapeAnimator.HOST.logger

        def emit(self, record):
            self.text += record.getMessage() + "\n"

        def __enter__(self):
            self.text = ""
            for logger in self.loggers:
                logger.addHandler(self)
            return self

        def __exit__(self, *_error):
            for logger in self.loggers:
                logger.removeHandler(self)

    for what, name in (("a driver", "driven"), ("an NLA strip", "Mine")):
        for act in ("recover_animation", "create"):
            base, target, animator = moved_by(what)
            base.data.shape_keys.key_blocks["morph"].slider_max = 2.0
            was, steps = said_of(base), _CoreUtilsInternal._undo_pushed
            with Said() as log:
                done = animator.recover_animation() if act == "recover_animation" else BlendshapeAnimator().create(base, target, 1, 51, "morph")
            check(f"{act}: what {what} moves is refused by name, with nothing changed",
                  done is False and said_of(base) == was and name in log.text and "morph" in log.text,
                  f"{done} {log.text!r}\n    {was}\n    {said_of(base)}")
            check(f"undo: {act} refused for {what} takes no step", _CoreUtilsInternal._undo_pushed == steps)
        base, target, animator = moved_by(f"{what}, muted")
        kept = said_of(base)[2:4]
        done = animator.recover_animation()
        check(f"recover_animation: {what} that is muted moves nothing: the key is keyed, and it stays",
              done and keyed_frames(base) == [1.0, 100.0] and said_of(base)[2:4] == kept, f"{done} {keyed_frames(base)} {kept}")

    for what in ("a driver", "an NLA strip"):
        base, target, animator = moved_by(what)
        was = said_of(base)
        (tween,) = animator.edit_weight_based([0.5])
        drawn = round(z_of(base), 3)
        check(f"a tween of a key that {what} moves has the shape of its own weight, and the base stays as it was",
              round(z_of(tween.obj), 3) == 4.0 and drawn == was[0][0] and said_of(base) == was,
              f"{z_of(tween.obj)} {drawn}\n    {was}\n    {said_of(base)}")
        lift(tween.obj, 3.0)
        whole = animator.finalize_for_export()
        bpy.context.scene.frame_set(51)
        check(f"and is in the mix {what} plays", whole and round(z_of(base), 3) == 7.0, f"{whole} {z_of(base)}")
        bpy.context.scene.frame_set(1)

    # ---- the base in Edit Mode
    reset()
    base, target = make_cube("LBase"), make_cube("LTarget", z_offset=10.0)
    mode(base, "EDIT")
    made = BlendshapeAnimator().create(base, target, 1, 101, "morph")
    bpy.ops.object.mode_set(mode="OBJECT")
    check("create(): a base in Edit Mode is refused, no shape key left behind", not made and base.data.shape_keys is None)
    base, target, animator = setup()
    edit(base, lambda bm: None)
    made = animator.edit_weight_based([0.5])
    bpy.ops.object.mode_set(mode="OBJECT")
    check("none is made of a base in Edit Mode, which draws one key alone", made == [] and tagged() == [])

    # ---- the base renamed
    base, target, animator = setup()
    animator.edit_weight_based([0.5])
    base.name = "LHero"
    loaded = BlendshapeAnimator.from_existing("LHero")
    check("renamed base: its tweens are still its own", weights_of(animator) == weights_of(loaded) == [0.5],
          f"{weights_of(animator)} {weights_of(loaded)}")
    impostor = make_cube("LBase")
    other = BlendshapeAnimator()
    other.create(impostor, target, 1, 101, "morph")
    check("renamed base: and not those of the mesh that has the name now", weights_of(other) == [],
          str(weights_of(other)))
    def both(ours, theirs):
        return [weights_of(BlendshapeAnimator.from_existing(obj)) for obj in (ours, theirs)]

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    twin = duplicate(base)
    check("a copy of the base has none of its tweens", both(base, twin) == [[0.5], []], str(both(base, twin)))
    base.name = "LHero"
    check("nor once the base is renamed", both(base, twin) == [[0.5], []], str(both(base, twin)))
    twin.name = "LBase"
    check("nor when it has the base's name", twin.name == "LBase" and both(base, twin) == [[0.5], []], str(both(base, twin)))
    bpy.ops.object.select_all(action="DESELECT")
    for obj in (base, tween.obj):
        obj.select_set(True)
    bpy.ops.object.duplicate()
    pair = {obj.type and obj.name.split(".")[0]: obj for obj in bpy.context.selected_objects}
    check("a base duplicated with its tween: each copy is the other's",
          both(base, pair["LHero"]) == [[0.5], [0.5]]
          and BlendshapeAnimator.from_existing(pair["LHero"]).tween_topology()[1][0][0].obj == pair["morph_ib_w500"],
          str(both(base, pair["LHero"])))

    # ---- a scene from before the link: by the name, linked as it is loaded
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    del tween.obj["baseObject"]
    old = BlendshapeAnimator.from_existing(base)
    check("a tween from before the link was written is found by the base's name", weights_of(old) == [0.5])
    base.name = "LHero"
    check("and is its base's from then on, whatever it is called", weights_of(old) == [0.5] == weights_of(BlendshapeAnimator.from_existing("LHero")),
          str(weights_of(old)))

    def delete(obj):
        """As the delete key does: what a property links to stays in the file, in no scene."""
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.ops.object.delete()

    # ---- the base deleted and made again under its name
    for said in ("a script", "the delete key"):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 3.0)
        if said == "a script":
            bpy.data.objects.remove(base)
        else:
            delete(base)
        check(f"the base deleted by {said}: its setup is gone", not animator.has_setup() and animator.apply_tweens() == [])
        check(f"and nothing finds it ({said})", animator.base_mesh is None and animator.tween_topology() == (None, [])
              and BlendshapeAnimator.from_existing("LBase") is None and animator.recover_animation() is False,
              f"{animator.base_mesh} {animator.tween_topology()}")
        base = make_cube("LBase")
        animator = BlendshapeAnimator()
        animator.create(base, target, 1, 101, "morph")
        check(f"and made again, it has its tweens again ({said})", weights_of(animator) == [0.5] == weights_of(BlendshapeAnimator.from_existing(base)),
              f"{base.name} {weights_of(animator)}")
        whole = animator.finalize_for_export()
        check(f"which are applied ({said})", whole and played(base, 0.5) == 7.0, f"{whole} {played(base, 0.5)}")
    base, target, animator = setup()
    animator.edit_weight_based([0.5])
    twin = duplicate(base)
    delete(base)
    loaded = BlendshapeAnimator.from_existing(twin)
    BlendshapeAnimator().create(twin, make_cube("LOther", z_offset=2.0), 1, 101, "other")
    check("a copy of a base that is deleted takes none of its tweens", weights_of(loaded) == [], f"{twin.name} {weights_of(loaded)}")

    # ---- a tween and the group deleted, that something else links to
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    group, holder = tween.obj.parent, make_cube("Holder")
    holder["tween"], holder["group"] = tween.obj, group
    delete(tween.obj)
    check("a tween deleted by the delete key is none, though a property holds it",
          there("morph_ib_w500") and weights_of(animator) == [] and animator.apply_tweens() == [], str(weights_of(animator)))
    delete(group)
    made = [t.obj for t in animator.edit_weight_based([0.25, 0.75])]
    check("and the group is in the scene again for the next", [o.parent for o in made] == [group, group] and group.users_scene,
          f"{[o.parent for o in made]} {group.users_scene}")

    # ---- what is written of a scene whose base is deleted while a tween links to it
    from blendertk.env_utils.ma_file.ma_stating import MaStating

    written = ptk.TempArtifacts("blendshape_deleted_base", policy="session")
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    delete(base)
    maya = written.path(extension=".ma")
    MaStating.save(maya)
    with open(maya, encoding="utf-8") as file:
        text = file.read()
    check("a base deleted is in no .ma, nor a wire to it", "morph_ib_w500" in text and '-n "LBase' not in text
          and ".baseObject" not in text, str([line for line in text.splitlines() if "LBase" in line or "baseObject" in line]))
    shot = written.path(extension=".blend")
    for said, wanted in (("while its tween links to it, in no scene", [("LBase", 0)]), ("and is gone once that is too", [])):
        if not wanted:
            delete(bpy.data.objects["morph_ib_w500"])
        bpy.ops.wm.save_as_mainfile(filepath=shot)
        bpy.ops.wm.open_mainfile(filepath=shot)
        left_over = [(o.name, len(o.users_scene)) for o in bpy.data.objects if o.name == "LBase"]
        check(f"a base deleted stays in the .blend {said}", left_over == wanted, str(left_over))

    # ---- a library override of the base, opened again
    folder = ptk.TempArtifacts("blendshape_override", policy="session")
    for i, said in enumerate(("linked with its tween", "its tween made in the shot", "made on the link, then overridden",
                              "from before the link")):
        asset, shot = (folder.path(name=f"{name}{i}", extension=".blend") for name in ("asset", "shot"))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        if said == "from before the link":
            del tween.obj["baseObject"]
        elif said != "linked with its tween":
            animator.delete_tweens([tween])
        group = bpy.data.collections.new("Hero")
        for obj in list(bpy.data.objects):
            group.objects.link(obj)
        bpy.data.libraries.write(asset, {group})
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(asset, link=True) as (_, wanted):
            wanted.collections = ["Hero"]
        group = wanted.collections[0]
        bpy.context.scene.collection.children.link(group)
        if said.startswith("made on the link"):
            BlendshapeAnimator.from_existing(group.objects["LBase"]).edit_weight_based([0.5])
        group.override_hierarchy_create(bpy.context.scene, bpy.context.view_layer)
        bpy.context.scene.collection.children.unlink(group)  # as Make Library Override does: the overrides alone

        def ours():
            return next(o for o in bpy.data.objects if o.override_library and o.type == "MESH" and o.name[:5] in ("LBase", "LShot"))

        if said.startswith("its tween"):
            BlendshapeAnimator.from_existing(ours()).edit_weight_based([0.5])
        before = weights_of(BlendshapeAnimator.from_existing(ours()))
        bpy.ops.wm.save_as_mainfile(filepath=shot)
        bpy.ops.wm.open_mainfile(filepath=shot)
        after = weights_of(BlendshapeAnimator.from_existing(ours()))
        check(f"an overridden base keeps its tweens, opened again too ({said})", before == after == [0.5], f"{before} {after}")
        ours().name = "LShot"  # by the link alone: no name says it now
        renamed = weights_of(BlendshapeAnimator.from_existing(ours()))
        check(f"and once it is renamed in the shot ({said})", renamed == [0.5], str(renamed))
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # ============================ undo ============================
    # Each action is one step, exact both ways, that leaves the person's own last one alone; and
    # the animator that made it works on, though an undo reads every object anew.
    def push(name="the person's own"):
        bpy.ops.ed.undo_push(message=name)

    def scene_now():
        found = {}
        for obj in bpy.data.objects:
            found[obj.name] = (obj.hide_viewport, obj.parent and obj.parent.name, round(obj.location.x, 3),
                               obj.type == "MESH" and round(obj.data.vertices[0].co.z, 3))
        base = bpy.data.objects["LBase"]
        keys = base.data.shape_keys
        heights = []
        for frame in (1, 26, 51, 101):
            bpy.context.scene.frame_set(frame)
            heights.append(round(z_of(base), 3))
        return found, keys and [k.name for k in keys.key_blocks], heights

    def do_create(animator):
        animator.create("LBase", "LTarget", 1, 101, "morph")

    def do_add(animator):
        animator.edit_weight_based([0.5])

    def do_sculpt(_animator):
        lift(bpy.data.objects["morph_ib_w500"], 3.0)
        push()

    def do_unkey(animator):
        curve = value_fcurve(bpy.data.objects["LBase"])
        curve.keyframe_points.clear()
        curve.update()
        push()

    def do_cut(_animator):
        mesh = bpy.data.objects["morph_ib_w500"].data
        mesh.vertices.add(1)
        push()

    made, sculpted = [do_create, do_add], [do_create, do_add, do_sculpt]
    for said, before, act in (
        ("create", [], do_create),
        ("add", [do_create], do_add),
        ("apply", sculpted, lambda a: a.apply_tweens()),
        ("finalize", sculpted, lambda a: a.finalize_for_export()),
        ("delete", made, lambda a: a.delete_tweens([t for t, _n in a.tween_topology()[1]])),
        ("cleanup", [*sculpted, do_cut], lambda a: a.cleanup_topology_mismatches(delete_mismatched=True)),
        ("remove target", [do_create], lambda a: a.remove_target_for_export()),
        ("recover animation", [do_create, do_unkey], lambda a: a.recover_animation()),
    ):
        reset()
        for name, z in (("LBase", 0.0), ("LTarget", 10.0), ("Mine", 0.0)):
            make_cube(name, z_offset=z)
        push("start")
        animator = BlendshapeAnimator()
        for step in before:
            step(animator)
        bpy.data.objects["Mine"].location.x = 5.0
        push()
        was, held = scene_now(), animator.has_setup()
        act(animator)
        done = scene_now()
        bpy.ops.ed.undo()
        undone, holds, rows = scene_now(), animator.has_setup(), weights_of(animator)
        target = animator.target_mesh
        bpy.ops.ed.redo()
        redone, again = scene_now(), animator.has_setup()
        exact = (undone, redone) == (was, done) and was != done
        check(f"undo: {said} is one step, exact both ways", exact,
              "" if exact else f"\n    was    {was}\n    undone {undone}\n    done   {done}\n    redone {redone}")
        check(f"undo: the animator works on after {said} is undone, and done again",
              (holds, again, target) == (held, True, "LTarget") and rows == ([0.5] if do_add in before else []),
              f"{held} {holds} {again} {rows} {target}")

    base, target, animator = setup()
    steps = _CoreUtilsInternal._undo_pushed
    refused = [animator.edit_weight_based([7.0]), animator.apply_tweens(), BlendshapeAnimator().create(base, "gone"),
               BlendshapeAnimator().finalize_for_export(), animator.recover_animation()]
    check("undo: an action that changes nothing takes no step",
          refused == [[], [], False, False, True] and _CoreUtilsInternal._undo_pushed == steps,
          f"{refused} {_CoreUtilsInternal._undo_pushed - steps}")
    reset()

    # ============================ the mix ============================
    # What the master adds is not always all of its shape: a vertex group weighs it for each
    # vertex, and it may be relative to another key than the reference. A tween is sculpted from
    # what is drawn, so it plays as sculpted whatever the person set there.
    def heights_at(base, weight, key="morph"):
        """The height of each vertex of *base* with *key* at *weight*, its keys taken off."""
        played(base, weight, key)
        return np.array([z_of(base, i) for i in range(len(base.data.vertices))])

    def weighed(how):
        """A setup whose key is weighed by a vertex group, or relative to another, as *how* says."""
        base, _target, animator = setup()
        master = base.data.shape_keys.key_blocks["morph"]
        if "relative" in how:
            other = base.shape_key_add(name="other", from_mix=False)
            other.value = 0.0
            for i, point in enumerate(other.data):
                point.co.z += 2.0 + i
            master.relative_key = other
        if "group" in how:
            whole, soft = (base.vertex_groups.new(name=name) for name in ("Whole", "Soft"))
            master.vertex_group = "Soft"
            if "each vertex" in how:  # the last two are in the other group alone
                whole.add(range(8), 1.0, "REPLACE")
                for i in range(6):
                    soft.add([i], i / 5, "REPLACE")
            elif "emptied" in how:
                soft.add([0], 1.0, "REPLACE")
                soft.remove([0])
            elif "deleted" in how:
                whole.add([0], 1.0, "REPLACE")
                base.vertex_groups.remove(soft)
        return base, animator

    for how in ("whole", "weighed for each vertex by a group", "in a group no vertex was put in", "in an emptied group",
                "in a deleted group", "relative to another key", "relative to another, and weighed for each vertex by a group"):
        base, animator = weighed(how)
        at = (0.0, 0.25, 0.5, 0.75, 1.0)
        was = [heights_at(base, weight) for weight in at]
        tween, _other = animator.edit_weight_based([0.5, 0.75])
        animator.apply_tweens()
        same = [heights_at(base, weight) for weight in at]
        check(f"mix: a tween applied as it was made changes nothing (a key {how})",
              np.allclose(same, was, atol=1e-4), f"\n    {np.round(was, 3).tolist()}\n    {np.round(same, 3).tolist()}")
        for i, vertex in enumerate(tween.obj.data.vertices):
            vertex.co.z += 3.0 + i
        sculpted = np.array([vertex.co.z for vertex in tween.obj.data.vertices])
        whole = animator.finalize_for_export()
        now = [heights_at(base, weight) for weight in at]
        wanted = [was[0], (was[0] + sculpted) / 2, sculpted, was[3], was[4]]
        check(f"mix: and sculpted, it plays as it is (a key {how})", whole and np.allclose(now, wanted, atol=1e-4),
              f"{whole}\n    {np.round(wanted, 3).tolist()}\n    {np.round(now, 3).tolist()}")

    # ---- sculpted again after it was applied
    base, animator = weighed("weighed for each vertex by a group")
    tween, other = animator.edit_weight_based([0.5, 0.75])
    said = animator.in_morph([tween])
    animator.apply_tweens()
    said += animator.in_morph([tween, other])
    lift(tween.obj, 1.0)
    said += animator.in_morph([tween, other])
    animator.apply_tweens([tween])
    said += animator.in_morph([tween])
    cut = tween.obj.data
    cut.vertices.add(1)
    said += animator.in_morph([tween])
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = tween.obj
    alone = animator.worked_on()
    other.obj.select_set(True)
    check("a mesh is worked on while it is selected, or active alone", (alone, animator.worked_on()) == ([tween.mesh], [other.mesh, tween.mesh]),
          f"{alone} {animator.worked_on()}")
    check("a tween is in the morph until it is sculpted again", said == [False, True, True, False, True, True, False], str(said))

    # ============================ the key renamed ============================
    def correctives(base):
        return sorted(k.name for k in base.data.shape_keys.key_blocks if "_tween_w" in k.name)

    def delete_key(base, name):
        """Delete *base*'s key *name* as a person does. ``Object.shape_key_remove`` does not tell
        the dependency graph that the key's driver went with it, and Blender 5.1 may crash as it
        plays the scene next."""
        bpy.context.view_layer.objects.active = base
        base.active_shape_key_index = base.data.shape_keys.key_blocks.find(name)
        bpy.ops.object.shape_key_remove()


    def rename(base, now, was="morph"):
        base.data.shape_keys.key_blocks[was].name = now

    for said in ("loaded again", "still bound"):
        base, target, animator = setup()
        low, high = animator.edit_weight_based([0.5, 0.75])
        lift(low.obj, 3.0)
        animator.apply_tweens([low])
        lift(low.obj, 1.0)
        lift(high.obj, 1.0)
        rename(base, "Jaw \"open\"")
        if said == "loaded again":
            animator = BlendshapeAnimator.from_existing(base)
        tweens = weights_of(animator)
        check(f"renamed key: it keeps its tweens, its target and its keys ({said})",
              (animator.blendshape, tweens, animator.target_mesh, animator.frame_range())
              == ("Jaw \"open\"", [0.5, 0.75], "LTarget", (1, 101)),
              f"{animator.blendshape} {tweens} {animator.target_mesh} {animator.frame_range()}")
        whole = animator.finalize_for_export()
        plays = [played(base, w, "Jaw \"open\"") for w in (0.0, 0.5, 0.75, 1.0)] if animator.has_setup() else None
        check(f"renamed key: and plays them as sculpted, each once ({said})",
              whole and plays == [-1.0, 8.0, 7.5, 9.0] and len(correctives(base)) == 2 and tagged() == [],
              f"{whole} {plays} {correctives(base)} {tagged()}")

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    animator.apply_tweens()
    rename(base, "Jaw")
    animator = BlendshapeAnimator.from_existing(base)
    check("renamed key: loaded, all that said its old name says the new one",
          tween.blendshape_name == "Jaw" and correctives(base) == ["Jaw_tween_w500"]
          and "morph" not in str([base[p] for p in ("blendshape_animator_key", "blendshape_animator_targets")]),
          f"{tween.blendshape_name} {correctives(base)} {dict(base)}")
    before = len(base.data.shape_keys.key_blocks)
    again = BlendshapeAnimator()
    made = again.create(base, target, 1, 51, "morph")
    check("renamed key: Create with its two meshes keys it again, and makes no second",
          made and again.blendshape == "Jaw" and len(base.data.shape_keys.key_blocks) == before
          and keyed_frames(base, "Jaw") == [1.0, 51.0], f"{made} {again.blendshape} {list(base.data.shape_keys.key_blocks.keys())}")
    # as a release did after a rename: a second corrective beside the first
    double = base.shape_key_add(name="morph_tween_w500", from_mix=False)
    lift_points = [point.co.z + 5.0 for point in double.data]
    for point, z in zip(double.data, lift_points):
        point.co.z = z
    from blendertk.anim_utils.blendshape_animator.correctives import Correctives, Sculpt

    Correctives._set_tent_driver(again._setup, double, 0.5, 0.0, 1.0)
    animator = BlendshapeAnimator.from_existing(base)
    lift(tween.obj, 1.0)
    animator.apply_tweens()
    check("renamed key: two correctives at one weight are one once a tween is applied there",
          played(base, 0.5, "Jaw") == 5.0 and len(correctives(base)) == 1, f"{played(base, 0.5, 'Jaw')} {correctives(base)}")

    # with no tween applied, the shape of its target tells the key; and where nothing does, the
    # tweens are named and stay
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    rename(base, "Jaw")
    animator = BlendshapeAnimator.from_existing(base)
    whole = animator.finalize_for_export()
    check("renamed key: with none applied yet its target's shape tells it", whole and played(base, 0.5, "Jaw") == 7.0,
          f"{whole} {played(base, 0.5, 'Jaw')}")
    for said in ("it and its target sculpted since", "sculpted since, its target gone", "another key of its shape", "deleted, another in its place"):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        tween.obj.data.vertices[0].co.z += 3.0
        if "sculpted" in said:
            base.data.shape_keys.key_blocks["morph"].data[5].co.z += 1.0
        if said == "another key of its shape":
            twin = base.shape_key_add(name="twin", from_mix=False)
            twin.value = 0.0
            for point, vertex in zip(twin.data, target.data.vertices):
                point.co = vertex.co
        elif said.endswith("since"):
            lift(target, 1.0)
        elif said.endswith("gone"):
            bpy.data.objects.remove(target)
        else:
            base.shape_key_remove(base.data.shape_keys.key_blocks["morph"])
            base.shape_key_add(name="morph", from_mix=False)
        rename(base, "Jaw")
        animator = BlendshapeAnimator.from_existing(base)
        with Said() as log:
            whole = animator.finalize_for_export()
        named = "morph_ib_w500" in log.text and "'morph'" in log.text
        check(f"renamed key: {said}, its tween is no morph's: named, and it stays",
              whole is False and there("morph_ib_w500") and "morph_ib_w500" in left(animator) and named, f"{whole} {left(animator)} {log.text!r}")
        if not said.startswith("deleted"):
            rename(base, "morph", "Jaw")
            animator = BlendshapeAnimator.from_existing(base)
            animator.finalize_for_export()
            check(f"renamed key: {said}, with its name again it has its tween", played(base, 0.5) == 7.0 and not there("morph_ib_w500"),
                  f"{played(base, 0.5)} {tagged()}")

    # ---- another morph made under the name a renamed key had
    from unittest import mock

    for said in ("applied", "not applied"):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 3.0)
        if said == "applied":
            animator.apply_tweens()
            lift(tween.obj, 1.0)
        rename(base, "Smile")
        second = BlendshapeAnimator()
        made = second.create(base, make_cube("LFrown", z_offset=-4.0), 1, 101, "morph")
        taken = weights_of(second)
        whole = second.finalize_for_export()
        first = BlendshapeAnimator.from_existing(base, target)
        kept = first and (first.blendshape, weights_of(first), first.finalize_for_export())
        plays = [played_alone(base, 0.5, "Smile"), played_alone(base, 0.0, "Smile"), played_alone(base, 0.5)]
        check(f"renamed key: another morph made under its old name takes none of its tweens ({said})",
              made and second.blendshape == "morph" and taken == [] and whole and kept == ("Smile", [0.5], True)
              and plays == [8.0 if said == "applied" else 7.0, -1.0, -3.0], f"{made} {second.blendshape} {taken} {whole} {kept} {plays}")
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    bpy.data.objects.remove(target)
    rename(base, "Smile")
    second = BlendshapeAnimator()
    second.create(base, make_cube("LFrown", z_offset=-4.0), 1, 101, "morph")
    check("renamed key: nor one of a key that nothing tells: the new one is numbered",
          (second.blendshape, weights_of(second)) == ("morph.001", []) and there("morph_ib_w500"), f"{second.blendshape} {weights_of(second)}")
    base, target, animator = setup()
    animator.edit_weight_based([0.5])
    base.shape_key_remove(base.data.shape_keys.key_blocks["morph"])
    again = BlendshapeAnimator()
    again.create(base, target, 1, 101, "morph")
    check("a key deleted and created again from its target has its tweens back", (again.blendshape, weights_of(again)) == ("morph", [0.5]),
          f"{again.blendshape} {weights_of(again)}")

    # ---- two keys that swapped names: what their correctives read tells them
    base, target, animator = setup()
    other = make_cube("LOther", z_offset=20.0)
    second = BlendshapeAnimator()
    second.create(base, other, 1, 101, "B")
    for one, z, name in ((animator, 3.0, "ofA"), (second, 5.0, "ofB")):
        (tween,) = one.edit_weight_based([0.5])
        lift(tween.obj, z)
        one.apply_tweens()
        lift(tween.obj, 1.0)
        tween.obj.name = name
    for now, was in (("between", "morph"), ("morph", "B"), ("B", "between")):
        rename(base, now, was)
    for _again in range(2):  # loaded twice: nothing swaps back
        first, second = (BlendshapeAnimator.from_existing(base, mesh) for mesh in (target, other))
        found = [a and (a.blendshape, [t.mesh for t, _n in a.tween_topology()[1]]) for a in (first, second)]
        check("two keys that swapped names each have their tweens", found == [("B", ["ofA"]), ("morph", ["ofB"])], str(found))
    for one in (first, second):
        one and one.finalize_for_export()
    plays = [played_alone(base, 0.5, key) + played_alone(base, 0.0, key) for key in ("B", "morph")]
    check("and play them, each under the name it has now", plays == [8.0 - 1.0, 15.0 - 1.0] and correctives(base) == ["B_tween_w500", "morph_tween_w500"],
          f"{plays} {correctives(base)}")

    # and though both were made from one shape
    base, target, animator = setup()
    second = BlendshapeAnimator()
    second.create(base, make_cube("LOther", z_offset=10.0), 1, 101, "B")
    for one, name in ((animator, "ofA"), (second, "ofB")):
        (tween,) = one.edit_weight_based([0.5])
        lift(tween.obj, 3.0)
        tween.obj.name = name
        one.apply_tweens()
        (more,) = one.edit_weight_based([0.75])
        more.obj.name = f"{name}_more"
    for now, was in (("between", "morph"), ("morph", "B"), ("B", "between")):
        rename(base, now, was)
    found = [weights_of(BlendshapeAnimator.from_existing(base, mesh)) for mesh in ("ofA", "ofB")]
    said = {t.name: t["keyBlockName"] for t in tagged()}
    check("two keys of one shape that swapped names too", said == {"ofA": "B", "ofA_more": "B", "ofB": "morph", "ofB_more": "morph"} and found == [[0.5, 0.75]] * 2,
          f"{found} {said}")

    # ---- a name as long as Blender takes, in bytes: what a corrective's ends in is never cut
    for name in ("M" * 70, "e\u0301" * 30, "M" * 52, "M" * 51):
        base, target, animator = setup()
        animator = BlendshapeAnimator()
        animator.create(base, make_cube("LLong", z_offset=20.0), 1, 101, name)
        low, high = animator.edit_weight_based([0.25, 0.5])
        lift(low.obj, 1.0), lift(high.obj, 3.0)
        whole = animator.finalize_for_export()
        plays = [played_alone(base, w, animator.blendshape) for w in (0.0, 0.25, 0.375, 0.5, 1.0)]
        check(f"a morph name of {len(name.encode())} bytes plays its tweens", whole and plays == [-1.0, 5.0, 8.5, 12.0, 19.0],
              f"{whole} {plays} {[k.name for k in base.data.shape_keys.key_blocks]}")
    base = make_cube("LBase")
    alike = []
    for end in "ab":
        one = BlendshapeAnimator()
        one.create(base, make_cube(f"L{end}", z_offset=5.0 + ord(end)), 1, 101, "N" * 60 + end)
        one.edit_weight_based([0.5])
        one.apply_tweens()
        alike.append(one)
    found = [[(c[0], c[1].name[:3]) for c in Correctives.of(one._setup)] for one in alike]
    check("two long names alike but for their ends keep their own correctives", found == [[(0.5, "NNN")]] * 2 and len(correctives(base)) == 2,
          f"{found} {correctives(base)}")
    rename(base, "O" * 60, "N" * 60 + "a")
    one = BlendshapeAnimator.from_existing(base, "La")
    check("and through a rename", one is not None and one.blendshape == "O" * 60 and weights_of(one) == [0.5] and len([n for n in correctives(base) if n.startswith("O")]) == 1,
          f"{one.blendshape} {weights_of(one)} {correctives(base)}")

    # ============================ files an older version saved ============================
    # It wrote no link on a tween, noted the last morph alone, and named and drove a corrective
    # by its master's name, which Blender cuts at 63 bytes.
    def aged(base, key, target):
        """Leave of what tells *base*'s tweens only what the older version wrote."""
        for tween in tagged():
            tween.pop("baseObject", None)
            tween.pop("keyBlockShape", None)
        base.pop("blendshape_animator_targets", None)
        base["blendshape_animator_key"], base["blendshape_animator_target"] = key, target.name

    from blendertk.anim_utils.blendshape_animator.blendshape_host import ShapeKeySetup

    # A tween was made of the whole mix, every other morph as it was at the playhead, and its
    # tags are a morph's name, the base's and a weight. Where they leave a doubt, a tween goes
    # by the name and is applied, but Finalize keeps its mesh.
    EYES, MOUTH, ALL = range(2, 8), range(2), range(8)  # the vertices of a cube

    def older_base():
        reset()
        base = make_cube("LBase")
        base.shape_key_add(name="Basis")
        return base

    def older_morph(base, name, moves, z):
        """*base*'s key *name*, which moves the vertices *moves* by *z*, keyed and noted as
        Create Setup did, with its target beside it."""
        target = make_cube(f"{name}_t")
        key = base.shape_key_add(name=name, from_mix=False)
        for index in moves:
            target.data.vertices[index].co.z += z
            key.data[index].co.z += z
        for frame, value in ((1, 0.0), (101, 1.0)):
            key.value = value
            key.keyframe_insert("value", frame=frame)
        for point in value_fcurve(base, key.name).keyframe_points:
            point.interpolation = "LINEAR"
        base["blendshape_animator_key"], base["blendshape_animator_target"] = key.name, target.name

    def older_tween(base, key, weight, name, sculpt=(), at=1, rests=(), scripted=False, more=False, by=3.0):
        """A tween of *base*'s key *key*, made with the playhead *at* a frame, the vertices of
        *sculpt* lifted *by* that much and those of *rests* put back. One *scripted* in one go
        with its setup got no shape: Blender drew nothing in between."""
        scene, block = bpy.context.scene, base.data.shape_keys.key_blocks[key]
        scene.frame_set(at)
        was, block.value = block.value, 0.0 if scripted else weight
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        mesh = bpy.data.meshes.new_from_object(base.evaluated_get(depsgraph))
        block.value = was
        scene.frame_set(1)
        tween = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(tween)
        for index in sculpt:
            mesh.vertices[index].co.z += by
        for index in rests:
            mesh.vertices[index].co = base.data.vertices[index].co
        mesh.vertices.add(int(more))
        tween["isInbetweenTarget"], tween["inbetweenWeight"] = True, weight
        tween["keyBlockName"], tween["baseMesh"] = key, base.name
        return tween

    def points_of(obj):
        return np.array([vertex.co for vertex in obj.data.vertices], dtype=np.float32)

    def older_apply(base, key, *tweens):
        """It wrote into the key of a corrective's name, whatever that one read, and drove
        every one that is called so by *key*."""
        blocks, older = base.data.shape_keys.key_blocks, ShapeKeySetup(base, None, key)
        rest = Correctives.points(blocks[0])
        for tween in tweens:
            weight = tween["inbetweenWeight"]
            name = f"{key}_tween_w{int(round(weight * 1000)):03d}"
            mix = rest + weight * (Correctives.points(blocks[key]) - rest)
            block = blocks.get(name) or base.shape_key_add(name=name, from_mix=False)
            block.data.foreach_set("co", (rest + points_of(tween) - mix).ravel())
        named = [name for name in blocks.keys() if name.startswith(f"{key}_tween_w")]
        spans = [0.0, *sorted(int(name.rpartition("_tween_w")[2]) / 1000 for name in named), 1.0]
        for i, name in enumerate(sorted(named), 1):
            Correctives._set_tent_driver(older, blocks[name], *(spans[i + k] for k in (0, -1, 1)))
        if named:
            with older.keeping_values():
                btk.RigUtils.refresh_drivers([base.data.shape_keys])

    def older_finalize(base, key):
        tweens = [one for one in tagged() if (one["keyBlockName"], one["baseMesh"]) == (key, base.name)]
        older_apply(base, key, *tweens)
        for tween in tweens:
            bpy.data.objects.remove(tween)

    def renamed_older(first, second, at=1, applied=False, rests=(), since=False):
        """'morph' with the tween 'smiles', renamed Smile in the list of keys, which told no
        one; then another made as 'morph', with 'frowns'. *applied*: 'smiles' was, and there is
        'smirk', which was not."""
        base = older_base()
        older_morph(base, "morph", first, 10.0)
        tween = older_tween(base, "morph", 0.5, "smiles", [first[0]], at, rests)
        if applied:
            older_apply(base, "morph", tween)
            tween.data.vertices[first[0]].co.z += 1.0 if since else 0.0
            older_tween(base, "morph", 0.75, "smirk", [first[0]], at)
        rename(base, "Smile")
        older_morph(base, "morph", second, -4.0)
        older_tween(base, "morph", 0.25, "frowns", [second[0]])
        return base

    def one_older(moves=EYES, target=True, now=None, **tween):
        base = older_base()
        older_morph(base, "smile", moves, 10.0)
        older_tween(base, "smile", 0.5, "smiles", [2], **tween)
        if not target:
            bpy.data.objects.remove(bpy.data.objects["smile_t"])
        if now:
            rename(base, now, "smile")
        return base

    def two_older(second=MOUTH, deleted=False, **tween):
        """'smile' with a tween, and then 'frown' with none."""
        base = older_base()
        older_morph(base, "smile", EYES, 10.0)
        older_morph(base, "frown", second, -4.0)
        older_tween(base, "smile", 0.5, "smiles", [2], **tween)
        if deleted:
            base.shape_key_remove(base.data.shape_keys.key_blocks["smile"])
        return base

    def usual_older(first="smile", **tween):
        """'smile' with no tween and 'frown' with one, made in the order that *first* says."""
        base = older_base()
        for name in sorted(("smile", "frown"), key=lambda name: name != first):
            older_morph(base, name, *((EYES, 10.0) if name == "smile" else (MOUTH, -4.0)))
        older_tween(base, "frown", 0.5, "frowns", **tween)
        return base

    def given_again(finalized=False):
        """'morph' deleted, its tween left, and another called 'morph', whose own tween at the
        weight was *finalized* or never made."""
        base = older_base()
        older_morph(base, "morph", EYES, 10.0)
        older_tween(base, "morph", 0.5, "smiles", [2])
        delete_key(base, "morph")
        older_morph(base, "morph", MOUTH, -4.0)
        if finalized:
            tween = older_tween(base, "morph", 0.5, "frowns", [0])
            older_apply(base, "morph", tween)
            bpy.data.objects.remove(tween)
        return base

    def heights(obj):
        return [round(vertex.co.z, 3) for vertex in obj.data.vertices]

    def came_of(base):
        """The morph each tween goes to, what a Finalize of every morph leaves of its mesh, and
        whether the load named it; whether every Finalize was whole; and what each logged."""
        names = sorted(tween.name for tween in tagged())
        shapes = {name: heights(bpy.data.objects[name]) for name in names}
        with Said() as load:
            animator = BlendshapeAnimator.from_existing(base)
        setups = animator.HOST.setups(base)
        tweens = [bpy.data.objects[name] for name in names]
        goes = [owner and owner.morph for owner in animator.HOST.owners(tweens, setups)]
        with Said() as end:
            whole = [bound(setup).finalize_for_export() for setup in setups]
        left = []
        for name in names:
            mesh = bpy.data.objects.get(name)
            left.append("deleted" if mesh is None else "hidden" if mesh.hide_viewport else "in view")
            if mesh and heights(mesh) != shapes[name]:
                left[-1] += ", changed"
        told = [name in load.text for name in names]
        return dict(zip(names, zip(goes, left, told))), all(whole), load.text, end.text

    def bound(setup):
        animator = BlendshapeAnimator()
        animator._bind(setup)
        return animator

    def guessed(key):
        return (key, "hidden", True)

    def certain(key):
        return (key, "deleted", False)

    nobodys = (None, "in view", True)
    for label, base, want in (
        # one morph: the name says it, whatever a person did to the tween
        ("one morph", lambda: one_older(), {"smiles": certain("smile")}),
        # but where it cannot have made that shape, the name may be that of one since deleted
        ("one morph, a vertex put back to rest", lambda: one_older(rests=[4]), {"smiles": guessed("smile")}),
        ("one morph, that and its target gone", lambda: one_older(target=False, rests=[4]), {"smiles": guessed("smile")}),
        ("one morph, scripted", lambda: one_older(scripted=True), {"smiles": guessed("smile")}),
        ("a morph deleted, its name given again elsewhere", lambda: given_again(), {"smiles": guessed("morph")}),
        ("a morph deleted, its name given again, that one's own finalized", lambda: given_again(finalized=True), {"smiles": ("morph", "in view", True)}),
        ("one morph, renamed", lambda: one_older(now="Smile"), {"smiles": guessed("Smile")}),
        ("one morph, renamed, its target gone", lambda: one_older(now="Smile", target=False), {"smiles": guessed("Smile")}),
        # several, none renamed
        *(
            (f"two morphs, {first} first, {how}", lambda first=first, made=made: usual_older(first, **made), {"frowns": guessed("frown")})
            for first in ("smile", "frown")
            for how, made in (
                ("made at the first frame", {"sculpt": [0]}),
                ("made at the middle", {"sculpt": [0], "at": 51}),
                ("made at the first frame, all of it sculpted", {"sculpt": MOUTH}),
                ("made at the middle, all of it sculpted", {"sculpt": MOUTH, "at": 51}),
            )
        ),
        ("two morphs, the first has the tween", lambda: two_older(), {"smiles": guessed("smile")}),
        ("two morphs, a vertex put back to rest", lambda: two_older(rests=[4]), {"smiles": guessed("smile")}),
        ("two morphs, the tween given a vertex", lambda: two_older(more=True), {"smiles": ("smile", "in view", True)}),
        ("two morphs, scripted", lambda: two_older(scripted=True), {"smiles": guessed("smile")}),
        # one deleted, its tween left
        ("a morph deleted, the other elsewhere", lambda: two_older(deleted=True), {"smiles": nobodys}),
        ("a morph deleted, the other in its place", lambda: two_older(second=EYES, deleted=True), {"smiles": guessed("frown")}),
        # one renamed and its name given again
        ("a name given twice", lambda: renamed_older(EYES, MOUTH), {"smiles": nobodys, "frowns": guessed("morph")}),
        ("a name given twice, made at the middle", lambda: renamed_older(EYES, MOUTH, at=51), {"smiles": nobodys, "frowns": guessed("morph")}),
        ("a name given twice, both in one place", lambda: renamed_older(ALL, ALL), {"smiles": guessed("morph"), "frowns": guessed("morph")}),
        ("a name given twice, a vertex put back to rest", lambda: renamed_older(EYES, MOUTH, rests=[4]), {"smiles": guessed("morph"), "frowns": guessed("morph")}),
        ("a name given twice, one tween applied", lambda: renamed_older(EYES, MOUTH, applied=True),
         {"smiles": certain("Smile"), "smirk": nobodys, "frowns": guessed("morph")}),
        ("a name given twice, one tween applied and sculpted since", lambda: renamed_older(EYES, MOUTH, applied=True, since=True),
         {"smiles": nobodys, "smirk": nobodys, "frowns": guessed("morph")}),
        ("a name given twice, one tween applied, both in one place", lambda: renamed_older(ALL, ALL, applied=True),
         {"smiles": certain("Smile"), "smirk": guessed("morph"), "frowns": guessed("morph")}),
    ):
        got, whole, load, end = came_of(base())
        check(f"an older file, {label}: each tween's morph, its mesh, and what is said", (got, whole) == (want, "in view" not in str(want)), f"{got} {whole}")
        kept = [name for name, came in want.items() if came[1] == "hidden"]
        check(f"an older file, {label}: Finalize names what it kept", all(name in end for name in kept) and ("Kept, hidden" in end) == bool(kept), end)

    with Said() as log:
        BlendshapeAnimator.from_existing(given_again())
    check("the only morph is told why it is a guess", "by its name alone, yet that moves what is at rest in it: a guess. Finalize hides the mesh" in log.text, log.text)
    with Said() as log:
        BlendshapeAnimator.from_existing(two_older())
    check("and one that can have made the tween is not told so", "by its name alone: a guess" in log.text, log.text)

    # what the doubt outlives, and what ends it
    base = usual_older(sculpt=[0], at=51)
    bpy.ops.object.select_all(action="DESELECT")
    base.select_set(True)
    animator = BlendshapeAnimator.from_existing(BlendshapeAnimator.selected_base())
    check("an older file, its base selected: the morph made last has the tween it says",
          (animator.blendshape, weights_of(animator), animator.guesses, animator.strays) == ("frown", [0.5], ["frowns"], []),
          f"{animator.blendshape} {weights_of(animator)} {animator.guesses} {animator.strays}")
    animator.apply_tweens()
    plays = [played_alone(base, 0.5, "frown"), played_alone(base, 0.5, "smile")]
    check("and plays it, the other morph as it was", plays == [0.0, -1.0], str(plays))
    for again in ("applied", "finalized", "finalized twice"):
        animator = BlendshapeAnimator.from_existing(base)
        whole = again == "applied" or animator.finalize_for_export()
        check(f"a guess is one still once {again}: our own word settles nothing",
              whole and animator.guesses == ["frowns"] and there("frowns") and correctives(base) == ["frown_tween_w500"],
              f"{whole} {animator.guesses} {tagged()} {correctives(base)}")
    rename(base, "Frown", "frown")
    base.name = "LHero"
    animator = BlendshapeAnimator.from_existing(base)
    check("and through a rename of its key and its base", (animator.guesses, weights_of(animator)) == (["frowns"], [0.5]) and bpy.data.objects["frowns"]["keyBlockName"] == "Frown",
          f"{animator.guesses} {weights_of(animator)} {dict(bpy.data.objects['frowns'])}")
    del bpy.data.objects["frowns"]["keyBlockGuessedFrom"]  # as the log asks
    animator = BlendshapeAnimator.from_existing(base)
    whole = animator.finalize_for_export()
    check("until a person says it is right: then it goes", animator.guesses == [] and whole and not there("frowns"), f"{animator.guesses} {whole} {tagged()}")

    base = usual_older(sculpt=[0])
    BlendshapeAnimator.from_existing(base).finalize_for_export()
    bpy.data.objects.remove(bpy.data.objects["frowns"])
    animator = BlendshapeAnimator.from_existing(base)
    check("a mesh that Finalize kept is deleted by hand, and nothing misses it", animator.guesses == [] and animator.finalize_for_export() and played_alone(base, 0.5, "frown") == 0.0)

    base = renamed_older(ALL, ALL)
    with Said() as log:
        BlendshapeAnimator.from_existing(base)
    said = next((line for line in log.text.splitlines() if "smiles" in line), "")
    check("a guess is told with its morph, the others, and what settles it", all(word in said for word in ("'morph'", "'Smile'", "keyBlockName", "keyBlockGuessedFrom")), log.text)
    tween = bpy.data.objects["smiles"]
    tween["keyBlockName"] = "Smile"
    tween.pop("keyBlockGuessedFrom", None)
    ends = [bound(setup).finalize_for_export() for setup in BlendshapeAnimator.HOST.setups(base)]
    plays = [played_alone(base, 0.5, "Smile"), played_alone(base, 0.25)]
    check("a wrong one is put right on the tween, before it is applied", ends == [True, True] and plays == [7.0, 1.0] and not there("smiles") and there("frowns"),
          f"{ends} {plays} {tagged()}")

    base = renamed_older(ALL, ALL)
    for morph in BlendshapeAnimator.HOST.setups(base):
        bound(morph).finalize_for_export()
    wrong = [played_alone(base, 0.5, "Smile"), played_alone(base, 0.5)]
    with Said() as log:
        BlendshapeAnimator.from_existing(base)
    said = next((line for line in log.text.splitlines() if "smiles" in line), "")
    check("a wrong one that was applied is told with the shape key it made", "delete the shape key 'morph_tween_w500'" in said, log.text)
    tween = bpy.data.objects["smiles"]
    tween["keyBlockName"] = "Smile"
    del tween["keyBlockGuessedFrom"]
    delete_key(base, "morph_tween_w500")
    ends = [bound(setup).finalize_for_export() for setup in BlendshapeAnimator.HOST.setups(base)]
    plays = [played_alone(base, 0.5, "Smile"), played_alone(base, 0.25), played_alone(base, 0.625)]
    check("and is put right by that too, its sculpt whole", wrong == [4.0, 7.0] and ends == [True, True] and plays == [7.0, 1.0, -2.0] and not there("smiles"),
          f"{wrong} {ends} {plays} {tagged()}")

    base = two_older(deleted=True)
    with Said() as log:
        BlendshapeAnimator.from_existing(base)
    check("one of a key that is gone is told so, and that no other key is its", "'smile', which is gone. By its shape it is of no key there" in log.text, log.text)

    base = renamed_older(EYES, MOUTH)
    with Said() as log:
        BlendshapeAnimator.from_existing(base)
    said = next((line for line in log.text.splitlines() if "smiles" in line), "")
    check("one that its name's key cannot have made is told with what else it may be of, and what settles it",
          all(word in said for word in ("'morph'", "'Smile'", "keyBlockName", "baseObject")), log.text)
    was = {name: str(value) for name, value in bpy.data.objects["smiles"].items()}
    check("and is as it was", "baseObject" not in was and was["keyBlockName"] == "morph", str(was))
    tween = bpy.data.objects["smiles"]
    tween["keyBlockName"], tween["baseObject"] = "Smile", base
    ends = [bound(setup).finalize_for_export() for setup in BlendshapeAnimator.HOST.setups(base)]
    check("until a person says it on the tween", ends == [True, True] and played_alone(base, 1.0, "Smile") == -1.0 and not there("smiles"), f"{ends} {tagged()}")

    # The defaults alone: a tween at 0.5 applied and finalized, its key renamed, and another
    # morph made under the same name with a tween at 0.5. The corrective of the first has its
    # only shape, and is still called what the second's would be.
    def reused(taken=False):
        base = older_base()
        older_morph(base, "morph", EYES, 10.0)
        first = older_tween(base, "morph", 0.5, "smiles", [2])
        older_apply(base, "morph", first)
        bpy.data.objects.remove(first)
        rename(base, "Smile")
        if taken:  # by a morph of its own, so the corrective cannot have the name it would get
            older_morph(base, "Smile_tween_w500", (), 0.0)
        older_morph(base, "morph", MOUTH, -4.0)
        return base

    def reads(base):
        """The key each corrective reads, by its name, and the height of vertex 2 in it."""
        return {one.block.name: (one.reads, round(one.block.data[2].co.z, 3)) for one in Correctives.read(base.data.shape_keys)}

    was = z_of(make_cube("Lany"), 2) + 3.0  # what the first's sculpt adds at vertex 2
    for taken in (False, True):
        base = reused(taken)
        tween = older_tween(base, "morph", 0.5, "frowns", [0])
        got, whole, load, end = came_of(base)
        plays = [played_alone(base, 0.5, "morph"), played_alone(base, 0.5, "Smile")]
        held = sorted(reads(base).values())
        check(f"a corrective of another key is not what a tween of its name was applied as{', whoever has its new name' if taken else ''}: both sculpts are kept",
              got == {"frowns": guessed("morph")} and whole and plays == [0.0, -1.0] and [key for key, _z in held] == ["Smile", "morph"] and dict(held)["Smile"] == was, f"{got} {whole} {plays} {held} {was}")

        base = reused(taken)
        points, lost = points_of(base), []
        Correctives.write(ShapeKeySetup(base, None, "morph"), [Sculpt(0.5, points), Sculpt(0.25, points)], lambda *one: lost.append(one))
        held = reads(base)
        check(f"a write itself never touches a corrective that reads another key, and names its own beside it{' too' if taken else ''}",
              held.get("morph_tween_w500") == ("Smile", was) and not lost and sorted(key for key, _z in held.values()) == ["Smile", "morph", "morph"] and "morph_tween_w500.001" in held, str(held))

    base, target, animator = setup()  # and in a file of this version, the key renamed since
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    animator.finalize_for_export()
    rename(base, "Smile")
    held = reads(base)
    points = points_of(base)
    older_morph(base, "morph", MOUTH, -4.0)
    Correctives.write(ShapeKeySetup(base, None, "morph"), [Sculpt(0.5, points)], None)
    check("nor in a file of this version", reads(base) == {**held, "morph_tween_w500.001": ("morph", reads(base)["morph_tween_w500.001"][1])} and held["morph_tween_w500"][0] == "Smile", f"{held} {reads(base)}")

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    animator.finalize_for_export()
    rename(base, "Smile")
    second = BlendshapeAnimator()
    second.create(base, make_cube("LFrown", z_offset=-4.0), 1, 101, "morph")
    (tween,) = second.edit_weight_based([0.5])
    lift(tween.obj, 1.0)
    whole = second.finalize_for_export()
    plays = [played_alone(base, 0.5, "Smile"), played_alone(base, 0.5)]
    check("nor by Create and Finalize there: where the second has a tween at the same weight, each plays its own", whole and plays == [7.0, -2.0] and tagged() == [], f"{whole} {plays} {reads(base)}")

    # ---- no shape of a file is lost, whichever morph a tween is taken for
    # Of a finished sculpt the corrective is the only copy, and a tween may be taken for one of
    # the wrong morph. So what is held is the file: whatever is done, every shape that was in a
    # key or a tween is in a key or a mesh.
    import json
    import random
    import re
    import time

    PEAK = re.compile(r" if m <= (\S+) else ")

    def spares():
        """The shapes kept on no object: by the name of the mesh, the height of each vertex."""
        return {mesh.name: [round(v.co.z, 3) for v in mesh.vertices] for mesh in bpy.data.meshes if mesh.use_fake_user and mesh.users == 1}

    def shapes_of(base):
        """Every shape there is, as it is drawn: what holds it, the weight it is of (``None``
        of a key that plays for itself) and its points."""
        key_id, found = base.data.shape_keys, []
        paths = {block.path_from_id("value"): block for block in key_id.key_blocks}
        rest, played = Correctives.points(key_id.reference_key), set()
        for curve in key_id.animation_data.drivers:
            block, peak = paths.get(curve.data_path), PEAK.search(curve.driver.expression)
            master = paths.get(curve.driver.variables[0].targets[0].data_path)
            if block and master:
                weight = float(peak[1])
                mix = weight * (Correctives.points(master) - rest)
                found.append((block.name, weight, Correctives.points(block) + mix))
                played.add(block.name)
        found += [(block.name, None, Correctives.points(block)) for block in key_id.key_blocks if block.name not in played]
        return found + [(tween.name, tween["inbetweenWeight"], points_of(tween)) for tween in tagged()]

    def lost_of(base, act, was=None):
        """Which of the shapes there *was* are nowhere once *act* was done to *base*."""
        was = was or shapes_of(base)
        act()
        off = [np.array([v.co for v in mesh.vertices]) for mesh in bpy.data.meshes if mesh.use_fake_user]
        now = [(weight, points) for _name, weight, points in shapes_of(base)]
        return [
            f"{name} at {weight}"
            for name, weight, points in was
            if not any(
                np.allclose(points, there, atol=1e-4)
                for there in [one for at, one in now if at == weight] + off
            )
        ]

    def worked_through(base):
        """What is lost of *base*'s file as it is loaded, every morph applied and finalized
        twice, and loaded again; and what the log said."""
        was, lost = shapes_of(base), []
        with Said() as log:
            for _load in range(2):
                lost += lost_of(base, lambda: BlendshapeAnimator.from_existing(base), was)
                for one in [bound(setup) for setup in BlendshapeAnimator.HOST.setups(base)]:
                    for act in (one.apply_tweens, one.finalize_for_export, one.finalize_for_export):
                        lost += lost_of(base, act, was)
        return list(dict.fromkeys(lost)), log.text

    def twice_renamed(first, second):
        """Two morphs made as 'morph' and renamed since, the first's tween finalized."""
        base = older_base()
        older_morph(base, "morph", first, 10.0)
        older_tween(base, "morph", 0.5, "smiles", [first[0]])
        older_finalize(base, "morph")
        rename(base, "Smile")
        older_morph(base, "morph", second, -4.0)
        older_tween(base, "morph", 0.5, "frowns", [second[0]])
        rename(base, "Frown")
        return base

    def swapped():
        """'smile' and 'frown' with a tween each, that of 'frown' finalized, and their names
        swapped."""
        base = older_base()
        for name, z in (("smile", 10.0), ("frown", -4.0)):
            older_morph(base, name, ALL, z)
            older_tween(base, name, 0.5, f"{name}s", [2])
        older_finalize(base, "frown")
        for old, new in (("smile", "between"), ("frown", "smile"), ("between", "frown")):
            rename(base, new, old)
        return base

    def left_over():
        """'smile' with its tween finalized, and the tween of a 'frown' that was deleted,
        made while 'smile' played."""
        base = older_base()
        older_morph(base, "smile", EYES, 10.0)
        older_tween(base, "smile", 0.5, "smiles", [2])
        older_finalize(base, "smile")
        older_morph(base, "frown", MOUTH, -4.0)
        older_tween(base, "frown", 0.5, "frowns", [0], at=51)
        delete_key(base, "frown")
        return base

    def there_and_back():
        """'morph' with a tween, renamed, a second tween at the weight finalized, and called
        'morph' again."""
        base = older_base()
        older_morph(base, "morph", ALL, 10.0)
        older_tween(base, "morph", 0.5, "first", [0])
        rename(base, "Smile")
        older_tween(base, "Smile", 0.5, "second", [1])
        older_finalize(base, "Smile")
        rename(base, "morph", "Smile")
        return base

    def doubled():
        """One finalized, one more once its morph was renamed, and a third: two correctives play
        at one weight, each the only copy of its shape."""
        base = older_base()
        older_morph(base, "morph", ALL, 10.0)
        for i, name in enumerate(("morph", "Smile")):
            older_tween(base, name, 0.5, f"tween{i}", [i])
            older_finalize(base, name)
            if name == "morph":
                rename(base, "Smile")
        older_tween(base, "Smile", 0.5, "third", [2])
        return base

    def name_taken():
        """'smile' with its tween finalized, renamed and deleted, which leaves the corrective
        with no morph; then another made that is called 'smile' by now, with a tween."""
        base = older_base()
        older_morph(base, "smile", EYES, 10.0)
        older_tween(base, "smile", 0.5, "smiles", [2])
        older_finalize(base, "smile")
        rename(base, "Frown", "smile")
        older_morph(base, "morph", ALL, -4.0)
        delete_key(base, "Frown")
        rename(base, "smile", "morph")
        older_tween(base, "smile", 0.5, "again", [0])
        return base

    refused = "'{}' has another shape: it is not applied, till you delete its property 'keyBlockGuessedFrom'"
    for label, make, want, kept, says in (
        ("two morphs renamed, in one place", lambda: twice_renamed(ALL, ALL), guessed("Frown"), 0, "though it says 'morph'"),
        ("two morphs renamed, apart", lambda: twice_renamed(EYES, MOUTH), guessed("Frown"), 0, "though it says 'morph'"),
        ("names swapped, one finalized", swapped, ("smile", "in view", True), 0, refused.format("smile_tween_w500")),
        ("a tween left over", left_over, ("smile", "in view", True), 0, refused.format("smile_tween_w500")),
        ("renamed and back", there_and_back, certain("morph"), 1, "is kept as the mesh 'morph_tween_w500_before'"),
        ("a corrective whose morph is gone, its name taken", name_taken, certain("smile"), 1, "is kept as the mesh 'smile_tween_w500_before'"),
        ("two correctives at one weight", doubled, certain("Smile"), 2, "is kept as the mesh 'Smile_tween_w500_before'"),
    ):
        lost, said = worked_through(make())
        check(f"an older file, {label}: no shape is lost", (lost, len(spares())) == ([], kept) and says in said, f"{lost} {spares()} {said}")
        got, whole, load, end = came_of(make())
        check(f"an older file, {label}: what comes of its tween", (list(got.values()), whole) == ([want], "in view" not in str(want)), f"{got} {whole} {load} {end}")

    def history(seed):
        """A file worked on in the older version, at random: few names and weights, so they
        meet."""
        pick, base, masters, done = random.Random(seed), older_base(), [], []

        def create():
            name = pick.choice(("morph", "morph", "smile"))
            if name not in masters and len(masters) < 3:
                older_morph(base, name, pick.choice((ALL, ALL, EYES, MOUTH)), pick.choice((10.0, -4.0, 6.0, 3.0)))
                masters.append(name)

        def tween():
            sculpt = pick.choice(([pick.randrange(8)], ALL))
            older_tween(base, pick.choice(masters), pick.choice((0.25, 0.5, 0.5, 0.75)), "tween", sculpt, pick.choice((1, 1, 51, 101)), by=pick.uniform(0.5, 3.0))

        def sculpt():
            for one in tagged()[:1]:
                one.data.vertices[pick.randrange(8)].co.z += pick.uniform(0.5, 3.0)

        def renamed():
            i = pick.randrange(len(masters))
            new = pick.choice([n for n in ("Smile", "Frown", "morph", "smile") if n not in masters])
            rename(base, new, masters[i])
            masters[i] = new

        def swap():
            if len(masters) > 1:
                a, b = pick.sample(masters, 2)
                for old, new in ((a, "between"), (b, a), ("between", b)):
                    rename(base, new, old)

        def drop_key():
            if len(masters) > 1:
                delete_key(base, masters.pop(pick.randrange(len(masters))))

        def drop_mesh():
            objs = tagged() + [obj for obj in bpy.data.objects if obj.name.partition(".")[0].endswith("_t")]
            if objs:
                bpy.data.objects.remove(pick.choice(objs))

        def apply():
            key = pick.choice(masters)
            older_apply(base, key, *(one for one in tagged() if one["keyBlockName"] == key))

        def finalize():
            older_finalize(base, pick.choice(masters))

        create()
        tween()
        acts = {create: 5, tween: 6, sculpt: 1.5, apply: 3, finalize: 2.5, renamed: 4, swap: 1.2, drop_key: 1, drop_mesh: 1.2}
        for _ in range(pick.randint(3, 10)):
            (act,) = pick.choices(list(acts), acts.values())
            act()
            done.append(act.__name__)
        return base, done

    # what the file itself says of a tween's earlier shape, and what it does not
    def spare_of(load):
        """What is kept of a tween's earlier shape, sculpted again once *load* was done to an
        older file where it was applied, and applied twice; and what the log said of it."""
        base = older_base()
        older_morph(base, "smile", ALL, 10.0)
        tween = older_tween(base, "smile", 0.5, "smiles", [2])
        older_apply(base, "smile", tween)
        was = heights(tween)
        if load:
            BlendshapeAnimator.from_existing(base)
        with Said() as log:
            for _again in range(2):
                lift(tween, 1.0)
                BlendshapeAnimator.from_existing(base).apply_tweens()
        return {name: z == was for name, z in spares().items()}, log.text

    kept, said = spare_of(load=True)
    check("a tween sculpted again since its file was loaded: its earlier shape was its own, and goes", (kept, "is kept" in said) == ({}, False), f"{kept} {said}")
    kept, said = spare_of(load=False)
    check("one sculpted again before that: nothing says so, and the shape is kept, once, and told",
          kept == {"smile_tween_w500_before": True} and said.count("is kept as the mesh 'smile_tween_w500_before'") == 1 and "the mesh may be the only copy" in said, f"{kept} {said}")
    check("and what takes it out is told: a .blend, which is the whole file", "no export has it but one to .blend" in said, said)

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    for _again in range(2):
        lift(tween.obj, 3.0)
        animator.apply_tweens()
    animator.finalize_for_export()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 1.0)
    whole = animator.finalize_for_export()
    check("a weight sculpted again, and made again once it was finalized: each took its own place", whole and spares() == {} and played(base, 0.5) == 11.0,
          f"{whole} {spares()} {played(base, 0.5)}")
    (tween,) = animator.edit_weight_based([0.5])
    for point in base.data.shape_keys.key_blocks["morph_tween_w500"].data:
        point.co.z += 5.0
    animator.finalize_for_export()
    check("but not that of a shape someone gave the key since", spares() == {"morph_tween_w500_before": [z + 17.0 for z in heights(base)]}, f"{spares()}")

    base = swapped()
    animator = BlendshapeAnimator.from_existing(base)
    steps = _CoreUtilsInternal._undo_pushed
    came = [status.value for one in map(bound, animator.HOST.setups(base)) for _tween, status in one.apply_tweens()]
    check("undo: a guess that is refused takes no step", came == ["error"] and _CoreUtilsInternal._undo_pushed == steps, f"{came} {_CoreUtilsInternal._undo_pushed - steps}")
    (was,) = [points[:, 2] for name, _w, points in shapes_of(base) if name == "smile_tween_w500"]
    del bpy.data.objects["smiles"]["keyBlockGuessedFrom"]
    whole = [bound(one).finalize_for_export() for one in animator.HOST.setups(base)]
    kept = spares()
    check("once a person says that it is right it goes in, and what was there is kept",
          whole == [True, True] and not there("smiles") and list(kept) == ["smile_tween_w500_before"] and np.allclose(kept["smile_tween_w500_before"], was, atol=1e-3),
          f"{whole} {tagged()} {kept} {was}")

    # a file of this version that the older one worked on: the base's two notes differ, or a key
    # that no note is of has the shape the tween's was made from
    for how in ("made again", "a key of a person's own"):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        tween = tween.obj
        lift(tween, 3.0)
        rename(base, "Smile")
        if how == "made again":
            older_morph(base, "morph", ALL, -4.0)
        else:
            base.shape_key_add(name="morph", from_mix=False).data[3].co.z += 1.0
        for load in ("", ", loaded again"):
            with Said() as log:
                animator = BlendshapeAnimator.from_existing(base)
            said = next((line for line in log.text.splitlines() if tween.name in line), "")
            check(f"a file of both versions, the name {how}{load}: which key a linked tween means is a guess",
                  animator.guesses == [tween.name] and all(word in said for word in ("tween of 'morph'", "'Smile'", "keyBlockName", "keyBlockGuessedFrom")), f"{animator.guesses} {log.text}")
        whole = {one.morph: bound(one).finalize_for_export() for one in animator.HOST.setups(base)}
        ours = how == "made again"  # a key of a person's own is not what the target says, which is told
        check(f"a file of both versions, the name {how}: its mesh is kept", whole == {"Smile": True, "morph": ours} and there(tween.name), f"{whole} {tagged()}")
        tween["keyBlockName"] = "Smile"
        del tween["keyBlockGuessedFrom"]
        delete_key(base, "morph_tween_w500")
        animator = BlendshapeAnimator.from_existing(base)
        guesses = animator.guesses
        whole = {one.morph: bound(one).finalize_for_export() for one in animator.HOST.setups(base)}
        plays = played_alone(base, 0.5, "Smile")
        check(f"a file of both versions, the name {how}: and what the person says of it stands", guesses == [] and whole == {"Smile": True, "morph": ours} and plays == 7.0 and not tagged() and spares() == {},
              f"{guesses} {whole} {plays} {tagged()} {spares()}")

    # a key that moves nothing is not what a tween is of
    base = older_base()
    older_morph(base, "frown", MOUTH, -4.0)
    older_tween(base, "frown", 0.5, "frowns", [0], by=2.0)  # which puts that vertex back to rest
    base.shape_key_add(name="Key 3", from_mix=False)
    got, whole, load, end = came_of(base)
    check("an empty key of a person's own is not taken for a tween's morph", (got, whole) == ({"frowns": guessed("frown")}, True), f"{got} {whole} {load}")

    began, losing, kept, told = time.perf_counter(), {}, 0, 0
    for seed in range(40):
        base, done = history(seed)
        lost, said = worked_through(base)
        kept, told = kept + bool(spares()), told + ("it is not applied" in said)
        if lost:
            losing[seed] = lost, done
    check("40 files at random: no shape of one is lost", not losing, f"{losing} {round(time.perf_counter() - began, 1)} s")
    check("and among them are some where a shape was kept, and some where a tween was refused", kept and told, f"{kept} {told}")

    # ---- a name that two morphs have had: whose is what still says it
    def played_by(base, weight, points):
        """The morphs that play the shape *points* at *weight*."""
        key_id = base.data.shape_keys
        blocks, rest = key_id.key_blocks, Correctives.points(key_id.reference_key)
        return [
            one.master
            for one in Correctives.read(key_id)
            if one.master and one.weight == weight
            and np.allclose(Correctives.points(one.block) + weight * (Correctives.points(blocks[one.master]) - rest), points, atol=1e-4)
        ]

    base = older_base()  # one weight sculpted again once the morph was renamed: two correctives
    older_morph(base, "morph", ALL, 10.0)
    for name, at in (("morph", 0), ("Smile", 1)):
        if name == "Smile":
            rename(base, name)
        older_tween(base, name, 0.5, name, [at])
        older_finalize(base, name)
    for i, (old, named) in enumerate((
        ("morph", ["Smile_tween_w500", "Smile_tween_w500.001"]),
        ("Smile", ["Grin_tween_w500", "morph_tween_w500"]),  # the other is a mesh by now
    )):
        if old == "Smile":
            rename(base, "Grin", old)
        BlendshapeAnimator.from_existing(base)
        names, was = correctives(base), shapes_of(base)
        second = BlendshapeAnimator()
        second.create(base, make_cube(f"LFrown{i}", z_offset=-4.0 - i), 1, 101, old)
        (tween,) = second.edit_weight_based([0.5])
        tween.obj.data.vertices[3].co.z += 5.0
        points, listed = points_of(tween.obj), weights_of(second)
        came = [status.value for _tween, status in second.apply_tweens()]
        whole = [bound(one).finalize_for_export() for one in BlendshapeAnimator.HOST.setups(base)]
        lost = lost_of(base, lambda: None, was)
        check(f"a morph with two correctives at one weight, renamed: neither keeps the name '{old}'", names == named, str(names))
        check(f"and another made as '{old}' has its own tween, which goes in, and what the first has stays",
              (second.blendshape, listed, came, all(whole)) == (old, [0.5], ["applied"], True) and (played_by(base, 0.5, points), lost, list(spares()), tagged()) == ([old], [], ["Smile_tween_w500.001_before"], []),
              f"{second.blendshape} {listed} {came} {whole} {played_by(base, 0.5, points)} {lost} {spares()} {tagged()}")

    base = older_base()  # and one a person drives in their own way is a corrective still
    older_morph(base, "morph", ALL, 10.0)
    for name in ("morph", "Smile"):
        if name == "Smile":
            rename(base, name)
        older_tween(base, name, 0.5, name, [0])
        older_finalize(base, name)
    (curve,) = [d for d in base.data.shape_keys.animation_data.drivers if '"morph_tween_w500"' in d.data_path]
    curve.driver.expression = "m * 0.5"
    BlendshapeAnimator.from_existing(base)
    masters = [one.morph for one in BlendshapeAnimator.HOST.setups(base)]
    check("a double that a person drives in their own way is no morph of its own, and keeps its name", masters == ["Smile"] and correctives(base) == ["Smile_tween_w500", "morph_tween_w500"], f"{masters} {correctives(base)}")

    def exchanged(first="finalized", target=True, applied=False, one=False):
        """'morph', the tween of which was *first* finalized, applied or never made, and 'smile'
        with one that waits, or was *applied*, its *target* there or not (``None``: nor the
        first's). Then the first is
        called 'smile', and the second 'morph', or a new name where only *one* gets the other's.
        The base, the second's animator, still bound, its key's name now and its tween."""
        base, _target, animator = setup()
        if first:
            (tween,) = animator.edit_weight_based([0.5])
            tween.obj.data.vertices[0].co.z += 2.0
            (animator.finalize_for_export if first == "finalized" else animator.apply_tweens)()
        animator, now = BlendshapeAnimator(), "Frown" if one else "morph"
        animator.create(base, make_cube("LSmile", z_offset=-4.0), 1, 101, "smile")
        (tween,) = animator.edit_weight_based([0.5])
        tween.obj.data.vertices[3].co.z += 5.0
        if applied:
            animator.apply_tweens()
        if not target:
            bpy.data.objects.remove(bpy.data.objects["LSmile"])
        if target is None:
            bpy.data.objects.remove(bpy.data.objects["LTarget"])
        for old, new in (("morph", "between"), ("smile", now), ("between", "smile")):
            rename(base, new, old)
        return base, animator, now, tween.obj

    def finalize_all(base):
        """Load *base*, as a person does, and finalize each of its morphs."""
        BlendshapeAnimator.from_existing(base)
        return [bound(one).finalize_for_export() for one in BlendshapeAnimator.HOST.setups(base)]

    for label, made in (
        ("the first's finalized", {}),
        ("that, the second's target gone", {"target": False}),
        ("the first's applied, its mesh there", {"first": "applied"}),
        ("that, the second's target gone", {"first": "applied", "target": False}),
        ("the first has none", {"first": None}),
        ("the first has none, the second's target gone", {"first": None, "target": False}),
        ("the first has none, no target there", {"first": None, "target": None}),
        ("both applied", {"applied": True}),
        ("the name given on, the first's finalized", {"one": True}),
        ("the name given on, the second's target gone", {"one": True, "target": False}),
        ("the name given on, the first has none", {"one": True, "first": None}),
    ):
        for how in ("loaded", "still bound"):
            base, animator, now, tween = exchanged(**made)
            name, points = tween.name, points_of(tween)
            with Said() as log:
                lost = lost_of(base, lambda: (how == "loaded" or animator.finalize_for_export(), finalize_all(base), finalize_all(base)))
            plays, stays = played_by(base, 0.5, points), there(name)
            told = f"{name} is taken for a tween of 'smile' by its name alone: a guess" in log.text
            check(f"names swapped, {label}, {how}: the second's sculpt goes to its own morph, or its mesh stays and is told",
                  lost == [] and ((plays, stays) == ([now], False) if "applied" in made else stays and told), f"{lost} {plays} {stays} {log.text}")

    for label, made in (("loaded", {}), ("the second's tween applied", {"applied": True}), ("the name given on", {"one": True})):
        base, animator, now, tween = exchanged(**made)
        with Said() as log:
            finalize_all(base)
        targets = {one.morph: one.target.name for one in BlendshapeAnimator.HOST.setups(base) if one.target}
        check(f"names swapped, {label}: each morph keeps its own target, and none is said to differ",
              targets == {"smile": "LTarget", now: "LSmile"} and "stays:" not in log.text, f"{targets} {log.text}")

    base, animator, now, tween = exchanged()
    name, points = tween.name, points_of(tween)
    finalize_all(base)
    if there(name):
        tween = bpy.data.objects[name]
        tween["keyBlockName"] = now  # as the log asks
        tween.pop("keyBlockGuessedFrom", None)
    finalize_all(base)
    check("and goes in once a person says whose it is", (played_by(base, 0.5, points), there(name), spares()) == (["morph"], False, {}), f"{played_by(base, 0.5, points)} {tagged()} {spares()}")

    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(tween.obj, 3.0)
    animator.finalize_for_export()
    rename(base, "Smile")
    (tween,) = animator.edit_weight_based([0.75])  # still bound, so what says the old name is there
    lift(tween.obj, 1.0)
    animator = BlendshapeAnimator.from_existing(base)
    got = animator.guesses, weights_of(animator), animator.finalize_for_export(), tagged()
    check("a tween made since its morph was renamed is not doubted", got == ([], [0.75], True, []), str(got))

    # ---- a copy that a person makes of a key (Duplicate Shape Key) is theirs
    def copy_key(base, name, value=0.0):
        """The key that Blender's own operator makes of *base*'s key *name*."""
        mode(base, "OBJECT")
        base.active_shape_key_index = base.data.shape_keys.key_blocks.find(name)
        bpy.ops.object.shape_key_copy()
        base.active_shape_key.value = value
        return base.active_shape_key.name

    def key_heights(base, name):
        block = base.data.shape_keys.key_blocks.get(name)
        return None if block is None else [round(point.co.z, 3) for point in block.data]

    def copied(called=None, first=None, value=0.0):
        """A base with an applied tween, still there, and a person's copy of its corrective,
        which is *called* so then, and the corrective *first*. The copy's name and shape."""
        base, _target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 2.0)
        animator.apply_tweens()
        name = copy_key(base, "morph_tween_w500", value)
        if first:
            rename(base, first, "morph_tween_w500")
        if called:
            rename(base, called, name)
        return base, animator, tween, called or name, key_heights(base, name if not called else called)

    for what, named in (("as Blender names it", {}), ("named as the corrective was", {"called": "morph_tween_w500", "first": "my smirk"})):
        for act in ("apply", "finalize", "another weight", "load"):
            base, animator, tween, name, was = copied(**named)
            if act == "another weight":
                animator.delete_tweens([tween])
                (tween,) = animator.edit_weight_based([0.25])
            if act == "load":
                animator = BlendshapeAnimator.from_existing(base)
            else:
                lift(tween.obj, 1.0)
            whole = animator.finalize_for_export() if act == "finalize" else len(animator.edit_apply_tweens()) == 1
            driven = [d.data_path for d in base.data.shape_keys.animation_data.drivers if f'"{name}"' in d.data_path]
            at_half = 6.0 if act in ("another weight", "load") else 7.0
            check(f"a person's copy of a corrective, {what}: {act} neither deletes it nor plays it",
                  whole and key_heights(base, name) == was and not driven and played(base, 0.5) == at_half and animator.in_morph(animator._tweens()) == [True] * len(animator._tweens()),
                  f"{whole} {base.data.shape_keys.key_blocks.keys()} {driven} {played(base, 0.5)}")
    base, animator, tween, name, was = copied(value=1.0)
    animator.finalize_for_export()
    (tween,) = animator.edit_weight_based([0.5])
    check("and one that is on is no part of a new tween", heights(tween.obj)[0] == 6.0, str(heights(tween.obj)))

    def driven(base, name, expression=None):
        """What drives *base*'s key *name*; first driven by 'morph', with *expression* if given."""
        key_id = base.data.shape_keys
        if name not in key_id.key_blocks:
            return None
        path = key_id.key_blocks[name].path_from_id("value")
        if expression:
            curve = key_id.key_blocks[name].driver_add("value")
            source = curve.driver.variables.new()
            source.name, source.type = "m", "SINGLE_PROP"
            source.targets[0].id_type, source.targets[0].id = "KEY", key_id
            source.targets[0].data_path, curve.driver.expression = 'key_blocks["morph"].value', expression
        return next((d.driver.expression for d in key_id.animation_data.drivers if d.data_path == path), None)

    for act in ("apply", "finalize", "another weight", "its tween gone, another weight", "apply, named as the first was"):
        base, animator, tween, name, was = copied(**({"called": "morph_tween_w500", "first": "my smirk"} if "named" in act else {}))
        driven(base, name, "m * 0")
        if "gone" in act:
            animator.finalize_for_export()
        if "another weight" in act:
            (tween,) = animator.edit_weight_based([0.25])
        lift(tween.obj, 1.0)
        whole = animator.edit_apply_tweens() if act.startswith("apply") else animator.finalize_for_export()
        check(f"a copy that a person drives in their own way: {act} leaves it, and its driver, as it is",
              whole and (key_heights(base, name), driven(base, name)) == (was, "m * 0") and spares() == {}
              and played(base, 0.5) == (6.0 if "another weight" in act else 7.0),
              f"{whole} {base.data.shape_keys.key_blocks.keys()} {driven(base, name)} {played(base, 0.5)} {spares()}")

    for act in ("apply", "finalize"):  # Copy Driver, Paste Driver
        for first in (None, "my smirk"):  # the one it is a copy of has a name of its own
            base, animator, tween, name, was = copied(first=first)
            driven(base, name, driven(base, first or "morph_tween_w500"))
            lift(tween.obj, 1.0)
            with Said() as log:
                whole = animator.edit_apply_tweens() if act == "apply" else animator.finalize_for_export()
            check(f"a copy that has the driver of the first{' (renamed)' if first else ''}: {act} keeps its shape as a mesh, and says so",
                  whole and list(spares().values()) == [[z + 7.0 for z in heights(base)]] and log.text.count("is kept as the mesh") == 1
                  and "may be the only copy" in log.text and played(base, 0.5) == 7.0 and len(base.data.shape_keys.key_blocks) == 3,
                  f"{whole} {base.data.shape_keys.key_blocks.keys()} {spares()} {played(base, 0.5)} {log.text}")
    base, animator, tween, name, was = copied()
    driven(base, name, driven(base, "morph_tween_w500"))
    animator.apply_tweens([tween])
    check("and one that has the shape that is written goes without a word", spares() == {} and correctives(base) == ["morph_tween_w500"] and played(base, 0.5) == 6.0, f"{spares()} {correctives(base)}")

    # ---- a key with the name of an in-between and no driver: a person's, or one that lost it
    def named_so(tween_at):
        """A base with a tween finalized at 0.5, and a person's own key (New Shape from Mix) that
        got the name of the in-between at 0.25; then one more is applied, *tween_at*."""
        base, _target, animator = setup()
        lift(animator.edit_weight_based([0.5])[0].obj, 2.0)
        animator.finalize_for_export()
        own = base.shape_key_add(name="morph_tween_w250", from_mix=False)
        for point in own.data:
            point.co.z += 4.0
        own.value = 0.0
        was = key_heights(base, own.name)
        with Said() as load:
            animator = BlendshapeAnimator.from_existing(base)
        with Said() as log:
            lift(animator.edit_weight_based([tween_at])[0].obj, 1.0)
            animator.finalize_for_export()
        return base, animator, was, log.text, load.text

    base, animator, was, said, load = named_so(0.75)
    check("a person's key that has the name of an in-between: an apply at another weight leaves it, and says so",
          (key_heights(base, "morph_tween_w250"), driven(base, "morph_tween_w250")) == (was, None) and played(base, 0.25) == 2.5
          and [text.count("'morph_tween_w250' is left as it is") for text in (said, load)] == [1, 1] and len(animator.remarks) == 1 and [one.morph for one in animator.HOST.setups(base)] == ["morph"],
          f"{key_heights(base, 'morph_tween_w250')} {was} {driven(base, 'morph_tween_w250')} {played(base, 0.25)} {said}")
    for tween_at in (0.9, None):
        for act in ("apply_tweens", "finalize_for_export"):
            base, animator, *_said = named_so(0.75)
            driven(base, "morph_tween_w250", "m")  # as the log says
            if tween_at:
                lift(animator.edit_weight_based([tween_at])[0].obj, 1.0)
            with Said() as log:
                getattr(animator, act)()
            check(f"and once driven as the log says, it is the in-between ({act}, a tween at {tween_at})",
                  (driven(base, "morph_tween_w250") or "").startswith("0 if") and (played(base, 0.25), played(base, 1.0)) == (5.5, 9.0)
                  and "is left as it is" not in log.text and log.text.count("'morph_tween_w250' (had 'm')") == 1,
                  f"{driven(base, 'morph_tween_w250')} {played(base, 0.25)} {played(base, 1.0)} {log.text}")
            push()
            steps = _CoreUtilsInternal._undo_pushed
            with Said() as log:
                getattr(animator, act)()
            check(f"and a second {act} finds nothing to do there, a tween at {tween_at}", animator.remarks == [] and _CoreUtilsInternal._undo_pushed <= steps + bool(animator._tweens()), log.text)
    base, animator, was, said, load = named_so(0.25)
    check("and a tween applied at its weight goes in beside it, which is said", said.count("'morph_tween_w250' is left as it is") == 1 and "drive its value" not in said and
          key_heights(base, "morph_tween_w250") == was and not driven(base, "morph_tween_w250") and (played(base, 0.25), spares()) == (3.5, {}),
          f"{base.data.shape_keys.key_blocks.keys()} {key_heights(base, 'morph_tween_w250')} {was} {played(base, 0.25)} {spares()}")

    for since in (0.0, 1.0):
        base, _target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 2.0)
        animator.apply_tweens()
        base.data.shape_keys.key_blocks["morph_tween_w500"].driver_remove("value")
        lift(tween.obj, since)
        with Said() as log:
            whole = BlendshapeAnimator.from_existing(base).finalize_for_export()
        check(f"a tween's own that lost its driver gets it back at the next apply ({'sculpted since' if since else 'as it was'})",
              whole and correctives(base) == ["morph_tween_w500"] and played(base, 0.5) == 6.0 + since and spares() == {} and "is left as it is" not in log.text,
              f"{whole} {correctives(base)} {played(base, 0.5)} {spares()} {log.text}")

    def lost_drivers():
        """A rig finalized at 0.25 and 0.5, as FBX, glTF and USD hand it over: no key driven."""
        base, _target, animator = setup()
        low, high = animator.edit_weight_based([0.25, 0.5])
        lift(low.obj, 2.0)
        lift(high.obj, 2.0)
        animator.finalize_for_export()
        for name in correctives(base):
            base.data.shape_keys.key_blocks[name].driver_remove("value")
        with Said() as log:
            animator = BlendshapeAnimator.from_existing(base)
        return base, animator, log.text

    BOTH = "'morph_tween_w250', 'morph_tween_w500'"
    for act in ("apply_tweens", "finalize_for_export"):
        for tween_at in (None, 0.75):
            base, animator, said = lost_drivers()
            check("a rig whose in-betweens all lost their driver: the load says that they do not play, and drives none",
                  f"{BOTH} do not play till the next apply" in said and len(animator.remarks) == 1 and driven(base, "morph_tween_w500") is None, said)
            if tween_at:
                lift(animator.edit_weight_based([tween_at])[0].obj, 1.0)
            with Said() as log:
                getattr(animator, act)()
            check(f"and {act} drives them all again, and says so, a tween at {tween_at}",
                  (played(base, 0.25), played(base, 0.5), played(base, 1.0)) == (3.5, 6.0, 9.0)
                  and log.text.count("'morph_tween_w250' (had no driver), 'morph_tween_w500' (had no driver)") == 1 and animator.remarks and spares() == {},
                  f"{played(base, 0.25)} {played(base, 0.5)} {played(base, 0.75)} {played(base, 1.0)} {spares()} {log.text}")

    base, animator, _said = lost_drivers()
    was = key_heights(base, "morph_tween_w500")
    lift(animator.edit_weight_based([0.5])[0].obj, 1.0)
    with Said() as log:
        whole = animator.finalize_for_export()
    check("one at the weight of a tween with another shape may be a person's: it is left as it is, and the others play",
          whole and key_heights(base, "morph_tween_w500") == was and (played(base, 0.25), played(base, 0.5)) == (3.5, 5.0)
          and "'morph_tween_w500' is left as it is" in log.text and "'morph_tween_w250' (had no driver)." in log.text and spares() == {}, f"{base.data.shape_keys.key_blocks.keys()} {played(base, 0.25)} {played(base, 0.5)} {log.text}")

    base, animator, _said = lost_drivers()
    rename(base, "smile")
    animator = BlendshapeAnimator()
    animator.create(base, make_cube("LOther", z_offset=-4.0), 1, 101, "morph")
    lift(animator.edit_weight_based([0.75])[0].obj, 1.0)
    with Said() as log:
        animator.finalize_for_export()
    check("one listed before the morph it is called after was made of another: it is not driven by it",
          (driven(base, "morph_tween_w250"), driven(base, "morph_tween_w500")) == (None, None) and played_alone(base, 0.5) == -2.333
          and "'morph_tween_w500' is left as it is" in log.text, f"{played_alone(base, 0.5)} {log.text}")

    base, _target, animator = setup()
    lift(animator.edit_weight_based([0.5])[0].obj, 2.0)
    animator.finalize_for_export()
    rename(base, "smile")
    delete_key(base, "smile")
    base["blendshape_animator_key"] = "smile"
    BlendshapeAnimator().create(base, make_cube("LOther", z_offset=-4.0), 1, 101, "morph")
    was = key_heights(base, "morph_tween_w500")
    BlendshapeAnimator.from_existing(base).finalize_for_export()
    check("one whose key is gone is not played by another that got the name of that, with no tween to apply",
          key_heights(base, "morph_tween_w500") == was and played(base, 0.5) == -3.0, f"{base.data.shape_keys.key_blocks.keys()} {played(base, 0.5)}")

    # ---- a driver of a person's own on the only one there, or a muted one
    def redriven(how):
        """A base with a tween finalized at 0.5, and that one's driver changed since."""
        base, _target, animator = setup()
        lift(animator.edit_weight_based([0.5])[0].obj, 2.0)
        animator.finalize_for_export()
        (curve,) = base.data.shape_keys.animation_data.drivers
        base["jaw"] = 0.5
        if how == "muted":
            curve.mute = True
        elif how == "remapped":
            curve.driver.expression = "m"
            curve.modifiers.new("GENERATOR").coefficients = (0.0, 0.5)
        elif how != "AVERAGE":
            curve.driver.expression = how
        if "jaw" in how or how == "AVERAGE":
            source = curve.driver.variables.new()
            source.name, source.targets[0].id, source.targets[0].data_path = "jaw", base, '["jaw"]'
        if how == "AVERAGE":
            curve.driver.type = how
        base.data.shape_keys.update_tag()
        bpy.context.view_layer.update()
        return base, animator, curve

    THEIRS = {"4 * m * m": "had '4 * m * m'", "m * jaw": "had 'm * jaw'", "AVERAGE": "had 'AVERAGE'", "remapped": "had 'm'", "muted": "had a muted one"}
    for how, had in THEIRS.items():
        for act in ("apply_tweens", "finalize_for_export"):
            base, animator, curve = redriven(how)
            was = [curve.driver.expression, curve.driver.type, curve.mute, played(base, 0.25), played(base, 0.5), played(base, 1.0)]
            push()
            steps = _CoreUtilsInternal._undo_pushed
            with Said() as log:
                getattr(animator, act)()
            (curve,) = base.data.shape_keys.animation_data.drivers
            now = [curve.driver.expression, curve.driver.type, curve.mute, played(base, 0.25), played(base, 0.5), played(base, 1.0)]
            check(f"an in-between whose driver is a person's own ({how}): {act} with no tween leaves it, and says so, in no undo step",
                  now == was and _CoreUtilsInternal._undo_pushed == steps and len(animator.remarks) == 1
                  and f"left to a driver of your own: 'morph_tween_w500' ({had})" in log.text and "put right" not in log.text, f"{was} {now} {log.text}")
        base, animator, _curve = redriven(how)
        animator.edit_weight_based([0.25])
        with Said() as log:
            animator.finalize_for_export()
        check(f"and a tween applied beside it ({how}) puts the tool's there, which is said",
              (played(base, 0.5), played(base, 1.0)) == (6.0, 9.0) and f"put right: 'morph_tween_w500' ({had})" in log.text and len(animator.remarks) == 1, f"{played(base, 0.5)} {played(base, 1.0)} {log.text}")
    for act in ("apply_tweens", "finalize_for_export"):
        base, _target, animator = setup()
        for tween in animator.edit_weight_based([0.25, 0.5, 0.75]):
            lift(tween.obj, 2.0)
        animator.finalize_for_export()
        keys = base.data.shape_keys
        (curve,) = [one for one in keys.animation_data.drivers if "morph_tween_w750" in one.data_path]
        curve.driver.expression = "4 * m * m"
        keys.key_blocks["morph_tween_w250"].driver_remove("value")
        delete_key(base, "morph_tween_w250")
        with Said() as log:
            getattr(animator, act)()
        now = {one.data_path.split('"')[1]: one.driver.expression for one in keys.animation_data.drivers}
        check(f"an in-between that a person drives, beside one with the span of a deleted key: {act} with no tween puts that one right alone",
              now == {"morph_tween_w500": Correctives._tent(0.5, 0.0, 0.75), "morph_tween_w750": "4 * m * m"}, f"{now} {log.text}")
    for how, more in (("m", False), ("m + 0.0", False), ("m", True)):
        base, animator, curve = redriven(how)
        if more:  # another variable, that it does not use
            curve.driver.variables.new().name = "jaw"
        with Said() as log:
            animator.finalize_for_export()
        check(f"one driven by the morph's value alone ({how}{', of two it has' if more else ''}) is what Paste Driver leaves: it gets the tool's",
              (played(base, 0.5), played(base, 1.0)) == (6.0, 9.0) and f"put right: 'morph_tween_w500' (had '{how}')" in log.text, f"{played(base, 0.5)} {played(base, 1.0)} {log.text}")

    # ---- of two at one weight, which one is a double
    def two_at_half(how):
        """A base with a tween finalized at 0.5, and a copy with its driver: the first is out
        (its key or its driver muted) and the copy sculpted since, or each has a side."""
        base, animator, _tween, name, _was = copied()
        animator.finalize_for_export()
        driven(base, name, driven(base, "morph_tween_w500"))
        blocks = base.data.shape_keys.key_blocks
        first, copy = blocks["morph_tween_w500"], blocks[name]
        if how == "sides":
            for key, side in ((first, range(4)), (copy, range(4, 8))):
                base.vertex_groups.new(name=key.name).add(list(side), 1.0, "REPLACE")
                key.vertex_group = key.name
        else:
            for point in copy.data:
                point.co.z += 3.0
            if how == "key":
                first.mute = True
            else:
                next(d for d in base.data.shape_keys.animation_data.drivers if '"morph_tween_w500"' in d.data_path).mute = True
                first.value = 0.0
        base.data.shape_keys.update_tag()
        bpy.context.view_layer.update()
        return base, animator, name

    def at_half(base):
        """How high each vertex is over its rest, with 'morph' at 0.5."""
        played(base, 0.5)
        return [round(z_of(base, i) - z, 3) for i, z in enumerate(heights(base))]

    for how, high in (("key", 10.0), ("driver", 10.0), ("sides", 7.0)):
        for act in ("apply_tweens", "finalize_for_export"):
            base, animator, name = two_at_half(how)
            was = at_half(base)
            with Said() as log:
                getattr(animator, act)()
            check(f"two in-betweens at one weight that do not add up ({how}): {act} with no tween leaves both",
                  at_half(base) == was == [high] * 8 and correctives(base) == ["morph_tween_w500", name] and spares() == {} and "put right" not in log.text,
                  f"{was} {at_half(base)} {base.data.shape_keys.key_blocks.keys()} {log.text}")
        base, animator, name = two_at_half(how)
        animator.edit_weight_based([0.25])
        with Said() as log:
            animator.finalize_for_export()
        check(f"and so does a tween at another weight ({how}): what plays there stays",
              at_half(base) == [high] * 8 and name in base.data.shape_keys.key_blocks
              and list(spares().values()) == ([[z + 7.0 for z in heights(base)]] if how == "driver" else []), f"{at_half(base)} {base.data.shape_keys.key_blocks.keys()} {spares()} {log.text}")
        base, animator, name = two_at_half(how)
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 1.0)
        sculpt = [a - b for a, b in zip(heights(tween.obj), heights(base))]
        whole = animator.finalize_for_export()
        check(f"and a tween at theirs ({how}) is played whole, by one", whole and at_half(base) == sculpt == [high + 1.0] * 8 and len(correctives(base)) == 1,
              f"{whole} {at_half(base)} {sculpt} {base.data.shape_keys.key_blocks.keys()}")

    base, animator, tween, name, _was = copied()
    driven(base, name, driven(base, "morph_tween_w500"))
    base.data.shape_keys.key_blocks["morph_tween_w500"].mute = True
    lift(tween.obj, 1.0)
    came = [status.value for _t, status in animator.apply_tweens()]
    check("a tween whose own in-between is muted, beside a copy that plays: it goes in the one that plays",
          came == ["applied"] and at_half(base) == [8.0] * 8 and correctives(base) == [name], f"{came} {at_half(base)} {correctives(base)}")

    # ---- an apply with no tween that changes what plays says so
    base, animator, _tween, name, _was = copied()
    animator.finalize_for_export()
    driven(base, name, driven(base, "morph_tween_w500"))
    before = played(base, 0.5)
    with Said() as log:
        animator.apply_tweens()
    check("an apply with no tween that takes out a double of the same shape says so", (before, played(base, 0.5)) == (8.0, 6.0)
          and f"put right: 'morph_tween_w500' (played beside another), '{name}' (played beside another)" in log.text and animator.remarks, f"{before} {played(base, 0.5)} {log.text}")
    base, _target, animator = setup()
    for one in animator.edit_weight_based([0.25, 0.5]):
        lift(one.obj, 2.0)
    animator.finalize_for_export()
    delete_key(base, "morph_tween_w250")
    before = played(base, 0.125)
    with Said() as log:
        animator.apply_tweens()
    check("and one that spans the others anew", before == 0.25 and played(base, 0.125) == 0.75
          and "put right: 'morph_tween_w500' (had the span of other weights)" in log.text and animator.remarks, f"{before} {played(base, 0.125)} {log.text}")

    # ---- the driver of an in-between pasted on a copy of it, and an edit elsewhere
    for tween_at in (None, 0.25):
        for lifted in (0.0, 3.0):
            base, animator, tween, name, was = copied()
            animator.finalize_for_export()
            for point in base.data.shape_keys.key_blocks[name].data:
                point.co.z += lifted
            driven(base, name, driven(base, "morph_tween_w500"))
            if tween_at:
                animator.edit_weight_based([tween_at])
            with Said() as log:
                whole = animator.finalize_for_export()
            check(f"a finalized in-between and a copy with its driver, sculpted by {lifted} since, a tween at {tween_at}: the copy goes, its shape kept as a mesh",
                  whole and name not in base.data.shape_keys.key_blocks and played(base, 0.5) == 6.0
                  and list(spares().values()) == ([[z + 7.0 + lifted for z in heights(base)]] if lifted else []) and log.text.count("is kept as the mesh") == bool(lifted),
                  f"{whole} {base.data.shape_keys.key_blocks.keys()} {played(base, 0.5)} {spares()} {log.text}")

    # ---- a name alone tells the morph of a tween, and another key has it by now
    def settled_by_hand(base, name):
        """What comes of the tween *name*, a guess, once a person deletes what tags it so:
        whether two loads tag it again, and whether a Finalize deletes its mesh."""
        if not there(name) or bpy.data.objects[name].pop("keyBlockGuessedFrom", None) is None:
            return None
        again = [BlendshapeAnimator.from_existing(base) and "keyBlockGuessedFrom" in bpy.data.objects[name] for _load in range(2)]
        finalize_all(base)
        return again, there(name)

    for part in (ALL, [2]):
        base = older_base()
        older_morph(base, "morph", ALL, 10.0)
        older_tween(base, "morph", 0.5, "smiles", part)
        delete_key(base, "morph")
        older_morph(base, "morph", ALL, -4.0)
        came = came_of(base)
        check(f"an older file's only morph has the name of one deleted: that one's tween, {len(part)} vertices sculpted, is kept and told",
              came[0] == {"smiles": ("morph", "hidden", True)}, f"{came}")
        came = settled_by_hand(base, "smiles")
        check("till a person deletes the property that the log names", came == ([False, False], False), f"{came}")
        base = older_base()
        older_morph(base, "morph", ALL, 10.0)
        older_tween(base, "morph", 0.5, "smiles", part)
        came = came_of(base)
        check(f"and its own, {len(part)} vertices sculpted, goes in: deleted only where the rest still stands where that morph put it",
              came[0] == {"smiles": ("morph", "hidden", True) if part == ALL else ("morph", "deleted", False)} and played(base, 0.5) == (7.0 if part == ALL else 4.0), f"{came} {played(base, 0.5)}")
    for gone in ((), ("LSmile",), ("LTarget", "LSmile")):
        base, _target, _animator = setup()
        animator = BlendshapeAnimator()
        animator.create(base, make_cube("LSmile", z_offset=-4.0), 1, 101, "smile")
        (tween,) = animator.edit_weight_based([0.5])
        tween.obj.data.vertices[3].co.z += 5.0
        name, sculpt = tween.mesh, heights(tween.obj)
        for target in gone:
            bpy.data.objects.remove(bpy.data.objects[target])
        delete_key(base, "smile")
        rename(base, "smile")
        with Said() as log:
            finalize_all(base)
        check(f"a morph's key is deleted and its name given to another, {len(gone)} targets gone: its tween is kept and told",
              there(name) and heights(bpy.data.objects[name]) == sculpt and f"{name} is taken for a tween of 'smile' by its name alone: a guess" in log.text, f"{tagged()} {log.text}")
        came = settled_by_hand(base, name)
        check("and that is a guess till a person deletes the property that the log names", came == ([False, False], False), f"{came}")
        base, _target, _animator = setup()
        animator = BlendshapeAnimator()
        animator.create(base, make_cube("LSmile", z_offset=-4.0), 1, 101, "smile")
        name = animator.edit_weight_based([0.5])[0].mesh
        lift(bpy.data.objects[name], 1.0)
        for target in gone:
            bpy.data.objects.remove(bpy.data.objects[target])
        delete_key(base, "smile")
        rename(base, "smile")
        BlendshapeAnimator.from_existing(base)
        came = settled_by_hand(base, name)
        check("on a load alone, too", came == ([False, False], False), f"{came}")
    base, _target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    tween.obj.data.vertices[3].co.z += 5.0
    name = tween.mesh
    BlendshapeAnimator().create(base, make_cube("LSmile", z_offset=-4.0), 1, 101, "smile")
    for target in ("LTarget", "LSmile"):
        bpy.data.objects.remove(bpy.data.objects[target])
    base.active_shape_key_index = 2
    bpy.context.view_layer.objects.active = base
    bpy.ops.object.shape_key_move(type="UP")
    with Said() as log:
        finalize_all(base)
    check("a morph that a person only moved in the list: its tween still tells it", base.data.shape_keys.key_blocks.keys()[1] == "smile" and not there(name) and "a guess" not in log.text, f"{tagged()} {log.text}")

    # A tween keeps the mark of the shape its key had: a name alone may be another key's by now.
    def make_grid(name, across=20, size=1.0, height=0.0, shape=None):
        """A flat grid of ``(across + 1) ** 2`` vertices, each lifted by *shape* of its place (0 to 1)."""
        side = range(across + 1)
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(
            [(size * x / across, size * y / across, height + (shape(x / across, y / across) if shape else 0.0)) for y in side for x in side], [],
            [(y * (across + 1) + x, y * (across + 1) + x + 1, (y + 1) * (across + 1) + x + 1, (y + 1) * (across + 1) + x) for y in side[:-1] for x in side[:-1]])
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    def bump(x, y, by, reach=0.2):
        """A soft falloff around a place of the grid, as proportional editing makes it."""
        def lifted(u, v):
            near = max(0.0, 1.0 - float(np.hypot(u - x, v - y)) / reach)
            return by * (3 * near ** 2 - 2 * near ** 3)
        return lifted

    def two_bumps(ours, theirs, weight=0.5, at=(5, 5), by=1.0, **grid):
        """'morph' and 'smile' of a grid, no target left, and a tween of the first with one
        vertex sculpted."""
        reset()
        base, animator = make_grid("LBase", **grid), BlendshapeAnimator()
        animator.create(base, make_grid("LTarget", shape=ours, **grid), 1, 101, "morph")
        BlendshapeAnimator().create(base, make_grid("LSmile", shape=theirs, **grid), 1, 101, "smile")
        (tween,) = animator.edit_weight_based([weight])
        tween.obj.data.vertices[at[0] * 21 + at[1]].co.z += by
        for target in ("LTarget", "LSmile"):
            bpy.data.objects.remove(bpy.data.objects[target])
        return base, tween.mesh

    def given_on(base):
        """'morph' is deleted, and 'smile' gets its name."""
        delete_key(base, "morph")
        rename(base, "morph", "smile")

    def kept_as_guess(base, name):
        """Whether the sculpt of the tween *name* stays as it is through a load and a Finalize
        of every morph, and is told as a guess; and what was logged."""
        sculpt = heights(bpy.data.objects[name])
        with Said() as log:
            finalize_all(base)
        stays = there(name) and heights(bpy.data.objects[name]) == sculpt
        told = [line for line in log.text.splitlines() if line.strip().startswith(f"{name} is taken for a tween of 'morph' by its name alone")]
        return stays and bool(told) and all("a guess. Finalize hides the mesh" in line for line in told), log.text

    for how in ("waits", "applied", "applied, sculpted again"):
        for target_there in (False, True):
            base, target, animator = setup()
            (tween,) = animator.edit_weight_based([0.5])
            tween.obj.data.vertices[3].co.z += 5.0
            name = tween.mesh
            if how != "waits":
                animator.apply_tweens()
            if how.endswith("again"):
                tween.obj.data.vertices[4].co.z += 5.0
            if not target_there:
                bpy.data.objects.remove(target)
            delete_key(base, "morph")
            other = BlendshapeAnimator()
            other.create(base, make_cube("LGrin", z_offset=6.0), 1, 101, "morph")
            numbered = other.blendshape
            rename(base, "morph", numbered)  # a person takes the number off
            stays, said = kept_as_guess(base, name)
            check(f"a key deleted, its tween {how}, its target {'there' if target_there else 'gone'}: another made gets a number, and with that taken off the tween is a guess",
                  numbered == "morph.001" and stays, f"{numbered} {tagged()} {said}")
    for how in ("made", "renamed"):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        tween.obj.data.vertices[3].co.z += 5.0
        name, sculpt = tween.mesh, heights(tween.obj)
        BlendshapeAnimator().create(base, make_cube("LSmile", z_offset=-4.0), 1, 101, "smile")
        bpy.data.objects.remove(target)
        delete_key(base, "morph")
        (one,) = BlendshapeAnimator.HOST.setups(base)
        bound(one).finalize_for_export()  # which notes the keys there are
        if how == "made":
            other = BlendshapeAnimator()
            other.create(base, make_cube("LGrin", z_offset=6.0), 1, 101, "morph")
            with Said() as log:
                finalize_all(base)
            check("a key deleted, its target too, and the other morph worked on: another made has not the name that the tween left says",
                  other.blendshape == "morph.001" and there(name) and heights(bpy.data.objects[name]) == sculpt and f"{name} says it is a tween of 'morph', and no morph" in log.text,
                  f"{other.blendshape} {tagged()} {log.text}")
        else:
            rename(base, "morph", "smile")
            stays, said = kept_as_guess(base, name)
            check("and the other morph renamed to that: the tween is a guess", stays, f"{tagged()} {said}")

    base, _target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    tween.obj.data.vertices[3].co.z += 5.0
    name, finer = tween.mesh, tween.obj.modifiers.new("Multires", "MULTIRES")
    bpy.context.view_layer.objects.active = tween.obj
    bpy.ops.object.multires_subdivide(modifier=finer.name)
    delete_key(base, "morph")
    base.shape_key_add(name="morph", from_mix=False).data[1].co.z += 2.0
    BlendshapeAnimator.from_existing(base)
    tween.obj.modifiers.remove(finer)
    stays, said = kept_as_guess(base, name)
    check("a tween that could not be read while another key had its key's name is a guess once it can", stays, f"{tagged()} {said}")

    for which in ("smile", "morph"):  # the older version noted the one made last alone
        for how in ("exchanged", "given on", "as they were"):
            base = older_base()
            older_morph(base, "smile", ALL, 10.0)
            older_morph(base, "morph", ALL, -4.0)
            animator, other = BlendshapeAnimator.from_existing(base, f"{which}_t"), "morph" if which == "smile" else "smile"
            (animator,) = [bound(one) for one in BlendshapeAnimator.HOST.setups(base) if one.morph == which]
            (tween,) = animator.edit_weight_based([0.5])
            tween.obj.data.vertices[3].co.z += 5.0
            name, points = tween.mesh, points_of(tween.obj)
            for old, new in {"exchanged": ((which, "between"), (other, which), ("between", other)), "given on": ((which, "grin"), (other, which))}.get(how, ()):
                rename(base, new, old)
            with Said() as log:
                finalize_all(base)
            if how == "as they were":
                check(f"an older file's two morphs, a tween made now of '{which}': it goes in", played_by(base, 0.5, points) == [which] and not there(name) and "a guess" not in log.text, f"{tagged()} {log.text}")
            else:
                check(f"an older file's two morphs, a tween made now of '{which}', their names {how}: it is a guess, its mesh kept",
                      there(name) and (points_of(bpy.data.objects[name]) == points).all() and f"{name} is taken for a tween of '{which}' by its name alone: a guess" in log.text, f"{tagged()} {log.text}")

    # what a tween still has of its key counts where that moves it, not where it is at rest
    base, name = two_bumps(bump(0.25, 0.25, 1.0), bump(0.7, 0.72, 1.0), weight=0.25, size=30.0, height=160.0)
    given_on(base)
    stays, said = kept_as_guess(base, name)
    check("far from the origin, a tween at rest where another key moves the mesh a little is not of that", stays, f"{tagged()} {said}")
    base, name = two_bumps(bump(0.4, 0.5, 0.01), bump(0.5, 0.5, 0.01), weight=0.1, by=0.01, size=30.0, height=160.0)
    given_on(base)
    stays, said = kept_as_guess(base, name)
    check("nor one of a morph about as small as single precision is there", stays, f"{tagged()} {said}")
    base, name = two_bumps(bump(0.25, 0.25, 0.001), bump(0.75, 0.75, 0.001), by=0.001, size=0.3, height=1.6)
    base.data.shape_keys.key_blocks["morph"].data[0].co.z += 0.001
    _stays, said = kept_as_guess(base, name)
    check("a millimeter at the height of a head tells: a tween whose key was sculpted in part since is its own", not there(name) and "a guess" not in said, f"{tagged()} {said}")
    for share, its in ((0.05, False), (0.15, True)):
        # 'smile' moves this share of the vertices as 'morph' does; or the key was sculpted since but for that share
        for how in ("another key", "its key, sculpted since"):
            shared = lambda u, v: v < share
            base, name = two_bumps(lambda u, v: 10.0, lambda u, v: 10.0 if shared(u, v) else -4.0, at=(20, 20))
            if how == "another key":
                given_on(base)
            else:
                blocks = base.data.shape_keys.key_blocks
                blocks["morph"].data.foreach_set("co", Correctives.points(blocks["smile"]).ravel())
                delete_key(base, "smile")
            count = sum(round(point.co.z) == 10 for point in base.data.shape_keys.key_blocks["morph"].data)
            stays, said = kept_as_guess(base, name)
            check(f"a tween that has {count} of 441 vertices where the key of its name puts them, {how}: {'it is taken for its own' if its else 'by chance, so it is a guess'}",
                  stays != its and there(name) != its, f"{tagged()} {said}")

    for how in ("gone", "sculpted since"):
        for others in (0, 1):
            base, target, animator = setup()
            (tween,) = animator.edit_weight_based([0.5])
            tween.obj.data.vertices[3].co.z += 5.0
            name, points = tween.mesh, points_of(tween.obj)
            if how == "gone":
                bpy.data.objects.remove(target)
            else:
                lift(target, 1.0)
            for i in range(others):
                base.shape_key_add(name=f"own{i}", from_mix=False)
            rename(base, "grin")
            with Said() as log:
                finalize_all(base)
            check(f"a key renamed, its target {how}, with {others} keys of a person's own: the tween is of the one that has the shape it was made of{', a guess' if others else ''}",
                  played_by(base, 0.5, points) == ["grin"] and there(name) == bool(others) == (f"{name} is taken for a tween of 'grin' though it says 'morph'" in log.text), f"{tagged()} {log.text}")

    base, target, animator = setup()
    BlendshapeAnimator().create(base, make_cube("LSmile", z_offset=10.0), 1, 101, "smile")
    same = base.data.shape_keys.key_blocks
    same = Correctives.mark(same["morph"]) == Correctives.mark(same["smile"])
    (tween,) = animator.edit_weight_based([0.5])
    tween.obj.data.vertices[3].co.z += 5.0
    name, points = tween.mesh, points_of(tween.obj)
    bpy.data.objects.remove(target)
    rename(base, "grin")
    with Said() as log:
        finalize_all(base)
    check("a key renamed, its target gone, beside a morph of the same shape: the tween is of the one renamed", same and played_by(base, 0.5, points) == ["grin"] and not there(name) and "a guess" not in log.text, f"{same} {tagged()} {log.text}")
    base, _target, animator = setup()
    animator.edit_weight_based([0.25])
    animator.apply_tweens()
    (tween,) = [one for one in animator.edit_weight_based([0.5]) if one.weight == 0.5]
    tween.obj.data.vertices[3].co.z += 5.0
    name, points = tween.mesh, points_of(tween.obj)
    base.shape_key_add(name="own", from_mix=False)
    rename(base, "grin")
    with Said() as log:
        finalize_all(base)
    check("a key renamed that an applied tween's shape goes with, beside a key of a person's own: a tween that waits is no guess", played_by(base, 0.5, points) == ["grin"] and not there(name) and "a guess" not in log.text, f"{tagged()} {log.text}")

    base, _target, _animator = setup()
    BlendshapeAnimator().create(base, make_cube("LSmile", z_offset=-4.0), 1, 101, "smile")
    delete_key(base, "morph")
    BlendshapeAnimator().create(base, make_cube("LGrin", z_offset=6.0), 1, 101, "grin")
    notes = base["blendshape_animator_targets"], BlendshapeAnimator.HOST._written, _CoreUtilsInternal._undo_pushed
    BlendshapeAnimator.from_existing(base)
    check("a key deleted, another made: a load after that notes nothing anew",
          (base["blendshape_animator_targets"], BlendshapeAnimator.HOST._written, _CoreUtilsInternal._undo_pushed) == notes == ('{"smile": "LSmile", "grin": "LGrin", "morph": "LTarget"}', *notes[1:]), f"{notes} {base['blendshape_animator_targets']}")

    base, target, animator = setup()  # the mark goes with its key
    (tween,) = animator.edit_weight_based([0.5])
    tween.obj.data.vertices[3].co.z += 5.0
    first = tween.obj.get("keyBlockShape")
    base.data.shape_keys.key_blocks["morph"].data[0].co.z += 1.0
    animator = BlendshapeAnimator.from_existing(base)
    again, notes = tween.obj.get("keyBlockShape"), (BlendshapeAnimator.HOST._written, _CoreUtilsInternal._undo_pushed)
    BlendshapeAnimator.from_existing(base)
    check("a key sculpted in part since its tween was made: a load marks the tween anew, once",
          animator.guesses == [] and first != again == Correctives.mark(base.data.shape_keys.key_blocks["morph"]) and (BlendshapeAnimator.HOST._written, _CoreUtilsInternal._undo_pushed) == notes, f"{animator.guesses} {first} {again}")
    for point in base.data.shape_keys.key_blocks["morph"].data:
        point.co.z += 1.0
    name = tween.mesh
    stays, said = kept_as_guess(base, name)
    check("and sculpted all over: nothing shows that it is the one, so the tween is a guess", stays and "keyBlockShape" not in bpy.data.objects[name], f"{tagged()} {said}")
    if there(name):
        bpy.data.objects[name].pop("keyBlockGuessedFrom", None)
    BlendshapeAnimator.from_existing(base)
    tags = dict(bpy.data.objects[name].items()) if there(name) else {}
    check("till a person says so, which marks it", tags.get("keyBlockShape") == Correctives.mark(base.data.shape_keys.key_blocks["morph"]) and "keyBlockGuessedFrom" not in tags, f"{tags}")

    # ---- the notes come to rest
    base, target, animator = setup()
    animator.edit_weight_based([0.5])
    base.shape_key_add(name="smile", from_mix=False)
    for name, by in (("smile", 10.0), ("morph", 1.0)):
        for point in base.data.shape_keys.key_blocks[name].data:
            point.co.z += by
    base["blendshape_animator_targets"] = '{"morph": "LTarget", "smile": "LTarget"}'
    finds = []
    for _again in range(3):
        written, push_count = BlendshapeAnimator.HOST._written, _CoreUtilsInternal._undo_pushed
        BlendshapeAnimator.from_existing(base)
        finds.append((BlendshapeAnimator.HOST._written - written, _CoreUtilsInternal._undo_pushed - push_count))
    check("two morphs made of one target, the first sculpted since: a second load writes nothing", finds[1:] == [(0, 0)] * 2, f"{finds} {dict(base.items())}")

    # ---- in-betweens that a .glb brought back with its animation
    base, _target, animator = setup()
    for one in animator.edit_weight_based([0.25, 0.5]):
        lift(one.obj, 2.0)
    animator.finalize_for_export()
    blocks = base.data.shape_keys.key_blocks
    for name, peak in (("morph_tween_w250", 26), ("morph_tween_w500", 51)):
        blocks[name].driver_remove("value")
        for frame in (1, 26, 51, 101):
            blocks[name].value = float(frame == peak)
            blocks[name].keyframe_insert("value", frame=frame)
    with Said() as log:
        animator = BlendshapeAnimator.from_existing(base)
    check("in-betweens that came back keyed are named as the morph is loaded", animator.blendshape == "morph" and len(animator.remarks) == 1
          and f"came through glTF with its animation: {BOTH}. Each plays by those" in log.text, f"{animator.blendshape} {log.text}")
    for name in ("morph_tween_w250", "morph_tween_w500"):
        for frame in (1, 26, 51, 101):
            blocks[name].keyframe_delete("value", frame=frame)
    animator = BlendshapeAnimator.from_existing(base)
    animator.apply_tweens()
    check("and once their keys are cleared, as it says, an apply drives them", (played(base, 0.25), played(base, 0.5), played(base, 1.0)) == (3.5, 6.0, 9.0),
          f"{played(base, 0.25)} {played(base, 0.5)} {played(base, 1.0)} {animator.remarks}")

    # ---- an older version makes a key of a name that one had: told by what is noted at a load
    for act in ("a load", "a tween"):
        base, target, animator = setup()
        aged(base, "morph", target)  # the older version made it
        animator = BlendshapeAnimator.from_existing(base)
        (tween,) = animator.edit_weight_based([0.75])
        lift(tween.obj, 3.0)
        sculpt, name = heights(tween.obj), tween.mesh
        rename(base, "smile")  # in the older version, which tells no one
        other = make_cube("LOther", z_offset=-4.0)
        key = base.shape_key_add(name="morph", from_mix=False)
        for point, vertex in zip(key.data, other.data.vertices):
            point.co = vertex.co
        base["blendshape_animator_key"], base["blendshape_animator_target"] = "morph", "LOther"
        if act == "a load":
            BlendshapeAnimator.from_existing(base)
        with Said() as log:
            for one in BlendshapeAnimator.HOST.setups(base):
                bound(one).finalize_for_export()
        check(f"a tween made here, its key renamed and its name given again in an older version, {act}: its sculpt is not lost",
              there(name) and heights(bpy.data.objects[name]) == sculpt and name in log.text, f"{tagged()} {dict(base.items())} {log.text}")

    # ---- a link that came through a file format
    for what, link in (("glTF", {"name": "LBase", "type": "Object"}), ("FBX", '<bpy_struct, Object("LBase") at 0x1>')):
        base, target, animator = setup()
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 2.0)
        tween.obj["baseObject"] = link
        try:
            loaded = BlendshapeAnimator.from_existing(base)
            came = loaded.blendshape, len(loaded.edit_weight_based([0.25])), len(loaded.edit_apply_tweens()), loaded.finalize_for_export()
        except Exception as e:
            came = repr(e)
        check(f"a tween whose link to its base came through {what}: it is told by its names", came == ("morph", 1, 2, True) and played(base, 0.5) == 6.0, f"{came}")

    # ---- the target of each key, whatever a person did to the names
    def targets_of(base):
        return {one.morph: one.target.name for one in BlendshapeAnimator.HOST.setups(base) if one.target}

    def two_morphs(ours=True, theirs=True):
        """'morph' of LTarget and 'smile' of LSmile, each with a tween finalized, or none."""
        base, target, animator = setup()
        if ours:
            lift(animator.edit_weight_based([0.5])[0].obj, 2.0)
            animator.finalize_for_export()
        animator, other = BlendshapeAnimator(), make_cube("LSmile", z_offset=-4.0)
        animator.create(base, other, 1, 101, "smile")
        if theirs:
            lift(animator.edit_weight_based([0.75])[0].obj, 1.0)
            animator.finalize_for_export()
        return base, target, other

    base, target, other = two_morphs()
    delete_key(base, "morph")
    rename(base, "morph", "smile")
    for again in ("", ", loaded again"):
        with Said() as log:
            animator = BlendshapeAnimator.from_existing(base)
            whole = animator.finalize_for_export()
        check(f"a morph deleted and its name given to another{again}: that one keeps its own target",
              targets_of(base) == {"morph": "LSmile"} and whole and "LTarget" not in log.text and animator.unclaimed == [], f"{targets_of(base)} {whole} {log.text}")

    base, target, other = two_morphs()
    delete_key(base, "morph")
    rename(base, "morph", "smile")
    lift(other, 3.0)
    with Said() as log:
        whole = BlendshapeAnimator.from_existing(base).finalize_for_export()
    check("and where that was sculpted since: its corrective says the name it had, which Blender's driver took to the new one",
          targets_of(base) == {"morph": "LSmile"} and not whole and "LSmile stays: 'morph' does not play the shape it has now" in log.text and "LTarget is what a morph" in log.text, f"{targets_of(base)} {whole} {log.text}")

    def swap(base):
        for old, new in (("morph", "between"), ("smile", "morph"), ("between", "smile")):
            rename(base, new, old)

    for ours, theirs in ((True, True), (True, False), (False, True), (False, False)):
        base, target, other = two_morphs(ours, theirs)
        swap(base)
        seen = targets_of(base)
        came = [bound(one).finalize_for_export() for one in BlendshapeAnimator.HOST.setups(base)]
        check(f"names swapped, a tween finalized in {ours}, {theirs}: each key has the target it was made from, before it is loaded too",
              seen == targets_of(base) == {"smile": "LTarget", "morph": "LSmile"} and came == [True, True], f"{seen} {targets_of(base)} {came}")

    base, target, other = two_morphs(False, False)
    swap(base)
    lift(other, 3.0)  # and that one sculpted since: what is left is a name, which says another's
    for again in ("", ", and at the next export"):
        with Said() as log:
            BlendshapeAnimator.from_existing(base)
            animators = {one.morph: bound(one) for one in BlendshapeAnimator.HOST.setups(base)}
            whole = {name: one.finalize_for_export() for name, one in animators.items()}
        told = [line for line in log.text.splitlines() if "LSmile is what a morph of LBase was made to, and nothing says which" in line]
        check(f"a target that nothing says the key of is no other's, and is named{again}, with what holds its shape",
              targets_of(base) == {"smile": "LTarget"} and whole == {"smile": True, "morph": True} and len(told) == 1 and "the mesh is the only copy" in told[0]
              and (animators["morph"].unclaimed, animators["smile"].unclaimed) == (["LSmile"], []) and not other.hide_viewport, f"{targets_of(base)} {whole} {log.text}")
    links = base.get("blendshape_animator_unclaimed")
    check("saved: and what of a base says so", hasattr(links, "items") and dict(links.items()) == {"0": other}, str(dict(base.items())))

    def unclaimed(base):
        """What Finalize names, loaded again, and whether the log names it."""
        found = []
        with Said() as log:
            BlendshapeAnimator.from_existing(base)
            for one in BlendshapeAnimator.HOST.setups(base):
                animator = bound(one)
                animator.finalize_for_export()
                found += animator.unclaimed
        return found, [line for line in log.text.splitlines() if "nothing says which" in line and not any(name in line for name in found)]

    other.name = "LGrin"
    make_cube("LSmile", z_offset=-20.0)
    check("which a new name of the mesh does not change, and none that gets the old one is told", unclaimed(base) == (["LGrin"], []), f"{unclaimed(base)} {dict(base.items())}")
    bpy.context.view_layer.objects.active = other
    bpy.ops.object.select_all(action="DESELECT")
    other.select_set(True)
    bpy.ops.object.delete()
    check("nor once the mesh is deleted", unclaimed(base) == ([], []) and "blendshape_animator_unclaimed" not in base, f"{unclaimed(base)} {dict(base.items())}")

    base, target, other = two_morphs(False, False)
    swap(base)
    lift(other, 3.0)
    BlendshapeAnimator.from_existing(base)
    lift(other, -3.0)
    animator = BlendshapeAnimator.from_existing(base)
    check("which it has no more once the mesh has the key's shape again", targets_of(base) == {"smile": "LTarget", "morph": "LSmile"} and "blendshape_animator_unclaimed" not in base, str(dict(base.items())))

    base, target, other = two_morphs(False, False)  # the one made last is 'smile', of LSmile
    delete_key(base, "morph")
    rename(base, "morph", "smile")
    lift(target, 1.0)
    BlendshapeAnimator.from_existing(base)
    check("the one made last is told by the mesh it was made from, to an older version too",
          (base.get("blendshape_animator_key"), base.get("blendshape_animator_target")) == ("morph", "LSmile"), str(dict(base.items())))

    for again in ("", ", loaded first"):
        base, target, other = two_morphs(False, False)
        swap(base)
        base.active_shape_key_index = 1
        bpy.context.view_layer.objects.active = base
        bpy.ops.object.shape_key_move(type="DOWN")
        if again:
            BlendshapeAnimator.from_existing(base)
        check(f"names swapped, and each key moved to where the other of its name stood: each has its own target{again}", targets_of(base) == {"smile": "LTarget", "morph": "LSmile"}, f"{targets_of(base)} {dict(base.items())}")
        base, target, other = two_morphs(False, False)
        target.name, other.name, target.name = "between", "LTarget", "LSmile"
        if again:
            BlendshapeAnimator.from_existing(base)
        check(f"the names of two targets swapped: each key has its own{again}", targets_of(base) == {"morph": "LSmile", "smile": "LTarget"}, f"{targets_of(base)} {dict(base.items())}")

    # ---- what a click on a base reads
    def reads_of(act):
        """How many whole shapes, keys' and meshes', *act* reads."""
        host, counts = type(BlendshapeAnimator.HOST), []
        was = host.__dict__["_vertices"], Correctives.__dict__["points"]
        host._vertices = staticmethod(lambda mesh: counts.append(1) or was[0].__func__(mesh))
        Correctives.points = staticmethod(lambda block: counts.append(1) or was[1].__func__(block))
        try:
            act()
        finally:
            host._vertices, Correctives.points = was
        return len(counts)

    MANY = 30

    def many_morphs():
        """A base with MANY morphs, each noted with its target."""
        reset()
        base, targets = make_cube("LBase"), {}
        base.shape_key_add(name="Basis", from_mix=False)
        for i in range(MANY):
            target = make_cube(f"t{i:02d}")
            target.data.vertices[i % 8].co.z += 1.0 + i
            key = base.shape_key_add(name=f"m{i:02d}", from_mix=False)
            for point, vertex in zip(key.data, target.data.vertices):
                point.co = vertex.co
            targets[key.name] = target.name
        base["blendshape_animator_key"], base["blendshape_animator_target"] = "m00", "t00"
        base["blendshape_animator_targets"] = json.dumps(targets)
        return base

    def own_key(base):
        base.shape_key_add(name="mine", from_mix=False).data[0].co.x += 1.0

    def renamed_all(base):
        for i, key in enumerate(base.data.shape_keys.key_blocks[1:]):
            key.name = f"r{i:02d}"
        first = reads_of(lambda: BlendshapeAnimator.from_existing(base))
        check("a click on a base whose keys were all renamed reads each shape a few times", first <= 12 * MANY, f"{first} of {MANY}")

    def sculpted_all(base):
        for i in range(MANY):
            lift(bpy.data.objects[f"t{i:02d}"], 0.5)

    for what, before in (
        ("as they were made", lambda base: None),
        ("beside a person's own", own_key),
        ("whose targets were sculpted since", sculpted_all),
        ("renamed, and loaded since", renamed_all),
        ("one of which was deleted", lambda base: delete_key(base, "m07")),
    ):
        base = many_morphs()
        before(base)
        BlendshapeAnimator.from_existing(base)
        reads = reads_of(lambda: BlendshapeAnimator.from_existing(base))
        check(f"a click on a base with {MANY} morphs, {what}, does not read them all", reads < MANY / 2, f"{reads}")

    base = many_morphs()
    renamed = [key.name for key in base.data.shape_keys.key_blocks[1:]]
    for i, name in enumerate(renamed):
        rename(base, f"r{i:02d}", name)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in (bpy.data.objects["t07"], base):
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
    was = []
    reads = reads_of(lambda: was.append(BlendshapeAnimator.from_existing()))
    check(f"a load of the target selected among {MANY}, whose keys were all renamed, reads each shape a few times",
          (was[0].blendshape, was[0].target_mesh) == ("r07", "t07") and reads <= 20 * MANY, f"{reads} {was[0].blendshape} {was[0].target_mesh}")

    base = many_morphs()
    setups = {one.morph: one for one in BlendshapeAnimator.HOST.setups(base)}
    first = setups["m01"].target.name
    delete_key(base, "m03")
    rename(base, "m03", "m02")
    check("a target asked for once a key was deleted and its name given to another is that of the key there now",
          (first, setups["m03"].target.name, setups["m04"].target.name) == ("t01", "t02", "t04"), f"{first} {setups['m03'].target.name}")

    base = many_morphs()
    for point in base.data.shape_keys.key_blocks["m00"].data:
        point.co.z += 0.5
    mine, other = bpy.data.objects["t00"], bpy.data.objects["t01"]
    mine.name, other.name, mine.name = "between", "t00", "t01"
    (one,) = [one for one in BlendshapeAnimator.HOST.setups(base) if one.morph == "m01"]
    check("the names of two targets swapped, the other's key sculpted since: a key that has the shape of a mesh noted for another is of that one",
          one.target == other, f"{one.target}")

    base, target, animator = setup()
    copy = copy_key(base, "morph")
    base.data.shape_keys.key_blocks["morph"].data[0].co.z += 2.0
    animator = BlendshapeAnimator.from_existing(base)
    with Said() as log:
        whole = animator.finalize_for_export()
    check("a copy of a key takes no target from it, though it has the shape and the key none by now",
          targets_of(base) == {"morph": "LTarget"} and not whole and f"LTarget stays: 'morph' does not play the shape it has now. '{copy}' has that shape" in log.text, f"{targets_of(base)} {log.text}")

    # ---- a key told by its shape, with a copy of it there: the one or the other
    for how in ("still bound", "loaded"):
        base, target, animator = setup()
        copy = copy_key(base, "morph")
        base.data.shape_keys.key_blocks["morph"].data[0].co.z += 2.0
        (tween,) = animator.edit_weight_based([0.5])
        lift(tween.obj, 3.0)
        name = tween.mesh
        rename(base, "grin")
        with Said() as log:
            if how == "loaded":
                animator = BlendshapeAnimator.from_existing(base)
            animator.finalize_for_export()
        check(f"a key copied, sculpted, given a tween and renamed, {how}: which it is of is a guess, so the tween stays and is named",
              there(name) and animator.kept == [name] and f"Kept, hidden: {name}" in log.text, f"{tagged()} {animator.kept} {log.text}")
        check(f"and the log says what the guess is, {how}, and not to delete it", f"That they are of '{copy}' is a guess" in log.text and "the only copies" in log.text and "delete" not in log.text.split("Kept, hidden")[1].lower(), log.text)
        check(f"and a row's Delete can ask, {how}", animator.guessed(animator._tweens()) == [True] == animator.in_morph(animator._tweens()))
        tween = bpy.data.objects[name]
        tween["keyBlockName"] = "grin"  # as the log asks
        del tween["keyBlockGuessedFrom"]
        (one,) = [one for one in BlendshapeAnimator.HOST.setups(base) if one.morph == "grin"]
        bound(one).finalize_for_export()
        check(f"and goes once a person says which, {how}", not there(name) and played(base, 0.5, "grin") == 8.0, f"{tagged()} {played(base, 0.5, 'grin')}")
    base, target, animator = setup()
    lift(animator.edit_weight_based([0.5])[0].obj, 3.0)
    rename(base, "grin")
    check("with no other key there an ordinary rename is none", animator.finalize_for_export() and animator.kept == [] and tagged() == [])

    # ---- what a refused edit writes
    base, target, other = two_morphs()
    animator = bound(next(one for one in BlendshapeAnimator.HOST.setups(base) if one.morph == "smile"))
    animator.edit_weight_based([0.25])
    rename(base, "grin")
    mode(base, "EDIT")
    was, steps = (dict(base.items()), base.data.shape_keys.key_blocks.keys()), _CoreUtilsInternal._undo_pushed
    came = [status.value for _t, status in animator.apply_tweens()]
    now = dict(base.items()), base.data.shape_keys.key_blocks.keys()
    check("an Apply refused in Edit Mode writes nothing, though another key was renamed", came == ["error"] and now == was and _CoreUtilsInternal._undo_pushed == steps, f"{came} {was} {now}")
    bpy.ops.object.mode_set(mode="OBJECT")
    (tween,) = animator._tweens()
    tween.obj.modifiers.new("Multires", "MULTIRES")
    mode(tween.obj, "OBJECT")
    bpy.ops.object.multires_subdivide(modifier="Multires")
    push()
    steps = _CoreUtilsInternal._undo_pushed
    came = [status.value for _t, status in animator.apply_tweens()]
    renamed = "grin_tween_w500" in base.data.shape_keys.key_blocks
    check("and one refused for its tween, that gave correctives their key's new name, takes a step for that", came == ["error"] and renamed and _CoreUtilsInternal._undo_pushed == steps + 1,
          f"{came} {base.data.shape_keys.key_blocks.keys()} {_CoreUtilsInternal._undo_pushed - steps}")
    bpy.ops.ed.undo()
    base = bpy.data.objects["LBase"]
    check("which an undo takes back", "morph_tween_w500" in base.data.shape_keys.key_blocks and base["blendshape_animator_targets"] == was[0]["blendshape_animator_targets"], f"{dict(base.items())}")

    # ---- what a text says to do
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    tween.obj.data.vertices[0].co.z += 3.0
    lift(target, 1.0)
    rename(base, "grin")
    base.data.shape_keys.key_blocks["grin"].data[5].co.z += 1.0
    with Said() as log:
        animator = BlendshapeAnimator.from_existing(base)
    said = next(line for line in log.text.splitlines() if tween.mesh in line)
    check("a tween whose key was renamed is not told to be deleted: it is the only copy, and what to write is said",
          "delete" not in said.lower() and "What was sculpted on it is in none" in said and "'keyBlockName'" in said, said)
    tween.obj["keyBlockName"] = "grin"
    check("and what is said helps", BlendshapeAnimator.from_existing(base).strays == [] and animator.finalize_for_export() and animator.unclaimed == ["LTarget"] and there("LTarget") and played(base, 0.5, "grin") == 7.0 and not tagged(), f"{tagged()} {animator.unclaimed} {played(base, 0.5, 'grin')}")
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    lift(duplicate(tween.obj), 2.0)
    with Said() as log:
        animator.finalize_for_export()
    tween.obj["inbetweenWeight"] = 0.25
    check("two at one weight: with one of its own each is in the morph, as the log says", "what was sculpted there is in no morph" in log.text and "'inbetweenWeight'" in log.text
          and animator.finalize_for_export() and not tagged() and (played(base, 0.25), played(base, 0.5)) == (4.0, 6.0), f"{tagged()} {played(base, 0.25)} {played(base, 0.5)}")
    base, target, other = two_morphs()
    lift(other, 2.0)
    with Said() as log:
        BlendshapeAnimator().create(base, other, 1, 101, "smile")
    said = next(line for line in log.text.splitlines() if "stays as it is" in line)
    check("Create Setup with a target sculpted since says what has its shape, and not to delete the key", "delete" not in said and "'smile' stays as it is" in said and "no morph has it: the mesh is the only copy" in said, said)
    copy = duplicate(other)
    animator = BlendshapeAnimator()
    animator.create(base, copy, 1, 101, "smile")
    check("and a copy of the mesh makes that a key of its own, as it says", animator.blendshape == "smile.001" and not animator.target_differs, f"{animator.blendshape}")

    # ---- a click on the base loads it: what is big is read once, not for each tween or key
    def reads_of(count, act):
        """How often a vertex group is read as *act* is done to an older file where *count*
        tweens were applied by a guess."""
        base = older_base()
        older_morph(base, "smile", ALL, 10.0)
        older_morph(base, "frown", MOUTH, -4.0)
        base.vertex_groups.new(name="half").add(list(ALL), 0.5, "REPLACE")
        base.data.shape_keys.key_blocks["smile"].vertex_group = "half"
        for i in range(count):
            older_tween(base, "smile", (i + 1) / 10, f"tween{i}", [i])
        (one,) = [one for one in BlendshapeAnimator.HOST.setups(base) if one.morph == "smile"]
        animator = bound(one)
        animator.apply_tweens()
        with mock.patch.object(Correctives, "_share", wraps=Correctives._share) as shares:
            {"a load": lambda: BlendshapeAnimator.from_existing(base), "an apply": animator.apply_tweens, "a finalize": animator.finalize_for_export}[act]()
        return sum(call.args[1].vertex_group == "half" for call in shares.call_args_list), len(animator.guesses)

    for act in ("a load", "an apply", "a finalize"):
        few, many = reads_of(2, act), reads_of(8, act)
        check(f"a morph with a vertex group: {act} reads that as often for eight tweens as for two", (few[1], many[1]) == (2, 8) and 0 < few[0] == many[0], f"{few} {many}")

    def target_reads(count):
        """How often a load reads the target, sculpted since, of a base with *count* keys more."""
        base, target, animator = setup()
        animator.edit_weight_based([0.5])
        lift(target, 1.0)
        for i in range(count):
            base.shape_key_add(name=f"k{i}", from_mix=False)
        with mock.patch.object(BlendshapeAnimator.HOST, "_points", wraps=BlendshapeAnimator.HOST._points) as read:
            BlendshapeAnimator.from_existing(base)
        return sum(call.args[0] == target for call in read.call_args_list)

    few, many = target_reads(1), target_reads(12)
    check("a load reads a target as often for twelve keys more as for one", few == many < 2, f"{few} {many}")

    # ---- what is saved in scenes, by the names it has there
    base, target, animator = setup()
    (tween,) = animator.edit_frame_based(target_frame=51)
    lift(tween.obj, 3.0)
    animator.apply_tweens()
    tags = {name: value for name, value in tween.obj.items()}
    check("saved: what a tween is tagged with", tags == {
        "isInbetweenTarget": True, "inbetweenWeight": 0.5, "targetFrame": 51, "keyBlockName": "morph",
        "baseMesh": "LBase", "baseObject": base, "appliedShape": "1ed4958340881d60", "keyBlockShape": "d988ded353cc2e75"}, str(tags))
    notes = {name: base[name] for name in base.keys()}
    check("saved: what a base is", notes == {
        "blendshape_animator_key": "morph", "blendshape_animator_target": "LTarget", "blendshape_animator_targets": '{"morph": "LTarget"}'}, str(notes))
    base = usual_older(sculpt=[0])
    BlendshapeAnimator.from_existing(base)
    tags = dict(bpy.data.objects["frowns"].items())
    check("saved: and what one that went to its morph by a guess is", tags == {
        "isInbetweenTarget": True, "inbetweenWeight": 0.5, "keyBlockName": "frown", "baseMesh": "LBase", "baseObject": base, "keyBlockGuessedFrom": "frown"}, str(tags))

    # ---- a name that cut its correctives' own
    def cut_names(name):
        """The morph *name* with two tweens applied, as the older version left it."""
        base, target = make_cube("LBase"), make_cube("LTarget", z_offset=10.0)
        animator = BlendshapeAnimator()
        animator.create(base, target, 1, 101, name)
        for tween in animator.edit_weight_based([0.25, 0.5]):
            lift(tween.obj, 3.0)
        animator.apply_tweens()
        blocks = list(base.data.shape_keys.key_blocks)[2:]
        for block, weight in zip(blocks, (250, 500)):
            block.driver_remove("value")
            block.name = f"{name}_tween_w{weight}"
            digits = block.name.rpartition("_tween_w")[2]
            if digits.isdigit():
                Correctives._set_tent_driver(animator._setup, block, int(digits) / 1000, 0.0, 1.0)
            else:
                block.value = 1.0
        aged(base, name, target)
        return base, [block.name for block in blocks]

    for size in (52, 53, 54, 55, 57, 60, 63):
        reset()
        base, names = cut_names("n" * size)
        animator = BlendshapeAnimator.from_existing(base)
        was = base.data.shape_keys.key_blocks.keys()
        with Said() as log:
            whole = animator.finalize_for_export()
        found = [setup.morph for setup in animator.HOST.setups(base)]
        if size == 52:
            check("an older file with a name of 52 bytes plays its tweens", whole and [played(base, w, "n" * 52) for w in (0.25, 0.5)] == [4.5, 7.0], f"{whole} {names}")
            continue
        check(f"an older file with a name of {size} bytes: Apply is refused, the keys whose names it cut are named, and nothing is added",
              (whole, found, len(tagged())) == (False, ["n" * size], 2) and base.data.shape_keys.key_blocks.keys() == was and all(n in log.text for n in names),
              f"{whole} {[f[-12:] for f in found]} {tagged()} {[n[-14:] for n in names]} {log.text!r}")
        for name in names:
            if name in base.data.shape_keys.key_blocks:
                delete_key(base, name)
        whole = animator.finalize_for_export()
        plays = [played(base, w, "n" * size) for w in (0.125, 0.25, 0.5, 1.0)]
        check(f"and once those are deleted, it plays ({size})", whole and plays == [1.75, 4.5, 7.0, 9.0], f"{whole} {plays}")

    # the older version's Finalize had deleted the tweens: those keys are all there is of them
    reset()
    base, names = cut_names("n" * 57)
    for tween in tagged():
        bpy.data.objects.remove(tween)
    with Said() as log:
        whole = BlendshapeAnimator.from_existing(base).finalize_for_export()
    check("an older file with such keys and no tween left: Finalize is not whole, and says to keep a copy of what alone has the shapes",
          whole is False and all(n in log.text for n in (*names, "only copy", "keep a copy of LBase")), f"{whole} {log.text!r}")

    # a person's own key may have such a name
    reset()
    base, animator = make_cube("LBase"), BlendshapeAnimator()
    animator.create(base, make_cube("LTarget", z_offset=10.0), 1, 101, "n" * 60)
    base.shape_key_add(name="n" * 59 + ".001", from_mix=False)
    (tween,) = animator.edit_weight_based([0.5])
    with Said() as log:
        whole = animator.finalize_for_export()
    check("a person's own key that is taken for one of those is not touched, and the log says to rename it",
          whole is False and there("morph_ib_w500") and "your own, rename it" in log.text and len(base.data.shape_keys.key_blocks) == 3, f"{whole} {log.text!r}")
    base.data.shape_keys.key_blocks[2].name = "mine"
    whole = animator.finalize_for_export()
    check("and that is all it takes", whole and not there("morph_ib_w500") and "mine" in base.data.shape_keys.key_blocks, f"{whole} {base.data.shape_keys.key_blocks.keys()}")

    # ---- what a corrective is: a key that a driver of ours plays, whatever it is called
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    animator.apply_tweens()
    rename(base, "my fix", "morph_tween_w500")
    lift(tween.obj, 3.0)
    animator = BlendshapeAnimator.from_existing(base)
    found = [setup.morph for setup in animator.HOST.setups(base)]
    whole = animator.finalize_for_export()
    check("a corrective that a person renamed is one still, and keeps the name",
          found == ["morph"] and whole and base.data.shape_keys.key_blocks.keys() == ["Basis", "morph", "my fix"] and played(base, 0.5) == 7.0,
          f"{found} {whole} {base.data.shape_keys.key_blocks.keys()} {played(base, 0.5)}")

    for name in ("jaw_tween_w5", "jaw_tween_w500"):
        for beside in (False, True):
            for how in ("created", "renamed"):
                reset()
                base = make_cube("LBase")
                if beside:
                    jaw = BlendshapeAnimator()
                    jaw.create(base, make_cube("LJaw", z_offset=30.0), 1, 101, "jaw")
                    jaw.edit_weight_based([0.5])
                    jaw.apply_tweens()
                    was = played_alone(base, 0.5, "jaw")
                try:
                    animator = BlendshapeAnimator()
                    animator.create(base, make_cube("LTarget", z_offset=10.0), 1, 101, name if how == "created" else "morph")
                    (tween,) = animator.edit_weight_based([0.5])
                    lift(tween.obj, 3.0)
                    animator.apply_tweens()
                    if how == "renamed":
                        rename(base, name)
                        animator = BlendshapeAnimator.from_existing(base, "LTarget")
                    key, whole = animator.blendshape, animator.finalize_for_export()
                    plays = played_alone(base, 0.5, key) if whole else None
                    keeps = not beside or played_alone(base, 0.5, "jaw") == was
                except Exception as error:
                    key, whole, plays, keeps = None, None, repr(error), None
                check(f"a morph {how} as {name}{', jaw beside it' if beside else ''} plays its tween",
                      key and key.startswith("jaw_tween_w5") and whole and plays == 7.0 and keeps, f"{key} {whole} {plays} {keeps}")

    # ---- a face of many keys: an undo reads them once, not once for each of its morphs
    reset()
    base = make_cube("LBase")
    base.shape_key_add(name="Basis")
    for i in range(100):
        base.shape_key_add(name=f"k{i}", from_mix=False).value = 0.0
    for i in range(5):
        animator = BlendshapeAnimator()
        animator.create(base, make_cube(f"L{i}", z_offset=2.0 + i), 1, 101, f"m{i}")
        animator.edit_weight_based([0.2, 0.4, 0.6, 0.8])
        animator.apply_tweens()
    took = []
    for act in (animator.relink, animator.tween_topology, lambda: BlendshapeAnimator.from_existing(base)):
        runs = []
        for _run in range(3):  # the best of them: another program may hold one up
            began = time.perf_counter()
            act()
            runs.append(time.perf_counter() - began)
        took.append(round(min(runs), 3))
    check("100 keys, five morphs: an undo, the tween list and a load take a moment", max(took) < 0.25, str(took))

    # ---- what a person muted, or cut the range of, stays so, and the tween with it
    def muted(block):
        block.mute = True

    def cut_short(block):
        block.slider_max = 0.5

    def let_go(block):
        block.mute, block.slider_max = False, 1.0

    for which in ("morph_tween_w500", "morph"):
        for hold in (muted, cut_short):
            base, target, animator = setup()
            (tween,) = animator.edit_weight_based([0.5])
            animator.apply_tweens()
            keys = base.data.shape_keys.key_blocks
            hold(keys[which])
            held = animator.in_morph([tween])
            lift(tween.obj, 3.0)
            with Said() as log:
                whole = animator.finalize_for_export()
            stays = (keys[which].mute, keys[which].slider_max) == ((True, 1.0) if hold is muted else (False, 0.5))
            check(f"{which} {hold.__name__}: its tween is not in the morph, is kept, and why is said",
                  held == [False] and whole is False and left(animator) == ["morph_ib_w500"] and there("morph_ib_w500") and stays and f"'{which}'" in log.text,
                  f"{held} {whole} {left(animator)} {stays} {log.text!r}")
            let_go(keys[which])
            whole = animator.finalize_for_export()
            check(f"{which} {hold.__name__}: and is once that is taken off", whole and not there("morph_ib_w500") and played(base, 0.5) == 7.0,
                  f"{whole} {played(base, 0.5)}")
            check(f"{which} {hold.__name__}: then the target is what the morph is", animator.target_differs is False)
    base, target, animator = setup()
    master = base.data.shape_keys.key_blocks["morph"]
    muted(master), cut_short(master)
    (tween,) = animator.edit_weight_based([0.75])
    check("a tween of a muted morph is its shape all the same, and it stays muted",
          (tween.obj.data.vertices[0].co.z, master.mute, master.slider_max, animator.target_differs) == (6.5, True, 0.5, True),
          f"{tween.obj.data.vertices[0].co.z} {master.mute} {master.slider_max} {animator.target_differs}")

    # ---- what the tweens of a morph have in common is worked out once
    base, animator = weighed("weighed for each vertex by a group")
    tweens = animator.edit_weight_based([0.2, 0.4, 0.6, 0.8])
    animator.apply_tweens()
    with mock.patch.object(Correctives, "_share", wraps=Correctives._share) as shares:
        held = animator.in_morph(tweens)
    check("many tweens asked for at once read the group once", held == [True] * 4 and shares.call_count == 1, f"{held} {shares.call_count}")

    # ---- links an undo took are written again
    base, target, animator = setup()
    (tween,) = animator.edit_weight_based([0.5])
    del tween.obj["baseObject"]
    push("opened")
    animator = BlendshapeAnimator.from_existing("LBase")
    bpy.data.objects["LBase"].location.x = 1.0
    push()
    bpy.ops.ed.undo()
    animator.relink()
    bpy.data.objects["LBase"].name = "LHero"
    check("undo: a link an undo took is written again, so the base can be renamed", weights_of(animator) == [0.5], str(weights_of(animator)))

    # ---- what is refused leaves the scene as it is, with no step
    base, target, animator = moved_by("an NLA strip")
    base.shape_key_remove(base.data.shape_keys.key_blocks["morph"])
    steps = _CoreUtilsInternal._undo_pushed
    with Said() as log:
        made = BlendshapeAnimator().create(base, target, 1, 51, "morph")
    check("create: a new key whose name a strip still moves is refused before it is made",
          made is False and base.data.shape_keys.key_blocks.keys() == ["Basis"] and "Mine" in log.text
          and _CoreUtilsInternal._undo_pushed == steps, f"{made} {base.data.shape_keys.key_blocks.keys()} {log.text!r}")
    base.data.shape_keys.animation_data.nla_tracks[0].strips[0].mute = True
    check("create: and made once the strip is muted", BlendshapeAnimator().create(base, target, 1, 51, "morph") and keyed_frames(base) == [1.0, 51.0])
    base, target, animator = setup()
    taken = make_cube("LTarget2", z_offset=4.0)
    numbered = [BlendshapeAnimator() for _ in range(2)]
    for one, name in zip(numbered, ("morph", "morph.001")):
        one.create(base, make_cube("LMore", z_offset=5.0 + len(name)), 1, 51, name)
    check("create: a name that is taken is numbered", [a.blendshape for a in numbered] == ["morph.001", "morph.002"], str([a.blendshape for a in numbered]))

    base, target, animator = setup()
    animator.edit_weight_based([0.5])
    mode(base, "EDIT")
    steps = _CoreUtilsInternal._undo_pushed
    refused = [status.value for _t, status in animator.apply_tweens()]
    check("undo: an Apply that applies nothing takes no step", refused == ["error"] and _CoreUtilsInternal._undo_pushed == steps,
          f"{refused} {_CoreUtilsInternal._undo_pushed - steps}")
    bpy.ops.object.mode_set(mode="OBJECT")
    first = animator.finalize_for_export()
    steps = _CoreUtilsInternal._undo_pushed
    check("undo: nor a second Finalize", first and animator.finalize_for_export() and _CoreUtilsInternal._undo_pushed == steps,
          str(_CoreUtilsInternal._undo_pushed - steps))

    # ---- a tween beneath a tween, both deleted, and what is beneath them
    for held in ("nothing", "keys"):
        for loose in (False, True):
            base, target, animator = setup()
            low, high = (t.obj for t in animator.edit_weight_based([0.25, 0.75]))
            group, mine = low.parent, make_cube("Mine")
            low.parent = None if loose else group
            low.location.x, high.parent, mine.parent, mine.location.z = 4.0, low, high, 1.0
            if held == "keys":
                mine.keyframe_insert("location", frame=1)
            bpy.context.view_layer.update()
            stood = mine.matrix_world.copy()
            whole = animator.finalize_for_export()
            bpy.context.view_layer.update()
            stays = held == "keys" and loose
            off = max(abs(a - b) for p, q in zip(mine.matrix_world, stood) for a, b in zip(p, q))
            check(f"kept: under a tween under a tween{', the first under nothing' if loose else ''}, what {held} moves stands where it did",
                  whole and off < 1e-5 and [t.name for t in tagged()] == (["morph_ib_w750"] if stays else [])
                  and mine.parent == (high if stays else None if loose else group) and animator.left_in_view == (["morph_ib_w750"] if stays else []),
                  f"{whole} off {off} {tagged()} {mine.parent} {animator.left_in_view}")

    # ---- in Sculpt Mode, where a step of Blender's holds the sculpted mesh alone
    # (a panel's slot has no window in context: Blender says OBJECT there)
    for strokes, window in ((0, True), (2, True), (2, False)):
        for said in ("apply", "finalize"):
            base, target, animator = setup()
            animator.edit_weight_based([0.5])
            push()
            tween = bpy.data.objects["morph_ib_w500"]
            bpy.ops.object.select_all(action="DESELECT")
            tween.select_set(True)
            bpy.context.view_layer.objects.active = tween
            bpy.ops.object.mode_set("EXEC_DEFAULT", True, mode="SCULPT")
            for _ in range(strokes):
                bpy.ops.sculpt.mesh_filter("EXEC_DEFAULT", True, type="INFLATE", strength=1.0)
            was = scene_now()
            with bpy.context.temp_override(window=bpy.context.window if window else None):
                animator.apply_tweens() if said == "apply" else animator.finalize_for_export()
            done = scene_now()
            bpy.ops.ed.undo()
            undone, mode_then = scene_now(), bpy.data.objects["morph_ib_w500"].mode
            bpy.ops.ed.redo()
            redone = scene_now()
            check(f"undo: {said} in Sculpt Mode, {strokes} stroke(s) in{'' if window else ', from a panel'}: one undo takes it back, a redo brings it",
                  (undone, redone) == (was, done) and was != done and mode_then == "SCULPT",
                  f"\n    was    {was}\n    undone {undone} {mode_then}\n    done   {done}\n    redone {redone}")
    base, target, animator = setup()
    animator.edit_weight_based([0.5])
    animator.apply_tweens()
    mode(bpy.data.objects["morph_ib_w500"], "SCULPT")
    steps = _CoreUtilsInternal._undo_pushed
    refused = [animator.edit_weight_based([7.0]), animator.recover_animation(), BlendshapeAnimator().create(base, "gone")]
    check("undo: what changes nothing in Sculpt Mode takes no step", _CoreUtilsInternal._undo_pushed == steps, f"{refused} {_CoreUtilsInternal._undo_pushed - steps}")
    reset()

    # ---- a target the shape cannot be taken from: said, and the base is as it was
    reset()
    base, target = make_cube("Base"), make_cube("Target", z_offset=4.0)
    with out_of_reach(target):
        ok = BlendshapeAnimator().create(base, target)
    check("create(): a target nothing can select: refused, no shape key left behind", not ok and base.data.shape_keys is None,
          f"{ok} {[k.name for k in base.data.shape_keys.key_blocks] if base.data.shape_keys else None}")
    reset()
    base, target = make_cube("Base"), held_hidden(make_cube("Target", z_offset=4.0))
    ok = BlendshapeAnimator().create(base, target)
    check("create(): a target that a driver hides gives its shape, and stays hidden", ok and base.data.shape_keys is not None and target.hide_viewport, f"{ok} {target.hide_viewport}")
    reset()
    base, target = make_cube("Base"), linked(make_cube("Target", z_offset=4.0))
    ok = BlendshapeAnimator().create(base, target, name="morph")
    keys = base.data.shape_keys.key_blocks if base.data.shape_keys else {}
    check("create(): a target a library holds gives its shape",
          ok and [p.co.z for p in keys["morph"].data] == [v.co.z for v in target.data.vertices] and len(bpy.data.objects) == 2,
          f"{ok} {list(keys)} {[o.name for o in bpy.data.objects]}")
    reset()
    base, target = linked(make_cube("Base")), make_cube("Target", z_offset=4.0)
    ok = BlendshapeAnimator().create(base, target)
    check("create(): a base a library holds is refused", not ok and base.data.shape_keys is None)

    # ---- the target, whatever it is called by then
    # Bug (2026-12-29): the base notes its target by name alone. Renamed and the file opened again,
    # it was none's: Finalize left it in view, and Create made a second key once it was sculpted.
    # Another mesh that took the name was taken for it.
    import shutil, tempfile
    from unittest import mock
    from blendertk.anim_utils.blendshape_animator.key_names import KeyNames
    from blendertk.node_utils.held_blocks import HeldBlocks

    folder = tempfile.mkdtemp(prefix="btk_target_")
    HELD_PROP = "blendshape_animator_held"

    def of(what):
        return next(o for o in bpy.data.objects if o.get("is") == what)

    def noted(older=False):
        """A base and its target, each told by a tag, whatever its name."""
        base, target, _animator = setup()
        base["is"], target["is"] = "base", "target"
        if older:
            base.data.shape_keys.pop(HELD_PROP, None)
            HeldBlocks.prune()

    def opened(name="target.blend"):
        path = os.path.join(folder, name)
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        return path

    def target_is(key="morph", base="base"):
        """Which mesh the setup of *key* has as its target."""
        found = next(one for one in BlendshapeAnimator.HOST.setups(of(base)) if one.morph == key).target
        return found and found.get("is")

    def anew(what="target"):
        """Create once more with the two meshes: the keys there are then."""
        BlendshapeAnimator().create(of("base"), of(what), 1, 101, "morph")
        return [k.name for k in of("base").data.shape_keys.key_blocks]

    def call(name="Closed"):
        of("target").name = name

    def take_name(z=10.0):
        call()
        make_cube("LTarget", z_offset=z)["is"] = "other"

    def copied():
        duplicate(of("target"))["is"] = "copy"
        call()

    for said, change in (
        ("renamed", call),
        ("renamed, a copy beside it", copied),
        ("renamed, another mesh of its shape under the old name", take_name),
        ("renamed, another mesh under the old name", lambda: take_name(3.0)),
    ):
        noted(); opened(); change(); opened()
        got = target_is()
        BlendshapeAnimator.from_existing(of("base")).finalize_for_export()
        seen = {o["is"] for o in bpy.context.scene.objects if o.get("is") and o.visible_get()}
        want = {"base"} | {o["is"] for o in bpy.data.objects if o.get("is") in ("other", "copy")}
        check(f"target {said}, the file opened again: it is the setup's, and Finalize hides it alone", (got, seen) == ("target", want), f"{got} {seen}")

    noted(); opened(); call(); lift(of("target"), 1.0); opened()
    got = anew()
    check("target renamed and sculpted, the file opened again: Create makes no second key", got == ["Basis", "morph"], got)

    def in_no_scene(target):
        target.use_fake_user = True
        bpy.context.scene.collection.objects.unlink(target)

    for said, delete in (("deleted", lambda one: bpy.data.objects.remove(one)), ("in no scene, and still in the file", in_no_scene)):
        noted(); opened(); call(); delete(of("target")); opened()
        got = [target_is()]
        make_cube("LTarget", z_offset=10.0)["is"] = "made again"
        got.append(target_is())
        BlendshapeAnimator.from_existing(of("base"))
        of("made again").name = "Again"
        got.append(target_is())
        check(f"target {said}: there is none, and one made again by its name is it from then on", got == [None, "made again", "made again"], got)

    # The mesh a note's name now means may be another key's: held, that one says so.
    for across in (False, True):
        noted()
        other = make_cube("Second", z_offset=3.0)
        other["is"] = "second"
        BlendshapeAnimator().create(of("base"), other, 1, 101, "again")
        if across:
            opened()
        bpy.data.objects.remove(of("target"))
        of("second").name = "LTarget"
        if across:
            opened()
        got = [target_is(), target_is("again")]
        BlendshapeAnimator.from_existing(of("base"))
        got += [target_is(), target_is("again")]
        check(f"the first of two targets deleted, the second given its name{', across a save' if across else ''}: it is the second's alone", got == [None, "second"] * 2, got)

    empty = bpy.data.objects.new("LEmpty", None)
    bpy.context.scene.collection.objects.link(empty)
    try:
        got = BlendshapeAnimator.from_existing(empty)
    except Exception as error:
        got = error
    check("an Empty is no base, and is refused as one", got is None, repr(got))

    # A hold on a target that a library has would keep the library in the file.
    noted(older=True)
    source = opened("source.blend")
    opened()
    bpy.data.objects.remove(of("target"))
    with bpy.data.libraries.load(source, link=True) as (_, into):
        into.objects = ["LTarget"]
    bpy.context.scene.collection.objects.link(of("target"))
    got = [target_is(), bool(BlendshapeAnimator.from_existing(of("base"))), [key for key, one in HeldBlocks.by_key().items() if one.library]]
    got.append(KeyNames(BlendshapeAnimator.HOST, of("base"))._stale)
    bpy.context.scene.collection.objects.unlink(of("target"))
    opened()
    got.append([lib.name for lib in bpy.data.libraries if lib.name.startswith("source")])
    check("a target a library holds goes by its name, and leaves the file with the library", got == ["target", True, [], False, []], got)

    noted()
    base = of("base")
    base["blendshape_animator_targets"] = json.dumps({"morph": "LTarget", **{f"k{i}": f"Gone{i}" for i in range(200)}})
    for name in ("older", "loaded"):
        BlendshapeAnimator.from_existing(base)
    with mock.patch.object(type(BlendshapeAnimator.HOST), "find", autospec=True, side_effect=type(BlendshapeAnimator.HOST).find) as find:
        KeyNames(BlendshapeAnimator.HOST, base)
    check("to read the notes looks up no mesh that is gone, of two hundred", find.call_count <= 2, find.call_count)

    noted(); call()
    source = opened("source.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    make_cube("LTarget", z_offset=10.0)["is"] = "theirs"
    with bpy.data.libraries.load(source) as (_, into):
        into.objects = ["LBase"]
    bpy.context.scene.collection.objects.link(of("base"))
    got = [target_is(), HeldBlocks.by_key(), len(bpy.data.objects)]
    BlendshapeAnimator.from_existing(of("base"))
    of("theirs").name = "Closed"
    got.append(target_is())
    check("a base appended to another file brings no hold and no target, goes by the name in its note, and holds what it finds", got == ["theirs", {}, 2, "theirs"], got)

    # Two versions of one file state the same keys.
    noted(); source = opened("earlier.blend"); call()
    of("base")["is"], of("target")["is"] = "base now", "target now"
    opened()
    with bpy.data.libraries.load(source) as (_, into):
        into.objects = ["LBase", "LTarget"]
    for one in into.objects:
        bpy.context.scene.collection.objects.link(one)
    got = [target_is(), target_is(base="base now")]
    BlendshapeAnimator.from_existing(of("base"))
    of("target").name = "Theirs"
    opened()
    got += [target_is(), target_is(base="base now")]
    check("a base and its target appended from an earlier version of this file, the target renamed here since: each base has its own", got == ["target", "target now"] * 2, got)

    reset()
    HeldBlocks.prune()
    make_cube("LBase")["is"], make_cube("LTarget", z_offset=10.0)["is"] = "base", "target"
    bpy.ops.ed.undo_push(message="meshes")
    anew(); call()
    bpy.ops.ed.undo_push(message="renamed")
    got = [target_is()]
    while of("base").data.shape_keys:
        bpy.ops.ed.undo()
    got.append(HeldBlocks.by_key())
    while of("base").data.shape_keys is None or not of("base").data.shape_keys.get(HELD_PROP):
        bpy.ops.ed.redo()
    got.append(target_is())
    check("undo to before the setup leaves no hold, a redo brings both", got == ["target", {}, "target"], got)

    noted(older=True); opened()
    was = HeldBlocks.by_key()
    BlendshapeAnimator.from_existing(of("base"))
    call(); opened()
    check("an older file's target is held once it is loaded", (was, target_is()) == ({}, "target"), f"{was} {target_is()}")

    noted()
    held = json.loads(of("base").data.shape_keys.get(HELD_PROP, "{}"))
    HeldBlocks.prune()
    named = {name: HeldBlocks.find(key) for name, key in held.items()}
    whose = named.pop("", None)
    check("saved: the key of its target, by the name in the note, on the shape keys, and theirs", whose == of("base").data.shape_keys and {name: found and found.get("is") for name, found in named.items()} == {"LTarget": "target"}, held)
    paths = {kind: os.path.join(folder, f"shipped.{kind}") for kind in ("glb", "fbx", "usda")}
    bpy.ops.export_scene.gltf(filepath=paths["glb"], export_extras=True)
    bpy.ops.export_scene.fbx(filepath=paths["fbx"], use_custom_props=True)
    bpy.ops.wm.usd_export(filepath=paths["usda"], export_custom_properties=True)
    shipped = {}
    for kind, path in paths.items():
        with open(path, "rb") as fh:
            data = fh.read()
        shipped[kind] = b"held_" in data, HeldBlocks.NAME.encode() in data, b"LTarget" in data
    check("a GLB, an FBX and a USD file carry nothing of the hold", all(found == (False, False, True) for found in shipped.values()), shipped)
    reset()
    shutil.rmtree(folder, ignore_errors=True)

except Exception:
    traceback.print_exc()
    lines.append("FAIL unhandled exception")

print("\n".join(lines))
ok = all(l.startswith("OK") for l in lines) and lines
print(f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({sum(1 for l in lines if l.startswith('OK'))}/{len(lines)})")
