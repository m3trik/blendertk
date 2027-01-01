# !/usr/bin/python
# coding=utf-8
"""Smart Bake engine test — Blender port of mayatk's ``test_smart_bake.py`` (the panel is
tentacle's shared ``slots/tools/smart_bake.py``, tested by tentacle's
``tests/test_smart_bake_panel.py``). Every check here needs **bpy**:

``_run_data_internal_export_exclusion_checks`` needs **bpy, not Qt** — it builds a real scene
(a ``data_internal`` carrier via ``DataNodes.ensure_internal()`` plus two ordinary meshes) and
proves the carrier is absent from all three Scene Exporter object-set modes (All Scene Objects /
All Visible Objects / Selected Objects Only), read through ``SceneExporter.objects_to_export``
-- the object set the panel's Scope row hands the export.

``_run_engine_round_trip_checks`` also needs **bpy, not Qt** — exercises
``SmartBake.analyze()``/``get_time_range()``/``bake()``/``restore()`` directly (not through
``TaskManager``) against a plain ``COPY_LOCATION``-constrained cube: the object holds its baked
value exactly even when the constraint's target is moved with no new keyframe (proves the
constraint was actually muted, not merely flagged), and ``SmartBake.restore()`` reverses
everything — action swapped back, constraint unmuted, live constraint-following behavior returns
exactly. Also proves ``analyze()`` correctly flags/omits ``requires_bake`` for a live constraint /
a plain object / an already-muted constraint, and that ``get_time_range()`` auto-detects the
driving constraint target's own keyframe range rather than falling back to the scene playback
range.

``_run_task_manager_wiring_checks`` also needs **bpy, not Qt** — it drives
``env_utils.scene_exporter.task_manager.TaskManager``'s ``smart_bake``/``optimize_keys``/
``tie_all_keyframes``/``snap_keys_to_frame``/``set_bake_animation_range`` (+ revert) task methods
and its ``check_untied_keyframes``/``check_floating_point_keys`` check methods directly against a
constraint-driven object and a hand-built fractional-key rig, then drives the full
``TaskFactory.run_tasks`` dispatch to prove ``TaskManager.run_tasks``'s
``self.run = self.run.with_tasks(tasks)`` line (the Optimize Keys level rides
``ptk.ExportRun``) actually reaches ``smart_bake()`` *before* it runs (``TASK_ORDER`` puts ``smart_bake`` first) — captured
via a plain ``logging.Handler`` on ``TaskManager.logger`` rather than mocking, since the forwarded
flag only ever surfaces as an informational log line (``TaskManager`` has no ``optimize_keys``
constructor knob to assert against directly, and ``SmartBake`` itself never consumes the flag).

``_run_blend_shape_driver_restore_checks`` also needs **bpy, not Qt** — it proves the shape-key
driven-weight bake+restore round trip (fact-set item 7): a ``SCRIPTED``/``SINGLE_PROP`` driver
survives ``bake_blend_shapes`` removing it, because ``SmartBake.restore()`` rebuilds an equivalent
driver (same expression, same variable target) from the snapshot ``bake_session`` took before the
bake, and the rebuilt driver genuinely re-evaluates on a live target change afterward (not a stale
baked value). It also proves the documented rebuild-scope limit: an ``AVERAGE``-type driver (an
otherwise-``SINGLE_PROP``-variable driver whose *type* alone disqualifies it — see
``bake_session.snapshot_blend_shape_driver``'s ``_REBUILDABLE_DRIVER_TYPES`` gate) is skipped with
a warning in ``RestoreResult.warnings`` instead of crashing the restore, and does not block the
other (rebuildable) driver in the SAME session from restoring cleanly.

``_run_driver_bake_restore_regression_checks``/``_run_ik_bake_restore_regression_checks`` also need **bpy, not Qt** -- they prove two concrete regressions: a SCRIPTED driver's baked value holds (does not snap to the live driver's result) once the scene frame moves outside the bake range, then re-evaluates live again exactly after ``SmartBake.restore()``; and a 2-bone IK chain (IK-type constraint on a pose bone) bakes/mutes/restores correctly through the SAME general constraint-mute path as any other constraint, with no dedicated IK subsystem (confirming ``_smart_bake.py``'s divergence-notes item 11 in practice).

``_run_preserve_outside_and_optimize_checks`` also needs **bpy, not Qt** -- proves the two REAL
engine gaps this port pass closed: ``preserve_outside_keys=True`` (the default) copies hand-keyed
frames OUTSIDE the detected bake range onto the fresh baked action with their original values
intact, while ``False`` drops them, since ``bake_keys`` always produces a brand-new Action
containing only the just-baked range (see ``_smart_bake.py``'s ``_copy_outside_range_keys``);
and ``optimize_keys=True`` actually invokes ``AnimUtils.optimize_keys()`` on the baked object(s),
collapsing 8 static freshly-baked transform curves down to the 1 that truly varies (mirroring
the same 9->1 result ``_run_task_manager_wiring_checks`` already proves for
``TaskManager.optimize_keys()``) and records it in ``BakeResult.optimized``, while ``False``
(the default) leaves all 9 untouched.

``_run_backup_mode_checks`` also needs **bpy, not Qt** -- proves ``cmb_backup``'s 3-way mapping
onto the engine's own (pre-existing) ``backup_file`` parameter: Auto (``None``) backs up only a
``delete_inputs`` Base Layer bake, Always (``True``) always does, Never (``False``) never does. Unlike
every other check in this file, ``SmartBake._save_backup`` no-ops on an unsaved scene, so this
one saves a real ``.blend`` under ``tests/temp_tests/`` and cleans up after itself.

``_run_option_parity_checks`` -- mayatk's option keywords (``use_override_layer`` /
``delete_inputs`` / ``mute_drivers``) with mayatk's precedence and auto-backup rule, and what the
shared panel reports of a bake (``BakeResult.deleted`` / ``restorable`` / ``describe()``).

When launched by the Blender harness (``--background --factory-startup``), the bpy-driven
checks run and print the ``===RESULT: PASS/FAIL===`` sentinel ``Run-Tests.ps1`` greps for;
without ``bpy`` there is nothing to assert and the run reports itself skipped. Engine
round-trip coverage (bake analyze/mute/restore against real ``bpy`` state) is exercised
separately during this port's live-Blender verification passes (see ``_smart_bake.py`` /
``bake_session.py`` module docstrings for what was proven).
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MONO = os.path.dirname(REPO)
for p in (REPO, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk")):
    if p not in sys.path:
        sys.path.insert(0, p)


def _run_data_internal_export_exclusion_checks():
    """bpy-driven checks (only meaningful under the Blender test harness) proving the
    ``data_internal`` carrier never appears in any of the three Scene Exporter object-set
    modes. Returns a list of ``"OK ..."``/``"FAIL ..."`` lines, mirroring the ``check()``
    sentinel convention used by the other headless suites in this directory (e.g.
    ``test_curtain.py``, ``test_render_opacity.py``).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy
        import bmesh
        from blendertk.node_utils.data_nodes import DataNodes
        from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter

        def reset():
            if (
                bpy.context.view_layer.objects.active
                and bpy.context.view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.select_all(action="DESELECT")
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)

        def cube(name):
            me = bpy.data.meshes.new(f"{name}_mesh")
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bm.to_mesh(me)
            bm.free()
            o = bpy.data.objects.new(name, me)
            bpy.context.collection.objects.link(o)
            return o

        reset()
        mesh_a = cube("MeshA")
        mesh_b = cube("MeshB")
        # The private carrier is a scene ID property group since 2026-09-18:
        # no object-set mode can sweep it in because it is not an object.
        internal = DataNodes.ensure_internal()
        check(
            "data_internal carrier is a scene property, not an object",
            internal is not None and bpy.data.objects.get(DataNodes.INTERNAL) is None,
        )
        # A fresh headless link doesn't retroactively refresh view_layer.objects — reading it
        # immediately after linking yields stale None entries (confirmed live); get_visible_
        # geometry()'s default pool walks exactly that collection, so force the refresh first.
        bpy.context.view_layer.update()

        # ---- "All Scene Objects" (export_mode == "all")
        all_names = {o.name for o in SceneExporter.objects_to_export("all")}
        check(
            "All Scene Objects excludes data_internal",
            DataNodes.INTERNAL not in all_names,
            str(all_names),
        )
        check(
            "All Scene Objects includes both meshes",
            {"MeshA", "MeshB"} <= all_names,
            str(all_names),
        )

        # ---- "All Visible Objects" (export_mode == "visible", the default/fallback)
        visible_names = {o.name for o in SceneExporter.objects_to_export("visible")}
        check(
            "All Visible Objects excludes data_internal",
            DataNodes.INTERNAL not in visible_names,
            str(visible_names),
        )
        check(
            "All Visible Objects includes both meshes",
            {"MeshA", "MeshB"} <= visible_names,
            str(visible_names),
        )

        # ---- "Selected Objects Only" (export_mode == "selected") — realistic usage, the
        # carrier is not part of the user's selection (it's an internal-only bookkeeping node).
        bpy.ops.object.select_all(action="DESELECT")
        mesh_a.select_set(True)
        mesh_b.select_set(True)
        selected_names = {o.name for o in SceneExporter.objects_to_export("selected")}
        check(
            "Selected Objects Only excludes data_internal when not selected",
            DataNodes.INTERNAL not in selected_names,
            str(selected_names),
        )
        check(
            "Selected Objects Only includes both selected meshes",
            {"MeshA", "MeshB"} <= selected_names,
            str(selected_names),
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("data_internal export-exclusion harness raised", False, repr(e))

    return lines


def _reset_smart_bake_regression_scene():
    """Clear objects/actions/armatures between the bpy-driven regression checks below -- each
    check builds its own scene from scratch."""
    import bpy

    if (
        bpy.context.view_layer.objects.active
        and bpy.context.view_layer.objects.active.mode != "OBJECT"
    ):
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    for a in list(bpy.data.actions):
        bpy.data.actions.remove(a, do_unlink=True)
    for arm in list(bpy.data.armatures):
        bpy.data.armatures.remove(arm, do_unlink=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 50
    scene.frame_set(1)


def _run_engine_round_trip_checks():
    """bpy-driven checks (only meaningful under the Blender test harness) exercising
    ``SmartBake.analyze()``/``get_time_range()``/``bake()``/``restore()`` directly against a
    plain ``COPY_LOCATION``-constrained cube. Returns ``"OK ..."``/``"FAIL ..."`` lines (see
    ``_run_data_internal_export_exclusion_checks``'s docstring for the sentinel convention).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy
        import bmesh
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            if (
                bpy.context.view_layer.objects.active
                and bpy.context.view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.select_all(action="DESELECT")
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            for a in list(bpy.data.actions):
                bpy.data.actions.remove(a)

        def cube(name="Box"):
            me = bpy.data.meshes.new(f"{name}_mesh")
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=2.0)
            bm.to_mesh(me)
            bm.free()
            o = bpy.data.objects.new(name, me)
            bpy.context.collection.objects.link(o)
            return o

        def spawn_empty(name="Empty", loc=(0.0, 0.0, 0.0)):
            o = bpy.data.objects.new(name, None)
            o.location = loc
            bpy.context.collection.objects.link(o)
            return o

        def key_loc(obj, frame, loc):
            obj.location = loc
            obj.keyframe_insert(data_path="location", frame=frame)

        def world_pos(obj):
            bpy.context.view_layer.update()
            deps = bpy.context.evaluated_depsgraph_get()
            eo = obj.evaluated_get(deps)
            return tuple(round(v, 4) for v in eo.matrix_world.translation)

        def approx3(a, b, tol=1e-3):
            return all(abs(x - y) <= tol for x, y in zip(a, b))

        # ==================== analyze(): constraint detection ====================
        reset()
        target = spawn_empty("Target", (0.0, 0.0, 0.0))
        key_loc(target, 5, (0.0, 0.0, 0.0))
        key_loc(target, 30, (10.0, 0.0, 0.0))

        driven = cube("Driven")
        c = driven.constraints.new("COPY_LOCATION")
        c.name = "CopyLoc"
        c.target = target

        plain = cube("Plain")

        muted_target = spawn_empty("MutedTarget", (0.0, 0.0, 0.0))
        key_loc(muted_target, 5, (0.0, 0.0, 0.0))
        key_loc(muted_target, 30, (5.0, 0.0, 0.0))
        muted_obj = cube("MutedDriven")
        mc = muted_obj.constraints.new("COPY_LOCATION")
        mc.target = muted_target
        mc.mute = True

        baker = SmartBake(objects=[driven, plain, muted_obj], bake_blend_shapes=False)
        analysis = baker.analyze()

        check(
            "analyze() flags a live-constrained object requires_bake True",
            "Driven" in analysis and analysis["Driven"].requires_bake,
            f"{analysis.get('Driven')}",
        )
        check(
            "analyze() gives a plain (unconstrained) object no entry -> requires_bake False",
            "Plain" not in analysis,
        )
        check(
            "analyze() ignores an already-muted constraint -> requires_bake False",
            "MutedDriven" not in analysis,
        )
        check(
            "analyze() records the live constraint's own name",
            analysis["Driven"].driven_sources.get("constraint") == [c.name],
            f"{analysis['Driven'].driven_sources}",
        )

        # ==================== get_time_range(): auto-detect vs scene fallback ====================
        scene = bpy.context.scene
        detected = baker.get_time_range(analysis)
        check(
            "get_time_range() auto-detects the constraint target's own key range (5, 30)",
            detected == (5, 30),
            f"{detected}",
        )

        empty_baker = SmartBake(objects=[plain], bake_blend_shapes=False)
        empty_analysis = empty_baker.analyze()
        fallback = empty_baker.get_time_range(empty_analysis)
        check(
            "get_time_range() falls back to the scene playback range with no driven sources",
            fallback == (int(scene.frame_start), int(scene.frame_end)),
            f"{fallback} vs scene ({scene.frame_start}, {scene.frame_end})",
        )

        # An animated parent carries a target past its own keys (mayatk's
        # TestTimeRangeFromAnimatedAncestor): the range covers the parent's.
        carrier = spawn_empty("Carrier", (0.0, 0.0, 0.0))
        key_loc(carrier, 1, (0.0, 0.0, 0.0))
        key_loc(carrier, 60, (40.0, 0.0, 0.0))
        carried = spawn_empty("CarriedTarget", (0.0, 0.0, 0.0))
        carried.parent = carrier
        key_loc(carried, 1, (0.0, 0.0, 0.0))
        key_loc(carried, 20, (5.0, 0.0, 0.0))
        follower = cube("Follower")
        follow = follower.constraints.new("COPY_LOCATION")
        follow.target = carried
        follower_baker = SmartBake(objects=[follower], bake_blend_shapes=False)
        carried_range = follower_baker.get_time_range(follower_baker.analyze())
        check(
            "get_time_range() covers the target's animated parent (1, 60)",
            carried_range == (1, 60),
            f"{carried_range}",
        )

        # ==================== bake() + restore(): full round trip ====================
        reset()
        scene = bpy.context.scene
        rt_target = spawn_empty("RTTarget", (0.0, 0.0, 0.0))
        key_loc(rt_target, 1, (0.0, 0.0, 0.0))
        key_loc(rt_target, 20, (10.0, 0.0, 0.0))

        rt = cube("RT")
        rt_constraint = rt.constraints.new("COPY_LOCATION")
        rt_constraint.name = "CopyLoc"
        rt_constraint.target = rt_target

        check(
            "RT has no pre-bake action (purely constraint-driven)",
            rt.animation_data is None or rt.animation_data.action is None,
        )

        result = SmartBake.run(objects=[rt], bake_blend_shapes=False)
        check("bake() reports RT as baked", "RT" in result.baked, f"{result.baked}")
        check("BakeResult.success is True", result.success is True)
        check(
            "bake() created a fresh action on RT",
            rt.animation_data is not None and rt.animation_data.action is not None,
        )
        baked_action_name = rt.animation_data.action.name
        check("bake() muted the CopyLoc constraint", rt_constraint.mute is True)
        check(
            "BakeResult.muted_constraints recorded CopyLoc",
            result.muted_constraints == ["CopyLoc"],
            f"{result.muted_constraints}",
        )
        check(
            "bake() recorded a restorable session id",
            bool(result.session_id),
            f"{result.session_id}",
        )

        scene.frame_set(10)
        baked_pos = world_pos(rt)

        # Move the constraint's target with NO new keyframe -- a live constraint would drag RT
        # along with it; a muted one must not.
        rt_target.location = (999.0, 999.0, 999.0)
        held_pos = world_pos(rt)
        check(
            "baked value HOLDS when the muted constraint's target moves with no new key",
            approx3(held_pos, baked_pos),
            f"held={held_pos} baked={baked_pos}",
        )

        restore_result = SmartBake.restore(result.session_id)
        check(
            "restore() succeeds with no warnings",
            restore_result.success and restore_result.warnings == [],
            f"{restore_result.warnings}",
        )
        check(
            "restore() reassigns RT's original (None) action",
            rt.animation_data is None or rt.animation_data.action is None,
        )
        check(
            "restore() deletes the baked action datablock",
            baked_action_name not in bpy.data.actions,
        )
        check("restore() unmutes the CopyLoc constraint", rt_constraint.mute is False)

        live_pos = world_pos(rt)
        check(
            "after restore, RT again follows the (already-moved) target LIVE",
            approx3(live_pos, (999.0, 999.0, 999.0)),
            f"{live_pos}",
        )

        # A second, independent move proves this is live tracking, not a coincidental value.
        rt_target.location = (42.0, -7.0, 3.0)
        live_pos2 = world_pos(rt)
        check(
            "RT continues to live-follow the target after a second move (behavior returns EXACTLY)",
            approx3(live_pos2, (42.0, -7.0, 3.0)),
            f"{live_pos2}",
        )

        check(
            "no bake sessions remain after restore",
            SmartBake.list_sessions() == [],
            f"{SmartBake.list_sessions()}",
        )

        # ==================== a SHARED original Action's keep-alive flip ====================
        # Two constrained objects holding one Action: the bake pins it (use_fake_user) once
        # per object, and the second object's record read the value the FIRST flip had
        # just set -- so restore, walking the records in order, left it pinned for good.
        # Added: 2026-09-27
        reset()
        sh_target = spawn_empty("ShTarget")
        key_loc(sh_target, 1, (0.0, 0.0, 0.0))
        key_loc(sh_target, 10, (5.0, 0.0, 0.0))
        sh_objs = []
        for sh_name in ("ShA", "ShB"):
            sh_obj = spawn_empty(sh_name)
            sh_obj.constraints.new("COPY_ROTATION").target = sh_target
            sh_objs.append(sh_obj)
        sh_objs[0].keyframe_insert(data_path="scale", frame=1)
        sh_action = sh_objs[0].animation_data.action
        sh_objs[1].animation_data_create()
        sh_objs[1].animation_data.action = sh_action
        sh_objs[1].animation_data.action_slot = sh_objs[0].animation_data.action_slot
        sh_result = SmartBake.run(objects=sh_objs, bake_blend_shapes=False)
        SmartBake.restore(sh_result.session_id)
        check(
            "restore() unpins an original Action two baked objects shared",
            sorted(sh_result.baked) == ["ShA", "ShB"]
            and all(o.animation_data.action == sh_action for o in sh_objs)
            and sh_action.use_fake_user is False,
            f"baked={sorted(sh_result.baked)} fake_user={sh_action.use_fake_user}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("smart_bake engine round-trip harness raised", False, repr(e))

    return lines


def _run_driver_bake_restore_regression_checks():
    """Regression: a SCRIPTED driver forwarding another object's animated value onto
    ``location.x`` must (1) survive a ``SmartBake`` bake as a *held* value once muted -- even when
    the scene frame moves outside the bake range to a point where the live driver expression
    would evaluate completely differently -- and (2) re-evaluate live again, exactly, once
    ``SmartBake.restore()`` unmutes it. Returns ``"OK ..."``/``"FAIL ..."`` lines (see
    ``_run_data_internal_export_exclusion_checks``'s docstring for the sentinel convention).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        _reset_smart_bake_regression_scene()
        scene = bpy.context.scene

        # A driven value with a distinctly different key OUTSIDE the intended bake range, so a
        # live-vs-baked divergence at that frame is unambiguous.
        source = bpy.data.objects.new("DriverSource", None)
        bpy.context.collection.objects.link(source)
        for f, v in [(1, 0.0), (10, 5.0), (20, 10.0), (30, 999.0)]:
            source.location.x = v
            source.keyframe_insert("location", index=0, frame=f)

        target = bpy.data.objects.new("DriverTarget", None)
        bpy.context.collection.objects.link(target)
        fcurve = target.driver_add("location", 0)
        drv = fcurve.driver
        drv.type = "SCRIPTED"
        drv.expression = "src"
        var = drv.variables.new()
        var.name = "src"
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = "OBJECT"
        var.targets[0].id = source
        var.targets[0].data_path = "location.x"

        scene.frame_set(30)
        bpy.context.view_layer.update()
        check(
            "sanity: driver forwards source's frame-30 value live, pre-bake",
            abs(target.location.x - 999.0) < 1e-3,
            f"{target.location.x}",
        )

        scene.frame_set(10)
        bpy.context.view_layer.update()

        baker = SmartBake(objects=[target], sample_by=1, use_override_layer=True)
        analysis = baker.analyze()
        check(
            "driver detected on target",
            "DriverTarget" in analysis
            and "driver" in analysis["DriverTarget"].driven_sources,
            f"{analysis}",
        )

        result = baker.bake(analysis, time_range=(1, 20))
        check("bake reports success", result.success, f"{result}")
        check(
            "session id recorded", result.session_id is not None, f"{result.session_id}"
        )
        check("driver fcurve muted after bake", fcurve.mute is True, f"{fcurve.mute}")

        scene.frame_set(20)
        bpy.context.view_layer.update()
        check(
            "baked value at the last baked frame matches the source's key there (~10.0)",
            abs(target.location.x - 10.0) < 0.5,
            f"{target.location.x}",
        )

        scene.frame_set(30)  # outside the (1, 20) bake range
        bpy.context.view_layer.update()
        baked_at_30 = target.location.x
        check(
            "regression: baked value at frame 30 does NOT jump to the live driver's 999.0",
            abs(baked_at_30 - 999.0) > 1.0,
            f"baked_at_30={baked_at_30}",
        )

        restore_result = SmartBake.restore(result.session_id)
        check("restore reports success", restore_result.success, f"{restore_result}")
        check(
            "restore reports no warnings",
            restore_result.warnings == [],
            f"{restore_result.warnings}",
        )
        check(
            "driver unmuted back to its prior (False) state",
            fcurve.mute is False,
            f"{fcurve.mute}",
        )

        scene.frame_set(30)
        bpy.context.view_layer.update()
        check(
            "driver re-evaluates live again exactly after restore (999.0 at frame 30)",
            abs(target.location.x - 999.0) < 1e-3,
            f"{target.location.x}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("driver bake+restore regression harness raised", False, repr(e))

    return lines


def _run_ik_bake_restore_regression_checks():
    """Regression: a 2-bone IK chain (IK-type constraint on the tip bone, targeting an animated
    empty) must bake and restore correctly through the SAME general constraint-mute path used for
    any other constraint -- confirming ``_smart_bake.py``'s divergence-notes claim (item 11: no
    dedicated IK subsystem needed) actually holds in practice, not just in theory. Returns
    ``"OK ..."``/``"FAIL ..."`` lines.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        _reset_smart_bake_regression_scene()
        scene = bpy.context.scene

        arm_data = bpy.data.armatures.new("Rig")
        arm_obj = bpy.data.objects.new("Rig", arm_data)
        bpy.context.collection.objects.link(arm_obj)
        bpy.context.view_layer.objects.active = arm_obj

        bpy.ops.object.mode_set(mode="EDIT")
        eb = arm_data.edit_bones
        b1 = eb.new("Bone1")
        b1.head = (0, 0, 0)
        b1.tail = (0, 0, 1)
        b2 = eb.new("Bone2")
        b2.head = (0, 0, 1)
        b2.tail = (0, 0, 2)
        b2.parent = b1
        b2.use_connect = True
        bpy.ops.object.mode_set(mode="OBJECT")

        ik_target = bpy.data.objects.new("IKTarget", None)
        bpy.context.collection.objects.link(ik_target)
        for f, loc in [(1, (0.3, 0, 1.8)), (10, (0.6, 0, 1.5)), (20, (0.2, 0, 1.9))]:
            ik_target.location = loc
            ik_target.keyframe_insert("location", frame=f)

        pbone = arm_obj.pose.bones["Bone2"]
        con = pbone.constraints.new("IK")
        con.target = ik_target
        con.chain_count = 2

        def tip_world():
            bpy.context.view_layer.update()
            return tuple(arm_obj.matrix_world @ pbone.tail)

        scene.frame_set(10)
        pre_bake_tip_10 = tip_world()

        baker = SmartBake(objects=[arm_obj], sample_by=1, use_override_layer=True)
        analysis = baker.analyze()
        key = "Rig:Bone2"
        check(
            "IK constraint bucketed under 'ik', not 'constraint' (no separate IK subsystem)",
            key in analysis
            and "ik" in analysis[key].driven_sources
            and "constraint" not in analysis[key].driven_sources,
            f"{analysis}",
        )

        result = baker.bake(analysis, time_range=(1, 20))
        check("IK bake reports success", result.success, f"{result}")
        check(
            "IK constraint muted after bake (plain constraint-mute path)",
            con.mute is True,
            f"{con.mute}",
        )

        scene.frame_set(10)
        baked_tip_10 = tip_world()
        check(
            "baked pose at frame 10 matches the pre-bake live IK-solved pose",
            all(abs(a - b) < 1e-3 for a, b in zip(pre_bake_tip_10, baked_tip_10)),
            f"pre={pre_bake_tip_10} baked={baked_tip_10}",
        )

        # Move the IK target far away and re-key it -- since the constraint is muted, the tip
        # must hold its baked pose rather than re-solving toward the new target.
        ik_target.location = (50, 50, 50)
        ik_target.keyframe_insert("location", frame=10)
        moved_tip_10 = tip_world()
        check(
            "moving the IK target while muted does not perturb the baked pose",
            all(abs(a - b) < 1e-3 for a, b in zip(baked_tip_10, moved_tip_10)),
            f"baked={baked_tip_10} after_move={moved_tip_10}",
        )

        restore_result = SmartBake.restore(result.session_id)
        check("IK restore reports success", restore_result.success, f"{restore_result}")
        check(
            "IK restore reports no warnings",
            restore_result.warnings == [],
            f"{restore_result.warnings}",
        )
        check("IK constraint unmuted after restore", con.mute is False, f"{con.mute}")

        live_tip_after_restore = tip_world()
        check(
            "live IK resumes and tracks the moved target (diverges from the stale baked pose)",
            any(abs(a - b) > 0.5 for a, b in zip(baked_tip_10, live_tip_after_restore)),
            f"baked={baked_tip_10} live_after_restore={live_tip_after_restore}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("IK bake+restore regression harness raised", False, repr(e))

    return lines


def _run_preserve_outside_and_optimize_checks():
    """bpy-driven checks proving the two REAL engine gaps closed by this port pass:
    ``SmartBake(preserve_outside_keys=...)`` and ``SmartBake(optimize_keys=...)``.

    ``preserve_outside_keys``: a COPY_LOCATION-constrained cube also carries hand-keyed
    ``rotation_euler.z`` keys at frames 60/80 -- well outside the (5, 10) range the constraint
    drives/gets baked over. ``bake_keys`` (``nla.bake`` with ``use_current_action=False``)
    confirmed live (see ``_smart_bake.py``'s ``_copy_outside_range_keys`` docstring) always
    produces a brand-new Action containing ONLY the baked range, so with the default
    ``preserve_outside_keys=True`` those two hand-keyed frames must survive (copied onto the new
    baked action's matching channel) with their ORIGINAL values intact; with
    ``preserve_outside_keys=False`` they must NOT appear at all -- the new action holds only the
    freshly baked (5, 10) range.

    ``optimize_keys``: a COPY_LOCATION-constrained cube whose target only varies on
    ``location.x`` (the other 8 baked transform channels are static) proves
    ``optimize_keys=False`` (default) leaves all 9 freshly-baked curves untouched, while
    ``optimize_keys=True`` actually invokes ``AnimUtils.optimize_keys()`` on the baked object and
    collapses the 8 static ones away (down to the 1 that truly varies) -- mirroring the exact
    9->1 result already proven for ``TaskManager.optimize_keys()`` in
    ``_run_task_manager_wiring_checks`` -- and records the object in
    ``BakeResult.optimized``. Returns ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    ``_run_data_internal_export_exclusion_checks``.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy
        import bmesh

        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def cube(name):
            me = bpy.data.meshes.new(f"{name}_mesh")
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bm.to_mesh(me)
            bm.free()
            o = bpy.data.objects.new(name, me)
            bpy.context.collection.objects.link(o)
            return o

        def build_driven_with_outside_keys(name):
            """A COPY_LOCATION-constrained cube (target keyed 5..10) that ALSO carries a
            hand-keyed rotation OUTSIDE that range, at frames 60/80."""
            target = bpy.data.objects.new(f"{name}Target", None)
            bpy.context.collection.objects.link(target)
            target.location = (0.0, 0.0, 0.0)
            target.keyframe_insert("location", frame=5)
            target.location = (10.0, 0.0, 0.0)
            target.keyframe_insert("location", frame=10)

            driven = cube(name)
            c = driven.constraints.new("COPY_LOCATION")
            c.name = "CopyLoc"
            c.target = target

            driven.rotation_euler = (0.0, 0.0, 0.1)
            driven.keyframe_insert("rotation_euler", frame=60, index=2)
            driven.rotation_euler = (0.0, 0.0, 0.5)
            driven.keyframe_insert("rotation_euler", frame=80, index=2)
            return driven

        # ==================== preserve_outside_keys=True (the default) ====================
        _reset_smart_bake_regression_scene()
        driven_true = build_driven_with_outside_keys("PreserveTrue")
        baker_true = SmartBake(objects=[driven_true], bake_blend_shapes=False)
        check(
            "preserve_outside_keys defaults to True",
            baker_true.preserve_outside_keys is True,
        )
        result_true = baker_true.bake(baker_true.analyze(), time_range=(5, 10))
        check(
            "preserve-True bake reports success", result_true.success, f"{result_true}"
        )

        rot_fc_true = next(
            fc
            for fc in AnimUtils.get_fcurves([driven_true])
            if fc.data_path == "rotation_euler" and fc.array_index == 2
        )
        frames_true = sorted(k.co.x for k in rot_fc_true.keyframe_points)
        check(
            "preserve_outside_keys=True keeps the hand-keyed frames 60 and 80",
            60.0 in frames_true and 80.0 in frames_true,
            f"{frames_true}",
        )
        check(
            "preserve_outside_keys=True preserves the ORIGINAL values at those frames",
            abs(rot_fc_true.evaluate(60) - 0.1) < 1e-3
            and abs(rot_fc_true.evaluate(80) - 0.5) < 1e-3,
            f"60->{rot_fc_true.evaluate(60)} 80->{rot_fc_true.evaluate(80)}",
        )
        if result_true.session_id:
            SmartBake.restore(result_true.session_id)

        # ==================== preserve_outside_keys=False ====================
        _reset_smart_bake_regression_scene()
        driven_false = build_driven_with_outside_keys("PreserveFalse")
        baker_false = SmartBake(
            objects=[driven_false], bake_blend_shapes=False, preserve_outside_keys=False
        )
        result_false = baker_false.bake(baker_false.analyze(), time_range=(5, 10))
        check(
            "preserve-False bake reports success",
            result_false.success,
            f"{result_false}",
        )

        rot_fc_false = next(
            fc
            for fc in AnimUtils.get_fcurves([driven_false])
            if fc.data_path == "rotation_euler" and fc.array_index == 2
        )
        frames_false = sorted(k.co.x for k in rot_fc_false.keyframe_points)
        check(
            "preserve_outside_keys=False drops the hand-keyed frames 60 and 80",
            60.0 not in frames_false and 80.0 not in frames_false,
            f"{frames_false}",
        )
        check(
            "preserve_outside_keys=False leaves ONLY the freshly baked (5, 10) range",
            bool(frames_false) and all(5.0 <= f <= 10.0 for f in frames_false),
            f"{frames_false}",
        )
        if result_false.session_id:
            SmartBake.restore(result_false.session_id)

        # ========= preserve_outside_keys: exact-boundary frames (off-by-one guard) =========
        # A hand-key sitting EXACTLY at the bake range's start/end frame must NOT be duplicated
        # (the freshly baked curve already carries a correctly-evaluated key at that same exact
        # frame — inserting the original point too would either overwrite it or create ambiguity)
        # while a hand-key one frame OUTSIDE either boundary must still survive untouched.
        _reset_smart_bake_regression_scene()
        target_b = bpy.data.objects.new("BoundaryTarget", None)
        bpy.context.collection.objects.link(target_b)
        target_b.location = (0.0, 0.0, 0.0)
        target_b.keyframe_insert("location", frame=5)
        target_b.location = (10.0, 0.0, 0.0)
        target_b.keyframe_insert("location", frame=10)

        driven_b = cube("Boundary")
        cb = driven_b.constraints.new("COPY_LOCATION")
        cb.name = "CopyLoc"
        cb.target = target_b
        for frame, val in ((4, 0.11), (5, 0.22), (10, 0.33), (11, 0.44)):
            driven_b.rotation_euler = (0.0, 0.0, val)
            driven_b.keyframe_insert("rotation_euler", frame=frame, index=2)

        baker_b = SmartBake(objects=[driven_b], bake_blend_shapes=False)
        result_b = baker_b.bake(baker_b.analyze(), time_range=(5, 10))
        check("boundary bake reports success", result_b.success, f"{result_b}")

        rot_fc_b = next(
            fc
            for fc in AnimUtils.get_fcurves([driven_b])
            if fc.data_path == "rotation_euler" and fc.array_index == 2
        )
        pts_b = sorted((k.co.x, k.co.y) for k in rot_fc_b.keyframe_points)
        counts = {x: sum(1 for f, _v in pts_b if f == x) for x in (5.0, 10.0)}
        check(
            "no duplicate keyframe_point is created exactly at the start/end boundary",
            counts[5.0] == 1 and counts[10.0] == 1,
            f"{pts_b}",
        )
        val4 = next((v for f, v in pts_b if f == 4.0), None)
        val11 = next((v for f, v in pts_b if f == 11.0), None)
        check(
            "keys one frame OUTSIDE either boundary (4 and 11) survive with original values",
            val4 is not None
            and abs(val4 - 0.11) < 1e-3
            and val11 is not None
            and abs(val11 - 0.44) < 1e-3,
            f"4->{val4} 11->{val11}",
        )
        if result_b.session_id:
            SmartBake.restore(result_b.session_id)

        # ===== preserve_outside_keys: sample_by tail-gap (nla.bake step-size off-by-one) =====
        # Confirmed live: nla.bake's `step` walks frame_start upward in fixed increments and does
        # NOT force a final sample exactly at frame_end when the range isn't evenly divisible by
        # it -- step=3 over (5, 10) bakes only frames 5 and 8, never 10. A hand-key at frame 9
        # (nominally "inside" (5, 10), but past the LAST frame nla.bake actually sampled) must
        # still be preserved -- comparing against the nominal range instead of the baked curve's
        # own real extent would otherwise silently drop it (neither baked nor preserved).
        _reset_smart_bake_regression_scene()
        target_g = bpy.data.objects.new("GapTarget", None)
        bpy.context.collection.objects.link(target_g)
        target_g.location = (0.0, 0.0, 0.0)
        target_g.keyframe_insert("location", frame=5)
        target_g.location = (10.0, 0.0, 0.0)
        target_g.keyframe_insert("location", frame=10)

        driven_g = cube("TailGap")
        cg = driven_g.constraints.new("COPY_LOCATION")
        cg.name = "CopyLoc"
        cg.target = target_g
        driven_g.rotation_euler = (0.0, 0.0, 0.99)
        driven_g.keyframe_insert("rotation_euler", frame=9, index=2)

        baker_g = SmartBake(objects=[driven_g], sample_by=3, bake_blend_shapes=False)
        result_g = baker_g.bake(baker_g.analyze(), time_range=(5, 10))
        check(
            "tail-gap bake (sample_by=3) reports success",
            result_g.success,
            f"{result_g}",
        )

        loc_fc_g = next(
            fc
            for fc in AnimUtils.get_fcurves([driven_g])
            if fc.data_path == "location" and fc.array_index == 0
        )
        baked_frames_g = sorted(k.co.x for k in loc_fc_g.keyframe_points)
        check(
            "sample_by=3 over (5, 10) really does stop short of frame_end (proves the gap "
            "this check targets is real, not hypothetical)",
            10.0 not in baked_frames_g,
            f"{baked_frames_g}",
        )

        rot_fc_g = next(
            fc
            for fc in AnimUtils.get_fcurves([driven_g])
            if fc.data_path == "rotation_euler" and fc.array_index == 2
        )
        val9 = next((k.co.y for k in rot_fc_g.keyframe_points if k.co.x == 9.0), None)
        check(
            "a hand-key in the sample_by tail gap (frame 9) is preserved, not silently dropped",
            val9 is not None and abs(val9 - 0.99) < 1e-3,
            f"{sorted((k.co.x, k.co.y) for k in rot_fc_g.keyframe_points)}",
        )
        if result_g.session_id:
            SmartBake.restore(result_g.session_id)

        # ==================== optimize_keys=False (default) vs True ====================
        def build_partially_varying_rig(name):
            target = bpy.data.objects.new(f"{name}Target", None)
            bpy.context.collection.objects.link(target)
            target.location.x = 0.0
            target.keyframe_insert("location", frame=1, index=0)
            target.location.x = 5.0
            target.keyframe_insert("location", frame=20, index=0)

            driven = cube(name)
            c = driven.constraints.new("COPY_LOCATION")
            c.name = "CopyLoc"
            c.target = target
            return driven

        check(
            "optimize_keys defaults to False on a plain SmartBake",
            SmartBake().optimize_keys is False,
        )

        _reset_smart_bake_regression_scene()
        driven_no_opt = build_partially_varying_rig("OptOff")
        baker_no_opt = SmartBake(objects=[driven_no_opt], bake_blend_shapes=False)
        result_no_opt = baker_no_opt.bake(baker_no_opt.analyze(), time_range=(1, 20))
        check("optimize_keys=False bake reports success", result_no_opt.success)
        check(
            "optimize_keys=False leaves all 9 freshly-baked transform curves untouched",
            len(AnimUtils.get_fcurves([driven_no_opt])) == 9,
            f"{len(AnimUtils.get_fcurves([driven_no_opt]))}",
        )
        check(
            "BakeResult.optimized stays empty when optimize_keys=False",
            result_no_opt.optimized == [],
            f"{result_no_opt.optimized}",
        )
        if result_no_opt.session_id:
            SmartBake.restore(result_no_opt.session_id)

        _reset_smart_bake_regression_scene()
        driven_opt = build_partially_varying_rig("OptOn")
        baker_opt = SmartBake(
            objects=[driven_opt], bake_blend_shapes=False, optimize_keys=True
        )
        result_opt = baker_opt.bake(baker_opt.analyze(), time_range=(1, 20))
        check(
            "optimize_keys=True bake reports success",
            result_opt.success,
            f"{result_opt}",
        )
        check(
            "BakeResult.optimized records the baked object",
            result_opt.optimized == ["OptOn"],
            f"{result_opt.optimized}",
        )
        post_curves = AnimUtils.get_fcurves([driven_opt])
        check(
            "optimize_keys=True actually invoked AnimUtils.optimize_keys and collapsed the "
            "8 static baked curves, leaving only the 1 that truly varies",
            len(post_curves) == 1,
            f"{len(post_curves)} fcurve(s) remain: "
            f"{[f'{fc.data_path}[{fc.array_index}]' for fc in post_curves]}",
        )
        if result_opt.session_id:
            SmartBake.restore(result_opt.session_id)

        # ========= optimize_keys=True on a BLEND-SHAPE bake (shape_keys datablock) =========
        # Proves optimize_keys is invoked against the mesh's `shape_keys` datablock -- not just
        # object-level transform bakes -- since `optimize_keys`'s underlying `_actions()` only
        # inspects `obj.animation_data`, never `obj.data.shape_keys.animation_data`. Two shape
        # keys are each independently driven (one truly varies over the bake range, one is
        # driven by a constant expression); after baking + optimizing, the constant one must
        # collapse away entirely, leaving only the one that actually varies.
        def build_driven_shape_key_mesh(name):
            target = bpy.data.objects.new(f"{name}Target", None)
            bpy.context.collection.objects.link(target)
            target.location.x = 0.0
            target.keyframe_insert("location", frame=1, index=0)
            target.location.x = 10.0
            target.keyframe_insert("location", frame=20, index=0)

            mesh_obj = cube(name)
            mesh_obj.shape_key_add(name="Basis")
            kb_varying = mesh_obj.shape_key_add(name="Varying")
            kb_static = mesh_obj.shape_key_add(name="Static")

            drv_v = kb_varying.driver_add("value").driver
            drv_v.type = "SCRIPTED"
            drv_v.expression = "x / 10.0"
            var_v = drv_v.variables.new()
            var_v.name = "x"
            var_v.type = "SINGLE_PROP"
            var_v.targets[0].id_type = "OBJECT"
            var_v.targets[0].id = target
            var_v.targets[0].data_path = "location.x"

            drv_s = kb_static.driver_add("value").driver
            drv_s.type = "SCRIPTED"
            drv_s.expression = "0.5"

            return mesh_obj

        _reset_smart_bake_regression_scene()
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 20
        mesh_bs = build_driven_shape_key_mesh("BsOpt")

        baker_bs = SmartBake(
            objects=[mesh_bs], bake_blend_shapes=True, optimize_keys=True
        )
        result_bs = baker_bs.bake(baker_bs.analyze(), time_range=(1, 20))
        check(
            "blend-shape optimize bake reports success",
            result_bs.success,
            f"{result_bs}",
        )
        check(
            "BakeResult.optimized includes the shape-key mesh object",
            "BsOpt" in result_bs.optimized,
            f"{result_bs.optimized}",
        )

        post_sk_curves = AnimUtils.get_fcurves([mesh_bs.data.shape_keys])
        check(
            "optimize_keys=True on a blend-shape bake collapsed the constant-valued shape-key "
            "curve, leaving only the one that truly varies",
            len(post_sk_curves) == 1
            and post_sk_curves[0].data_path == 'key_blocks["Varying"].value',
            f"{[fc.data_path for fc in post_sk_curves]}",
        )
        if result_bs.session_id:
            SmartBake.restore(result_bs.session_id)
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("preserve_outside_keys/optimize_keys harness raised", False, repr(e))

    return lines


def _run_skip_reason_checks():
    """Every analyzed key ends in ``baked`` or ``skipped``, and every skipped one says why
    (``BakeResult.skip_reasons``, mirror of mayatk's). mayatk's twin once lost a keyed AND
    constrained object from BOTH lists: Maya routes that object through a ``pairBlend`` and
    its driver walk read the object's own curve as the driver (backlog 2026-09-15). Blender
    has no pairBlend -- an unmuted constraint is a source whatever its influence, so the same
    object bakes here; pinned so the twins cannot drift apart on it.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy

        from blendertk.anim_utils.smart_bake._smart_bake import (
            BakeAnalysis,
            BakeResult,
            SmartBake,
        )

        for o in list(bpy.data.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 10

        target = bpy.data.objects.new("SkipTarget", None)
        scene.collection.objects.link(target)
        for frame, x in ((1, 0.0), (10, 5.0)):
            target.location.x = x
            target.keyframe_insert("location", index=0, frame=frame)
        cube = bpy.data.objects.new("SkipKeyedAndConstrained", None)
        scene.collection.objects.link(cube)
        for frame, y in ((1, 3.0), (10, -3.0)):
            cube.location.y = y
            cube.keyframe_insert("location", index=1, frame=frame)
        con = cube.constraints.new("COPY_LOCATION")
        con.target = target

        result = SmartBake(objects=[cube]).bake()
        check(
            "a keyed AND constrained object bakes (no pairBlend walk to misread)",
            cube.name in result.baked,
            f"baked={sorted(result.baked)} skipped={result.skipped}",
        )

        plain = BakeAnalysis(object="SkipPlain")
        unbaked = SmartBake(objects=[]).bake(analysis={"SkipPlain": plain})
        check(
            "an analysed key with nothing to bake is skipped WITH a reason",
            unbaked.skipped == ["SkipPlain"]
            and bool(unbaked.skip_reasons.get("SkipPlain")),
            f"skipped={unbaked.skipped} reasons={unbaked.skip_reasons}",
        )
        check(
            "every skipped key has a reason, and nothing else does",
            set(result.skip_reasons) == set(result.skipped)
            and set(unbaked.skip_reasons) == set(unbaked.skipped),
            f"{result.skip_reasons} / {unbaked.skip_reasons}",
        )

        probe = BakeResult()
        probe.skip("a", "first")
        probe.skip("a", "second")
        probe.skip("a", "first")
        check(
            "skip() joins distinct reasons once each",
            probe.skip_reasons == {"a": "first; second"} and probe.skipped == ["a"] * 3,
            repr(probe.skip_reasons),
        )
        # `declined` is what the bake REFUSED: a key with nothing to bake is
        # skipped, not declined, and a report counting it inflated every run.
        probe.skip("b", "nothing to bake: no live source")
        probe.skip("c", "nothing to bake: no live source")
        probe.skip("c", "its bake keyed nothing")
        check(
            "declined: refusals only, each with only its refusal reasons",
            probe.declined == {"a": "first; second", "c": "its bake keyed nothing"}
            and unbaked.declined == {},
            f"{probe.declined} / {unbaked.declined}",
        )
        if cube.name in result.baked and result.session_id:
            SmartBake.restore(result.session_id)
        for obj in (cube, target):  # leave the scene as the next checks expect it
            bpy.data.objects.remove(obj, do_unlink=True)
    except Exception as exc:  # noqa: BLE001 -- reported as a FAIL line
        import traceback

        check("skip-reason checks ran", False, f"{exc!r}\n{traceback.format_exc()}")
    return lines


def _run_backup_mode_checks():
    """bpy-driven checks proving ``cmb_backup``'s 3-way mapping onto
    ``SmartBake(backup_file=...)`` -- ``None`` (Auto) backs up only a ``delete_inputs`` Base Layer bake,
    ``True`` (Always) always backs up, ``False`` (Never) never backs up -- against a REAL saved
    ``.blend`` (``SmartBake._save_backup`` no-ops on an unsaved scene, unlike every other check
    in this file, which is why this one saves to ``tests/temp_tests/`` and cleans up after
    itself). Returns ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    ``_run_data_internal_export_exclusion_checks``.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    import os

    here = os.path.dirname(os.path.abspath(__file__))
    temp_dir = os.path.join(here, "temp_tests")
    scene_path = os.path.join(temp_dir, "smart_bake_backup_probe.blend")
    # The scene's incremental-save folder (``ptk.Workspace.backup_dir``), where
    # mayatk's backups of a scene go too -- never beside the scene.
    backup_dir = os.path.join(
        temp_dir, "incrementalSave", "smart_bake_backup_probe.blend"
    )
    expected_backup_path = os.path.join(
        backup_dir, "smart_bake_backup_probe_prebake.blend"
    )
    beside_scene_path = os.path.join(
        temp_dir, "smart_bake_backup_probe_prebake.blend"
    )

    try:
        import bpy
        import bmesh

        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        os.makedirs(temp_dir, exist_ok=True)

        def cube(name):
            me = bpy.data.meshes.new(f"{name}_mesh")
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bm.to_mesh(me)
            bm.free()
            o = bpy.data.objects.new(name, me)
            bpy.context.collection.objects.link(o)
            return o

        def build_driven_rig(name):
            target = bpy.data.objects.new(f"{name}Target", None)
            bpy.context.collection.objects.link(target)
            target.location = (0.0, 0.0, 0.0)
            target.keyframe_insert("location", frame=1)
            target.location = (5.0, 0.0, 0.0)
            target.keyframe_insert("location", frame=10)

            driven = cube(name)
            c = driven.constraints.new("COPY_LOCATION")
            c.name = "CopyLoc"
            c.target = target
            return driven

        def clear_backup_file():
            if os.path.exists(expected_backup_path):
                os.remove(expected_backup_path)

        _reset_smart_bake_regression_scene()
        bpy.ops.wm.save_as_mainfile(filepath=scene_path)
        check(
            "scene saved to a real path for the backup probe (SmartBake._save_backup no-ops "
            "on an unsaved scene)",
            bpy.data.filepath == scene_path,
            bpy.data.filepath,
        )

        # ---- Auto (None): no backup for a plain (no delete_inputs) bake ----
        clear_backup_file()
        _reset_smart_bake_regression_scene()
        driven_a1 = build_driven_rig("AutoNoDelete")
        result_a1 = SmartBake.run(
            objects=[driven_a1],
            bake_blend_shapes=False,
            backup_file=None,
            delete_inputs=False,
        )
        check(
            "Auto (None) does NOT back up a plain bake",
            result_a1.backup_path is None and not os.path.exists(expected_backup_path),
            f"{result_a1.backup_path}",
        )
        if result_a1.session_id:
            SmartBake.restore(result_a1.session_id)

        # ---- Auto (None): backs up a delete_inputs Base Layer bake (the one non-restorable path) ----
        clear_backup_file()
        _reset_smart_bake_regression_scene()
        driven_a2 = build_driven_rig("AutoDelete")
        result_a2 = SmartBake.run(
            objects=[driven_a2],
            bake_blend_shapes=False,
            backup_file=None,
            use_override_layer=False,
            delete_inputs=True,
        )
        check(
            "Auto (None) DOES back up a delete_inputs Base Layer bake",
            bool(result_a2.backup_path) and os.path.exists(expected_backup_path),
            f"{result_a2.backup_path}",
        )

        # ---- Always (True): backs up even without delete_inputs ----
        clear_backup_file()
        _reset_smart_bake_regression_scene()
        driven_always = build_driven_rig("Always")
        result_always = SmartBake.run(
            objects=[driven_always],
            bake_blend_shapes=False,
            backup_file=True,
            delete_inputs=False,
        )
        check(
            "Always (True) backs up even without delete_inputs",
            bool(result_always.backup_path) and os.path.exists(expected_backup_path),
            f"{result_always.backup_path}",
        )
        check(
            "the backup lands in the scene's incremental-save folder, not beside it",
            os.path.normcase(result_always.backup_path or "")
            == os.path.normcase(expected_backup_path)
            and not os.path.exists(beside_scene_path),
            f"{result_always.backup_path}",
        )
        if result_always.session_id:
            SmartBake.restore(result_always.session_id)

        # ---- Never (False): never backs up, even a delete_inputs Base Layer bake ----
        clear_backup_file()
        _reset_smart_bake_regression_scene()
        driven_never = build_driven_rig("Never")
        result_never = SmartBake.run(
            objects=[driven_never],
            bake_blend_shapes=False,
            backup_file=False,
            use_override_layer=False,
            delete_inputs=True,
        )
        check(
            "Never (False) does not back up even a delete_inputs Base Layer bake",
            result_never.backup_path is None
            and not os.path.exists(expected_backup_path),
            f"{result_never.backup_path}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("backup-mode harness raised", False, repr(e))
    finally:
        try:
            if os.path.exists(expected_backup_path):
                os.remove(expected_backup_path)
        except OSError:
            pass
        try:
            if os.path.exists(scene_path):
                os.remove(scene_path)
        except OSError:
            pass
        import shutil

        shutil.rmtree(backup_dir, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(backup_dir))  # only when now empty
        except OSError:
            pass
        if os.path.exists(beside_scene_path):
            os.remove(beside_scene_path)

    return lines


def _run_task_manager_wiring_checks():
    """bpy-driven checks proving the 7 ``task_manager.py`` methods that consume
    ``anim_utils.smart_bake``/``_anim_utils`` (``smart_bake``, ``optimize_keys``,
    ``tie_all_keyframes``, ``snap_keys_to_frame``, ``set_bake_animation_range`` +
    ``revert_bake_animation_range``, ``check_untied_keyframes``, ``check_floating_point_keys``)
    behave as documented, and that ``TaskManager.run_tasks``'s
    ``run.optimize_keys_level`` forwarding actually reaches ``smart_bake()`` before it runs.
    Returns ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    :func:`_run_data_internal_export_exclusion_checks`.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import logging

        import bpy
        import bmesh

        from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            if (
                bpy.context.view_layer.objects.active
                and bpy.context.view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.select_all(action="DESELECT")
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            for a in list(bpy.data.actions):
                bpy.data.actions.remove(a)
            bpy.context.scene.frame_start = 1
            bpy.context.scene.frame_end = 250

        def empty(name):
            o = bpy.data.objects.new(name, None)
            bpy.context.collection.objects.link(o)
            return o

        def cube(name):
            me = bpy.data.meshes.new(f"{name}_mesh")
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bm.to_mesh(me)
            bm.free()
            o = bpy.data.objects.new(name, me)
            bpy.context.collection.objects.link(o)
            return o

        class _ListHandler(logging.Handler):
            def __init__(self):
                super().__init__()
                self.messages = []

            def emit(self, record):
                self.messages.append(record.getMessage())

        # ---- check_floating_point_keys / check_untied_keyframes / snap / tie -------------
        reset()
        rig = cube("WiringCube1")
        rig.keyframe_insert(data_path="scale", frame=3.3, index=0)
        rig.scale[0] = 2.0
        rig.keyframe_insert(data_path="scale", frame=17.7, index=0)
        rig.rotation_euler[2] = 0.0
        rig.keyframe_insert(data_path="rotation_euler", frame=5, index=2)
        rig.rotation_euler[2] = 1.0
        rig.keyframe_insert(data_path="rotation_euler", frame=20, index=2)

        tm = SceneExporter(log_level="DEBUG").task_manager
        tm.objects = [rig]

        passed, _ = tm.check_floating_point_keys(True)
        check("check_floating_point_keys detects fractional keys", passed is False)

        passed, _ = tm.check_untied_keyframes(True)
        check(
            "check_untied_keyframes detects mismatched curve extents", passed is False
        )

        tm.snap_keys_to_frame()
        scale_fc = next(
            fc for fc in AnimUtils.get_fcurves([rig]) if fc.data_path == "scale"
        )
        frames = sorted(k.co.x for k in scale_fc.keyframe_points)
        check(
            "snap_keys_to_frame snaps to whole frames",
            frames == [3.0, 18.0],
            str(frames),
        )

        passed, msgs = tm.check_floating_point_keys(True)
        check(
            "check_floating_point_keys passes after snap", passed is True and msgs == []
        )

        tm.tie_all_keyframes()
        scale_fc = next(
            fc for fc in AnimUtils.get_fcurves([rig]) if fc.data_path == "scale"
        )
        rot_fc = next(
            fc
            for fc in AnimUtils.get_fcurves([rig])
            if fc.data_path == "rotation_euler"
        )
        s_frames = sorted(k.co.x for k in scale_fc.keyframe_points)
        r_frames = sorted(k.co.x for k in rot_fc.keyframe_points)
        check(
            "tie_all_keyframes adds matching bookend keys",
            s_frames[0] == r_frames[0] and s_frames[-1] == r_frames[-1],
            f"scale={s_frames} rot={r_frames}",
        )

        passed, msgs = tm.check_untied_keyframes(True)
        check("check_untied_keyframes passes after tie", passed is True and msgs == [])

        # ---- smart_bake / optimize_keys / set+revert_bake_animation_range -----------------
        reset()
        source = empty("WiringSource")
        source.location.x = 0.0
        source.keyframe_insert(data_path="location", frame=2, index=0)
        source.location.x = 5.0
        source.keyframe_insert(data_path="location", frame=15, index=0)

        target = cube("WiringTarget")
        con = target.constraints.new("COPY_LOCATION")
        con.target = source

        tm2 = SceneExporter(log_level="DEBUG").task_manager
        tm2.objects = [target]

        check("_has_keyframes False before bake", tm2._has_keyframes is False)

        try:
            tm2.optimize_keys()
            tm2.tie_all_keyframes()
            tm2.snap_keys_to_frame()
            noop_ok = True
        except Exception as e:  # pragma: no cover
            noop_ok = False
            check("pre-bake no-keyframe methods raised", False, repr(e))
        if noop_ok:
            check("pre-bake no-keyframe methods do not raise", True)

        tm2.smart_bake()
        check(
            "smart_bake assigns a fresh Action",
            target.animation_data is not None
            and target.animation_data.action is not None,
        )
        check("smart_bake mutes the constraint by default", con.mute is True)
        check(
            "smart_bake records a session id",
            getattr(tm2, "_bake_session_id", None) is not None,
        )
        session2 = tm2._bake_session_id
        check("_has_keyframes True after bake", tm2._has_keyframes is True)

        before = len(AnimUtils.get_fcurves([target]))
        tm2.optimize_keys()
        after = len(AnimUtils.get_fcurves([target]))
        check(
            "optimize_keys runs after bake without raising",
            after <= before,
            f"{before}->{after}",
        )

        tm2.tie_all_keyframes()
        tm2.snap_keys_to_frame()
        whole = all(
            abs(k.co.x - round(k.co.x)) < 1e-6
            for fc in AnimUtils.get_fcurves([target])
            for k in fc.keyframe_points
        )
        check("post-bake tie/snap keep keys on whole frames", whole)

        result = tm2.set_bake_animation_range()
        scene = bpy.context.scene
        frames_all = [
            k.co.x for fc in AnimUtils.get_fcurves([target]) for k in fc.keyframe_points
        ]
        expected = (int(min(frames_all)), int(max(frames_all)))
        check(
            "set_bake_animation_range sets scene range to keyed extent",
            (scene.frame_start, scene.frame_end) == expected,
            f"actual=({scene.frame_start},{scene.frame_end}) expected={expected}",
        )
        # Regression guard: the FBX writer bakes over the SCENE range, and the
        # TaskFactory's set_/revert_ pair fires when run_tasks returns — BEFORE
        # the write. Returning a prior value here re-armed that pairing and made
        # the whole task inert (the FBX shipped at the original range).
        check(
            "set_bake_animation_range returns None (too-early revert stays disarmed)",
            result is None,
            f"returned {result!r}",
        )
        check(
            "the range restore is staged as a deferred restore instead",
            "frame_range" in tm2._deferred_restores,
            f"staged={sorted(tm2._deferred_restores)}",
        )

        tm2.run_deferred_restores()
        check(
            "run_deferred_restores restores the scene range",
            (scene.frame_start, scene.frame_end) == (1, 250),
        )
        check(
            "the staged-restore ledger is empty afterwards",
            not tm2._deferred_restores,
        )

        # The session's restore is STAGED by smart_bake (2026-09-13) and ran with
        # the deferred restores above: the constraint is live again, the marker
        # is cleared, and a second restore of the same session has nothing left.
        check(
            "SmartBake.restore cleans up the session",
            con.mute is False
            and tm2._bake_session_id is None
            and SmartBake.restore(session2).success is False,
            f"mute={con.mute} marker={tm2._bake_session_id!r}",
        )

        # ---- NLA-only / data-level animation awareness (2026-08-01 fix) -------------------
        # AnimUtils._actions reads only o.animation_data.action, so an action pushed to
        # an NLA strip (no active action) or shape-key/data-level animation was invisible
        # to set_bake_animation_range AND to every anim check — while the FBX write bakes
        # the evaluated scene: wrong bake range + vacuously green checks.
        reset()
        nla_obj = cube("WiringNlaCube")
        nla_obj.location.x = 0.0
        nla_obj.keyframe_insert(data_path="location", frame=5, index=0)
        nla_obj.location.x = 4.0
        nla_obj.keyframe_insert(data_path="location", frame=30, index=0)
        nla_act = nla_obj.animation_data.action
        nla_track = nla_obj.animation_data.nla_tracks.new()
        nla_strip = nla_track.strips.new("WiringStrip", 40, nla_act)
        nla_obj.animation_data.action = None  # NLA-only: invisible to get_fcurves

        tm5 = SceneExporter(log_level="DEBUG").task_manager
        tm5.objects = [nla_obj]
        check(
            "NLA-only object is invisible to the active-action reader (the gap)",
            tm5._has_keyframes is False and AnimUtils.get_fcurves([nla_obj]) == [],
        )
        extent = AnimUtils.get_animated_extent([nla_obj])
        check(
            "get_animated_extent covers the strip extent in scene time",
            extent == (nla_strip.frame_start, nla_strip.frame_end),
            f"extent={extent} strip=({nla_strip.frame_start},{nla_strip.frame_end})",
        )
        muted_track = nla_obj.animation_data.nla_tracks.new()
        muted_strip = muted_track.strips.new("WiringStripMuted", 200, nla_act)
        muted_strip.mute = True
        check(
            "muted strips are skipped by the extent",
            AnimUtils.get_animated_extent([nla_obj]) == extent,
            f"{AnimUtils.get_animated_extent([nla_obj])}",
        )
        tm5.set_bake_animation_range()
        scene5 = bpy.context.scene
        check(
            "set_bake_animation_range covers an NLA-only strip",
            (scene5.frame_start, scene5.frame_end)
            == (int(nla_strip.frame_start), int(nla_strip.frame_end)),
            f"actual=({scene5.frame_start},{scene5.frame_end})",
        )
        tm5.run_deferred_restores()

        handler5 = _ListHandler()
        tm5.logger.addHandler(handler5)
        passed_u, msgs_u = tm5.check_untied_keyframes(True)
        passed_f, msgs_f = tm5.check_floating_point_keys(True)
        warns5 = [
            m for m in handler5.messages if "NLA/data-level animation present" in m
        ]
        check(
            "anim checks stay green on active actions but WARN once about unseen animation",
            passed_u is True
            and msgs_u == []
            and passed_f is True
            and msgs_f == []
            and len(warns5) == 1,
            f"warns={warns5}",
        )
        check(
            "the warning names the first check that hit it",
            bool(warns5) and "check_untied_keyframes" in warns5[0],
            f"{warns5}",
        )
        tm5.logger.removeHandler(handler5)

        # shape-key (data-level) animation: same gap, fcurve-range branch
        reset()
        sk_obj = cube("WiringShapeKeyCube")
        sk_obj.shape_key_add(name="Basis")
        kb = sk_obj.shape_key_add(name="Key1")
        kb.value = 0.0
        kb.keyframe_insert("value", frame=2)
        kb.value = 1.0
        kb.keyframe_insert("value", frame=77)

        tm6 = SceneExporter(log_level="DEBUG").task_manager
        tm6.objects = [sk_obj]
        check(
            "shape-key-only animation is invisible to the active-action reader",
            tm6._has_keyframes is False,
        )
        extent6 = AnimUtils.get_animated_extent([sk_obj])
        check(
            "get_animated_extent covers shape-key (data-level) fcurves",
            extent6 == (2.0, 77.0),
            f"{extent6}",
        )
        tm6.set_bake_animation_range()
        check(
            "set_bake_animation_range covers data-level animation",
            (bpy.context.scene.frame_start, bpy.context.scene.frame_end) == (2, 77),
            f"({bpy.context.scene.frame_start},{bpy.context.scene.frame_end})",
        )
        tm6.run_deferred_restores()
        check(
            "has_nla_or_data_animation flags the shape-key action (and not an empty scope)",
            AnimUtils.has_nla_or_data_animation([sk_obj]) is True
            and AnimUtils.has_nla_or_data_animation([]) is False,
        )
        handler6 = _ListHandler()
        tm6.logger.addHandler(handler6)
        tm6.check_framerate("film")  # a real FRAME_RATES key -> the check is ON
        warns6 = [
            m for m in handler6.messages if "NLA/data-level animation present" in m
        ]
        check(
            "check_framerate also raises the unseen-animation advisory",
            len(warns6) == 1 and "check_framerate" in warns6[0],
            f"warns={warns6}",
        )
        tm6.logger.removeHandler(handler6)

        # ---- _optimize_keys_level forwarding reaches smart_bake() before it logs --------
        reset()
        source2 = empty("WiringSource2")
        source2.location.x = 0.0
        source2.keyframe_insert(data_path="location", frame=1, index=0)
        source2.location.x = 8.0
        source2.keyframe_insert(data_path="location", frame=24, index=0)
        target2 = cube("WiringTarget2")
        con2 = target2.constraints.new("COPY_LOCATION")
        con2.target = source2

        tm3 = SceneExporter(log_level="DEBUG").task_manager
        tm3.objects = [target2]
        handler = _ListHandler()
        tm3.logger.addHandler(handler)

        ok = tm3.run_tasks(
            {
                "smart_bake": True,
                "optimize_keys": True,
                "tie_all_keyframes": True,
                "snap_keys_to_frame": True,
                "set_bake_animation_range": True,
            }
        )
        check("run_tasks full pipeline returns True", ok is True)
        # The whole point of the staging seam: run_tasks has returned (so every
        # set_/revert_ pair has already fired) yet the frame range the FBX
        # writer will read is STILL the one the task set.
        scene3 = bpy.context.scene
        frames3 = [
            k.co.x
            for fc in AnimUtils.get_fcurves(tm3.objects)
            for k in fc.keyframe_points
        ]
        expected3 = (int(min(frames3)), int(max(frames3)))
        check(
            "scene range set by the task survives run_tasks (reaches the write)",
            (scene3.frame_start, scene3.frame_end) == expected3,
            f"actual=({scene3.frame_start},{scene3.frame_end}) expected={expected3}",
        )
        tm3.run_deferred_restores()
        check(
            "…and is restored once the post-write cleanups run",
            (scene3.frame_start, scene3.frame_end) == (1, 250),
        )
        check(
            "_optimize_keys_level set before smart_bake runs",
            tm3.run.optimize_keys_level is True,
        )
        check(
            "smart_bake's log reflects the forwarded flag",
            any("optimize_keys will run next" in m for m in handler.messages),
        )

        # Same dispatch WITHOUT optimize_keys in the task dict — proves the forwarding is
        # state-driven (reads what was actually requested), not always-on.
        reset()
        source3 = empty("WiringSource3")
        source3.location.x = 0.0
        source3.keyframe_insert(data_path="location", frame=1, index=0)
        source3.location.x = 3.0
        source3.keyframe_insert(data_path="location", frame=10, index=0)
        target3 = cube("WiringTarget3")
        con3 = target3.constraints.new("COPY_LOCATION")
        con3.target = source3

        tm4 = SceneExporter(log_level="DEBUG").task_manager
        tm4.objects = [target3]
        handler2 = _ListHandler()
        tm4.logger.addHandler(handler2)
        tm4.run_tasks({"smart_bake": True})
        check(
            "_optimize_keys_level False when task absent from the dispatch dict",
            tm4.run.optimize_keys_level is False,
        )
        check(
            "smart_bake's log omits the forwarded-flag line when disabled",
            not any("optimize_keys will run next" in m for m in handler2.messages),
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("task_manager wiring harness raised", False, repr(e))

    return lines


def _run_exporter_bake_restore_checks():
    """bpy-driven checks proving ``SceneExporter.perform_export`` restores the
    smart_bake session in its ``finally`` — on BOTH the success path and the
    failed-check path.  Regression (2026-08-01 audit): the exporter stored
    ``_bake_session_id`` but nothing ever consumed it, so every export with
    Smart Bake on permanently muted the user's constraints/drivers and left
    the baked Action in place, despite the task's "restorable" contract.
    Returns ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    :func:`_run_data_internal_export_exclusion_checks`.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    import shutil

    export_dir = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "temp_tests",
        "exporter_bake_restore",
    )
    try:
        import bpy
        import bmesh

        from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            for session_id in reversed(SmartBake.list_sessions()):
                SmartBake.restore(session_id)
            if (
                bpy.context.view_layer.objects.active
                and bpy.context.view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.select_all(action="DESELECT")
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            for a in list(bpy.data.actions):
                bpy.data.actions.remove(a)
            bpy.context.scene.frame_start = 1
            bpy.context.scene.frame_end = 250

        def constrained_cube(suffix):
            source = bpy.data.objects.new(f"RestoreSource{suffix}", None)
            bpy.context.collection.objects.link(source)
            source.location.x = 0.0
            source.keyframe_insert(data_path="location", frame=1, index=0)
            source.location.x = 4.0
            source.keyframe_insert(data_path="location", frame=12, index=0)
            me = bpy.data.meshes.new(f"RestoreTarget{suffix}_mesh")
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=1.0)
            bm.to_mesh(me)
            bm.free()
            target = bpy.data.objects.new(f"RestoreTarget{suffix}", me)
            bpy.context.collection.objects.link(target)
            con = target.constraints.new("COPY_LOCATION")
            con.target = source
            return target, con

        os.makedirs(export_dir, exist_ok=True)

        # ---- success path: export completes, then the finally restores ----
        reset()
        target, con = constrained_cube("A")
        exporter = SceneExporter(log_level="DEBUG")
        ok = exporter.perform_export(
            export_dir,
            objects=[target],
            output_name="bake_restore_wiring",
            tasks={"smart_bake": True},
        )
        check("perform_export succeeds with smart_bake on", ok is True)
        check(
            "FBX deliverable written",
            bool(exporter.export_path) and os.path.isfile(exporter.export_path),
            str(exporter.export_path),
        )
        check("constraint unmuted after export (restore ran)", con.mute is False)
        check(
            "baked Action swapped back off the target",
            target.animation_data is None or target.animation_data.action is None,
        )
        check(
            "session id cleared on the task manager",
            getattr(exporter.task_manager, "_bake_session_id", None) is None,
        )
        check(
            "no bake session left in the manifest",
            not list(SmartBake.list_sessions()),
        )

        # ---- failed-check path: export blocked AFTER the bake — the finally
        # must still restore (this is the path that used to leak the bake) ----
        reset()
        target2, con2 = constrained_cube("B")
        target2.hide_set(True)  # trips check_hidden_geometry
        exporter2 = SceneExporter(log_level="DEBUG")
        ok2 = exporter2.perform_export(
            export_dir,
            objects=[target2],
            output_name="bake_restore_blocked",
            tasks={"smart_bake": True, "check_hidden_geometry": True},
        )
        check("failed check blocks the export", ok2 is False)
        check(
            "no deliverable written for the blocked export",
            not os.path.isfile(os.path.join(export_dir, "bake_restore_blocked.fbx")),
        )
        check(
            "constraint unmuted after BLOCKED export (finally restored)",
            con2.mute is False,
        )
        check(
            "no bake session left after blocked export",
            not list(SmartBake.list_sessions()),
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("exporter bake-restore harness raised", False, repr(e))
    finally:
        shutil.rmtree(export_dir, ignore_errors=True)

    return lines


def _run_blend_shape_driver_restore_checks():
    """bpy-driven checks proving the shape-key driven-weight bake+restore round trip (fact-set
    item 7): a ``SCRIPTED``/``SINGLE_PROP`` driver is rebuilt by ``SmartBake.restore()`` from the
    snapshot ``bake_session.snapshot_blend_shape_driver`` took before ``bake_blend_shapes()``
    destructively removed it, and genuinely re-evaluates afterward; an ``AVERAGE``-type driver in
    the SAME session is outside the documented rebuild scope and must be skipped with a warning,
    never a crash, without blocking the rebuildable driver from restoring. Returns
    ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    :func:`_run_data_internal_export_exclusion_checks`.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy

        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            for session_id in reversed(SmartBake.list_sessions()):
                SmartBake.restore(session_id)
            if (
                bpy.context.view_layer.objects.active
                and bpy.context.view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.select_all(action="DESELECT")
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            for a in list(bpy.data.actions):
                bpy.data.actions.remove(a)
            bpy.context.scene.frame_start = 1
            bpy.context.scene.frame_end = 250

        def eval_key(mesh_obj, key_name, frame):
            scene = bpy.context.scene
            scene.frame_set(frame)
            depsgraph = bpy.context.evaluated_depsgraph_get()
            sk_eval = mesh_obj.evaluated_get(depsgraph).data.shape_keys
            return sk_eval.key_blocks[key_name].value

        reset()
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 10

        bpy.ops.mesh.primitive_cube_add()
        target = bpy.context.active_object
        target.name = "DriverTarget"
        for frame, x, y in ((1, 0.0, 0.2), (10, 10.0, 0.8)):
            target.location.x = x
            target.location.y = y
            target.keyframe_insert(data_path="location", index=0, frame=frame)
            target.keyframe_insert(data_path="location", index=1, frame=frame)

        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        mesh = bpy.context.active_object
        mesh.name = "ShapeMesh"
        mesh.shape_key_add(name="Basis")
        kb1 = mesh.shape_key_add(name="Key1")
        kb2 = mesh.shape_key_add(name="Key2")

        drv1 = kb1.driver_add("value").driver
        drv1.type = "SCRIPTED"
        drv1.expression = "x / 10.0"
        var1 = drv1.variables.new()
        var1.name = "x"
        var1.type = "SINGLE_PROP"
        var1.targets[0].id_type = "OBJECT"
        var1.targets[0].id = target
        var1.targets[0].data_path = "location.x"

        # AVERAGE-type driver — outside the SCRIPTED/SINGLE_PROP rebuild scope (item 7) even
        # though its lone variable is itself SINGLE_PROP; the DRIVER TYPE disqualifies it.
        drv2 = kb2.driver_add("value").driver
        drv2.type = "AVERAGE"
        var2 = drv2.variables.new()
        var2.name = "y"
        var2.type = "SINGLE_PROP"
        var2.targets[0].id_type = "OBJECT"
        var2.targets[0].id = target
        var2.targets[0].data_path = "location.y"

        result = SmartBake.run(
            objects=[mesh, target], bake_blend_shapes=True, sample_by=1
        )
        check("bake succeeded", result.success, f"baked={result.baked}")
        check("bake recorded a restorable session", result.session_id is not None)

        sk = mesh.data.shape_keys
        check(
            "bake removed both shape-key drivers",
            bool(sk.animation_data) and len(sk.animation_data.drivers) == 0,
        )
        check(
            "bake wrote plain keyframes for the driven weights",
            bool(sk.animation_data) and sk.animation_data.action is not None,
        )

        v1 = eval_key(mesh, "Key1", 1)
        v10 = eval_key(mesh, "Key1", 10)
        check(
            "baked Key1 values match the sampled driver expression (x/10)",
            abs(v1 - 0.0) < 0.02 and abs(v10 - 1.0) < 0.02,
            f"v1={v1:.3f} v10={v10:.3f}",
        )

        restore_result = SmartBake.restore(result.session_id)
        check("restore reported success", restore_result.success)
        check(
            "restore rebuilt Key1's driver",
            f"{mesh.name}.Key1" in restore_result.blend_shapes_restored,
            f"{restore_result.blend_shapes_restored}",
        )
        check(
            "restore warned about the non-rebuildable Key2 driver",
            any("Key2" in w for w in restore_result.warnings),
            f"{restore_result.warnings}",
        )
        check(
            "restore_result.success stayed True despite Key2's warning",
            restore_result.success,
        )
        check(
            "Key2 not falsely reported as restored",
            f"{mesh.name}.Key2" not in restore_result.blend_shapes_restored,
        )

        sk = mesh.data.shape_keys
        rebuilt_drivers = {fc.data_path: fc.driver for fc in sk.animation_data.drivers}
        rebuilt = rebuilt_drivers.get('key_blocks["Key1"].value')
        check(
            "Key1 driver rebuilt with the same expression",
            bool(rebuilt) and rebuilt.expression == "x / 10.0",
            getattr(rebuilt, "expression", None),
        )
        var = rebuilt.variables[0] if rebuilt else None
        check(
            "Key1 driver rebuilt targeting the same object/data_path",
            bool(var)
            and var.targets[0].id is target
            and var.targets[0].data_path == "location.x",
        )
        check(
            "Key2 driver correctly left un-rebuilt (out of scope)",
            'key_blocks["Key2"].value' not in rebuilt_drivers,
        )

        # Live-behavior-returns proof: detach the target's own keyed action (it only existed to
        # drive time-range detection / the pre-bake sample), then move it to a value never seen
        # during the bake and confirm the REBUILT driver re-evaluates it, not a stale baked value.
        target.animation_data_clear()
        target.location.x = 6.0
        v_live = eval_key(mesh, "Key1", 1)
        check(
            "rebuilt driver re-evaluates on a live target change (x=6 -> 0.6)",
            abs(v_live - 0.6) < 0.02,
            f"v_live={v_live:.3f}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("blend-shape driver bake+restore harness raised", False, repr(e))

    return lines


def _run_session_fidelity_checks():
    """bpy-driven checks for the session-fidelity fixes (2026-08-14 backlog entry): (a) a
    shape-keys datablock carrying BOTH drivers and a hand-keyed action gets both snapshotted
    (the old ``if drivers … elif action`` skipped the action, so restore left the dense
    resample in place, and ``get_time_range`` ignored the action's own key extent); (b) the
    ``use_fake_user`` keep-alive flip only happens when a session can record the prior value,
    and is undone on the skip path (bake produced no new action); (c) ``restore_session``
    reports an object in ``restored_actions`` only when an action was actually reassigned
    (not when ``animation_data`` is gone); (d) restoring a blend-shape driver over one the
    user re-added since the bake completes with a warning — never a raise, never a clobber.
    Returns ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    :func:`_run_data_internal_export_exclusion_checks`.
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy

        from blendertk.anim_utils import _anim_utils
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            for session_id in reversed(SmartBake.list_sessions()):
                SmartBake.restore(session_id)
            if (
                bpy.context.view_layer.objects.active
                and bpy.context.view_layer.objects.active.mode != "OBJECT"
            ):
                bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.object.select_all(action="DESELECT")
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            for a in list(bpy.data.actions):
                bpy.data.actions.remove(a)
            bpy.context.scene.frame_start = 1
            bpy.context.scene.frame_end = 250

        def keyed_target(name, frames=((1, 0.0), (10, 10.0))):
            bpy.ops.mesh.primitive_cube_add()
            t = bpy.context.active_object
            t.name = name
            for frame, x in frames:
                t.location.x = x
                t.keyframe_insert(data_path="location", index=0, frame=frame)
            return t

        def scripted_driver(key_block, target, data_path="location.x", expr="x / 10.0"):
            drv = key_block.driver_add("value").driver
            drv.type = "SCRIPTED"
            drv.expression = expr
            var = drv.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id_type = "OBJECT"
            var.targets[0].id = target
            var.targets[0].data_path = data_path
            return drv

        # ============ (a) drivers + action on ONE shape-keys datablock ============
        reset()
        target = keyed_target("FidTarget")
        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        mesh = bpy.context.active_object
        mesh.name = "FidMesh"
        mesh.shape_key_add(name="Basis")
        kb_a = mesh.shape_key_add(name="KeyA")
        kb_b = mesh.shape_key_add(name="KeyB")
        scripted_driver(kb_a, target)
        # Hand-keyed action on the SAME datablock, extending past the driver
        # target's own key range (1-10) so range detection is distinguishable.
        kb_b.value = 0.0
        kb_b.keyframe_insert(data_path="value", frame=1)
        kb_b.value = 1.0
        kb_b.keyframe_insert(data_path="value", frame=20)

        baker = SmartBake(objects=[mesh, target], bake_blend_shapes=True, sample_by=1)
        analysis = baker.analyze()
        bs_names = (
            analysis["FidMesh"].driven_sources.get("blend_shape", [])
            if "FidMesh" in analysis
            else []
        )
        check(
            "analyze() lists BOTH the driver path and the action path",
            'key_blocks["KeyA"].value' in bs_names
            and 'key_blocks["KeyB"].value' in bs_names,
            f"{bs_names}",
        )
        rng = baker.get_time_range(analysis)
        check(
            "get_time_range() covers the datablock's own action keys too (1-20)",
            rng[0] <= 1 and rng[1] >= 20,
            f"{rng}",
        )

        result = baker.bake(analysis)
        check("drivers+action bake succeeded", result.success, f"{result.baked}")
        check("drivers+action session recorded", result.session_id is not None)

        sk = mesh.data.shape_keys
        fc_b = next(
            (
                fc
                for fc in _anim_utils.AnimUtils._slot_fcurves(sk.animation_data.action)
                if fc.data_path == 'key_blocks["KeyB"].value'
            ),
            None,
        )
        check(
            "fixture: bake densely resampled the hand-keyed KeyB fcurve",
            fc_b is not None and len(fc_b.keyframe_points) > 2,
            f"n={len(fc_b.keyframe_points) if fc_b else None}",
        )

        restore_result = SmartBake.restore(result.session_id)
        fc_b = next(
            (
                fc
                for fc in _anim_utils.AnimUtils._slot_fcurves(sk.animation_data.action)
                if fc.data_path == 'key_blocks["KeyB"].value'
            ),
            None,
        )
        keys_b = sorted(kp.co.x for kp in fc_b.keyframe_points) if fc_b else []
        check(
            "restore rebuilt KeyB's hand-keyed action (original 2 keys, not the resample)",
            keys_b == [1.0, 20.0],
            f"keys={keys_b}",
        )
        check(
            "restore also rebuilt KeyA's driver in the same session",
            f"{mesh.name}.KeyA" in restore_result.blend_shapes_restored,
            f"{restore_result.blend_shapes_restored}",
        )

        # ============ (b) use_fake_user: flip only when recordable ============
        reset()
        target = keyed_target("FakeUserTarget")
        bpy.ops.mesh.primitive_cube_add()
        driven = bpy.context.active_object
        driven.name = "FakeUserDriven"
        driven.location = (1.0, 0.0, 0.0)
        driven.keyframe_insert(data_path="location", frame=1)  # own pre-bake action
        con = driven.constraints.new("COPY_LOCATION")
        con.target = target
        original_action = driven.animation_data.action
        check(
            "fixture: pre-bake action starts with use_fake_user False",
            original_action.use_fake_user is False,
        )

        result = SmartBake(
            objects=[driven, target], bake_blend_shapes=False, restorable=False
        ).execute()
        check("non-restorable bake succeeded", result.success, f"{result.baked}")
        check(
            "non-restorable bake leaves use_fake_user untouched (no session to record it)",
            original_action.use_fake_user is False,
            f"use_fake_user={original_action.use_fake_user}",
        )

        # Skip path: a restorable bake whose bake pass produces NO new action must
        # undo the keep-alive flip (no session entry records it otherwise).
        reset()
        target = keyed_target("SkipTarget")
        bpy.ops.mesh.primitive_cube_add()
        skip_obj = bpy.context.active_object
        skip_obj.name = "SkipDriven"
        skip_obj.location = (1.0, 0.0, 0.0)
        skip_obj.keyframe_insert(data_path="location", frame=1)
        con = skip_obj.constraints.new("COPY_LOCATION")
        con.target = target
        skip_action = skip_obj.animation_data.action

        orig_bake_keys = _anim_utils.AnimUtils.__dict__["bake_keys"]
        _anim_utils.AnimUtils.bake_keys = staticmethod(lambda *a, **k: None)
        try:
            result = SmartBake(
                objects=[skip_obj, target], bake_blend_shapes=False, restorable=True
            ).execute()
        finally:
            _anim_utils.AnimUtils.bake_keys = orig_bake_keys
        check(
            "skip path (bake produced no new action) reports nothing baked",
            not result.baked,
            f"{result.baked}",
        )
        check(
            "skip path leaves use_fake_user unchanged",
            skip_action.use_fake_user is False,
            f"use_fake_user={skip_action.use_fake_user}",
        )

        # ============ (c) restore with animation_data gone ============
        reset()
        target = keyed_target("AdNoneTarget")
        bpy.ops.mesh.primitive_cube_add()
        gone = bpy.context.active_object
        gone.name = "AdNoneDriven"
        gone.location = (1.0, 0.0, 0.0)
        gone.keyframe_insert(data_path="location", frame=1)
        gone_action = gone.animation_data.action
        con = gone.constraints.new("COPY_LOCATION")
        con.target = target

        result = SmartBake(objects=[gone, target], bake_blend_shapes=False).execute()
        check("ad-None fixture bake succeeded", result.success, f"{result.baked}")
        gone.animation_data_clear()  # as a key task that emptied the bake does
        restore_result = SmartBake.restore(result.session_id)
        # The restore hands the original back on new animation data: before
        # (2026-12-06, review) it warned and left the original at 0 users,
        # gone at the next save.
        check(
            "restore with ad=None hands the object its original action back",
            "AdNoneDriven" in restore_result.restored_actions
            and gone.animation_data is not None
            and gone.animation_data.action == gone_action,
            f"{restore_result.restored_actions} "
            f"{gone.animation_data and gone.animation_data.action}",
        )
        check(
            "...and warns of nothing",
            not any("animation data" in w for w in restore_result.warnings),
            f"{restore_result.warnings}",
        )

        # ============ (d) restore over a user re-added driver ============
        reset()
        target = keyed_target("ReAddTarget")
        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        mesh = bpy.context.active_object
        mesh.name = "ReAddMesh"
        mesh.shape_key_add(name="Basis")
        kb1 = mesh.shape_key_add(name="Key1")
        scripted_driver(kb1, target)

        result = SmartBake.run(
            objects=[mesh, target], bake_blend_shapes=True, sample_by=1
        )
        check("re-add fixture bake succeeded", result.success, f"{result.baked}")
        # The user re-adds their own driver on the same weight before restoring.
        sk = mesh.data.shape_keys
        scripted_driver(sk.key_blocks["Key1"], target, expr="0.42")
        restore_result = SmartBake.restore(result.session_id)
        check(
            "restore over a re-added driver completes (never raises)",
            restore_result.success,
        )
        check(
            "restore warns about the re-added driver instead of clobbering it",
            any("already has a driver" in w for w in restore_result.warnings),
            f"{restore_result.warnings}",
        )
        drv_now = next(
            (
                fc.driver
                for fc in sk.animation_data.drivers
                if fc.data_path == 'key_blocks["Key1"].value'
            ),
            None,
        )
        check(
            "the user's re-added driver is left in place",
            drv_now is not None and drv_now.expression == "0.42",
            f"expr={getattr(drv_now, 'expression', None)}",
        )
        check(
            "the untouched driver is not falsely reported restored",
            f"{mesh.name}.Key1" not in restore_result.blend_shapes_restored,
            f"{restore_result.blend_shapes_restored}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("session-fidelity harness raised", False, repr(e))

    return lines


def _run_failed_bake_rollback_checks():
    """A bake that raises part-way hands the scene back as it found it (mirror of
    mayatk's transactional ``bake``): each phase records its change in the
    session BEFORE making it, and ``bake`` reverses that session and re-raises.
    Before the fix (measured 2026-09-27) the session was pushed only at the end
    and the transform entries were written only after ``nla.bake`` returned, so
    a raise left the fresh baked Actions assigned, the keep-alive
    ``use_fake_user`` flips set and the sources muted, with no session to undo
    any of it. Returns ``"OK ..."``/``"FAIL ..."`` lines, same convention as
    :func:`_run_data_internal_export_exclusion_checks`. Added: 2026-09-27
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import logging

        import bpy

        from blendertk.anim_utils import _anim_utils
        from blendertk.anim_utils.smart_bake import bake_session
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            for session_id in reversed(SmartBake.list_sessions()):
                SmartBake.restore(session_id)
            _reset_smart_bake_regression_scene()

        def rig():
            """A keyed target; a cube with its own action AND a constraint on it; an
            empty whose location.x is driven by the target. Both need a bake."""
            bpy.ops.object.empty_add()
            target = bpy.context.active_object
            target.name = "RbTarget"
            for frame, x in ((1, 0.0), (10, 10.0)):
                target.location.x = x
                target.keyframe_insert(data_path="location", index=0, frame=frame)
            bpy.ops.mesh.primitive_cube_add()
            cube = bpy.context.active_object
            cube.name = "RbCube"
            cube.rotation_euler.z = 0.5
            cube.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
            con = cube.constraints.new("COPY_LOCATION")
            con.target = target
            bpy.ops.object.empty_add()
            follower = bpy.context.active_object
            follower.name = "RbDriven"
            drv = follower.driver_add("location", 0).driver
            drv.type = "SCRIPTED"
            drv.expression = "x"
            var = drv.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id_type = "OBJECT"
            var.targets[0].id = target
            var.targets[0].data_path = "location.x"
            return target, cube, con, follower

        def state(cube, con, follower):
            """What a bake changes and a rollback must hand back."""
            ad = cube.animation_data
            fad = follower.animation_data
            return {
                "cube_action": ad.action.as_pointer() if ad and ad.action else None,
                "cube_fake_user": ad.action.use_fake_user if ad and ad.action else None,
                "follower_action": (
                    fad.action.as_pointer() if fad and fad.action else None
                ),
                "constraint_mute": con.mute,
                "driver_mute": [fc.mute for fc in fad.drivers] if fad else None,
                "actions": sorted(a.name for a in bpy.data.actions),
                "sessions": list(SmartBake.list_sessions()),
            }

        def bake_raising(patch_name, raise_after=True, **kwargs):
            """Run a bake with ``AnimUtils.<patch_name>`` raising; return
            ``(raised, boom)``: the exception that left ``bake`` and the one raised."""
            boom = RuntimeError(f"boom in {patch_name}")
            original = _anim_utils.AnimUtils.__dict__[patch_name]

            def patched(*args, **kw):
                if raise_after:
                    original.__func__(*args, **kw)
                raise boom

            setattr(_anim_utils.AnimUtils, patch_name, staticmethod(patched))
            raised = None
            try:
                SmartBake(bake_blend_shapes=False, **kwargs).bake()
            except RuntimeError as error:
                raised = error
            finally:
                setattr(_anim_utils.AnimUtils, patch_name, original)
            return raised, boom

        # ---- (1) nla.bake ran, then raised: the fresh Actions are assigned ----
        for label, patch_name, raise_after, extra in (
            ("inside nla.bake, after it keyed", "bake_keys", True, {}),
            ("inside nla.bake, before it keyed", "bake_keys", False, {}),
            (
                "after the sources were muted",
                "optimize_keys",
                True,
                {"optimize_keys": "flat"},
            ),
        ):
            reset()
            target, cube, con, follower = rig()
            before = state(cube, con, follower)
            raised, boom = bake_raising(
                patch_name,
                raise_after=raise_after,
                objects=[target, cube, follower],
                **extra,
            )
            after = state(cube, con, follower)
            check(
                f"a bake raising {label} re-raises its own error",
                raised is boom,
                f"raised={raised!r}",
            )
            check(
                f"...and hands the scene back as it found it ({label})",
                after == before,
                f"before={before} after={after}",
            )

        # ---- (2) the rollback itself fails: the session is kept, restorable ----
        reset()
        target, cube, con, follower = rig()
        before = state(cube, con, follower)
        messages = []

        class _Grab(logging.Handler):
            def emit(self, record):
                messages.append(record.getMessage())

        grab = _Grab(level=logging.WARNING)
        sb_logger = logging.getLogger("blendertk.anim_utils.smart_bake._smart_bake")
        sb_logger.addHandler(grab)
        store = bake_session.BakeSessionStore
        real_restore = store.__dict__["restore_session"]

        def failing_restore(session):
            raise RuntimeError("rollback exploded")

        store.restore_session = staticmethod(failing_restore)
        try:
            raised, boom = bake_raising(
                "optimize_keys",
                objects=[target, cube, follower],
                optimize_keys="flat",
            )
        finally:
            store.restore_session = real_restore
            sb_logger.removeHandler(grab)
        kept = list(SmartBake.list_sessions())
        check(
            "a failed rollback still re-raises the bake's own error",
            raised is boom,
            f"raised={raised!r}",
        )
        check(
            "...keeps the session, and says how to finish it",
            len(kept) == 1
            and any(f"SmartBake.restore('{kept[0]}')" in m for m in messages),
            f"sessions={kept} messages={messages}",
        )
        restored = SmartBake.restore(kept[0]) if kept else None
        check(
            "...and SmartBake.restore(id) then hands the scene back",
            restored is not None
            and restored.success
            and state(cube, con, follower) == before,
            f"before={before} after={state(cube, con, follower)} "
            f"warnings={getattr(restored, 'warnings', None)}",
        )

        # ---- (3) a bake that keyed nothing leaves nothing behind ----
        reset()
        target, cube, con, follower = rig()
        before = state(cube, con, follower)
        original = _anim_utils.AnimUtils.__dict__["bake_keys"]
        _anim_utils.AnimUtils.bake_keys = staticmethod(lambda *a, **k: None)
        try:
            noop = SmartBake(
                objects=[target, cube, follower], bake_blend_shapes=False
            ).bake()
        finally:
            _anim_utils.AnimUtils.bake_keys = original
        check(
            "a bake that keyed nothing leaves the scene and the session store as found",
            not noop.baked
            and not noop.session_id
            and state(cube, con, follower) == before,
            f"before={before} after={state(cube, con, follower)}",
        )

        # ---- (4) a progress callback hears each step; its False (the panel's
        # bar, with Esc held on it) stops the bake there, rolled back ----
        import pythontk as ptk

        reset()
        target, cube, con, follower = rig()
        before = state(cube, con, follower)
        heard = []

        def refuse_the_second(done, total, text):
            heard.append(text)
            return False if len(heard) == 2 else None

        stopped = None
        try:
            SmartBake(
                objects=[target, cube, follower],
                bake_blend_shapes=False,
                optimize_keys="flat",
            ).bake(progress_callback=refuse_the_second)
        except ptk.OperationCancelled as error:
            stopped = error
        check(
            "a progress callback hears each step of the bake, and its False stops it",
            stopped is not None and len(heard) == 2,
            f"heard={heard} stopped={stopped!r}",
        )
        check(
            "...and the stopped bake hands the scene back as it found it",
            state(cube, con, follower) == before,
            f"before={before} after={state(cube, con, follower)}",
        )

        # ---- (5) Esc, in the scope a panel's slot arms, stops the bake at its
        # next step, rolled back ----
        reset()
        target, cube, con, follower = rig()
        before = state(cube, con, follower)
        scope = ptk.CancelScope("bake")
        original = _anim_utils.AnimUtils.__dict__["bake_keys"]

        def bake_then_esc(*args, **kw):
            original.__func__(*args, **kw)
            scope.cancel("esc")  # held while nla.bake ran

        _anim_utils.AnimUtils.bake_keys = staticmethod(bake_then_esc)
        stopped = None
        try:
            with scope.activate():
                SmartBake(
                    objects=[target, cube, follower],
                    bake_blend_shapes=False,
                    optimize_keys="flat",
                ).bake()
        except ptk.OperationCancelled as error:
            stopped = error
        finally:
            _anim_utils.AnimUtils.bake_keys = original
        check(
            "Esc held during the bake stops it at its next step, rolled back",
            stopped is not None
            and scope.consumed
            and state(cube, con, follower) == before,
            f"stopped={stopped!r} before={before} "
            f"after={state(cube, con, follower)}",
        )

        # ---- (5b) ...with Optimize off as well (the panel's default): the
        # step after nla.bake sees it, not the end of the bake ----
        reset()
        target, cube, con, follower = rig()
        before = state(cube, con, follower)
        scope = ptk.CancelScope("bake")  # bake_then_esc reads these two names
        original = _anim_utils.AnimUtils.__dict__["bake_keys"]
        _anim_utils.AnimUtils.bake_keys = staticmethod(bake_then_esc)
        stopped = None
        try:
            with scope.activate():
                SmartBake(
                    objects=[target, cube, follower], bake_blend_shapes=False
                ).bake()
        except ptk.OperationCancelled as error:
            stopped = error
        finally:
            _anim_utils.AnimUtils.bake_keys = original
        check(
            "...with Optimize off too, the step after nla.bake stops it, rolled back",
            stopped is not None
            and scope.consumed
            and state(cube, con, follower) == before,
            f"stopped={stopped!r} before={before} "
            f"after={state(cube, con, follower)}",
        )

        # ---- (6) a bake with nothing recorded to reverse (delete_inputs),
        # stopped part-way, names what it baked and the ways back ----
        from blendertk.anim_utils.smart_bake import _smart_bake as _sb

        reset()
        target, cube, con, follower = rig()
        heard, said = [], []
        backup = "C:/backups/shot_backup.blend"
        real_backup, real_warning = SmartBake._save_backup, _sb.logger.warning
        SmartBake._save_backup = lambda self: backup
        _sb.logger.warning = lambda msg, *a, **k: said.append(str(msg))
        try:
            SmartBake(
                objects=[target, cube, follower],
                bake_blend_shapes=False,
                optimize_keys="flat",
                use_override_layer=False,
                delete_inputs=True,
            ).bake(progress_callback=refuse_the_second)
        except ptk.OperationCancelled:
            pass
        finally:
            SmartBake._save_backup, _sb.logger.warning = real_backup, real_warning
        note = " ".join(said)
        check(
            "a stopped bake with nothing to reverse names the ways back",
            "not rolled back" in note and "Ctrl+Z" in note and backup in note,
            note[:300],
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("failed-bake rollback harness raised", False, repr(e))

    return lines


def _run_shape_key_stop_checks():
    """A bake stopped during its shape keys hands them back whole, a stop
    that changed nothing says nothing, and a weight nothing moves is left
    alone. The sampling changes nothing and now runs before the snapshots, so
    a stop there leaves nothing to reverse. Before the fix (measured
    2026-12-04) the snapshots came first: the rollback rebuilt drivers the
    bake never removed (a warning each) and re-keyed a curve it never touched,
    dropping each key's easing and type, which the snapshot did not record.
    And the bake keyed every weight of a mesh it baked, and removed every
    driver on its Key: a still weight kept a curve after the restore, and a
    driver on a slider's range came back as a driver on the weight. Its
    analysis still named that driver, so the result listed it as baked and a
    Key with only such a driver ran a bake that keyed nothing. Returns
    ``"OK ..."``/``"FAIL ..."`` lines. Added: 2026-12-04
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy

        import pythontk as ptk
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.anim_utils.smart_bake import _smart_bake as _sb
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            for session_id in reversed(SmartBake.list_sessions()):
                SmartBake.restore(session_id)
            _reset_smart_bake_regression_scene()
            bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, 10

        def rig():
            """A mesh whose Key1 a keyed target drives and whose Key2 is keyed
            by hand, its middle key eased, a breakdown, with a BACK overshoot.
            Nothing moves KeyS's weight; a driver sets its slider's range."""
            bpy.ops.object.empty_add()
            target = bpy.context.active_object
            target.name = "SkStopTarget"
            for frame, x in ((1, 0.0), (10, 10.0)):
                target.location.x = x
                target.keyframe_insert(data_path="location", index=0, frame=frame)
            bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
            mesh = bpy.context.active_object
            mesh.name = "SkStopMesh"
            mesh.shape_key_add(name="Basis")
            driven = mesh.shape_key_add(name="Key1")
            keyed = mesh.shape_key_add(name="Key2")
            still = mesh.shape_key_add(name="KeyS")
            still.value = 0.3
            ranged = still.driver_add("slider_max").driver
            ranged.type = "SCRIPTED"
            ranged.expression = "2.0"
            drv = driven.driver_add("value").driver
            drv.type = "SCRIPTED"
            drv.expression = "x / 10.0"
            var = drv.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id_type = "OBJECT"
            var.targets[0].id = target
            var.targets[0].data_path = "location.x"
            for frame, value in ((1, 0.0), (5, 1.0), (10, 0.0)):
                keyed.value = value
                keyed.keyframe_insert("value", frame=frame)
            ad = mesh.data.shape_keys.animation_data
            curve = next(
                fc for fc in AnimUtils._slot_fcurves(ad.action) if "Key2" in fc.data_path
            )
            middle = curve.keyframe_points[1]
            middle.interpolation = "BACK"
            middle.easing = "EASE_IN"
            middle.back = 2.5
            middle.type = "BREAKDOWN"
            return target, mesh

        def state(mesh):
            """Its shape keys' drivers and every key of their own curves, whole."""
            ad = mesh.data.shape_keys.animation_data
            curves = AnimUtils._slot_fcurves(ad.action) if ad.action else []
            return {
                "drivers": sorted((fc.data_path, fc.driver.expression) for fc in ad.drivers),
                "action": ad.action.name if ad.action else None,
                "keys": {
                    fc.data_path: [
                        (
                            tuple(round(v, 4) for v in k.co),
                            k.interpolation,
                            k.easing,
                            round(k.back, 4),
                            k.type,
                        )
                        for k in fc.keyframe_points
                    ]
                    for fc in curves
                },
                "sessions": list(SmartBake.list_sessions()),
            }

        def bake_quietly(baker, **kwargs):
            """Run *baker*.bake(**kwargs); return ``(stopped, warnings)``."""
            said, real = [], _sb.logger.warning
            _sb.logger.warning = lambda msg, *a, **k: said.append(str(msg))
            stopped = None
            try:
                baker.bake(**kwargs)
            except ptk.OperationCancelled as error:
                stopped = error
            finally:
                _sb.logger.warning = real
            return stopped, said

        # ---- (1) Esc during the sampling: nothing changed, nothing said ----
        reset()
        target, mesh = rig()
        before = state(mesh)
        heard, polls = [], []

        def esc_once_the_pass_began():
            # Pressed as the shape-key pass begins: its own step's poll
            # passes; the next checkpoint, in the sampling, sees it.
            if not heard:
                return False
            polls.append(True)
            return len(polls) >= 2

        scope = ptk.CancelScope(
            "bake", sources=[esc_once_the_pass_began], poll_min_interval=0
        )
        with scope.activate():
            stopped, said = bake_quietly(
                SmartBake(objects=[mesh, target], bake_blend_shapes=True),
                progress_callback=lambda done, total, text: heard.append(text),
            )
        check(
            "Esc during the shape-key sampling stops the bake",
            stopped is not None,
            f"heard={heard}",
        )
        check(
            "...with every driver and key as it was, and no rollback warnings",
            state(mesh) == before and not said,
            f"warnings={said} before={before} after={state(mesh)}",
        )

        # ---- (2) a stop after the write: the rollback hands each key back whole ----
        reset()
        target, mesh = rig()
        before = state(mesh)
        heard = []

        def stop_at_the_optimize(done, total, text):
            heard.append(text)
            return False if text.startswith("Optimizing") else None

        stopped, said = bake_quietly(
            SmartBake(
                objects=[mesh, target], bake_blend_shapes=True, optimize_keys="flat"
            ),
            progress_callback=stop_at_the_optimize,
        )
        check(
            "a stop after the shape keys are written hands each key back whole",
            stopped is not None and state(mesh) == before and not said,
            f"warnings={said} before={before} after={state(mesh)}",
        )
        sampled = [text for text in heard if text.startswith("Sampling shape keys")]
        check(
            "the shape-key sampling reports each frame it samples",
            len(sampled) == 10,
            f"heard={heard}",
        )

        # ---- (3) a stop before the first change, with nothing recorded to
        # reverse (restorable=False), says nothing ----
        reset()
        target, mesh = rig()
        before = state(mesh)
        stopped, said = bake_quietly(
            SmartBake(objects=[mesh, target], bake_blend_shapes=True, restorable=False),
            progress_callback=lambda done, total, text: False,
        )
        check(
            "a stop before the bake changed anything leaves it as found, unremarked",
            stopped is not None and state(mesh) == before and not said,
            f"warnings={said} before={before} after={state(mesh)}",
        )

        # ---- (4) a weight nothing moves is left alone: not keyed, and the
        # driver on its slider's range kept, through the bake and its restore ----
        reset()
        target, mesh = rig()
        before = state(mesh)
        result = SmartBake(objects=[mesh, target], bake_blend_shapes=True).bake()
        after = state(mesh)
        check(
            "the bake keys no weight nothing drives or keys, and keeps a slider's driver",
            result.success
            and 'key_blocks["KeyS"].value' not in after["keys"]
            and 'key_blocks["Key1"].value' in after["keys"]
            and after["drivers"] == [('key_blocks["KeyS"].slider_max', "2.0")],
            f"after={after}",
        )
        baked = sorted(result.baked.get(mesh.name, []))
        check(
            "...and its result names the weights it keyed, not the slider's driver",
            baked == ['key_blocks["Key1"].value', 'key_blocks["Key2"].value'],
            f"baked={baked}",
        )
        SmartBake.restore(result.session_id)
        check(
            "...and its restore hands the shape keys back as they were",
            state(mesh) == before,
            f"before={before} after={state(mesh)}",
        )

        # ---- (5) a Key whose only driver sets a slider's range has nothing
        # to bake, so the analysis, which names what the bake keys, finds none ----
        reset()
        bpy.ops.mesh.primitive_cube_add()
        lone = bpy.context.active_object
        lone.name = "SkSliderOnly"
        lone.shape_key_add(name="Basis")
        ranged = lone.shape_key_add(name="KeyS").driver_add("slider_max").driver
        ranged.type = "SCRIPTED"
        ranged.expression = "2.0"
        entry = SmartBake(objects=[lone], bake_blend_shapes=True).analyze().get(lone.name)
        check(
            "a Key whose only driver sets a slider's range needs no bake",
            entry is None or "blend_shape" not in entry.driven_sources,
            f"driven_sources={entry.driven_sources if entry else None}",
        )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("shape-key stop harness raised", False, repr(e))

    return lines


def _run_restore_exactness_checks():
    """Restore (and a failed bake's rollback) puts back exactly what the bake
    replaced: (1) the Action a shape-key datablock held -- ``bake_blend_shapes``
    keys a driver-only weight into an Action (a new one when the Key had none),
    which the rebuilt driver did not take away; (2) the SLOT an object used on
    its original Action, which was left to Blender's last-used pick. Returns
    ``"OK ..."``/``"FAIL ..."`` lines. Added: 2026-09-27
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy

        from blendertk.anim_utils import _anim_utils
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        def reset():
            for session_id in reversed(SmartBake.list_sessions()):
                SmartBake.restore(session_id)
            _reset_smart_bake_regression_scene()

        def keyed_target(name):
            bpy.ops.object.empty_add()
            t = bpy.context.active_object
            t.name = name
            for frame, x in ((1, 0.0), (10, 10.0)):
                t.location.x = x
                t.keyframe_insert(data_path="location", index=0, frame=frame)
            return t

        def driven_key_mesh(name, target):
            bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
            mesh = bpy.context.active_object
            mesh.name = name
            mesh.shape_key_add(name="Basis")
            kb = mesh.shape_key_add(name="KeyA")
            drv = kb.driver_add("value").driver
            drv.type = "SCRIPTED"
            drv.expression = "x / 10.0"
            var = drv.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id_type = "OBJECT"
            var.targets[0].id = target
            var.targets[0].data_path = "location.x"
            return mesh

        def key_value(mesh, frame):
            bpy.context.scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            sk = mesh.evaluated_get(deps).data.shape_keys
            return round(sk.key_blocks["KeyA"].value, 4)

        def key_state(mesh):
            ad = mesh.data.shape_keys.animation_data
            return {
                "action": ad.action.as_pointer() if ad and ad.action else None,
                "fcurves": sorted(
                    (fc.data_path, fc.array_index)
                    for fc in (
                        _anim_utils.AnimUtils._slot_fcurves(ad.action, ad.action_slot)
                        if ad and ad.action
                        else []
                    )
                ),
                "drivers": sorted(fc.driver.expression for fc in ad.drivers)
                if ad
                else [],
                "actions": sorted(a.name for a in bpy.data.actions),
            }

        # ---- (1) a driver-only shape key: restore and rollback drop the bake's Action ----
        for mode in ("restore", "rollback"):
            reset()
            target = keyed_target("SkTarget")
            mesh = driven_key_mesh("SkMesh", target)
            before = key_state(mesh)
            if mode == "restore":
                result = SmartBake(
                    objects=[mesh, target], bake_blend_shapes=True
                ).bake()
                baked = key_state(mesh)
                check(
                    "fixture: the bake keyed the driver-only weight into an Action",
                    baked["action"] is not None,
                    f"{baked}",
                )
                SmartBake.restore(result.session_id)
            else:
                internal = _anim_utils._AnimUtilsInternal
                real = internal.__dict__["_write_blend_shapes"]

                def _write_then_raise(*args, **kwargs):
                    real.__func__(*args, **kwargs)
                    raise RuntimeError("the shape-key write exploded")

                internal._write_blend_shapes = staticmethod(_write_then_raise)
                try:
                    SmartBake(objects=[mesh, target], bake_blend_shapes=True).bake()
                except RuntimeError:
                    pass
                finally:
                    internal._write_blend_shapes = real
            after = key_state(mesh)
            target.location.x = 7.0
            target.keyframe_insert(data_path="location", index=0, frame=5)
            live_after = key_value(mesh, 5)
            check(
                f"a driver-only shape key after the {mode}: no Action, the driver back",
                after == before,
                f"before={before} after={after}",
            )
            check(
                f"...and the weight follows its driver again, not baked keys ({mode})",
                live_after == 0.7,
                f"value={live_after} (the target moved to x=7 at frame 5)",
            )

        # ---- (1c) drivers + an action on ONE Key: the bake's extra fcurve goes ----
        reset()
        target = keyed_target("MixTarget")
        mesh = driven_key_mesh("MixMesh", target)
        kb_b = mesh.shape_key_add(name="KeyB")
        kb_b.value = 0.0
        kb_b.keyframe_insert(data_path="value", frame=1)
        kb_b.value = 1.0
        kb_b.keyframe_insert(data_path="value", frame=20)
        before = key_state(mesh)
        result = SmartBake(objects=[mesh, target], bake_blend_shapes=True).bake()
        SmartBake.restore(result.session_id)
        after = key_state(mesh)
        check(
            "a Key with drivers AND its own Action: the same Action, with only its own "
            "fcurves",
            after == before,
            f"before={before} after={after}",
        )

        # ---- (2) the object's slot on its original Action is re-selected ----
        # Blender picks a slot by the ID's last-used identifier when an Action is
        # assigned, and nla.bake's fresh Action inherits that identifier, so a
        # plain restore lands on the right slot by luck of that inheritance;
        # another Action assigned in between (the user browsing Actions) moves
        # the last-used identifier, and the pick finds no slot at all (measured:
        # ``action_slot`` None -- the object stops animating).
        for mode in ("restore", "restore after the last-used slot moved", "rollback"):
            reset()
            target = keyed_target("SlotTarget")
            bpy.ops.mesh.primitive_cube_add()
            cube = bpy.context.active_object
            cube.name = "SlotCube"
            action = bpy.data.actions.new("TwoSlotAction")
            first = action.slots.new("OBJECT", "First")
            custom = action.slots.new("OBJECT", "Custom")
            ad = cube.animation_data_create()
            ad.action = action
            ad.action_slot = first
            cube.location.z = 5.0
            cube.keyframe_insert(data_path="location", index=2, frame=1)
            ad.action_slot = custom
            cube.rotation_euler.z = 0.5
            cube.keyframe_insert(data_path="rotation_euler", index=2, frame=1)
            con = cube.constraints.new("COPY_LOCATION")
            con.target = target
            used = ad.action_slot.identifier
            if mode.startswith("restore"):
                result = SmartBake(
                    objects=[cube, target], bake_blend_shapes=False
                ).bake()
                baked_slot = cube.animation_data.action_slot
                check(
                    f"fixture: nla.bake's Action inherits the used identifier ({mode})",
                    baked_slot is not None and baked_slot.identifier == used,
                    f"baked={baked_slot.identifier if baked_slot else None}",
                )
                if mode != "restore":
                    # The user browses another Action on the object before the
                    # restore: unassigning it records ITS slot as the last used.
                    browsed = bpy.data.actions.new("BrowsedAction")
                    browsed_slot = browsed.slots.new("OBJECT", "Browsed")
                    cube.animation_data.action = browsed
                    cube.animation_data.action_slot = browsed_slot
                SmartBake.restore(result.session_id)
            else:
                real = _anim_utils.AnimUtils.__dict__["bake_keys"]

                def _keys_then_raise(*args, **kwargs):
                    real.__func__(*args, **kwargs)
                    raise RuntimeError("nla.bake exploded")

                _anim_utils.AnimUtils.bake_keys = staticmethod(_keys_then_raise)
                try:
                    SmartBake(objects=[cube, target], bake_blend_shapes=False).bake()
                except RuntimeError:
                    pass
                finally:
                    _anim_utils.AnimUtils.bake_keys = real
            now = cube.animation_data.action_slot
            check(
                f"the object is back on the slot it used, not Blender's pick ({mode})",
                cube.animation_data.action == action
                and now is not None
                and now.identifier == used,
                f"used={used} now={now.identifier if now else None}",
            )
    except Exception as e:  # pragma: no cover - failure path prints its own traceback
        import traceback

        traceback.print_exc()
        check("restore-exactness harness raised", False, repr(e))

    return lines


def _run_option_parity_checks():
    """mayatk's option keywords on Blender's engine (the shared panel passes them):
    ``use_override_layer`` / ``delete_inputs`` / ``mute_drivers`` with mayatk's precedence -- a
    source is removed only by a ``delete_inputs`` Base Layer bake without ``mute_drivers``, and
    muted otherwise -- and mayatk's auto-backup rule; plus what the panel reports of a bake
    (``BakeResult.deleted`` / ``restorable`` / ``describe()``). Returns ``"OK ..."``/``"FAIL ..."``
    lines (see ``_run_data_internal_export_exclusion_checks``).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy

        from blendertk.anim_utils.smart_bake._smart_bake import BakeResult, SmartBake

        def bake(name, **kwargs):
            """An empty following a keyed empty (COPY_LOCATION on x/y) with a driver on its
            z, baked with *kwargs*: ``(result, constraint or None, its drivers)``."""
            _reset_smart_bake_regression_scene()
            target = bpy.data.objects.new(f"{name}Target", None)
            bpy.context.collection.objects.link(target)
            for frame, x in ((1, 0.0), (10, 5.0)):
                target.location.x = x
                target.keyframe_insert("location", index=0, frame=frame)
            driven = bpy.data.objects.new(name, None)
            bpy.context.collection.objects.link(driven)
            con = driven.constraints.new("COPY_LOCATION")
            con.name = "CopyLoc"
            con.target = target
            con.use_z = False
            fc = driven.driver_add("location", 2)
            fc.driver.type = "SCRIPTED"
            fc.driver.expression = "x * 0.5"
            var = fc.driver.variables.new()
            var.name = "x"
            var.type = "SINGLE_PROP"
            var.targets[0].id_type = "OBJECT"
            var.targets[0].id = target
            var.targets[0].data_path = "location.x"
            result = SmartBake(
                objects=[driven], bake_blend_shapes=False, backup_file=False, **kwargs
            ).execute()
            ad = driven.animation_data
            return result, driven.constraints.get("CopyLoc"), list(ad.drivers) if ad else []

        def muted(name, result, con, drivers):
            check(
                f"{name}: the sources are muted, not removed, and the session is restorable",
                con is not None
                and con.mute
                and len(drivers) == 1
                and drivers[0].mute
                and result.muted_constraints == ["CopyLoc"]
                and result.muted_drivers == ["location"]
                and result.deleted == []
                and result.restorable,
                f"con={con} drivers={drivers} deleted={result.deleted} "
                f"restorable={result.restorable}",
            )
            if result.session_id:
                SmartBake.restore(result.session_id)

        result, con, drivers = bake("ParityOverride")
        muted("an override-layer bake (the default)", result, con, drivers)
        lines_ = result.describe()
        check(
            "describe: the baked sources and the mutes, no session wording",
            "ParityOverride: CopyLoc, location" in lines_
            and "Muted 1 constraint(s)." in lines_
            and "Muted 1 driver(s)." in lines_
            and not any("session" in line.lower() for line in lines_),
            f"{lines_}",
        )

        result, con, drivers = bake("ParityIgnored", delete_inputs=True)
        muted("delete_inputs with an override layer (ignored, as in mayatk)", result, con,
              drivers)

        result, con, drivers = bake("ParityKept", use_override_layer=False,
                                    delete_inputs=True, mute_drivers=True)
        muted("delete_inputs with mute_drivers (mute wins, as in mayatk)", result, con, drivers)

        result, con, drivers = bake("ParityBase", use_override_layer=False)
        muted("a Base Layer bake without delete_inputs", result, con, drivers)

        result, con, drivers = bake("ParityDeleted", use_override_layer=False,
                                    delete_inputs=True)
        check(
            "a delete_inputs Base Layer bake removes the sources and reports them",
            con is None
            and drivers == []
            and sorted(result.deleted) == ["CopyLoc", "location"]
            and result.muted_constraints == []
            and result.muted_drivers == [],
            f"con={con} drivers={drivers} deleted={result.deleted}",
        )
        check(
            "its session is recorded but not restorable",
            bool(result.session_id) and not result.restorable,
            f"session={result.session_id} restorable={result.restorable}",
        )
        check(
            "describe names the removed sources",
            "Deleted 2 constraint(s) / driver(s)." in result.describe(),
            f"{result.describe()}",
        )
        if result.session_id:
            from blendertk.anim_utils.smart_bake.bake_session import BakeSessionStore

            BakeSessionStore.pop(result.session_id)

        check(
            "auto backup: only a delete_inputs Base Layer bake (mayatk's rule)",
            SmartBake(use_override_layer=False, delete_inputs=True).backup_file is True
            and SmartBake(delete_inputs=True).backup_file is False
            and SmartBake().backup_file is False,
        )

        probe = BakeResult(baked={"Kept": ["CopyLoc"]}, backup_path="/tmp/x_prebake.blend")
        probe.skip("Plain", "nothing to bake: no live source")
        probe.skip("Refused", "its bake keyed nothing")
        lines_ = probe.describe()
        check(
            "describe names the refusals only, then the backup",
            lines_
            == [
                "Kept: CopyLoc",
                "Declined Refused: its bake keyed nothing",
                "Backup saved: /tmp/x_prebake.blend",
            ],
            f"{lines_}",
        )
        _reset_smart_bake_regression_scene()
    except Exception as exc:  # noqa: BLE001 -- reported as a FAIL line
        import traceback

        check("option-parity checks ran", False, f"{exc!r}\n{traceback.format_exc()}")
    return lines


def _run_other_channels_checks():
    """What a bake does not work into the transform it writes plays as it did: a keyed
    visibility, a keyed property with its steps, a property nothing animates. Bugs:
    ``nla.bake`` took no keyed visibility into its new action, so what a key hid shipped as
    shown, and it keyed each still custom property, whose constant ``opacity`` was then
    stated as a fade in the visibility's place; and it baked no bone of an armature that was
    baked with an object that has none, whose constraints were muted all the same.
    Fixed: 2026-12-26. Returns ``"OK ..."``/``"FAIL ..."`` lines (see
    ``_run_data_internal_export_exclusion_checks``).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    try:
        import bpy
        from bpy_extras import anim_utils

        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake
        from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

        def curves(obj):
            """``{(path, index): [(frame, value, interpolation), ...]}`` of the action *obj* plays."""
            return {
                (fc.data_path, fc.array_index): [
                    (k.co.x, round(k.co.y, 4), k.interpolation) for k in fc.keyframe_points
                ]
                for fc in AnimUtils.get_fcurves([obj])
            }

        def placed(obj, rig):
            """Where *obj* and the bone of *rig* stand on each frame."""
            out = []
            for frame in range(1, 11):
                bpy.context.scene.frame_set(frame)
                bpy.context.view_layer.update()
                stands = (*obj.matrix_world.translation, *rig.pose.bones["Hand"].matrix.translation)
                out.append([round(v, 4) for v in stands])
            return out

        def key(owner, path, values, name=None):
            """Key *path* of *owner* to each of *values* ``{frame: value}``, stepped."""
            for frame, value in values.items():
                if path.startswith("["):
                    owner[path[2:-2]] = value
                else:
                    setattr(owner, path, value)
                owner.keyframe_insert(path, frame=frame)
            for fc in AnimUtils.get_fcurves([owner.id_data]):
                if fc.data_path == (name or path):
                    for point in fc.keyframe_points:
                        point.interpolation = "CONSTANT"

        def build():
            """``(a mover, an object that follows it, an armature whose bone does)``."""
            _reset_smart_bake_regression_scene()
            scene = bpy.context.scene
            scene.frame_start, scene.frame_end = 1, 10
            mover, held = (bpy.data.objects.new(n, None) for n in ("Mover", "Held"))
            rig = bpy.data.objects.new("Rig", bpy.data.armatures.new("Rig"))
            for obj in (mover, held, rig):
                scene.collection.objects.link(obj)
            for frame, x in ((1, 0.0), (10, 5.0)):
                mover.location.x = x
                mover.keyframe_insert("location", index=0, frame=frame)
            follows = held.constraints.new("COPY_LOCATION")
            follows.target, follows.use_offset = mover, True
            for name in ("hide_render", "show_name"):
                key(held, name, {1: False, 5: True, 10: True})
            key(held, '["tension"]', {1: 1.0, 4: 0.25})
            held["opacity"], held["note"], held["reach"] = 1.0, "a", 0.0
            driver = held.driver_add('["reach"]').driver
            variable = driver.variables.new()
            variable.type, variable.targets[0].id = "TRANSFORMS", mover
            driver.expression = variable.name
            for frame, y in ((1, 0.0), (10, 2.0)):  # moves it beside its transform
                held.delta_location.y = y
                held.keyframe_insert("delta_location", index=1, frame=frame)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = rig.data.edit_bones.new("Hand")
            bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
            bpy.ops.object.mode_set(mode="OBJECT")
            hand = rig.pose.bones["Hand"]
            hand.constraints.new("COPY_LOCATION").target = mover
            hand["still"] = 2.0
            key(hand, '["grip"]', {1: 0.0, 6: 1.0}, 'pose.bones["Hand"]["grip"]')
            scene.frame_set(1)
            return held, rig

        held, rig = build()
        was, bones, stated = curves(held), curves(rig), RenderEffects.effect_curves()
        stood = placed(held, rig)
        baked = SmartBake(objects=[held, rig]).execute()
        now, hand = curves(held), curves(rig)
        check("both are baked", {"Held", "Rig:Hand"} <= set(baked.baked), str(baked.baked))
        kept = [("hide_render", 0), ("show_name", 0), ('["tension"]', 0)]
        check(
            "what the bake writes no transform of keeps its keys, stepped",
            [now.get(path) for path in kept] == [was[path] for path in kept],
            {path: now.get(path) for path in kept},
        )
        check("a property nothing animates takes no key", not {('["opacity"]', 0), ('["note"]', 0)} & set(now), sorted(now))
        reach = [value for _frame, value, _kind in now.get(('["reach"]', 0), [])]
        check("a driven property is sampled", len(reach) == 10 and reach[0] < 0.01 and reach[-1] > 4.99, reach)
        grip = ('pose.bones["Hand"]["grip"]', 0)
        check(
            "nor does a bone's, and its keyed one keeps its keys",
            hand.get(grip) == bones[grip] and ('pose.bones["Hand"]["still"]', 0) not in hand,
            sorted(hand),
        )
        check(
            "the record states the hide it stated",
            stated and RenderEffects.effect_curves() == stated,
            (stated, RenderEffects.effect_curves()),
        )
        stands = placed(held, rig)
        check(
            "the object and the bone stand where they stood",
            stands == stood and stood[-1] == [5.0, 2.0, 0.0, 5.0, 0.0, 0.0],
            (stood, stands),
        )
        SmartBake.restore()
        check("a restore gives its own keys back", curves(held) == was, curves(held))

        # In place, the keys it had are where they were.
        held, _rig = build()
        AnimUtils.bake_keys([held], frame_range=(1, 10))
        now = curves(held)
        check(
            "a bake in place keys no property nothing animates, and drops no key",
            now.get(("hide_render", 0)) == was[("hide_render", 0)] and ('["opacity"]', 0) not in now,
            sorted(now),
        )

        source = next(fc for fc in AnimUtils.get_fcurves([held]) if fc.data_path == "hide_render")
        source.mute, source.extrapolation = True, "LINEAR"
        source.group = next(iter(anim_utils.action_get_channelbag_for_slot(held.animation_data.action, held.animation_data.action_slot).groups))
        action = bpy.data.actions.new("copies")
        bag = anim_utils.action_ensure_channelbag_for_slot(action, action.slots.new("OBJECT", "Held"))
        copy = AnimUtils.copy_fcurve(source, bag)
        read = [[(k.co.x, k.co.y, k.interpolation) for k in fc.keyframe_points] for fc in (source, copy)]
        check(
            "a copy of a curve is the curve",
            read[0] == read[1] and copy.mute and copy.extrapolation == "LINEAR" and copy.group.name == source.group.name,
            (read, copy.mute, copy.extrapolation, copy.group),
        )
        _reset_smart_bake_regression_scene()
    except Exception as exc:  # noqa: BLE001 -- reported as a FAIL line
        import traceback

        check("the other channels' checks ran", False, f"{exc!r}\n{traceback.format_exc()}")
    return lines


def _run_left_as_authored_checks():
    """A bake writes where a thing stands, and its restore puts back where it was authored.
    Bugs: the transform of an object or a bone that has no key of it stayed at the bake's
    first frame, so an object that follows with an offset drifted by it at every export with
    Smart Bake; an object parented with an inverse, or to a bone, was baked in its parent's
    space, units off; and a bendy bone's keyed scale was baked still. Fixed: 2026-12-26.
    Returns ``"OK ..."``/``"FAIL ..."`` lines (see
    ``_run_data_internal_export_exclusion_checks``).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    import shutil

    export_dir = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "temp_tests", "left_as_authored"
    )
    try:
        import bpy
        import pythontk as ptk
        from mathutils import Euler, Matrix

        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake
        from blendertk.anim_utils.smart_bake.bake_session import BakeSessionStore
        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.env_utils.scene_exporter._scene_exporter import SceneExporter

        scene = bpy.context.scene
        held = ("rotation_mode", "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")

        def owners():
            for obj in bpy.data.objects:
                yield obj.name, obj
                for bone in obj.pose.bones if obj.pose else ():
                    yield f"{obj.name}:{bone.name}", bone

        def authored():
            """What each object and bone holds of its own transform."""
            return {
                (name, prop): value if isinstance(value, str) else [round(v, 5) for v in value]
                for name, owner in owners()
                for prop in held
                for value in (getattr(owner, prop),)
            }

        def stands():
            """Where each stands on each frame."""
            out = {}
            go = CoreUtils.frame_player(scene)
            for frame in range(1, 11):
                go(frame)
                bpy.context.view_layer.update()
                for name, owner in owners():
                    matrix = owner.matrix_world if ":" not in name else owner.matrix
                    out[name, frame] = [round(v, 3) for row in matrix for v in row]
            scene.frame_set(1)
            bpy.context.view_layer.update()
            return out

        def changed(before, now):
            return {key: (value, now.get(key)) for key, value in before.items() if now.get(key) != value}

        def new(name, data=None, **values):
            obj = bpy.data.objects.new(name, data)
            scene.collection.objects.link(obj)
            for prop, value in values.items():
                setattr(obj, prop, value)
            return obj

        def armature(name, *bones):
            rig = new(name, bpy.data.armatures.new(name))
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            for at, bone in enumerate(bones):
                made = rig.data.edit_bones.new(bone)
                made.head, made.tail = (at, 0, 0), (at, 0, 1)
            bpy.ops.object.mode_set(mode="OBJECT")
            return rig

        def mesh(name):
            data = bpy.data.meshes.new(name)
            data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            return data

        def moving(name="Mover"):
            mover = new(name)
            for frame, place, turn in ((1, (5, 0, 1), 0.3), (10, (9, 2, 0), 1.2)):
                mover.location, mover.rotation_euler = place, (0, turn, turn)
                mover.keyframe_insert("location", frame=frame)
                mover.keyframe_insert("rotation_euler", frame=frame)
            return mover

        def build():
            """An object that follows with an offset, and a rig beside its skin."""
            _reset_smart_bake_regression_scene()
            scene.frame_start, scene.frame_end = 1, 10
            mover = moving()
            off = new("Off", mesh("Off"), location=(1, 2, 3), rotation_mode="AXIS_ANGLE")
            off.rotation_axis_angle = (0.5, 1, 0, 0)
            follows = off.constraints.new("COPY_LOCATION")
            follows.target, follows.use_offset = mover, True
            rig = armature("Rig", "Hand", "Posed", "Rest", "Keyed")
            bones = rig.pose.bones
            carried = bones["Hand"].constraints.new("CHILD_OF")
            carried.target, carried.set_inverse_pending = mover, False
            bones["Hand"].location, bones["Hand"].scale = (0, 0.5, 0), (1, 2, 1)
            bones["Posed"].rotation_mode, bones["Posed"].rotation_euler = "ZXY", (0.1, 0.2, 0.3)
            for frame, x in ((1, 0.25), (10, 2.0)):
                bones["Keyed"].location.x = x
                bones["Keyed"].keyframe_insert("location", index=0, frame=frame)
            skin = new("Skin", mesh("Skin"), parent=rig)
            skin.vertex_groups.new(name="Posed").add([0, 1, 2], 1, "REPLACE")
            skin.modifiers.new("Armature", "ARMATURE").object = rig
            scene.frame_set(1)
            bpy.context.view_layer.update()
            return [off, rig, skin, mover]

        exported = build()
        before, stood = authored(), stands()
        os.makedirs(export_dir, exist_ok=True)
        for turn in ("once", "twice"):
            done = SceneExporter(log_level="ERROR").perform_export(
                export_dir, objects=exported, output_name="left", tasks={"smart_bake": True}
            )
            now = stands()
            check(
                f"a scene exported {turn} with Smart Bake holds what was authored",
                done is True and not changed(before, authored()) and not changed(stood, now),
                (done, changed(before, authored()), list(changed(stood, now))[:6]),
            )

        # ---- a bake stopped part-way ----
        build()
        try:
            SmartBake(objects=[bpy.data.objects[n] for n in ("Off", "Rig", "Skin")], sample_by=1).bake(progress_callback=lambda at, *_: at < 1)
            stopped = False
        except ptk.OperationCancelled:
            stopped = True
        check(
            "a bake stopped after it wrote leaves what was authored",
            stopped and not changed(before, authored()) and not changed(stood, stands()),
            (stopped, changed(before, authored())),
        )

        # ---- a session of an older version, and a rig edited since ----
        build()
        result = SmartBake(objects=[bpy.data.objects[n] for n in ("Off", "Rig", "Skin")], sample_by=1).execute()
        sessions = BakeSessionStore.load()
        size = len(json.dumps(sessions))
        for entry in sessions[-1]["baked_objects"]:
            entry.pop("transforms", None)
        BakeSessionStore.save(sessions)
        back = SmartBake.restore(result.session_id)
        rig = bpy.data.objects["Rig"]
        check(
            "a session with no transforms in it restores the rest",
            back.success and not back.warnings and not rig.pose.bones["Hand"].constraints[0].mute,
            (back.warnings, size),
        )
        build()
        result = SmartBake(objects=[bpy.data.objects[n] for n in ("Off", "Rig", "Skin")], sample_by=1).execute()
        rig = bpy.data.objects["Rig"]
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        rig.data.edit_bones.remove(rig.data.edit_bones["Rest"])
        bpy.ops.object.mode_set(mode="OBJECT")
        back = SmartBake.restore(result.session_id)
        check(
            "a bone removed since the bake stops no restore",
            back.success and tuple(round(v, 4) for v in rig.pose.bones["Hand"].location) == (0, 0.5, 0),
            back.warnings,
        )

        # ---- what the person did since ----
        # Bug: an object made again under the name, or freed of the baked keys and placed,
        # was moved to where the old one stood. Fixed: 2026-12-26
        for name in ("made again", "cleared and placed", "emptied by the key tasks"):
            build()
            scene.objects["Mover"].animation_data_clear()  # it holds still, and so does what follows it
            bpy.context.view_layer.update()
            result = SmartBake(
                objects=[bpy.data.objects["Off"]], sample_by=1, optimize_keys=name.startswith("emptied")
            ).execute()
            off = bpy.data.objects["Off"]
            wanted = (20, 20, 20)
            if name == "made again":
                bpy.data.objects.remove(off)
                off = new("Off", mesh("Off"), location=wanted)
            elif name == "cleared and placed":
                off.animation_data_clear()
                off.location = wanted
            else:
                wanted = (1, 2, 3)
                check("...a bake of what holds still leaves no key", off.animation_data is None, off.animation_data)
            SmartBake.restore(result.session_id)
            check(f"a restore leaves an object where it is the person's ({name})", tuple(off.location) == wanted, tuple(off.location))

        # Bug: with the bake's action taken off and nothing placed, the object stayed where the
        # bake left it; a bake restored before a later one of the same object took its action
        # away. Fixed: 2026-12-27
        for name in ("pushed down", "unassigned", "copied", "baked again", "baked again, the first restored first"):
            build()

            def bake():
                scene.frame_set(1)
                result = SmartBake(objects=[bpy.data.objects[n] for n in ("Off", "Rig")], sample_by=3).execute()
                scene.frame_set(5)  # between two keys
                return result.session_id

            ids = [bake()]
            for obj in (bpy.data.objects["Off"], bpy.data.objects["Rig"]):
                ad = obj.animation_data
                action = ad.action
                if name == "copied":
                    ad.action = action.copy()
                elif name.startswith("baked again"):
                    for owner in (obj, *(obj.pose.bones if obj.pose else ())):
                        for constraint in owner.constraints:
                            constraint.mute = False
                    if obj.name == "Off" and name == "baked again":
                        ad.action = None
                else:
                    ad.action = None
                    if name == "pushed down":
                        ad.nla_tracks.new().strips.new("baked", 1, action)
            if name.startswith("baked again"):
                ids.append(bake())
            said = []
            if name.endswith("first"):
                # Newest first: out of turn, one restored the other's pose and keys.
                state = authored(), [(o.name, o.animation_data.action, o.animation_data.action.users) for o in map(bpy.data.objects.get, ("Off", "Rig"))]
                back = SmartBake.restore(ids[0])
                now = authored(), [(o.name, o.animation_data.action, o.animation_data.action.users) for o in map(bpy.data.objects.get, ("Off", "Rig"))]
                check(
                    "a bake is not restored before a later one of the same object, and names it",
                    not back.success and state == now and BakeSessionStore.list_ids() == ids and len(back.warnings) == 1 and ids[1] in back.warnings[0] and "'Off'" in back.warnings[0],
                    (back, BakeSessionStore.list_ids()),
                )
            for session_id in reversed(ids):
                back = SmartBake.restore(session_id)
                said.append((back.success, back.warnings))
            moved = changed(stood, stands())  # goes back to the first frame
            check("...no session is left", not BakeSessionStore.list_ids(), BakeSessionStore.list_ids())
            check(
                f"a restore puts back what was authored where the bake is off the object ({name})",
                not moved and not changed(before, authored()),
                (said, changed(before, authored()), list(moved)[:6]),
            )

        # Bug: of two objects of one mesh, only each object was asked after, and the shapes both play went
        # back to the first bake's. Fixed: 2026-12-27
        build()
        face = new("Face", mesh("Face"))
        twin = new("Twin", face.data)
        face.shape_key_add(name="Basis")
        smile = face.shape_key_add(name="Smile")
        for frame, value in ((1, 0.0), (10, 1.0)):
            smile.value = value
            smile.keyframe_insert("value", frame=frame)
        shapes = face.data.shape_keys
        frown = face.shape_key_add(name="Frown").driver_add("value").driver
        frown.expression = "frame / 20"
        ids = []
        for one in (face, twin):
            for fc in shapes.animation_data.drivers:
                fc.mute = False
            ids.append(SmartBake(objects=[one], sample_by=1).execute().session_id)
        played = shapes.animation_data.action
        back = SmartBake.restore(ids[0])
        check(
            "a bake of shape keys is not restored before a later one of another object on the same mesh",
            None not in ids and not back.success and shapes.animation_data.action == played and BakeSessionStore.list_ids() == ids and ids[1] in back.warnings[0],
            (ids, back, shapes.animation_data.action, played),
        )
        said = [SmartBake.restore(session_id).success for session_id in reversed(ids)]
        curves = AnimUtils._slot_fcurves(shapes.animation_data.action)
        check("...and both, newest first, leave the authored keys", all(said) and [len(fc.keyframe_points) for fc in curves] == [2], (said, [(fc.data_path, len(fc.keyframe_points)) for fc in curves]))

        # Bug: Restore raised where the bake was pushed down and its strip was being tweaked, and
        # left half of it done: Blender lets no action be given then. Fixed: 2026-12-27
        build()
        result = SmartBake(objects=[bpy.data.objects[n] for n in ("Rig", "Off")], sample_by=3).execute()
        ad = bpy.data.objects["Off"].animation_data
        track, action = ad.nla_tracks.new(), ad.action
        ad.action = None
        strip = track.strips.new("baked", 1, action)
        ad.nla_tracks.active, track.select, strip.select = track, True, True
        ad.use_tweak_mode = True
        rigged = bpy.data.objects["Rig"].animation_data.action
        back = SmartBake.restore(result.session_id)
        check(
            "a bake whose strip is being tweaked is not restored, and why is said",
            not back.success and ad.use_tweak_mode and bpy.data.objects["Rig"].animation_data.action == rigged
            and BakeSessionStore.list_ids() == [result.session_id] and len(back.warnings) == 1 and "'Off'" in back.warnings[0] and "Tweak" in back.warnings[0],
            back,
        )
        ad.use_tweak_mode = False
        back = SmartBake.restore(result.session_id)
        check("...and is once that is left", back.success and not changed(before, authored()), (back, changed(before, authored())))

        # A later bake of another object is in nobody's way.
        build()
        ids = [SmartBake(objects=[bpy.data.objects[n]], sample_by=3).execute().session_id for n in ("Off", "Rig")]
        said = [SmartBake.restore(session_id) for session_id in ids]
        check("a bake is restored before a later one of another object", all(back.success and not back.warnings for back in said) and not changed(before, authored()), said)

        # Bug: an action given to the object since was taken off it, and gone at the next save.
        build()
        result = SmartBake(objects=[bpy.data.objects["Off"]], sample_by=1).execute()
        off = bpy.data.objects["Off"]
        off.animation_data.action, off.location = None, (20, 20, 20)
        off.keyframe_insert("location", frame=1)
        mine = off.animation_data.action
        mine.name = "Mine"
        back = SmartBake.restore(result.session_id)
        check(
            "a restore keeps the action a person gave the object since, and says so",
            back.success and mine.use_fake_user and "Mine" in " ".join(back.warnings)
            and off.animation_data.action is None and tuple(off.location) == (20, 20, 20),
            (mine.users, mine.use_fake_user, back.warnings, tuple(off.location)),
        )

        # Bug: a restore deleted the bake a person had kept: cleaned up and renamed, given a fake
        # user, or played by another object too. Fixed: 2026-12-27
        def count(action):
            return sum(len(fc.keyframe_points) for fc in AnimUtils._slot_fcurves(action))

        for name in ("renamed", "renamed and pushed down", "given a fake user", "played by another", "pushed down"):
            build()
            result = SmartBake(objects=[bpy.data.objects["Off"]], sample_by=1).execute()
            off = bpy.data.objects["Off"]
            bake = off.animation_data.action
            keys = count(bake)
            if name.startswith("renamed"):
                bake.name = "MyWalk"
            if name.endswith("pushed down"):
                off.animation_data.nla_tracks.new().strips.new("baked", 1, bake)
                off.animation_data.action = None
            elif name == "given a fake user":
                bake.use_fake_user = True
            elif name == "played by another":
                new("Other").animation_data_create().action = bake
            called = bake.name
            back = SmartBake.restore(result.session_id)
            bake, kept = bpy.data.actions.get(called), name != "pushed down"
            check(
                f"a restore {'keeps' if kept else 'removes'} the bake ({name})",
                (bake is not None and bake.use_fake_user and count(bake) == keys and any(called in w for w in back.warnings)) if kept else (bake is None and not back.warnings),
                (called, list(bpy.data.actions), back.warnings),
            )
            strips = [s for t in off.animation_data.nla_tracks for s in t.strips] if off.animation_data else []
            check(f"...which the object plays no more ({name})", back.success and not strips and not changed(before, authored()) and not changed(stood, stands()), (strips, changed(before, authored())))
            if name == "played by another":
                check("...and the other does", bpy.data.objects["Other"].animation_data.action == bake)

        # The bake is all that is left of the motion once the object's own action is deleted.
        build()
        scene.frame_set(1)
        off = bpy.data.objects["Off"]
        for frame in (1, 10):
            off.scale.x = frame
            off.keyframe_insert("scale", index=0, frame=frame)
        off.animation_data.action.name = "Own"
        result = SmartBake(objects=[off], sample_by=1).execute()
        bake = off.animation_data.action
        bpy.data.actions.remove(bpy.data.actions["Own"])
        played = []
        for _ in range(2):
            played.append([])
            for frame in (1, 4, 10):
                scene.frame_set(frame)
                bpy.context.view_layer.update()
                played[-1].append([round(v, 4) for row in off.matrix_world for v in row])
            back = SmartBake.restore(result.session_id) if len(played) == 1 else back
        told = [w for w in back.warnings if "'Off'" in w and "'Own'" in w and f"'{bake.name}'" in w]
        check(
            "a bake whose object's own action was deleted since stays and plays, and is said",
            not back.success and off.animation_data.action == bake and played[0] == played[1] and off.constraints[0].mute and len(told) == 1,
            (off.animation_data.action, played[0] == played[1], back.warnings),
        )

        # The same of a shape key's bake, which only drivers moved before.
        for name in ("nothing done", "on a mesh two objects share", "renamed", "given a fake user"):
            build()
            face = new("Face", mesh("Face"))
            faces = [face] + ([new("Twin", face.data)] if name.startswith("on") else [])
            face.shape_key_add(name="Basis")
            driver = face.shape_key_add(name="Smile").driver_add("value").driver
            variable = driver.variables.new()
            variable.targets[0].id, variable.targets[0].data_path = bpy.data.objects["Mover"], "location.x"
            driver.expression = f"{variable.name} / 10"
            result = SmartBake(objects=faces, sample_by=1).execute()
            bake = face.data.shape_keys.animation_data.action
            if name == "renamed":
                bake.name = "MySmile"
            bake.use_fake_user = name == "given a fake user"
            called, kept = bake.name, name in ("renamed", "given a fake user")
            back = SmartBake.restore(result.session_id)
            moved, bake = face.data.shape_keys.animation_data, bpy.data.actions.get(called)
            check(
                f"a restore {'keeps' if kept else 'removes'} a shape key's bake ({name})",
                (bake is not None and bake.use_fake_user and any(called in w for w in back.warnings)) if kept else (bake is None and not any(called in w for w in back.warnings)),
                (called, list(bpy.data.actions), back.warnings),
            )
            check(f"...which it plays no more ({name})", back.success and moved.action is None and len(moved.drivers) == 1, (moved.action, len(moved.drivers)))

        # ---- a child of a parent inverse, or of a bone ----
        for scaled in (1.0, 2.0):
            _reset_smart_bake_regression_scene()
            scene.frame_start, scene.frame_end = 1, 10
            mover = moving()
            top = moving("Top")
            top.scale = (scaled,) * 3
            rig = armature("Rig", "Arm")
            rig.location, rig.pose.bones["Arm"].rotation_mode = (1, 2, 3), "XYZ"
            for frame, turn in ((1, 0.0), (10, 1.0)):
                rig.pose.bones["Arm"].rotation_euler.x = turn
                rig.pose.bones["Arm"].keyframe_insert("rotation_euler", frame=frame)
            inverse = Matrix.LocRotScale((1, 2, -1), Euler((0.4, 0.1, 0.8)), (1, 1, 1))
            kept, driven, on_bone, mirrored = (new(n, location=(4, 1, 0)) for n in ("Kept", "Driven", "OnBone", "Mirrored"))
            mirrored.scale.x = -1
            for child, parent in ((kept, top), (driven, top), (on_bone, rig), (mirrored, top)):
                child.parent, child.matrix_parent_inverse = parent, inverse
            on_bone.parent_type, on_bone.parent_bone = "BONE", "Arm"
            for child in (kept, on_bone, mirrored):
                child.constraints.new("COPY_ROTATION").target = mover
            mirrored.constraints[0].mix_mode = "AFTER"
            driver = driven.driver_add("location", 1).driver
            variable = driver.variables.new()
            variable.type, variable.targets[0].id = "TRANSFORMS", mover
            driver.expression = variable.name
            scene.frame_set(1)
            bpy.context.view_layer.update()
            stood = stands()
            AnimUtils.bake_keys([kept, driven, on_bone, mirrored], use_current_action=False)
            for child in (kept, on_bone, mirrored):
                child.constraints[0].mute = True
            driven.animation_data.drivers[0].mute = True
            now = stands()
            worst = {}
            for (name, frame), matrix in stood.items():
                gap = max(abs(a - b) for a, b in zip(matrix, now[name, frame]))
                worst[name] = max(worst.get(name, 0), gap)
            check(
                f"a child of a parent inverse, or of a bone, is baked where it stands (parent's size {scaled:g})",
                max(worst.values()) < 0.005,
                worst,
            )

        # ---- a child of a mesh's points, or of a curve's path ----
        # Bug: it was baked units from where it stood. Fixed: 2026-12-26
        _reset_smart_bake_regression_scene()
        scene.frame_start, scene.frame_end = 1, 10
        mover, top = moving(), moving("Top")
        cage = new("Cage", mesh("Cage"), parent=top)
        path = bpy.data.curves.new("Path", "CURVE")
        path.dimensions, path.use_path, path.path_duration = "3D", True, 10
        spline = path.splines.new("POLY")
        spline.points.add(2)
        for point, place in zip(spline.points, ((0, 0, 0), (3, 1, 0), (5, 3, 2))):
            point.co = (*place, 1)
        for frame, along in ((1, 0.0), (10, 10.0)):
            path.eval_time = along
            path.keyframe_insert("eval_time", frame=frame)
        rail = new("Rail", path)
        inverse = Matrix.LocRotScale((1, 2, -1), Euler((0.4, 0.1, 0.8)), (1, 1, 1))
        riders = []
        for name, parent, values in (
            ("OnPoint", cage, {"parent_type": "VERTEX", "parent_vertices": (2, 0, 0)}),
            ("OnThree", cage, {"parent_type": "VERTEX_3", "parent_vertices": (0, 1, 2)}),
            ("OnPath", rail, {}),
        ):
            rider = new(name, location=(4, 1, 0), parent=parent, **values)
            rider.matrix_parent_inverse = inverse
            rider.constraints.new("COPY_ROTATION").target = mover
            riders.append(rider)
        scene.frame_set(1)
        bpy.context.view_layer.update()
        stood = stands()
        AnimUtils.bake_keys(riders, use_current_action=False)
        for rider in riders:
            rider.constraints[0].mute = True
        now = stands()
        worst = {
            rider.name: max(
                abs(a - b) for f in range(1, 11) for a, b in zip(stood[rider.name, f], now[rider.name, f])
            )
            for rider in riders
        }
        check("a child of points, or of a path, is baked where it stands", max(worst.values()) < 0.005, worst)

        # ---- a bendy bone's own keys ----
        for in_place in (False, True):
            _reset_smart_bake_regression_scene()
            scene.frame_start, scene.frame_end = 1, 10
            rig = armature("Rig", "Bent")
            rig.data.bones["Bent"].bbone_segments = 8
            bone = rig.pose.bones["Bent"]
            for prop, values in {"bbone_scaleout": ((1, 1, 1), (2, 1, 0.5)), "bbone_curveinx": (0.0, 0.5)}.items():
                for frame, value in zip((1, 10), values):
                    setattr(bone, prop, value)
                    bone.keyframe_insert(prop, frame=frame)
            bone.constraints.new("COPY_LOCATION").target = moving()

            def bends():
                return {
                    (fc.data_path, fc.array_index): [tuple(k.co) for k in fc.keyframe_points]
                    for fc in AnimUtils.get_fcurves([rig])
                    if "bbone_" in fc.data_path
                }

            keyed = bends()
            AnimUtils.bake_keys([rig], use_current_action=in_place)
            check(
                f"a bendy bone's keys are left as they are ({'in place' if in_place else 'a new action'})",
                len(keyed) == 4 and bends() == keyed,
                {key: values[:3] for key, values in bends().items()},
            )

        # Bug: the size a driver gives a bendy bone was baked still. Fixed: 2026-12-26
        _reset_smart_bake_regression_scene()
        scene.frame_start, scene.frame_end = 1, 10
        mover = moving()
        rig = armature("Rig", "Bent")
        rig.data.bones["Bent"].bbone_segments = 8
        bone = rig.pose.bones["Bent"]
        bone.bbone_scalein = (1, 3, 1)
        for prop, axis in (("bbone_scaleout", 0), ("bbone_scaleout", 2), ("bbone_scalein", 0)):
            driver = bone.driver_add(prop, axis).driver
            variable = driver.variables.new()
            variable.type, variable.targets[0].id = "TRANSFORMS", mover
            driver.expression = f"{variable.name} * {axis + 1}"
        driven = {}
        for frame in range(1, 11):
            scene.frame_set(frame)
            driven[frame] = [round(v, 3) for end in ("in", "out") for v in getattr(bone, f"bbone_scale{end}")]
        AnimUtils.bake_keys([rig], use_current_action=False)
        curves = {(fc.data_path.rpartition(".")[2], fc.array_index): fc for fc in AnimUtils.get_fcurves([rig])}
        baked = {
            frame: [
                round(curves[f"bbone_scale{end}", axis].evaluate(frame), 3) if (f"bbone_scale{end}", axis) in curves else None
                for end in ("in", "out")
                for axis in range(3)
            ]
            for frame in driven
        }
        check("the size a driver gives a bendy bone is baked as it goes", baked == driven, (driven, baked))

        # Bug: beside a driver, the size the bone's own keys give was baked still, in place.
        # Fixed: 2026-12-27
        for in_place in (False, True):
            _reset_smart_bake_regression_scene()
            scene.frame_start, scene.frame_end = 1, 10
            rig = armature("Rig", "Bent")
            rig.data.bones["Bent"].bbone_segments = 8
            bone = rig.pose.bones["Bent"]
            for frame, size in ((1, (1, 1, 1)), (10, (2, 1, 0.5))):
                bone.bbone_scaleout = size
                bone.keyframe_insert("bbone_scaleout", frame=frame)
            bone.driver_add("bbone_curveinx").driver.expression = "frame * 0.1"

            def bent():
                played = {}
                for frame in range(1, 11):
                    scene.frame_set(frame)
                    played[frame] = [round(v, 3) for v in (*bone.bbone_scaleout, bone.bbone_curveinx)]
                return played

            played = bent()
            AnimUtils.bake_keys([rig], use_current_action=in_place)
            for driver in rig.animation_data.drivers:
                driver.mute = True
            check(
                f"a bendy bone's keys beside a driver of it are baked as they go ({'in place' if in_place else 'a new action'})",
                bent() == played,
                (played, bent()),
            )
        _reset_smart_bake_regression_scene()
    except Exception as exc:  # noqa: BLE001 -- reported as a FAIL line
        import traceback

        check("the checks of what a bake leaves ran", False, f"{exc!r}\n{traceback.format_exc()}")
    finally:
        shutil.rmtree(export_dir, ignore_errors=True)
    return lines


def _run_renamed_since_checks():
    """A restore finds what the bake changed by itself, whatever it is called by then.
    Bug: it looked by name, so with the object's own action renamed since the bake it took the
    object's animation away and said nothing, and a renamed object stayed muted, or another that
    had taken its name was changed in its place. Fixed: 2026-12-27.
    Returns ``"OK ..."``/``"FAIL ..."`` lines (see
    ``_run_data_internal_export_exclusion_checks``).
    """
    lines = []

    def check(name, cond, detail=""):
        lines.append(
            f"{'OK  ' if cond else 'FAIL'} {name}{(' | ' + str(detail)) if detail else ''}"
        )

    import shutil
    import tempfile

    folder = tempfile.mkdtemp(prefix="btk_renamed_since_")
    try:
        import bpy

        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake
        from blendertk.anim_utils.smart_bake.bake_session import BakeSessionStore

        data = bpy.data

        def new(name, **places):
            obj = data.objects.new(name, data.meshes.new(name))
            bpy.context.scene.collection.objects.link(obj)
            for prop, values in places.items():
                for frame, value in zip((1, 10), values):
                    setattr(obj, prop, value)
                    obj.keyframe_insert(prop, frame=frame)
            return obj

        def baked():
            """An object with keys of its own, a constraint and a driver, baked."""
            _reset_smart_bake_regression_scene()
            scene = bpy.context.scene
            scene.frame_start, scene.frame_end = 1, 10
            lead = new("Lead", location=((0, 0, 1), (9, 2, 0)))
            obj = new("Off", rotation_euler=((0, 0, 0), (1, 0, 2)))
            obj.constraints.new("COPY_LOCATION").target = lead
            driver = obj.driver_add("scale", 0).driver
            variable = driver.variables.new()
            variable.type, variable.targets[0].id, driver.expression = "TRANSFORMS", lead, f"1 + {variable.name}"
            obj.animation_data.action.name = "Own"
            result = SmartBake(objects=[obj], sample_by=1).execute()
            return obj, result.session_id

        def authored(obj, action="Own"):
            anim = obj.animation_data
            return (getattr(anim.action, "name", None), obj.constraints[0].mute, anim.drivers[0].mute) == (action, False, False)

        def said(obj, back):
            anim = obj.animation_data
            return (getattr(anim and anim.action, "name", None), [c.mute for c in obj.constraints], back.warnings)

        # ---- renamed, one or both, and the name taken ----
        for name in ("nothing", "the object", "its action", "both", "both, and the names taken", "both, saved and opened again"):
            obj, session_id = baked()
            action = "Own"
            if name.startswith(("its", "both")):
                data.actions["Own"].name = action = "Mine"
            if name.startswith(("the", "both")):
                obj.name = "Crate"
            if name.endswith("taken"):
                other = new("Off", location=((1, 1, 1), (2, 2, 2)))
                other.constraints.new("COPY_LOCATION").mute = True
                other.animation_data.action.name = "Own"
            if name.endswith("again"):
                path = os.path.join(folder, "renamed.blend")
                bpy.ops.wm.save_as_mainfile(filepath=path)
                bpy.ops.wm.open_mainfile(filepath=path)
                obj = data.objects["Crate"]
            back = SmartBake.restore(session_id)
            check(f"a restore finds what it baked, renamed since: {name}", back.success and not back.warnings and authored(obj, action), said(obj, back))
            if name.endswith("taken"):
                check("...and leaves the others by those names", other.constraints[0].mute and other.animation_data.action.name == "Own" and other.location.x == 2, said(other, back))
            check("...then the file holds nothing for it", not data.speakers and not BakeSessionStore.load(), list(data.speakers))

        # ---- deleted, and another made by the name ----
        obj, session_id = baked()
        data.objects.remove(obj)
        made = new("Off")
        made.constraints.new("COPY_LOCATION").mute = True
        back = SmartBake.restore(session_id)
        check(
            "one deleted since is said by the name it had, one made by that name is left",
            not back.success and made.constraints[0].mute and "Baked object 'Off' not found: it was deleted since the bake." in back.warnings,
            said(made, back),
        )
        obj, session_id = baked()
        data.actions.remove(data.actions["Own"])
        back = SmartBake.restore(session_id)
        check("an own action deleted since is said, by the name it had", not back.success and any("'Own' not found: it was deleted since the bake" in w for w in back.warnings), said(obj, back))

        # ---- in no collection, and another by the name of an emptied bake ----
        obj, session_id = baked()
        obj.use_fake_user = True
        bpy.context.scene.collection.objects.unlink(obj)
        back = SmartBake.restore(session_id)
        check("an object taken out of its collection is restored", back.success and not back.warnings and authored(obj), said(obj, back))
        obj, session_id = baked()
        called = obj.animation_data.action.name
        sessions = BakeSessionStore.load()
        for ref in BakeSessionStore._refs(sessions):
            if ref["name"] == called:
                ref["held"] = None  # as the key tasks leave a bake of what holds still: gone when recorded
        BakeSessionStore.save(sessions)
        data.actions.remove(obj.animation_data.action)
        other = new("Other")
        other.animation_data_create().action = data.actions.new(called)
        back = SmartBake.restore(session_id)
        check("an action by the name of a bake that was gone is left alone", back.success and not back.warnings and not data.actions[called].use_fake_user and authored(obj), said(obj, back))

        # ---- a scene copy: a restore in one leaves the other's record good ----
        obj, session_id = baked()
        first = bpy.context.scene
        bpy.ops.scene.new(type="LINK_COPY")
        copy = bpy.context.scene
        back = [SmartBake.restore(session_id)]
        bpy.context.window.scene = first
        back.append(SmartBake.restore(session_id))
        check("a scene copy's restore leaves the first scene's record good", all(b.success and not b.warnings for b in back) and authored(obj), [b.warnings for b in back])
        check("...then the file holds nothing for either", not data.speakers, list(data.speakers))
        data.scenes.remove(copy)

        # ---- a scene whose record states another's keys: a copy, or one appended ----
        # Bug (2026-12-29): a restore in a full copy of a baked scene, or in one appended from an
        # earlier version of the file, undid the bake of this file's own scene, left the one at hand
        # baked, and said nothing. A bake is restored where it was made, or where its very objects are.
        def followed(names=("Off",), own=False):
            """A scene with an object of each name that follows another, baked; *own*: over keys of
            its own. The session's id, and the scene."""
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            scene.name, scene.frame_start, scene.frame_end = "Here", 1, 10
            lead = new("Lead", location=((0, 0, 1), (9, 2, 0)))
            for name in names:
                obj = new(name, **({"rotation_euler": ((0, 0, 0), (1, 0, 2))} if own else {}))
                obj.constraints.new("COPY_LOCATION").target = lead
            return SmartBake(objects=[data.objects[name] for name in names], sample_by=1).execute().session_id, scene

        def bakes(scene):
            """What each object of *scene* that follows another plays, and whether it follows."""
            return {o.name: (getattr(o.animation_data and o.animation_data.action, "name", None), not o.constraints[0].mute) for o in scene.objects if o.constraints}

        def copied(kind="FULL_COPY"):
            bpy.ops.scene.new(type=kind)
            return bpy.context.scene

        def beside(change=None, link=False):
            """The scene of the file as it is, brought into a later version of it that *change* made."""
            paths = [os.path.join(folder, f"{name}_{len(os.listdir(folder))}.blend") for name in ("earlier", "now")]
            for path in paths:
                bpy.ops.wm.save_as_mainfile(filepath=path)
            if change:
                change()
            with data.libraries.load(paths[0], link=link) as (_, into):
                into.scenes = ["Here"]
            bpy.context.window.scene = into.scenes[0]
            return into.scenes[0]

        def elsewhere(there=None):
            """The scene of the file as it is, appended to an empty one that *there* put something in."""
            path = os.path.join(folder, f"other_{len(os.listdir(folder))}.blend")
            bpy.ops.wm.save_as_mainfile(filepath=path)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            if there:
                there()
            with data.libraries.load(path) as (_, into):
                into.scenes = ["Here"]
            bpy.context.window.scene = into.scenes[0]
            return into.scenes[0]

        def refused(ids, where="'Here'"):
            """Whether a restore in the scene at hand changes nothing, keeps its sessions *ids* and
            says once where to restore instead; with what it did."""
            was = [bakes(scene) for scene in data.scenes], sorted((a.name, a.users) for a in data.actions)
            back = SmartBake.restore()
            now = [bakes(scene) for scene in data.scenes], sorted((a.name, a.users) for a in data.actions)
            said_so = len(back.warnings) == 1 and "in another scene" in back.warnings[0] and back.warnings[0].endswith(f"Restore it in {where}.")
            return now == was and not back.success and said_so and BakeSessionStore.list_ids() == ids, (was, now, back.warnings, BakeSessionStore.list_ids())

        came_from, gone = "the file it came from", "the scene it was made in, deleted since"
        crate = lambda: setattr(data.objects["Off"], "name", "Crate")  # noqa: E731
        for name, bring in (
            ("a full copy", copied),
            ("an earlier version, appended beside an object of the name", beside),
            ("an earlier version, appended, the object here renamed since", lambda: beside(crate)),
            ("a library's scene", lambda: beside(link=True)),
        ):
            for own in (False, True):
                session_id, _ = followed(own=own)
                bring()
                here = next(s for s in data.scenes if s.name == "Here" and not s.library)
                check(f"{name}{', keys of its own' if own else ''}: a restore changes nothing, and says where to", *refused([session_id]))
                copy = bpy.context.scene
                bpy.context.window.scene = here
                back = SmartBake.restore()
                check("...where it is restored", back.success and not back.warnings and list(bakes(here).values()) == [("OffAction" if own else None, True)], (bakes(here), back.warnings))
                bpy.context.window.scene = copy
                check("...and the copy is as it was", refused([session_id])[0], bakes(copy))

        for own in (False, True):
            for name, there in (
                ("none of its names", None),
                ("a name of its object", lambda: data.objects.new("Off", None)),
                ("a name of its bake", lambda: data.actions.new("Action")),
            ):
                session_id, _ = followed(own=own)
                elsewhere(there)
                check(f"a scene{' with keys of its own' if own else ''} appended to a file that has {name}: a restore changes nothing, and says where to", *refused([session_id], came_from))
        for name, where in (("appended", came_from), ("a full copy, the first deleted", gone)):
            session_id, here = followed()
            if where == came_from:
                scene = elsewhere()
                data.actions.remove(data.actions["Action"])
            else:
                scene = copied()
                data.scenes.remove(here)
                data.batch_remove([data.objects["Off"], data.actions["Action"], data.actions["Action.001"]])
                data.objects["Off.001"].name = "Off"
            hand, obj = data.actions.new("Action"), data.objects["Off"]
            obj.animation_data.action = hand
            obj.keyframe_insert("location", frame=3)
            check(f"{name}: an action a person made there since, by the name the bake had, is theirs", *refused([session_id], where))
            check("...and plays", obj.animation_data.action == data.actions.get("Action") and scene.objects.get("Off") == obj, list(data.actions))

        for deleted in (False, True):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            obj, session_id = baked()
            first = bpy.context.scene
            copied("LINK_COPY")
            obj.name, data.actions["Own"].name = "Crate", "Mine"
            if deleted:
                data.scenes.remove(first)
            back = SmartBake.restore(session_id)
            check(f"a linked copy of a baked scene has its very objects, and restores them, renamed since{', the first deleted' if deleted else ''}", back.success and not back.warnings and authored(obj, "Mine"), said(obj, back))
        session_id, here = followed(("Off", "Nut"))
        scene = copied("LINK_COPY")
        data.scenes.remove(here)
        data.objects.remove(data.objects["Nut"])
        back = SmartBake.restore()
        check(
            "...one that lost the first scene and an object since restores the others",
            back.success and bakes(scene) == {"Off": (None, True)} and all("'Nut' not found: it was deleted" in w for w in back.warnings) and not BakeSessionStore.load(),
            (bakes(scene), back.warnings),
        )
        session_id, _ = followed(("Off", "Nut"))
        scene, obj = copied("LINK_COPY"), data.objects["Off"]
        scene.collection.objects.unlink(obj)
        scene.collection.objects.link(obj.copy())
        check("...not one where an object was made its own", *refused([session_id]))
        session_id, here = followed()
        copied()
        data.scenes.remove(here)
        check("a full copy whose first scene was deleted says so much", *refused([session_id], gone))

        # Bug (2026-12-29): a bake refused here stood before the older ones that are not
        for deleted in (False, True):
            for over in (False, True):
                first_id, here = followed(("Nut",))
                off, nut = new("Off"), data.objects["Nut"]
                off.constraints.new("COPY_LOCATION").target = data.objects["Lead"]
                nut.constraints.new("LIMIT_LOCATION")
                later_id = SmartBake(objects=[off, nut] if over else [off], sample_by=1).execute().session_id
                scene = copied("LINK_COPY")
                scene.collection.objects.unlink(off)
                scene.collection.objects.link(off.copy())
                if deleted:
                    data.scenes.remove(here)
                where, lost = (gone, ", the first scene deleted") if deleted else ("'Here'", "")
                if over:
                    check(f"a bake under one that is not to be restored here is not, either{lost}", *refused([first_id, later_id], where))
                    continue
                back = SmartBake.restore()
                check(
                    f"a restore passes over a later bake that is not to be restored here{lost}",
                    back.success and not back.warnings and back.session_id == first_id and bakes(scene) == {"Nut": (None, True), "Off.001": ("Action.001", False)},
                    (bakes(scene), back.warnings),
                )
                check("...which stays, and is said once it is the last", *refused([later_id], where))

        followed()
        SmartBake.restore()
        SmartBake(objects=[data.objects["Off"]], sample_by=1, delete_inputs=True, use_override_layer=False).execute()
        copied()
        back = SmartBake.restore()
        check("...one whose sources the bake deleted says that anywhere, and its session goes", not back.success and "destructive" in back.warnings[0] and not BakeSessionStore.load(), back.warnings)

        for kind in ("FULL_COPY", "LINK_COPY"):
            ids, here = [followed()[0]], bpy.context.scene
            obj = data.objects["Off"]
            obj.constraints.new("LIMIT_LOCATION").use_max_x = True
            ids.append(SmartBake(objects=[obj], sample_by=1).execute().session_id)
            copied(kind)
            if kind == "FULL_COPY":
                check("a copy of a scene baked twice: neither bake is touched", *refused(ids))
                bpy.context.window.scene = here
            back = [SmartBake.restore(), SmartBake.restore()]
            check(
                f"...and both are restored, newest first, {'in the first' if kind == 'FULL_COPY' else 'in a linked copy'}",
                all(b.success and not b.warnings for b in back) and obj.animation_data.action is None and not any(c.mute for c in obj.constraints) and not BakeSessionStore.load(),
                said(obj, back[1]),
            )

        session_id, here = followed()
        scene = copied()
        obj = data.objects["Off.001"]
        obj.constraints[0].mute = False
        SmartBake(objects=[obj], sample_by=1).execute()
        back = SmartBake.restore()
        check("one baked again in the copy: that bake is restored there", back.success and not back.warnings and bakes(scene) == {"Off.001": ("Action.001", True)}, (bakes(scene), back.warnings))
        check("...and the one it was copied with is not", *refused([session_id]))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        obj, session_id = baked()
        aside = data.scenes.new("Aside")
        aside.collection.objects.link(obj)
        bpy.context.scene.collection.objects.unlink(obj)
        bpy.context.scene.name, obj.name = "Renamed", "Crate"
        path = os.path.join(folder, "renamed.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        obj = data.objects["Crate"]
        back = SmartBake.restore(session_id)
        check("a baked scene renamed, its object in another scene by then, is restored", back.success and not back.warnings and authored(obj), said(obj, back))

        # shape keys: a driver's bake is an action of its own, keys of its own are baked in place
        from blendertk.anim_utils._anim_utils import AnimUtils

        def morphed(own):
            """Two objects of one mesh, a shape of it driven, baked; *own*: another keyed as well."""
            bpy.ops.wm.read_factory_settings(use_empty=True)
            here = bpy.context.scene
            here.name, here.frame_start, here.frame_end = "Here", 1, 10
            lead, face = new("Lead", location=((0, 0, 0), (1, 0, 0))), new("Face")
            face.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            for shape in ("Basis", "Smile", "Own"):
                face.shape_key_add(name=shape)
            shapes = face.data.shape_keys.key_blocks
            fcurve = shapes["Smile"].driver_add("value")
            fcurve.driver.type, fcurve.driver.expression = "SCRIPTED", "var"
            variable = fcurve.driver.variables.new()
            variable.name, variable.targets[0].id, variable.targets[0].data_path = "var", lead, "location.x"
            for frame, shapes["Own"].value in ((1, 0), (10, 1)) if own else ():
                shapes["Own"].keyframe_insert("value", frame=frame)
            twin = face.copy()
            here.collection.objects.link(twin)
            return SmartBake(objects=[face, twin], sample_by=1).execute().session_id, here

        def morph(scene):
            """How many keys the shapes of *scene* have, and what drives them."""
            anim = next(o for o in scene.objects if o.type == "MESH" and o.data.shape_keys).data.shape_keys.animation_data
            return sum(len(fc.keyframe_points) for fc in AnimUtils._slot_fcurves(anim.action)) if anim.action else 0, [v.targets[0].id for d in anim.drivers for v in d.driver.variables]

        for own in (False, True):
            keyed = ", another of them keyed," if own else ""
            session_id, here = morphed(own)
            scene = copied()
            was = morph(here), morph(scene)
            check(f"a full copy's shapes{keyed} are left, and the first's", *refused([session_id]))
            check("...as they were", (morph(here), morph(scene)) == was and was[0][0] > 2, (morph(here), morph(scene)))
            bpy.context.window.scene = here
            back = SmartBake.restore(session_id)
            check("...where they were baked they have their driver again; that two objects share them is no news", back.success and not back.warnings and morph(here) == (2 if own else 0, [data.objects["Lead"]]), (morph(here), back.warnings))
            session_id, _ = morphed(own)
            scene = copied("LINK_COPY")
            back = SmartBake.restore()
            check(f"shapes{keyed} of a linked copy are restored", back.success and not back.warnings and morph(scene) == (2 if own else 0, [data.objects["Lead"]]), (morph(scene), back.warnings))
            session_id, _ = morphed(own)
            elsewhere()
            check(f"shapes{keyed} appended to another file are left", *refused([session_id], came_from))
            session_id, _ = morphed(own)
            data.objects["Face"].shape_key_clear()
            back = SmartBake.restore()
            check(f"shapes{keyed} deleted since: a restore says it did none, and its session goes", not back.success and "'Smile' on 'Face' not found" in back.warnings[0] and not BakeSessionStore.load(), back.warnings)
        bpy.ops.wm.read_factory_settings(use_empty=True)

        # ---- undo ----
        bpy.ops.ed.undo_push(message="before")
        obj, session_id = baked()  # the bake is a step of its own
        bpy.ops.ed.undo()
        got = BakeSessionStore.list_ids(), len(data.speakers)
        bpy.ops.ed.redo()
        obj = data.objects["Off"]
        back = SmartBake.restore(session_id)
        check("a bake undone leaves no session and no hold, redone it is restored", got == ([], 0) and not back.warnings and authored(obj), (got, said(obj, back)))
        obj, session_id = baked()
        bpy.ops.ed.undo_push(message="baked")
        obj.name = "Crate"
        bpy.ops.ed.undo_push(message="renamed")
        SmartBake.restore(session_id)  # one undo step
        bpy.ops.ed.undo()
        obj = data.objects["Crate"]
        check("an undo of the restore brings the session and what it holds back", obj.constraints[0].mute and BakeSessionStore.list_ids() == [session_id], obj.constraints[0].mute)
        back = SmartBake.restore(session_id)
        check("...to be restored again", back.success and not back.warnings and authored(obj), said(obj, back))

        # ---- a baked scene deleted, something else written, the deletion undone ----
        # Bug (2026-12-29): a save of another scene's shots, or a base's notes, let go of its holds
        # outside any undo step, so the undo brought the bake back with nothing to restore it by.
        from blendertk import BlendshapeAnimator, ShotStore

        for wrote in ("the file saved", "a base of an older version read"):
            ShotStore.clear_active()
            _obj, session_id = baked()
            bpy.context.scene.name = "Baked"
            bpy.context.window.scene = data.scenes.new("Looked at")
            base, target = new("Base"), new("Target")
            for one, z in ((base, 0), (target, 1)):
                one.data.from_pydata([(0, 0, z), (1, 0, z), (0, 1, z)], [], [(0, 1, 2)])
            BlendshapeAnimator().create(base, target, 1, 101, "morph")
            base.data.shape_keys.pop("blendshape_animator_held")
            with ShotStore.active().scene_edit("S0"):
                ShotStore.active().define_shot("S0", 0, 20, objects=["Base"])
            bpy.ops.ed.undo_push(message="looked")
            data.scenes.remove(data.scenes["Baked"])
            bpy.ops.ed.undo_push(message="deleted")
            if wrote == "the file saved":
                bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "deleted.blend"))
            else:
                BlendshapeAnimator.from_existing(data.objects["Base"])
            bpy.ops.ed.undo()
            bpy.context.window.scene = data.scenes["Baked"]
            obj = data.objects["Off"]
            back = SmartBake.restore(session_id)
            check(f"a baked scene deleted, {wrote}, the deletion undone: the bake is restored", back.success and not back.warnings and authored(obj), said(obj, back))
        ShotStore.clear_active()

        # ---- the record of an older version, and one of another file ----
        # Bug (2026-12-29): a restore in a copy, or in another scene, undid the first scene's bake
        for released in (False, True):
            for kind in ("FULL_COPY", "EMPTY", "LINK_COPY"):
                session_id, here = followed()
                sessions = BakeSessionStore.load()
                sessions[0].pop("scene")
                for ref in BakeSessionStore._refs(sessions) if released else ():
                    ref.pop("held")
                BakeSessionStore.save(sessions)
                copied(kind)
                name = f"a record of {'the released version' if released else 'one that held no scene'}, in a scene made {kind}"
                if kind != "LINK_COPY":
                    check(f"{name}: a restore changes nothing, and says where to", *refused([session_id]))
                    bpy.context.window.scene = here
                back = SmartBake.restore()
                check(f"{name}: restored where its objects are", back.success and not back.warnings and bakes(here) == {"Off": (None, True)}, (bakes(here), back.warnings))
        obj, session_id = baked()
        sessions = BakeSessionStore.load()
        sessions[0].pop("scene")
        for ref in BakeSessionStore._refs(sessions):
            ref.pop("held")
        BakeSessionStore.save(sessions)
        back = SmartBake.restore(session_id)
        check("a record of the released version is read by name", back.success and not back.warnings and authored(obj), said(obj, back))
        for elsewhere in (False, True):  # a record from before a session held its scene
            obj, session_id = baked()
            sessions = BakeSessionStore.load()
            sessions[0].pop("scene")
            BakeSessionStore.save(sessions)
            obj.name = "Crate"
            if elsewhere:
                data.speakers.remove(data.speakers[0])  # as a scene brought from another file has none
            back = SmartBake.restore(session_id)
            if elsewhere:
                check(
                    "a record of another file that holds no scene is not guessed at by name, and says so",
                    obj.constraints[0].mute and any("'Off' not found: its record came from another file" in w for w in back.warnings),
                    said(obj, back),
                )
            else:
                check("a record that holds no scene goes by the keys it has", back.success and not back.warnings and authored(obj), said(obj, back))

        # ---- a bone, which has no pointer: by its name in its armature ----
        for renamed in (False, True):
            _reset_smart_bake_regression_scene()
            bpy.context.scene.frame_end = 10
            lead = new("Lead", location=((0, 0, 1), (9, 2, 0)))
            rig = data.objects.new("Rig", data.armatures.new("Rig"))
            bpy.context.scene.collection.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            for at, bone in enumerate(("Hand", "Foot")):
                made = rig.data.edit_bones.new(bone)
                made.head, made.tail = (at, 0, 0), (at, 0, 1)
            bpy.ops.object.mode_set(mode="OBJECT")
            for bone in rig.pose.bones:
                bone.location = (0, 0.5, 0)
                bone.constraints.new("COPY_LOCATION").target = lead
            session_id = SmartBake(objects=[rig], sample_by=1).execute().session_id
            if renamed:
                rig.data.bones["Hand"].name = "Paw"
            back = SmartBake.restore(session_id)
            hand, foot = rig.pose.bones[0], rig.pose.bones["Foot"]
            check(f"...the other bones are put back (one renamed: {renamed})", not foot.constraints[0].mute and tuple(foot.location) == (0, 0.5, 0), back.warnings)
            told = [w for w in back.warnings if "'Hand'" in w]
            check(f"...with what becomes of its own keys (renamed: {renamed})", any("play only under that name" in w for w in told) == renamed, told)
            check(f"a bone's name is what it is found by, and one not found is said (renamed: {renamed})", (hand.constraints[0].mute, len(told)) == (renamed, 2 * renamed), (hand.constraints[0].mute, back.warnings))
        _reset_smart_bake_regression_scene()
    except Exception as exc:  # noqa: BLE001 -- reported as a FAIL line
        import traceback

        check("the checks of what is renamed since a bake ran", False, f"{exc!r}\n{traceback.format_exc()}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return lines


if __name__ == "__main__":
    import importlib

    try:
        importlib.import_module("bpy")
        have_bpy = True
    except Exception:
        have_bpy = False

    if have_bpy:
        result_lines = _run_data_internal_export_exclusion_checks()
        result_lines += _run_engine_round_trip_checks()
        result_lines += _run_driver_bake_restore_regression_checks()
        result_lines += _run_ik_bake_restore_regression_checks()
        result_lines += _run_preserve_outside_and_optimize_checks()
        result_lines += _run_task_manager_wiring_checks()
        result_lines += _run_exporter_bake_restore_checks()
        result_lines += _run_blend_shape_driver_restore_checks()
        result_lines += _run_session_fidelity_checks()
        result_lines += _run_failed_bake_rollback_checks()
        result_lines += _run_restore_exactness_checks()
        result_lines += _run_shape_key_stop_checks()
        result_lines += _run_skip_reason_checks()
        result_lines += _run_option_parity_checks()
        result_lines += _run_other_channels_checks()
        result_lines += _run_left_as_authored_checks()
        result_lines += _run_renamed_since_checks()
        # Saves a REAL .blend under temp_tests/ — run last so its bpy.data.filepath side
        # effect (persists for the rest of this process) can't affect any earlier check.
        result_lines += _run_backup_mode_checks()
        print("\n".join(result_lines))
        passed = sum(1 for ln in result_lines if ln.startswith("OK"))
        ok = bool(result_lines) and all(ln.startswith("OK") for ln in result_lines)
        print(
            f"===RESULT: {'PASS' if ok else 'FAIL'}=== ({passed}/{len(result_lines)})"
        )
    else:
        # Every check needs Blender: nothing to assert in this interpreter.
        print("===RESULT: PASS=== (skipped)")
