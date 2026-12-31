# !/usr/bin/python
# coding=utf-8
"""Animation-phase export tasks (mirror of mayatk's): the smart bake and its
restore, key optimization / snap / tie, the bake range, the data_export
carrier, and the declared takes.
"""

import math
from typing import Optional, Tuple

import pythontk as ptk

from blendertk.env_utils.scene_exporter._task_data import _TaskDataMixin


class _AnimationTasksMixin(_TaskDataMixin):
    """Animation-phase export tasks (mirror of mayatk's): the smart bake and its
    restore, key optimization / snap / tie, the bake range, the data_export carrier, and the declared takes."""

    def smart_bake(self):
        """Pre-bake constrained/driven objects before export.

        Uses SmartBake to detect constraints (including IK), drivers, and driven blend-shape
        weights, then bakes each into a fresh Action while muting the sources that were
        fighting it -- non-destructive: the pre-bake action and the constraint/driver network
        both survive, and the bake is restorable via ``SmartBake.restore()``.
        """
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        self.logger.info("Analyzing scene for bake requirements...")
        baker = SmartBake(objects=self._live_objects(), sample_by=1)
        analysis = baker.analyze()
        if not any(a.requires_bake for a in analysis.values()):
            self.logger.info(
                "No constrained/driven objects found. Skipping smart bake."
            )
            return

        bake_count = sum(1 for a in analysis.values() if a.requires_bake)
        self.logger.info(f"Found {bake_count} object(s)/bone(s) requiring bake.")

        result = baker.bake(analysis)
        # The session manifest (SmartBake.restore swaps the actions back and
        # unmutes the sources) -- undone by _restore_bake_session, staged
        # HERE, after every earlier task's restore, so it unwinds FIRST.
        # Nothing is staged for a bake that raised: bake() rolled it back
        # before the error reached here, in write-back mode too (a partial
        # bake is never a kept edit). Mirror of mayatk.
        if result.session_id:
            self._bake_session_id = result.session_id
            self.stage_deferred_restore("smart_bake", self._restore_bake_session)
            if self.run.animation_write_back:  # that restore keeps the bake
                self.record_kept_edit("key edits")

        log_parts = [
            f"Smart bake completed: {result.baked_count} unit(s) baked",
            f"range {result.time_range[0]}-{result.time_range[1]}",
        ]
        # SmartBake never optimizes its own output -- that's the separate optimize_keys
        # task's job (TASK_ORDER runs it immediately after this one).
        if self.run.optimize_keys_level:
            log_parts.append("optimize_keys will run next")
        self.logger.info(", ".join(log_parts) + ".")
        if result.declined:
            told = [f"{key} ({reason})" for key, reason in result.declined.items()]
            self.logger.warning(
                "Smart bake could not bake these, and the file may ship them still: "
                + ", ".join(self._truncate_obj_entries(told))
            )

    def optimize_keys(self, level=True):
        """Remove redundant animation data from all exported objects, at *level*.

        Parameters:
            level: A key of ``AnimUtils.OPTIMIZE_LEVELS`` (``"static"``, ``"flat"``,
                ``"simplify"``, ``"extremes"``), ``True`` for the default level, or
                anything falsy for OFF. Mirror of mayatk's task: the panel's Optimize
                Keys combo supplies the token, a headless caller's legacy ``True``
                keeps behaving as it did, and an unknown level raises out of the
                resolver rather than silently optimizing at a setting nobody chose.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        kwargs = AnimUtils.resolve_optimize_level(level)
        if not kwargs:  # OFF — a headless caller's falsy value; the panel's own
            return  # OFF row never reaches the dispatcher (b000 filters it)
        if not self._has_keyframes:
            self.logger.debug("No keyframes found. Skipping optimization.")
            return

        # The Animation Output gate: the copies are swapped in before any edit.
        self._protect_scene_animation()
        resolved = AnimUtils.normalize_optimize_level(level)
        self.logger.info(f"Optimizing baked animation keys ({resolved})...")
        stats = AnimUtils.optimize_keys(self.objects, **kwargs)
        self.logger.info(
            f"Optimization completed: {stats['curves_before']} -> {stats['curves_after']} "
            f"curve(s), {stats['keys_before']} -> {stats['keys_after']} key(s)."
        )

    def tie_all_keyframes(self):
        """Tie (bookend) keyframes at the union keyed extent across all exported objects."""
        if not self._has_keyframes:
            self.logger.debug("No keyframes found. Skipping tie operation.")
            return

        from blendertk.anim_utils._anim_utils import AnimUtils

        self._protect_scene_animation()
        self.logger.info("Tying keyframes for all objects.")
        changed = AnimUtils.tie_keyframes(self.objects, absolute=True)
        self.logger.info(f"Tied {changed} keyframe(s).")

    def snap_keys_to_frame(self):
        """Snap all keyframes to the nearest whole frame."""
        if not self._has_keyframes:
            self.logger.debug("No keyframes found. Skipping snap operation.")
            return

        from blendertk.anim_utils._anim_utils import AnimUtils

        self._protect_scene_animation()
        self.logger.info("Snapping keyframes to nearest whole frame.")
        snapped = AnimUtils.snap_keys(self.objects)
        self.logger.info(f"Snapped {snapped} keyframe(s).")

    def _bake_range_from_shots(self):
        """The union of the scene's declared shots, or None when there are none.

        Reads the ShotStore, never the published ``data_export`` carrier: the carrier
        is a projection, and refreshing it to answer a question about RANGE would
        stamp a metadata node as a side effect of computing a number -- on scenes
        where the user deliberately switched that off. ``declared_range`` rounds
        through the same ``resolve_clip_specs`` the export's takes do
        (``ShotStore.declared_takes``), so this range and the takes cannot
        disagree about a fractional boundary.
        """
        from blendertk.anim_utils.shots._shots import BlenderShotStore

        return BlenderShotStore.declared_range()

    def _bake_range_from_keys(self):
        """The exported objects' FULL evaluated animated extent, or None.

        ``AnimUtils.get_animated_extent``: active-action fcurves UNION non-muted NLA
        strip extents in scene time UNION data-level / shape-key fcurve ranges. The
        FBX write bakes the *evaluated* scene, so an NLA-strip-only or shape-key-driven
        object used to export with a wrong bake range (the active-action reader saw no
        keys at all).
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        rng = AnimUtils.get_animated_extent(self.objects)
        if rng is None:
            return None
        return math.floor(rng[0]), math.ceil(rng[1])

    def _bake_range_from_scene(self):
        """The scene's own frame range.

        Mirrors mayatk's ``"scene"`` mode in MEANING -- "bake the scene's authored
        range" -- though the mechanics differ: Maya copies the scene range onto a
        separate FBX bake-complex range, while in Blender the range the exporter
        bakes over IS the scene's, so this writes it back unchanged. It is therefore
        a near no-op by design, and still differs from OFF: it participates in the
        widen below, so a declared take is covered either way.
        """
        scene = self._scene()
        return scene.frame_start, scene.frame_end

    def set_bake_animation_range(self, mode="auto"):
        """Set the scene's playback range for the export, from the selected source.

        Blender's FBX exporter bakes over the *scene's* frame range (``bake_anim=True``
        in ``_scene_exporter.py`` -- there is no separate "bake complex start/end" knob
        the way Maya's FBX plugin exposes via MEL), so the analog of mayatk's Bake
        Range dial is to set the scene's own range for the export.

        Mirror of mayatk's redesign: this task now OWNS the range and runs LAST in
        TASK_ORDER, after ``apply_declared_takes``, instead of being overwritten by
        that task's widen. Every mode is then widened to cover the takes realized this
        run, so no source can write a range that clips a clip the same export
        declared.

        **Staged** -- for the same reason as :meth:`set_linear_unit`: the range
        is read by the *write*, so the restore rides ``stage_deferred_restore``
        (see :meth:`_set_frame_range`) and is undone after it.

        Parameters:
            mode: ``"auto"`` (shot union, falling back to the animated extent when
                the scene declares no shots), ``"keys"`` (animated extent),
                ``"scene"`` (the scene's own range), or anything falsy for OFF.
                A legacy ``True`` reads as ``"keys"`` -- what this task did as a
                checkbox.
        """
        mode = self._bake_range_token(mode)
        if mode is None:  # OFF — as optimize_keys: the panel filters its own OFF
            return None  # row out, so this is a headless caller's falsy value

        found = self._bake_range_to_set(mode)
        if found is None:
            return None
        start, end, source = found
        self._set_frame_range(start, end)
        self.logger.info(f"Set bake range to {start}-{end} ({source}).")
        return None

    def export_data_node(self):
        """State the scene's records in the file, on its data node (default on).

        The ONE publish of an export (mirror of mayatk's ``export_data_node``):
        every producer in ``FbxUtils.PRODUCERS`` runs here, in dependency
        order, with the run's decisions as INPUT -- the export set, the
        writer's options -- and the scene is only read. The write puts what it states
        in the file, whatever the export set holds.
        """
        self._data_node_ships = True
        # The render effects of what ships claim the frames they key before
        # the publish cuts them per take (``RenderEffects.export_record``).
        self._cover_effect_frames()

        self._scene_snapshot = self._publish_scene_records()
        self._log_data_node_summary()

    def _stage_session(self) -> None:
        """Stage the session stagers for the whole run, before it reads the
        scene (mirror of mayatk's).

        A shadow preview hides its plane, so an export set read first left the
        plane out, and the hidden-geometry check refused the run over it. They
        stay prepared through the checks and the write, whichever task
        publishes.
        """
        self._stage_write(())

    def _stage_write(self, names=None) -> None:
        """``FbxUtils.stage`` for the rest of the run, before the write's
        bracket opens (mirror of mayatk's): its finish is a deferred restore
        too, for a run that stops before that bracket. A completed run finishes
        twice, which a stager's ``finish`` tolerates (it undoes what its
        ``prepare`` recorded, and the first pass consumed that).
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        # Every stager's, whichever call stages it (first wins).
        self.stage_deferred_restore(
            "export_stagers", lambda: FbxUtils._run_stagers("finish", FbxUtils.stagers())
        )
        FbxUtils.stage(names)

    def _publish_records(self, **stated):
        """``FbxUtils.publish`` over the export set, its context stating
        *stated* too, on the scene staged for that write (mirror of mayatk's).

        The range this run's write bakes is set LAST
        (:meth:`set_bake_animation_range`), after this publish: the producers
        read the one predicted (``FbxUtils._planning``) -- an audio cue in a
        shotless file counts from where its one take starts (2026-11-05: a
        "keys" Bake Range baked 0-100 and the cues counted from the scene
        range's 20).
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        ctx = FbxUtils.export_context(
            scope=self._live_objects() or None,
            # Whether the write carries animation is its options' (the
            # preset's bake_anim), never the scene's.
            animated=FbxUtils._writer_animates(
                "fbx", getattr(self, "write_options", None)
            ),
            **stated,
        )
        self._stage_write()
        with FbxUtils._planning(self._predicted_bake_range()):
            return FbxUtils.publish(ctx)

    def _predicted_bake_range(self) -> Optional[Tuple[int, int]]:
        """The range this run's write will bake over, before anything sets it:
        what :meth:`set_bake_animation_range` sets last
        -- the Bake Range row's reading, widened over the coverage claimed so
        far -- or None with the row OFF, when the scene's range stands. What
        the producers publish against (``FbxUtils.bake_range``)."""
        try:
            mode = self._bake_range_token(self.run.bake_range_mode)
        except ValueError:  # the range task raises it, naming the mode
            return None
        if mode is None:
            return None
        found = self._bake_range_to_set(mode)
        return None if found is None else found[:2]

    def _set_frame_range(self, start, end) -> None:
        """Set the scene's frame range for the export, staging its restore.

        Deferred past the write (the FBX writer reads the range *at* the
        write); ``stage_deferred_restore`` keys on ``frame_range`` so a later
        widen builds on the first caller's original.
        """
        scene = self._scene()
        original = (scene.frame_start, scene.frame_end)

        def restore():
            reverting = self._scene()
            reverting.frame_start, reverting.frame_end = original
            self.logger.debug(f"Reverted animation range to {original}.")

        self.stage_deferred_restore("frame_range", restore)
        scene.frame_start, scene.frame_end = int(start), int(end)

    def _cover_effect_frames(self) -> None:
        """Widen the scene's frame range so the keys of what ships' render
        effects all fall inside it.

        Blender bakes over the SCENE range, and a shotless file's one take is
        that range: the ``render_effects`` record cuts each curve to it. An
        effect -- an emissive copy's weight above all, keyed in its material
        -- can sit outside the exported objects' own key extent, which the
        Bake Range dial measures, so the range it needs is claimed here.
        Only ever widens (never clips someone else's range), and rides the
        same staged restore.

        Both halves are load-bearing. The immediate widen covers the case
        where Bake Range is OFF (nothing else sets the range at all), and the
        :meth:`_require_range_coverage` claim covers the case where it is not:
        that task runs LAST and would otherwise overwrite this widen with its
        own measurement.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils
        from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

        scope = tuple(o.name for o in self._live_objects()) or None
        stated = RenderEffects.effect_curves(FbxUtils.export_context(scope=scope))
        frames = [float(k[0]) for c in stated.get("curves") or () for k in c["keys"]]
        if not frames:
            return
        first, last = math.floor(min(frames)), math.ceil(max(frames))
        # Claim FIRST, unconditionally: the widen below is skipped when the
        # scene range already covers these keys, but set_bake_animation_range
        # runs later and measures the EXPORTED OBJECTS, a different (and
        # routinely narrower) span.
        self._require_range_coverage(first, last)
        scene = self._scene()
        start = min(scene.frame_start, first)
        end = max(scene.frame_end, last)
        if (start, end) == (scene.frame_start, scene.frame_end):
            return
        self._set_frame_range(start, end)
        self.logger.info(
            f"Widened the export frame range to {int(start)}-{int(end)} so the "
            "render effects' keys play in full."
        )

    def apply_declared_takes(self, enabled: bool = True):
        """Split the write into the takes the shots hold (mirror of mayatk's).

        One form: every FBX export of a scene with shots ships the takes they
        hold -- a shot's own takes, else one named after it -- each spanning
        its range, and no whole-timeline
        take; a scene with none ships its one scene-range take
        (``ExportRun.from_tasks`` arms this task on every FBX write, so
        *enabled* is the dispatcher's ``True``). Publishes the scene records
        once when no task has this run, then arms ``FbxUtils`` with the takes
        the shot store declares (``ptk.ShotStore.declared_takes``), and the file
        states the records with them (a scene declaring none is a true
        no-op). The write realizes them by replacing its baked
        scene-range AnimStack with one stack per take (see ``fbx_utils``'
        module docstring for the divergence from Maya's exporter-state
        mechanism), and the GLB is converted from that file: its clips are
        the takes.

        Widens the scene range to cover the takes it arms, so every window lies
        inside the baked span whatever else runs — the same self-guarantee Maya's
        ``FbxUtils.apply_takes`` makes internally. It does not DECIDE the range:
        ``set_bake_animation_range`` owns that and runs after this (TASK_ORDER),
        widening in turn to cover what this task stamped. Clamping an export to
        its shots is <b>Bake Range: Auto</b>.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        if not enabled:
            return
        # The carrier task is off: publish here, once, so the record ships
        # beside the takes armed below.
        self.ensure_scene_records_published()

        count = FbxUtils.apply_takes_from_node()
        if count:
            # The data node ships WITH the clips, never instead of them (mirror of
            # mayatk's): its record names each shot by take name, so a run that never
            # named its task states it only once takes were realized.
            self._data_node_ships = True
            # Armed takes are sticky FbxUtils state consumed by EVERY write
            # until reset — stage the clear deferred (post-write) so nothing
            # leaks into a later export this session (mirror of mayatk's
            # fbx_takes deferred restore).
            self.stage_deferred_restore("fbx_takes", FbxUtils.reset_takes)
            takes = FbxUtils._pending_takes or []
            scene = self._scene()
            start = min(scene.frame_start, *(s for _n, s, _e in takes))
            end = max(scene.frame_end, *(e for _n, _s, e in takes))
            if (start, end) != (scene.frame_start, scene.frame_end):
                self._set_frame_range(start, end)
                self.logger.debug(
                    f"Widened the scene range to {start}-{end} so every take "
                    "window lies inside the baked span."
                )
            # The union this task realized, CLAIMED so set_bake_animation_range
            # (which runs after it) widens to cover it. Read off the takes rather
            # than off the scene range, which a later mode is about to overwrite.
            self._require_range_coverage(
                min(s for _n, s, _e in takes),
                max(e for _n, _s, e in takes),
            )
            self.logger.info(
                f"Animation takes: {count} take(s) armed, the ones the shots hold."
            )
        else:
            self.logger.debug("No shots declared: one scene-range take ships.")

    def ship_declared_takes(self, fbx_path: str) -> Optional[dict]:
        """Hold the written FBX to the shots' takes (mirror of mayatk's).

        Every take the shot store does not declare is dropped from the file
        (``ptk.FbxMedia.keep_takes``, the rule both hosts share) whenever the
        scene has shots -- a whole-timeline take a writer wrote beside them,
        which Blender's split already replaces, so on this host it is a guard
        that normally finds nothing. Runs right after the write and BEFORE any
        GLB conversion, which converts this file's takes as its clips. Never
        raises: the FBX already ships, and a take left in it is a warning, not
        a broken file.

        Parameters:
            fbx_path: The FBX just written (the deliverable, or a GLB-only
                run's intermediate).

        Returns:
            The ``drop_takes`` report, or ``None`` when nothing was dropped.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        try:
            declared = [take["name"] for take in FbxUtils.declared_takes()]
        except Exception:  # noqa: BLE001 - the deliverable already shipped
            self.logger.warning("The declared takes could not be read.", exc_info=True)
            return None
        return ptk.FbxMedia.keep_takes(fbx_path, declared, logger=self.logger)

    def _restore_bake_session(self) -> None:
        """Undo :meth:`smart_bake`'s session -- the restore that task stages.

        Swaps the original actions back and unmutes the constraints and
        drivers the bake silenced (``SmartBake.restore``). Staged right after
        the bake, so LIFO unwinds it before anything an earlier task staged.
        Animation Output at Scene Keys (In Place) keeps the bake instead (the
        manifest stays recorded for a manual ``SmartBake.restore('<id>')``).
        Never raises: a failure is logged, and every other staged restore
        still runs. Mirror of mayatk's.
        """
        from blendertk.anim_utils.smart_bake._smart_bake import SmartBake

        session, self._bake_session_id = self._bake_session_id, None
        if not session:
            return
        if self.run.animation_write_back:
            self.logger.info(
                f"Bake kept in the scene (session '{session}') — Animation "
                "Output is set to Scene Keys (In Place)."
            )
            return
        try:
            restore = SmartBake.restore(session)
            if restore.success:
                self.logger.info(
                    f"Restored pre-bake scene state (session '{session}')."
                )
            else:
                # A refused session stays in the manifest, so a manual retry is
                # possible, once what stopped it is seen to; one with nothing
                # left to restore is gone from it.
                stays = session in SmartBake.list_sessions()
                retry = f" Then retry with SmartBake.restore('{session}')." if stays else ""
                self.logger.warning(
                    f"SmartBake restore failed for session '{session}' — "
                    f"constraints/drivers may still be muted. {' '.join(restore.warnings)}{retry}"
                )
        except Exception as e:  # noqa: BLE001 -- a restore never raises
            self.logger.error(f"SmartBake restore failed: {e}")
