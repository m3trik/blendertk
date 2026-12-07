# !/usr/bin/python
# coding=utf-8
"""Scene Exporter engine -- Blender port of mayatk's ``env_utils.scene_exporter``.

Batch-exports scene objects to FBX (optionally + GLB) through a configurable task/check
pipeline. Mirror of mayatk's ``SceneExporter`` at the name+behavior level; see
``task_manager.py`` for which of mayatk's tasks/checks are ported vs. disabled placeholders.

FBX export-option presets
--------------------------
Maya's ``cmb000`` picks a ``*.fbxexportpreset`` file from a directory and MEL
``FBXLoadExportPresetFile`` loads it into Maya's own persistent FBX-exporter globals; its
option-box buttons add/delete/browse-to/edit those files. Blender's ``export_scene.fbx``
operator takes its options as direct ``bpy.ops`` keyword args (see ``fbx_utils.py``), so the
Blender-native counterpart of a "preset" is a *named dict of those kwargs*.

Two designs were weighed for storing that dict:

* **Blender's native operator-preset system** (``bl_options={'PRESET'}`` -> the generic
  ``wm.operator_preset_add`` / ``bl_operators.presets.AddPresetBase`` machinery behind the "+"
  button in Blender's own File > Export > FBX dialog). Confirmed live (headless probe) that
  ``export_scene.fbx`` does carry ``'PRESET'`` in its ``bl_options`` and that
  ``bl_operators.presets.AddPresetBase`` is importable -- but that machinery only ever reads
  from / writes to ``context.active_operator``, i.e. a live, *interactively invoked* operator
  instance sitting in its own redo panel. There is no supported way to drive "add" or "edit"
  from an unrelated custom panel button -- let alone headlessly, which the preset test in
  ``test_scene_exporter.py`` requires -- without actually popping Blender's own export
  file-browser: a materially worse UX than Maya's settings-only editor dialog, and untestable
  outside an interactive session.
* **A named JSON store of the kwargs dict** via ``pythontk.PresetStore`` -- Qt-free, works
  headlessly, and is the SAME built-in+user two-tier mechanism already used for this exact
  shape of problem elsewhere in blendertk (``edit_utils.macros``, ``edit_utils.curtain``,
  ``display_utils.color_id``). **Chosen**: it is a straight 1:1 fit for
  ``_DEFAULT_FBX_OPTIONS`` (no exec/attribute-capture indirection needed to get a plain dict
  back out), reuses established ecosystem infra rather than inventing a new one, and is
  trivially unit-testable.

:meth:`SceneExporter.load_fbx_export_preset` resolves a preset *name* (not a file path, unlike
mayatk) via :meth:`SceneExporter._preset_store`; :meth:`SceneExporter.verify_fbx_preset` returns
the resulting kwargs dict that ``perform_export`` forwards to ``export_selection_fbx``.
The shared panel (tentacle's ``slots/tools/scene_exporter.py``) reads :attr:`SceneExporter.presets`
(name -> name) and calls :meth:`~SceneExporter.fbx_preset_dir`,
:meth:`~SceneExporter.edit_fbx_preset` and the embedding pair
:meth:`~SceneExporter.fbx_preset_metadata` / :meth:`~SceneExporter.restore_fbx_preset` --
mayatk's names, over this store.

``import bpy`` is deferred into call bodies (no import side effects).
"""

import base64
import contextlib
import os
import json
import time
import logging
from pathlib import Path
from typing import List, Dict, Optional, Callable, Union, Any

import pythontk as ptk

from blendertk.xform_utils._xform_utils import XformUtils
from blendertk.env_utils.scene_exporter.task_manager import TaskManager
from blendertk.node_utils.data_nodes import DataNodes
from blendertk.env_utils.usd import UsdUtils

# The engine's game-asset baseline (also shipped as the "game_asset" built-in preset -- see
# presets/game_asset.json): embedded textures so nothing ships missing; baked animation since
# there's no bake-pipeline task in this cut to have pre-baked it. Used whenever no preset is
# loaded, and as the seed a fresh "Add Preset" saves from when nothing is selected.
#
# NOT the "default" built-in preset: that one is Blender's OWN export_scene.fbx defaults,
# generated from the operator's live RNA (presets/default.json, drift-guarded by
# test_scene_exporter.py) -- a preset named "default" has to mean what the user gets from
# File > Export > FBX, not this tool's opinion. Select "game_asset" for these values.
#
# ``use_custom_props`` + ``object_types`` are what let the shared ``data_export`` Empty's
# metadata channels (``lightmaps``, ...) ride into the FBX as user properties --
# Blender defaults custom-property export OFF, so it must be overridden here or the
# ``export_data_node`` task ships an FBX with no metadata. ``object_types`` is pinned
# EXPLICITLY (not inherited from ``fbx_utils._EXPORT_DEFAULTS``, which also carries
# ``EMPTY``): the carrier Empty is a hard requirement of this task, not a default worth
# silently tracking. Stored as a list (JSON presets can't hold a set); ``FbxUtils.export``
# coerces it.
#
# ``bake_anim_use_nla_strips`` / ``bake_anim_use_all_actions`` are pinned OFF here AND
# enforced for every resolved option set by ``_force_scene_range_take`` (no preset may
# separate "export animation" from "export it in one coherent take" -- Blender's own
# defaults, which the "default" preset now carries verbatim, turn BOTH on) for
# a reason that is invisible until you read ``export_fbx_bin.fbx_animations``:
# with EITHER left at Blender's default (both are ``True``) the exporter writes
# one FBX take *per action*, each baked over that action's own frame range and
# **start-zeroed** (``fbx_animations_do(..., start_zero=True)``), and — the line
# that makes it a correctness bug rather than a preference —
#
#     # Global (containing everything) animstack, only if not exporting NLA
#     # strips and/or all actions.
#     if not ...bake_anim_use_nla_strips and not ...bake_anim_use_all_actions:
#         add_anim(..., scene.frame_start, scene.frame_end, False)
#
# skips the scene-range take entirely. So the shipped FBX had NO take covering
# the scene range: ``set_bake_animation_range`` could not affect the file at all,
# and independently-authored curves (a mesh's action and EmissiveGroups' staged
# weight-curve proxies) landed in SEPARATE takes, each rebased to frame 1 —
# i.e. silently time-misaligned with each other in the engine. One scene-range
# take is also what mayatk's FBX path produces (FBXExportBakeComplexStart/End),
# so this is the parity-correct setting; per-shot takes, replacing it, are the
# job of the ``apply_declared_takes`` task, not an accident of the defaults.
_DEFAULT_FBX_OPTIONS: Dict[str, Any] = {
    "mesh_smooth_type": "FACE",
    "use_tspace": True,
    "embed_textures": True,
    "path_mode": "COPY",
    "bake_anim": True,
    "bake_anim_use_nla_strips": False,
    "bake_anim_use_all_actions": False,
    "use_custom_props": True,
    "object_types": ["EMPTY", "ARMATURE", "MESH"],
}


class SceneExporter(ptk.SceneExporterBase):
    """Blender's Scene Exporter: the export write, its scope and its FBX
    presets over ``ptk.SceneExporterBase`` (progress, consent, run config
    and the log file, shared with mayatk). It configures the shell and adds
    to it; it overrides none of it."""

    #: How a row's spec reads at rest (``ptk.SceneExporterBase.panel_defaults``):
    #: uitk's Qt-free reader, imported on use.
    ROW_DEFAULT = "uitk.managers.widget_spec:WidgetSpec.default"

    TASK_MANAGER_CLASS = TaskManager
    #: The scene store the shell reads the saved .blend's path from
    #: (``DataNodes.scene_path``: ``bpy.data.filepath``).
    STORE = DataNodes

    # PresetStore identity for FBX export-option presets (see module docstring).
    # NOT "scene_exporter": that name is taken by the panel's uitk window-template
    # store (PresetManager preset_dir="blendertk/scene_exporter" resolves under the
    # same user_config_root), and sharing the directory made the FBX combo list
    # window templates, let a same-named template shadow a shipped FBX preset, and
    # crossed the two stores' ``.active`` sidecars.
    PRESET_NAME = "fbx_presets"
    PRESET_PACKAGE = "blendertk"

    #: Where the panel keeps its export presets (its whole configuration under
    #: a name; uitk ``PresetManager.preset_dir``) -- the window-template store the
    #: note above keeps apart from the FBX presets. Mirror of mayatk's.
    EXPORT_PRESET_DIR = "blendertk/scene_exporter"
    #: Whether Exclude HDR can act under the Visible scope: it can here -- the
    #: exclusion also strips a visible mesh dome (a sphere whose materials sample
    #: an Environment Texture), which that scope holds -- so the panel keeps the
    #: row; mayatk's is False (Maya's visible geometry never holds its skydome).
    EXCLUDE_HDR_IN_VISIBLE_SCOPE = True

    #: One-shot guard for :meth:`_migrate_legacy_preset_dir` (the legacy scan is
    #: pure filesystem work; once per process is enough).
    _legacy_fbx_presets_migrated = False

    def _initialize_objects(self, objects: Optional[Union[List, Callable]]) -> List:
        """Initialize objects for the scene, including all descendants that will be
        exported (mirror of mayatk's, whose FBX writer ships each node's hierarchy).

        Each object (or its name) brings its children with it, and a collection
        every object in it and theirs -- each one the write can ship
        (:meth:`_shippable`: visible in the active view layer and selectable), as
        mayatk's set holds only what it was handed and its writer takes the rest.
        A hidden child (a collision proxy), a locked one, or one in an excluded
        collection, another scene or no scene stays out, so the hidden-geometry
        check fails only over what the caller handed in. A child handed in without
        its parent ships without it; an object reached twice is in the set once, at
        its first place.
        """
        import bpy

        import blendertk as btk
        from blendertk.core_utils._core_utils import CoreUtils

        if objects is None:
            self.logger.debug(
                "No objects provided. Defaulting to the current selection."
            )
            objects = btk.selected_objects()
        elif callable(objects):
            self.logger.debug(
                "Callable provided for objects. Resolving objects dynamically."
            )
            objects = objects()
        else:
            self.logger.debug("Static list of objects provided.")

        vl = CoreUtils.active_view_layer()
        shipped = []
        for item in CoreUtils.get_objects(objects) if objects else []:
            if isinstance(item, bpy.types.Collection):
                members = [o for o in item.all_objects if self._shippable(o, vl)]
            else:
                members = [item]  # handed in: the checks judge it
            for obj in members:
                shipped.append(obj)
                shipped.extend(
                    child
                    for child in getattr(obj, "children_recursive", ())
                    if self._shippable(child, vl)
                )
        objs = list(dict.fromkeys(shipped))

        if hasattr(self, "task_manager"):
            self.task_manager.objects = objs

        self.logger.info(f"{len(objs)} object(s) prepared for export.")
        return objs

    @XformUtils.at_rest()  # rest transforms as the file rests, whatever frame it was saved on
    def perform_export(
        self,
        export_dir: str,
        objects: Optional[Union[List, Callable]] = None,
        preset_file: Optional[str] = None,
        output_name: Optional[str] = None,
        export_visible: bool = True,
        create_log_file: bool = False,
        *,
        log_level: Optional[str] = None,
        log_handler: Optional[object] = None,
        tasks: Optional[Dict[str, Any]] = None,
        usd_options: Optional[Dict[str, Any]] = None,
        progress_callback: Optional[Callable[[int, int, Optional[str]], Any]] = None,
    ) -> bool:
        """Perform the export operation, including initialization and task management.

        Returns True only when the deliverable was written -- every abort
        (no export dir, no objects, a failed check, a declined encoder
        install, a cancel) returns False. The panel's export button reads
        this to disarm its Override Checks toggle.

        *progress_callback* ``(current, total, message)`` receives ONE stream
        for the whole run (mirror of mayatk): the task manager's per-entry
        ticks and the post-pipeline phases (write, GLB, sidecar) share a
        count, so a determinate bar can be driven from the first tick; uitk's
        ``sb.progress_adapter(update)`` is the panel's adapter. An explicit
        ``False`` cancels the run before its next step: nothing is written,
        and the tasks that already ran stay applied (as after a failed
        check). Once the write has begun a ``False`` is reported and ignored.

        *tasks* is EXACT (mirror of mayatk): only the entries it names run, and
        an absent task or check is off -- there are no implicit defaults. The
        panel sends every row (tentacle's ``SceneExporterSlots`` reads them), so a headless
        caller that wants the panel's behavior passes every row it wants on.

        ``tasks["version"]``, the retired Version input, was removed in
        pythontk 0.19.0: a run that still sends it is refused before anything
        is touched, and the log names the Output Filename counter that
        replaces it (``*_v{n:03d}``; mirror of mayatk).

        *create_log_file* appends the run to the .blend's log -- one file per
        scene in the per-user cache, its runs trimmed to the newest
        (``ptk.SceneExporterBase.log_file_path``) -- never a file beside the
        export, recording down to DEBUG whatever *log_level* shows; the
        panel always sets it.

        *preset_file* is the FBX preset the write loads -- a value of
        :attr:`presets`, so a preset NAME here (mayatk's keyword, where it is a
        file path); ``None`` writes with the built-in defaults.
        """
        # First, so a caller's level/handler sees every message of this run,
        # the early aborts below included.
        self._setup_logging(log_level, log_handler)
        start_time = time.time()
        self.logger.info("Starting export process ...")

        # Default to the saved .blend's directory when none is given.
        self.export_dir = self.resolve_export_dir(export_dir)
        if not self.export_dir:
            self.logger.error(
                "Export directory not set and the file is unsaved — save "
                "the file or specify an output directory."
            )
            return False
        if not export_dir:
            self.logger.info(
                f"No export directory given; exporting alongside the .blend "
                f"file: {self.export_dir}"
            )

        if not os.path.isdir(self.export_dir):
            self.logger.error(f"Export directory does not exist: {self.export_dir}")
            return False

        self.preset_file = preset_file
        self.output_name = output_name
        self.create_log_file = create_log_file

        tasks = dict(tasks) if tasks else {}
        # Every UI-only setting the export button's dict carries beside the
        # tasks -- output format, texture file type, the two write-back flags,
        # the size dial, the verification row and their legacy spellings --
        # is popped into ONE frozen value object (``ptk.ExportRun``), the
        # same parse mayatk uses, so none reaches the dispatcher as an unknown
        # task and nothing is stamped on the manager piecemeal.
        run, tasks, notes = ptk.ExportRun.from_tasks(
            tasks, TaskManager._texture_file_type_options.values()
        )
        for level, message in notes:
            getattr(self.logger, level)(message)
        if any(level == "error" for level, _ in notes):
            # A config error: an unknown texture file type, or the removed
            # tasks["version"] (the note names the counter replacing it).
            return False
        # "usd": the deliverable is a USD package (.usdz: its records and its
        # media inside; mirror of mayatk). Same pipeline up to the write; the
        # FBX-only knobs (preset, takes, GLB) are reported inert rather than
        # silently ignored.
        self._usd_options = dict(usd_options or {})
        if run.usd:
            for key in ("apply_declared_takes", "set_bake_animation_range"):
                if tasks.get(key):
                    self.logger.warning(
                        f"Task '{key}' shapes the FBX take/animation range only; "
                        "a USD export samples the frames that carry motion instead."
                    )
            if self.preset_file:
                self.logger.warning(
                    "The FBX export preset does not apply to a USD export "
                    f"(ignored: {self.preset_file})."
                )
        if run.texture_file_type == "ktx2":
            # Encoder presence is ENVIRONMENT state, so this gate is
            # unconditional (never a user-toggleable check row) and runs
            # before the first scene mutation — a missing toktx is settled
            # in second zero, not after N-1 objects already exported.
            # Missing = offer the managed KTX-Software install through
            # :meth:`confirm` (the panel's dialog; a console [y/N]
            # headless) and carry on when accepted; a decline or a failed
            # install aborts with the install URL. Abort idiom, not a
            # raise: the panel's export button reads the return value and
            # the log.
            if not ptk.ImgUtils.ktx2_available():
                self.logger.info(
                    "KTX2 delivery needs KTX-Software's toktx, which is "
                    "not installed: offering the managed install."
                )
            if not ptk.ImgUtils.settle_ktx2_encoder(
                prompt=self.confirm,
                refused=lambda why: self.logger.error(f"Export aborted: {why}"),
                installed=lambda path: self.logger.info(
                    f"Installed KTX-Software (toktx): {path}"
                ),
            ):
                return False

        resolved = self.resolve_export_path(
            self.output_name, self.export_dir, output_format=run.output_format
        )
        self.export_path = resolved["path"]
        self.logger.debug(f"Generated export path: {self.export_path}")
        run = run.replace(
            export_path=self.export_path,
            # A versioned name routes the sidecar through the base stem so
            # every version of a series shares one manifest.
            versioned=resolved["n"] is not None,
        )
        # The ONE per-run reset: the manager adopts this run's modes and drops
        # every marker a previous run left, BEFORE the export set is seeded --
        # so a run with no task checked still starts clean.
        self.task_manager.begin_run(run)

        if self.create_log_file:
            self._setup_file_logging()

        # Everything from here on can stage export-transient state (scene units,
        # the bake frame range, EmissiveGroups' keyed-weight curve proxies) that
        # must survive the FBX write and be undone right after it. The outer
        # ``finally`` is what guarantees "right after it" on EVERY exit —
        # a failed check, an aborted task, an empty export set, or a raising
        # write — so a bad run can never leave staged state in the user's scene.
        self._overridden_checks = []  # per-run; see the attribute's __init__ note
        # Progress (mirror of mayatk): the pipeline's entries, then the write,
        # a GLB conversion and the sidecar -- one count for the run.
        self._progress_begin(progress_callback, tasks, phases=2 + int(run.create_glb))
        # A transient edit until the restores are done (``ShotStore.
        # transient_edit``, mirror of mayatk's run scope): the run's bake,
        # snap and tie are put back, so the Shot Sequencer credits none of
        # their keys to the active shot. Blender's own bracket evaluates the
        # scene before it closes, so the restores' edits are heard inside it.
        from blendertk.anim_utils.shots.shot_sequencer.sequencer_host import SequencerHost

        transient = contextlib.ExitStack()
        transient.enter_context(SequencerHost.transient_edit())
        succeeded = False
        try:
            # Inside the try (mirror of mayatk), so the finally below closes the
            # run's log on these exits too: a preset that would not load raised,
            # and an empty export set returned, before it -- leaving the log
            # file locked on Windows until the next run (2026-10-13).
            #
            # The FBX export kwargs for this run: the named preset merged over
            # the built-in defaults, or the defaults alone when no preset is
            # selected. Called unconditionally so a prior run's loaded preset
            # never leaks into one with none picked. Whatever the preset says,
            # the deliverable carries its media (``_SELF_CONTAINED_FBX_OPTIONS``),
            # so the texture passes stage in scratch for every FBX
            # (``_texture_staging_dir``).
            self.load_fbx_export_preset(self.preset_file)
            preset = getattr(self, "_fbx_preset_options", None) or {}
            overridden = [
                key
                for key, value in self._SELF_CONTAINED_FBX_OPTIONS.items()
                if key in preset and preset[key] != value
            ]
            if overridden:
                self.logger.info(
                    f"FBX preset overridden: {', '.join(overridden)} -- the "
                    "deliverable carries its media; the preset's other settings "
                    "stand."
                )

            initialized_objs = self._initialize_objects(objects)
            if not initialized_objs:
                self.logger.error("Export aborted: No objects available for export.")
                return False
            # The options the write will use, its repairs applied: the
            # records' context states what the write carries (its animation).
            self.task_manager.write_options = self._resolved_fbx_options()

            self._progress_note("Preparing export…")
            # Each failed check is decided where it fails (mirror of mayatk:
            # SceneExporterBase._run_task_pipeline); a stop returns here and
            # the staged edits unwind in the finally below.
            if tasks and not self._run_task_pipeline(tasks):
                return False

            if export_visible:
                # "visible"/"all": the task pipeline's object set is authoritative.
                export_objects = list(self.task_manager.objects or [])
            else:
                # "selected": export the resolved selection captured at init time (already
                # filtered by the caller's ``objects_to_export()``, e.g. excluding the
                # data_internal carrier), then fold in any objects the task pipeline added to
                # the export set — otherwise they'd silently never ship. Re-querying the live
                # selection here instead would bypass that filtering and re-admit anything it
                # deliberately excluded by name.
                current = set(initialized_objs)
                extras = [
                    o for o in (self.task_manager.objects or []) if o not in current
                ]
                # Most Detailed Only: the lower levels leave the selection too.
                export_objects = self.task_manager.lod_write_selection(list(current) + extras)

            # The FBX funnel is selection-based (use_selection + select_set) and
            # can only ship selectable, visible objects — pre-filter here with a
            # visible INFO log so the funnel's own dropped-object WARNING stays a
            # backstop, not the primary signal. check_hidden_geometry (default
            # on) remains the gate that FAILS the export over hidden meshes.
            export_objects = self._filter_exportable(export_objects)

            if not export_objects:
                self.logger.error("No objects to export.")
                return False

            succeeded = self._write_export(export_objects, start_time)
            return succeeded
        except ptk.OperationCancelled as e:
            # The progress callback asked to stop (Esc held over the panel's
            # footer; a headless caller's own gate). Only reachable before the
            # write -- see _emit_progress -- so nothing shipped; the staged
            # edits unwind in the finally below and what the tasks kept is
            # named, exactly as after a failed check.
            self._export_cancelled = True
            self._warn_stopped_before_write(f"Export {e or 'cancelled'}.")
            return False
        finally:
            self._progress_end()
            try:
                self.task_manager.run_deferred_restores()
            finally:
                transient.close()
            # The bake session is among what run_deferred_restores just
            # unwound: smart_bake stages its restore after every earlier
            # task's, so LIFO undoes it first (it used to be a hand-rolled
            # block here, before the registry). Every export with Smart Bake
            # on once permanently muted the user's constraint/driver network
            # and left the baked Action in place, despite the task's
            # "restorable" contract.
            # Closed here rather than around the write: a failed check or an
            # aborted task returns before the write and used to leak the handler
            # (and with it the open .log file). The footer says how it ended.
            self._close_file_logging(succeeded)

    def _filter_exportable(self, objects: List) -> List:
        """Drop objects the selection-based FBX funnel cannot ship — hidden,
        selection-locked (``hide_select``), or outside the active view layer (an
        excluded collection makes ``select_set`` raise). Mirrors the
        ``exclude_hdr``/``ignore_groups`` pattern: the exclusion is logged (INFO,
        naming what was dropped) rather than silent. ``check_hidden_geometry`` is
        what *fails* an export over hidden meshes; this filter keeps the write
        honest when that check is off or the members aren't meshes. The
        ``data_export`` carrier always stays: the write shows it for itself and
        hides it again after (``FbxUtils._carriers_shippable``)."""
        from blendertk.core_utils._core_utils import CoreUtils

        # the window's layer -- the one FbxUtils.export selects in (windowless, a
        # bare visible_get reads the scene's default layer)
        vl = CoreUtils.active_view_layer()
        exportable, dropped = [], []
        for o in objects:
            (exportable if self._shippable(o, vl) else dropped).append(o)
        if dropped:
            shown = ", ".join(o.name for o in dropped[:10]) + (
                " …" if len(dropped) > 10 else ""
            )
            self.logger.info(
                f"Excluding {len(dropped)} hidden/unselectable object(s) the "
                f"selection-based FBX funnel cannot ship: {shown}"
            )
        return exportable

    @staticmethod
    def _shippable(obj, view_layer) -> bool:
        """Whether the selection-based FBX funnel can ship *obj*: visible in
        *view_layer* and selectable (``hide_select`` off), or the ``data_export``
        carrier, which the write shows for itself. An object outside the layer
        (an excluded collection, no scene) is not: ``select_set`` raises there."""
        from blendertk.node_utils.data_nodes import DataNodes

        try:
            return bool(
                DataNodes.is_carrier(getattr(obj, "name", None))
                or (
                    not getattr(obj, "hide_select", False)
                    and obj.visible_get(view_layer=view_layer)
                )
            )
        except RuntimeError:  # not in the view layer
            return False

    def _write_export(self, export_objects: List, start_time: float) -> bool:
        """Write the FBX (and any GLB deliverable) for an already-prepared export
        set. Split out of :meth:`perform_export` so the staged-state cleanup can
        wrap the whole task+write span in one ``finally`` without nesting."""
        from blendertk.env_utils.fbx_utils import FbxUtils

        run = self.task_manager.run
        # From here the manager's set IS what ships: the GLB's scene sidecar,
        # the scene-data sidecar and every post-write read describe it.
        self.task_manager.objects = export_objects
        export_succeeded = False
        # The deliverable is written to, and finished in, a LOCAL stage -- the
        # GLB conversion, the takes and the embedded maps read or rewrite the
        # FBX there; a USD's layer, its maps and its package are made there --
        # and reaches the output directory once (``_deliver``): a synced
        # output folder holds a just-written file while it uploads, and a
        # rewrite in place is then refused. Mirror of mayatk's. GLB-only throws
        # the staged FBX away. A scoped store: the stage goes when the run
        # ends, unless it holds the only copy of a deliverable whose placement
        # failed (``keep``).
        stage_store = stage_dir = None
        # The export bracket (mirror of mayatk's): it stages the scene for the
        # write and finishes it in the ``finally`` below, AFTER the GLB
        # conversion and the sidecar have read the scene -- a session stager
        # such as the shadow preview stands down for the write and comes back
        # after it.  Opened with no context: the records are published ONCE,
        # by ``export_data_node`` or just below.
        FbxUtils.begin_export()
        try:
            stage_store = ptk.TempArtifacts.scoped("scene_exporter_stage")
            stage_dir = stage_store.dir_path()
            fbx_write_path = os.path.join(
                stage_dir, os.path.basename(self.export_path)
            )

            # A run with the carrier tasks off still publishes the scene
            # records exactly once before the write (mirror of mayatk's
            # bracket fallback); a run with them on published in the task.
            self.task_manager.ensure_scene_records_published()
            self._progress_step("Writing USD…" if run.usd else "Writing FBX…")
            # From here the deliverable is finished regardless of a stop
            # request (see _emit_progress).
            self._progress_cancellable = False
            if run.usd:
                self._write_usd(fbx_write_path, export_objects, run.drop_rig_apparatus)
            else:
                # Resolve -> repair -> report -> write, in that order: the settings
                # report must describe the kwargs actually handed to the exporter,
                # so the carrier repair (which needs the export set) runs first.
                fbx_options = self._resolved_fbx_options()
                self._force_carrier_readability(export_objects, fbx_options)
                self._force_glb_requirements(fbx_options, run)
                if run.drop_rig_apparatus:
                    # Exclude Rig Helpers: a Blender rig's apparatus is its
                    # control and mechanism bones, which the exporter's own
                    # deform-only mode leaves out (keeping a non-deform bone
                    # that deform bones hang under). Before the report, which
                    # must describe the kwargs actually written with.
                    fbx_options["use_armature_deform_only"] = True
                self._log_fbx_options(fbx_options)
                FbxUtils.export_selection_fbx(
                    filepath=fbx_write_path,
                    objects=export_objects,
                    **fbx_options,
                )
                # The shots' takes only, held right after the write and BEFORE any
                # GLB conversion, which converts this file's takes as its
                # clips -- a GLB-only run's intermediate too (mirror of mayatk).
                self.task_manager.ship_declared_takes(fbx_write_path)
                # Each LOD group's switch heights, which Blender's writer
                # leaves out of its LodGroup -- before the GLB reads them.
                self.task_manager._state_lod_thresholds(fbx_write_path)
            export_succeeded = True

            deliverable_path = self.export_path
            if run.glb_only:
                self._progress_step("Converting to GLB…")
                glb_path = self.task_manager.create_glb(
                    fbx_path=fbx_write_path, announce=False
                )
                if not (glb_path and os.path.exists(glb_path)):
                    self.logger.error(
                        "GLB-only export failed: FBX→GLB conversion produced no file."
                    )
                    export_succeeded = False
                    return False
                deliverable_path = os.path.splitext(self.export_path)[0] + ".glb"
                placed = self._deliver(glb_path, deliverable_path)
                if placed != deliverable_path:
                    if placed == glb_path:
                        stage_store.keep(stage_dir)  # the only copy
                    export_succeeded = False
                    return False
                self._glb_created(deliverable_path)

            elapsed = time.time() - start_time
            export_info_lines = [
                "✓ File written successfully",
                "",
                f"Path: {deliverable_path}",
                f"Duration: {elapsed:.1f}s",
            ]
            tm = self.task_manager
            t_cnt = getattr(tm, "_last_task_count", 0)
            c_cnt = getattr(tm, "_last_check_count", 0)
            overridden = self._overridden_checks
            f_cnt = len(overridden)
            if t_cnt or c_cnt:
                export_info_lines.append("")
                export_info_lines.append(f"Tasks Executed: {t_cnt}")
                if c_cnt:
                    # Never "N/N" after an override: the deliverable shipped
                    # WITH known failures and the banner is the record of it.
                    export_info_lines.append(f"Checks Passed: {c_cnt - f_cnt}/{c_cnt}")
                    if f_cnt:
                        export_info_lines.append(
                            f"Checks Overridden: {', '.join(overridden)}"
                        )

            self.logger.log_box("EXPORT SUCCESSFUL", export_info_lines, level="SUCCESS")

            glb_alongside = None
            if run.create_glb and not run.glb_only:
                self._progress_step("Converting to GLB…")
                glb_alongside = self.task_manager.create_glb(
                    fbx_path=fbx_write_path, announce=False
                )

            # A GLB-only run's FBX is not shipped.
            if not run.glb_only:
                if not run.usd:
                    # The FBX made to read as its GLB twin does -- each pivot
                    # set its own mesh, the probe's highlight copies (the
                    # GLB's) in, and every file the scene records name by file
                    # name (the lightmaps, the reflection probe, the shadow
                    # maps) INSIDE it -- after the GLB, which binds its own
                    # copies. Mirror of mayatk. (A USD package is finished by
                    # its write: ``_write_usd``.)
                    FbxUtils.finish_deliverable(
                        fbx_write_path,
                        glb=glb_alongside,
                        search_dirs=self.task_manager._lightmap_search_dirs(),
                        logger=self.logger,
                    )
                # The finished files, into place (mirror of mayatk): the FBX or
                # the USD package is the deliverable; a GLB that cannot land is
                # dropped from the sidecar rather than failing the run.
                placed = self._deliver(fbx_write_path, self.export_path)
                if placed != self.export_path:
                    if placed == fbx_write_path:
                        stage_store.keep(stage_dir)  # the only copy
                    export_succeeded = False
                    return False
                if glb_alongside:
                    placed_glb = os.path.splitext(self.export_path)[0] + ".glb"
                    landed = self._deliver(glb_alongside, placed_glb)
                    if landed == placed_glb:
                        glb_alongside = placed_glb
                    else:
                        if landed == glb_alongside:
                            stage_store.keep(stage_dir)  # the only copy
                        glb_alongside = None
                    if glb_alongside:
                        self._glb_created(glb_alongside)

            # Write the scene-data sidecar (hierarchy baseline + data_export
            # snapshot) as the single LAST step of every mode, so it can
            # describe the deliverable that actually shipped rather than the
            # state before the GLB existed. Safe after create_glb because that
            # never raises -- every failure path inside it logs and returns None
            # -- so a failed conversion still leaves the sidecar written, simply
            # without a section describing the GLB. An export that shipped
            # NOTHING still writes none: glb-only returns above on a failed
            # conversion, and rolling the hierarchy-diff baseline forward for a
            # phantom would make the next run compare against it. Keyed off the
            # logical export path (output dir + stem), independent of where the
            # FBX was actually written. Mirror of mayatk's ordering.
            self._progress_step("Writing scene sidecar…")
            self.task_manager.write_scene_data_sidecar(
                glb_path=deliverable_path if run.glb_only else glb_alongside
            )
            self._progress_finish("Export complete")
        except Exception as e:
            self.logger.error(f"Failed to export objects: {e}")
            raise RuntimeError(f"Failed to export objects: {e}")
        finally:
            FbxUtils.end_export()
            if stage_store is not None:
                stage_store.cleanup()

        if not export_succeeded:
            return False

        return True

    def _deliver(self, staged: str, destination: str) -> str:
        """Put the finished *staged* file at *destination* (``ptk.FileUtils.deliver_file``).

        Returns where the file is now: *destination* when it landed; else the
        copy parked beside it, or *staged* itself when the output folder takes
        nothing -- both named in the log, so the run's output is never lost
        with its stage. Mirror of mayatk's.
        """
        placed, reason = ptk.FileUtils.deliver_file(staged, destination)
        if reason:
            self.logger.error(f"Could not write {destination}: {reason}")
            self.logger.warning(f"The finished file was kept at: {placed}")
        return placed

    #: ``wm.usd_export`` kwargs for the USD output format: the shared interchange
    #: set for a deliverable (``btk.UsdUtils.DELIVERABLE_EXPORT_OPTIONS``; a
    #: MaterialX network is a ``usd_options`` override), the texture files
    #: referenced relative to the layer, unlike a scratch payload. Mirror of
    #: mayatk's ``USD_EXPORT_OPTIONS``.
    USD_EXPORT_OPTIONS: Dict[str, Any] = UsdUtils.DELIVERABLE_EXPORT_OPTIONS

    def _write_usd(
        self, usd_path: str, export_objects: List, drop_rig_apparatus: bool = False
    ) -> str:
        """Write *export_objects* as the USD delivery at *usd_path* (the
        ``usd`` output format): one ``.usdz`` package, its records and its
        media inside (``ptk.UsdDelivery``). Mirror of mayatk's.

        The layer is written beside *usd_path*, in the run's stage: animation
        sampled only across the frames that carry motion
        (:meth:`UsdUtils.sampling_frame_range`, over the scene range widened to
        cover the declared takes; it is set for the call and restored), the objects and their materials under one root
        prim named after the file, the stage stating the scene's unit as the
        FBX write does (``apply_unit_scale``). The package then states the
        records of the ``data_export`` carriers the write ships on one prim of
        that name over the layer (:meth:`_usd_records`;
        :meth:`UsdUtils.export` leaves the nodes themselves out of every
        layer), and carries each file the layer or a record names, the sounds
        the cues play included.
        """
        from blendertk.env_utils.fbx_utils import FbxUtils

        options = dict(self.USD_EXPORT_OPTIONS)
        options.update(getattr(self, "_usd_options", None) or {})
        if drop_rig_apparatus:  # Exclude Rig Helpers, as the FBX write takes it
            options["only_deform_bones"] = True
        # Every frame a shot spans, as the FBX bakes it: the record states
        # each shot's range (OPENUSD_TAKES), so the samples hold it whole.
        try:
            declared = FbxUtils.declared_takes()
            # With no shot, the range the records of its one take count from.
            window = None if declared else FbxUtils._take_window(ptk.ExportContext(animated=True))
        except Exception as error:  # noqa: BLE001 -- a sampling probe never fails the write
            self.logger.warning(
                f"USD: the shots' takes could not be read ({error}): no shot "
                "widens the frames sampled or has its range stated."
            )
            declared, window = [], None
        frame_range = UsdUtils.sampling_frame_range(export_objects, declared)
        if frame_range:
            options["export_animation"] = True
            self.logger.info(f"USD: sampling frames {frame_range[0]}-{frame_range[1]}.")
        shared = {}
        for obj in export_objects:
            data = getattr(obj, "data", None)
            if data is not None and getattr(obj, "type", None) == "MESH":
                shared.setdefault(data.name, []).append(obj.name)
        linked = {m: n for m, n in shared.items() if len(n) > 1}
        if linked:
            self.logger.warning(
                f"USD: {len(linked)} shared mesh(es) are written flat; every linked "
                "duplicate ships as its own mesh."
            )
        # One root prim, so a stage referencing the deliverable receives every
        # object and the materials scope beside them (UsdUtils.single_root).
        written = UsdUtils.export(
            filepath=os.path.splitext(usd_path)[0] + ".usdc",
            objects=export_objects,
            selection_only=True,
            frame_range=frame_range,
            single_root=True,
            **options,
        )
        self.logger.info(f"USD layer written: {written}")
        self._author_lod_variants(written, export_objects)
        # The record's materials over Blender's own conversion (which drops a
        # map read through Separate Color); its render-active UV map is ``st``.
        from blendertk.audio_utils._audio_utils import AudioUtils
        from blendertk.env_utils._env_utils import EnvUtils
        from blendertk.env_utils.material_records import MaterialRecords

        # Where the delivery looks for a file a record names, as the FBX's does.
        dirs, walk_root, _ = FbxUtils._dependency_inputs(written, None, None, (), self.logger)

        def read_inputs():
            # A USD names every map (an FBX embeds its material maps itself):
            # each found as the file the scene uses, else where the delivery looks.
            return MaterialRecords.entries(export_objects), list(dirs) + EnvUtils.texture_search_dirs(), walk_root

        self._state_usd_materials(written, ("st",), read_inputs)
        # Every carrier the write ships, as an FBX would (mirror of mayatk's).
        channels = DataNodes.dump_export_nodes(decode=False)
        carriers = [
            (obj.name, obj.parent is None, channels.get(obj.name_full) or {})
            for obj in DataNodes.get_export_nodes()
            if obj in export_objects
        ]
        # A USD holds no takes: its shots' ranges are the takes an FBX
        # would split, stated in the record (OPENUSD_TAKES, a stand-in).
        takes = declared if carriers else ()
        return ptk.UsdDelivery.package(
            written,
            usd_path,
            self._usd_records(carriers, takes),
            search_dirs=dirs,
            walk_root=walk_root,
            track_files=AudioUtils.track_files,
            take_window=window,
            logger=self.logger,
        )["path"]

    def _author_lod_variants(self, written: str, export_objects: List) -> None:
        """State the written LOD groups as USD variant sets ``LOD`` -- mirror of
        mayatk's (``ptk.UsdLayers.author_lod_variants``)."""
        from blendertk.edit_utils.lods import LodUtils

        shipped = set(export_objects)
        roots = [o for o in export_objects if o.parent not in shipped]
        # The levels the write ships: a root's children hold the ones Most
        # Detailed Only (or a Selected scope) left out of the layer.
        names = {o.name for o in export_objects}
        groups = [
            dict(g, levels=[p for p in g["levels"] if p and p.rsplit("|", 1)[-1] in names])
            for g in LodUtils.groups(roots)
        ]
        plan = ptk.LodChain.variant_plan(groups)
        self._state_lod_variants(written, plan, ptk.UsdLayers.author_lod_variants)

    #: Token -> meaning for every placeholder the Output Filename accepts, in
    #: tooltip order (meanings are tooltip markup). A subclass extends the
    #: vocabulary here; pythontk supplies the universal clock/user tokens.
    NAME_TOKENS: Dict[str, str] = {
        "scene": "the .blend's basename &mdash; <b>untitled</b> while it is "
        "unsaved. Reshape it in place with a regex: "
        "<b>{scene:PATTERN-&gt;REPLACEMENT}</b>",
        "folder": "name of the folder the .blend lives in",
        ptk.ExportProfile.VERSION_TOKEN: "version number: one past the highest this name already "
        "has in the output folder &mdash; <b>{n:03d}</b> pads it to 3 digits",
        **ptk.StrUtils.NAME_PATTERN_TOKENS,
    }

    def name_context(self) -> Dict[str, str]:
        """Live value for every token in :attr:`NAME_TOKENS` but the counter.

        The .blend's own tokens; pythontk adds the universal ones (date/time/user)
        and samples them once, so a pattern using several cannot straddle a tick.
        The counter resolves later, against the output folder
        (:meth:`resolve_export_path`).
        """
        import bpy

        scene_path = bpy.data.filepath or ""
        basename = os.path.splitext(os.path.basename(scene_path))[0]
        # ONE token spells the name. A regex reaches it as an inline modifier on
        # {scene} now, so nothing is applied here -- the pattern says it.
        # "untitled" keeps an unsaved file exporting as it always has, and is
        # what a blank field and ``*`` resolve to (``ExportProfile.NAME_KEY``).
        scene = basename or "untitled"
        return ptk.StrUtils.name_pattern_context(
            # DEPRECATED alias (``ExportProfile.NAME_KEY_ALIASES``), still
            # honored -- no removal release is set yet -- and deliberately
            # absent from NAME_TOKENS: a saved pattern spelling the name {name}
            # keeps resolving instead of baking a literal "{name}" into a
            # filename.
            name=scene,
            scene=scene,
            folder=os.path.basename(os.path.dirname(scene_path)),
        )

    def resolve_export_path(
        self,
        pattern: Optional[str] = None,
        export_dir: Optional[str] = None,
        output_format: str = "fbx",
        *,
        report: bool = True,
    ) -> Dict[str, Any]:
        """Resolve the Output Filename field into the file(s) an export writes.

        ONE call behind the write and the panel's "writes" preview, so the two
        cannot disagree (mirror of mayatk): this file's tokens
        (:meth:`name_context`) through ``ptk.ExportProfile.resolve_output_path``,
        the rule both DCC panels share (wildcard, ``{n}`` counter, the files the
        format ships).

        Parameters:
            pattern: The Output Filename text.
            export_dir: The folder written to; the counter scans it.
            output_format: An :attr:`OUTPUT_EXTENSIONS` key.
            report: Log what the pattern hit. The tooltip passes False: it
                resolves on every hover and shows the diagnostics itself.

        Returns:
            ``ExportProfile.resolve_output_path``'s dict (``path``, ``paths``,
            ``n``, ``expanded``, ...) plus ``"context"``, the token values it
            resolved against.
        """
        context = self.name_context()
        resolved = ptk.ExportProfile.resolve_output_path(
            pattern,
            context,
            export_dir or "",
            output_format=output_format,
        )
        if report:
            for level, message in ptk.ExportProfile.naming_report(
                resolved, self.NAME_TOKENS
            ):
                getattr(self.logger, level)(message)
        return dict(resolved, context=context)

    def generate_export_path(
        self,
        *,
        extension: str = ".fbx",
        output_format: Optional[str] = None,
    ) -> str:
        """The full export path, from the fields :meth:`perform_export` stamps.

        A view of :meth:`resolve_export_path`, which the panel's preview calls
        too.

        Parameters:
            extension: ``.usdz`` (or ``.usd``) selects the USD format when
                *output_format* is not given; anything else FBX.
            output_format: An :attr:`OUTPUT_EXTENSIONS` key.
        """
        if output_format is None:
            output_format = "usd" if extension.lower() in (".usdz", ".usd") else "fbx"
        return self.resolve_export_path(
            self.output_name,
            self.export_dir,
            output_format=output_format,
        )["path"]

    # ------------------------------------------------------------------ FBX export presets
    # (pythontk.PresetStore-backed named dicts of export_scene.fbx kwargs -- see module
    # docstring for the design rationale.)

    @classmethod
    def _preset_store(cls) -> ptk.PresetStore:
        """Two-tier store for FBX export-option presets: shipped ``presets/`` (built-in,
        read-only) + a writable user tier under ``user_config_root()``."""
        builtin_dir = os.path.join(os.path.dirname(__file__), "presets")
        store = ptk.PresetStore(
            cls.PRESET_NAME, package=cls.PRESET_PACKAGE, builtin_dir=builtin_dir
        )
        cls._migrate_legacy_preset_dir(store)
        return store

    @classmethod
    def _migrate_legacy_preset_dir(cls, store: ptk.PresetStore) -> None:
        """One-time move of FBX presets out of the window-template directory.

        ``PRESET_NAME`` used to be ``"scene_exporter"``, which resolved the user
        tier to the SAME directory the panel's uitk ``PresetManager`` keeps its
        window templates in. This relocates any stranded FBX kwarg dicts to the
        new ``fbx_presets`` tier and leaves the window templates untouched:

        * a JSON **with** a ``_meta`` block is a window template — skipped;
        * a JSON **without** one is an FBX preset — moved (unless the new tier
          already has the name, or its payload equals ANY shipped built-in's, in
          which case it carries no user intent — it is a copy of something we
          ship — and promoting it would only pin a stale shadow of that built-in
          when its shipped values later change; deleted instead);
        * the shared ``.active`` sidecar is removed when it names a preset this
          migration took away (it belonged to the FBX store's combo, and the
          template combo would otherwise restore an FBX preset name as the
          "active template").
        """
        if cls._legacy_fbx_presets_migrated:
            return
        cls._legacy_fbx_presets_migrated = True
        legacy = (
            Path(ptk.UserConfig.user_config_root())
            / cls.PRESET_PACKAGE
            / "scene_exporter"
        )
        log = logging.getLogger(__name__)
        try:
            if not legacy.is_dir():
                return
            # Read the shipped payloads ONCE: the "is this just a copy of something
            # we ship?" test is by CONTENT, not by name — a stale ``default.json``
            # written when the built-in of that name held different values is still
            # a copy of a shipped preset (today's ``game_asset``), and promoting it
            # would shadow the built-in forever.
            builtin_payloads = []
            builtin_dir = Path(store.builtin_dir) if store.builtin_dir else None
            if builtin_dir is not None and builtin_dir.is_dir():
                for bf in builtin_dir.glob(f"*{store.ext}"):
                    try:
                        builtin_payloads.append(
                            json.loads(bf.read_text(encoding="utf-8"))
                        )
                    except (ValueError, OSError):
                        continue
            for f in legacy.glob(f"*{store.ext}"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    continue
                if not isinstance(data, dict) or "_meta" in data:
                    continue  # window template (or not ours) — leave in place
                target = Path(store.user_dir) / f.name
                if target.exists():
                    f.unlink()  # already migrated on a previous run
                elif data in builtin_payloads:
                    f.unlink()  # a copy of a shipped built-in — no user intent
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    f.replace(target)
                    log.info(f"Migrated legacy FBX preset: {f.name}")
            active = legacy / ".active"
            if active.is_file():
                try:
                    name = json.loads(active.read_text(encoding="utf-8")).get("name")
                except (ValueError, OSError, AttributeError):
                    name = None
                # The file is the sanitized stem of the name ("win (A)" is
                # win _A_.json), never the name as typed.
                stem = store.sanitize_preset_name(name) if name else ""
                if stem and not (legacy / f"{stem}{store.ext}").exists():
                    active.unlink()
                    log.info(f"Cleared cross-store .active pointer ({name!r}).")
        except OSError as e:
            log.warning(f"Legacy FBX preset migration incomplete: {e}")

    @classmethod
    def list_fbx_presets(cls) -> List[str]:
        """All FBX export-option preset names (built-in + user; a user preset shadows a
        built-in of the same name)."""
        return cls._preset_store().list()

    @classmethod
    def fbx_preset_dir(cls) -> str:
        """Writable directory FBX export-option presets are saved to (the "Open Preset
        Directory" option-box button's target)."""
        return str(cls._preset_store().user_dir)

    @classmethod
    def fbx_preset_path(cls, name: str) -> Optional[str]:
        """Filesystem path *name* resolves to (built-in or user tier), or ``None`` if it
        doesn't exist in either tier."""
        store = cls._preset_store()
        tier = store.source(name)
        return str(store.path(name, tier)) if tier else None

    @classmethod
    def save_fbx_preset(
        cls, name: str, options: Optional[Dict[str, Any]] = None
    ) -> str:
        """Save *options* (default: :data:`_DEFAULT_FBX_OPTIONS`) as user preset *name*.

        Returns the written path (as ``str``).
        """
        data = dict(options) if options is not None else dict(_DEFAULT_FBX_OPTIONS)
        return str(cls._preset_store().save(name, data))

    @classmethod
    def delete_fbx_preset(cls, name: str) -> bool:
        """Delete the *user* FBX export-option preset *name* (built-ins are read-only).
        Returns whether a file was actually removed."""
        return cls._preset_store().delete(name)

    @property
    def presets(self) -> Dict[str, Optional[str]]:
        """The FBX presets the panel's FBX Preset combo lists, keyed by name --
        mirror of mayatk's ``presets``, whose values are file paths; here each
        value is the preset's name, which :meth:`perform_export`'s *preset_file*
        takes. ``"None"`` maps to ``None``: no preset, the export writes with the
        built-in defaults (``_DEFAULT_FBX_OPTIONS``)."""
        return {"None": None, **{name: name for name in self.list_fbx_presets()}}

    def refresh_fbx_presets(self) -> Dict[str, Optional[str]]:
        """Re-scan the FBX presets (the panel's refresh button) and return
        :attr:`presets` -- mirror of mayatk's, which drops its scan cache first;
        ``PresetStore.list()`` globs both tiers on every call, so here the read
        is the whole refresh."""
        return self.presets

    #: What :meth:`fbx_preset_summary` reads of a preset: ``(export_scene.fbx
    #: keyword, label)``, in the FBX export dialog's own words. No Path Mode or
    #: Embed Textures: every export sets them (:attr:`_SELF_CONTAINED_FBX_OPTIONS`).
    _PRESET_SUMMARY = (
        ("global_scale", "Scale"),
        ("apply_unit_scale", "Apply Unit"),
        ("axis_up", "Up"),
        ("mesh_smooth_type", "Smoothing"),
        ("use_tspace", "Tangent Space"),
        ("use_mesh_modifiers", "Apply Modifiers"),
        ("bake_anim", "Baked Animation"),
        ("object_types", "Object Types"),
        ("use_custom_props", "Custom Properties"),
    )

    def fbx_preset_summary(self, preset: Optional[str]) -> List[str]:
        """``"<label>: <value>"`` for what *preset* (a value of :attr:`presets`,
        its name) sets, in Blender's FBX export dialog's words: the panel's FBX
        Preset tooltip. ``[]`` for no preset, or one that cannot be read. Twin
        of mayatk's."""
        if not preset:
            return []
        try:
            options = self._preset_store().load(preset)
        except Exception:  # noqa: BLE001 -- a missing or unreadable preset: nothing to say
            return []
        lines = []
        for key, label in self._PRESET_SUMMARY:
            if key not in options:
                continue
            value = options[key]
            if isinstance(value, bool):
                value = "on" if value else "off"
            elif isinstance(value, (list, tuple, set)):
                value = ", ".join(str(v) for v in value)
            lines.append(f"{label}: {value}")
        return lines

    def fbx_preset_metadata(self, preset: Optional[str]) -> Dict[str, str]:
        """*preset* -- a value of :attr:`presets`, its name -- as metadata an export
        preset embeds, so a preset shared to another machine brings its FBX preset
        along (:meth:`restore_fbx_preset`; mirror of mayatk's).

        Returns:
            ``{"fbx_preset_name", "fbx_preset_data"}`` (its JSON file, base64);
            ``{}`` for no preset or one that does not exist.
        """
        path = self.fbx_preset_path(preset) if preset else None
        if not path or not os.path.isfile(path):
            return {}
        with open(path, "rb") as f:
            encoded = base64.b64encode(f.read()).decode("ascii")
        return {"fbx_preset_name": preset, "fbx_preset_data": encoded}

    def restore_fbx_preset(self, metadata: Optional[Dict[str, str]]) -> Optional[str]:
        """Save the FBX preset an export preset embedded (:meth:`fbx_preset_metadata`)
        as a user preset, when no preset of its name exists here (built-in or user:
        the local one is authoritative). Mirror of mayatk's.

        Parameters:
            metadata: ``{"fbx_preset_name", "fbx_preset_data"}``.

        Returns:
            The path written; ``None`` when nothing was restored (incomplete or
            unreadable metadata, a local preset of that name).
        """
        name = (metadata or {}).get("fbx_preset_name")
        data = (metadata or {}).get("fbx_preset_data")
        if not name or not data or name in self.list_fbx_presets():
            return None
        try:
            options = json.loads(base64.b64decode(data).decode("utf-8"))
        except (ValueError, TypeError) as e:  # binascii.Error is a ValueError
            self.logger.warning(f"Embedded FBX preset {name!r} is not readable: {e}")
            return None
        if not isinstance(options, dict):
            self.logger.warning(f"Embedded FBX preset {name!r} is not a preset.")
            return None
        path = self.save_fbx_preset(name, options)
        self.logger.info(f"Restored embedded FBX preset: {path}")
        return path

    def edit_fbx_preset(self, preset: Optional[str] = None) -> None:
        """Open *preset* (a value of :attr:`presets`) for editing: its JSON in the
        OS's default editor -- Blender has no per-field editor for an arbitrary
        ``export_scene.fbx`` kwargs dict the way Maya's FBX exporter dialog has
        (mirror of mayatk's, which opens that dialog). The panel's Edit FBX Preset.

        A built-in preset is copied to the user tier first ("duplicate to edit",
        the pattern ``PresetStore`` documents and :meth:`delete_fbx_preset`
        enforces), so editing never touches the shipped, read-only file in place
        (which may not even be writable on a non-editable install, and would
        otherwise change a tracked default for every user). Nothing selected is
        said in the log.
        """
        if not preset:
            self.logger.error("No preset selected to edit.")
            return
        store = self._preset_store()
        if store.source(preset) == "builtin":
            try:
                options = store.load(preset)
            except (KeyError, ValueError, OSError) as e:
                self.logger.error(
                    f"Failed to read built-in preset {preset!r} to shadow for editing: {e}"
                )
                return
            store.save(preset, options)
            self.logger.info(
                f"Copied built-in preset {preset!r} to the user tier for editing."
            )
        path = self.fbx_preset_path(preset)
        if not path or not os.path.isfile(path):
            self.logger.error(f"Preset file does not exist: {preset}")
            return
        ptk.FileUtils.open_explorer(path, logger=self.logger)

    @staticmethod
    def objects_to_export(export_mode: str = "visible") -> List:
        """The objects an export scope names -- what the panel's Scope row hands
        :meth:`perform_export` (as a callable, so the run resolves it); mirror of
        mayatk's.

        Parameters:
            export_mode: ``"selected"`` the selection, minus the ``data_internal``
                carrier a file saved before 2026-09-18 may still keep as an Empty
                (a selection must not ship it); ``"all"`` every mesh in the scene;
                ``"visible"`` (the default, and any unknown mode) the visible
                geometry.
        """
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils
        from blendertk.display_utils._display_utils import DisplayUtils
        from blendertk.node_utils.data_nodes import DataNodes

        if export_mode == "selected":
            return [
                o for o in CoreUtils.selected_objects() if o.name != DataNodes.INTERNAL
            ]
        if export_mode == "all":
            return [o for o in bpy.context.scene.objects if o.type == "MESH"]
        return DisplayUtils.get_visible_geometry()

    def load_fbx_export_preset(
        self, name: Optional[str] = None, verify: bool = False
    ) -> Optional[dict]:
        """Load a named FBX export-option preset so the next :meth:`perform_export` call
        forwards its kwargs to ``bpy.ops.export_scene.fbx`` (see module docstring for the
        PresetStore-backed design, chosen over Blender's native operator-preset system).

        Parameters:
            name: preset name, as returned by :meth:`list_fbx_presets`. Falsy clears any
                loaded preset, reverting to the built-in defaults (``_DEFAULT_FBX_OPTIONS``).
            verify: if True, also logs + returns the resolved kwargs (see
                :meth:`verify_fbx_preset`).

        Returns:
            The resolved kwargs dict when *verify* is True, otherwise ``None``.

        Raises:
            RuntimeError: *name* does not resolve to an existing preset, or the preset file
                is malformed.
        """
        if not name:
            self._fbx_preset_options = None
        else:
            try:
                options = self._preset_store().load(name)
            except (KeyError, ValueError, OSError) as e:
                self.logger.error(f"Failed to load FBX export preset {name!r}: {e}")
                raise RuntimeError(
                    f"Failed to load FBX export preset {name!r}: {e}"
                ) from e
            self._fbx_preset_options = options
            self.logger.info(f"Loaded FBX export preset: {name}")

        return self.verify_fbx_preset() if verify else None

    def _resolved_fbx_options(self) -> dict:
        """The FBX export kwargs the next write will use — the active preset's options
        merged over the built-in defaults, with the scene-range-take invariant applied.
        The single home of that merge, shared by :meth:`verify_fbx_preset` (which logs
        it) and :meth:`perform_export`'s media-selfcontained probe.

        The invariant is applied HERE rather than at the write so every consumer — the
        settings report included — sees what is actually written; a repair applied after
        the report would make that report lie about the very values it exists to
        disclose."""
        options = {
            **_DEFAULT_FBX_OPTIONS,
            **(getattr(self, "_fbx_preset_options", None) or {}),
        }
        self._force_scene_range_take(options)
        options.update(self._SELF_CONTAINED_FBX_OPTIONS)
        return options

    #: What every FBX deliverable needs, preset or not: its media inside it --
    #: nothing ships beside a deliverable (the user's rule, 2026-10-05). The
    #: exporter embeds only under ``COPY`` (Blender's own rule). The files the
    #: scene records name follow after the write (``FbxUtils.embed_dependencies``).
    #: Mirror of mayatk's ``_SELF_CONTAINED_FBX_OPTIONS``.
    _SELF_CONTAINED_FBX_OPTIONS: Dict[str, Any] = {
        "embed_textures": True,
        "path_mode": "COPY",
    }

    def _force_carrier_readability(self, export_objects, fbx_options: dict) -> None:
        """When the ``data_export`` carrier is in the export set, force the two exporter options that make it readable — Blender's FBX
        exporter drops custom properties by default and excluded object types outright,
        so a user preset carrying ``use_custom_props: false`` or an ``object_types``
        without ``EMPTY`` would ship a carrier holding nothing (or no carrier at all) with
        no signal: the failure that looks most like success. The shared step
        (``FbxUtils._force_carrier_readability``, which the write and the hand-off
        bridges take too), run here so the settings report describes it. Mutates
        *fbx_options* in place and logs any repair."""
        from blendertk.env_utils.fbx_utils import FbxUtils

        repaired = FbxUtils._force_carrier_readability(export_objects, fbx_options)
        if repaired:
            self.logger.warning(
                "The active FBX preset would ship an unreadable data_export "
                "carrier — forced " + ", ".join(repaired) + "."
            )

    #: What a GLB deliverable cannot ship without, whatever the preset says. Mirror of
    #: mayatk's ``_GLB_REQUIRED_FBX_OPTIONS`` (tangents half): with no tangent layer the
    #: GLB carries no TANGENT and every viewer invents its own normal-map basis -- three.js
    #: a screen-space one -- which is how a production assembly's baked specular went soft.
    _GLB_REQUIRED_FBX_OPTIONS = {"use_tspace": True}

    def _force_glb_requirements(self, fbx_options: dict, run) -> None:
        """Force :attr:`_GLB_REQUIRED_FBX_OPTIONS` when *run* writes a GLB.

        Same rule as :meth:`_force_carrier_readability`: a preset owns content choices,
        never what the deliverable needs to be correct. An FBX-only run keeps the
        preset's value. The preset's object types stand either way, as mayatk's
        preset keeps its content choices: an ``fbx_glb`` run's FBX carries a light
        or a camera only where they include ``LIGHT`` or ``CAMERA`` (Blender's
        ``default`` preset does; the built-in defaults and ``game_asset`` leave
        both out). A light the FBX carries, which Unity reads, the GLB built from
        it does not (the build strips each and names it once:
        ``ptk.MeshConvert.strip_glb_baked_lights``); a camera it carries rides
        both, the viewer starting from one and aiming the highlight pass's eye
        with it. Mutates *fbx_options* in place and logs any repair."""
        if not getattr(run, "create_glb", False):
            return
        repaired = [
            key
            for key, value in self._GLB_REQUIRED_FBX_OPTIONS.items()
            if fbx_options.get(key) != value
        ]
        fbx_options.update(self._GLB_REQUIRED_FBX_OPTIONS)
        if repaired:
            self.logger.info(
                "FBX preset overridden for the GLB: "
                + ", ".join(repaired)
                + " turned on -- a GLB needs its tangents shipped; the preset's "
                "other settings stand."
            )

    def _force_scene_range_take(self, fbx_options: dict) -> None:
        """Force the ONE scene-range animation take this exporter's contract rests on.

        With ``bake_anim_use_nla_strips`` or ``bake_anim_use_all_actions`` left at
        Blender's own default (both ``True``), ``export_fbx_bin.fbx_animations``
        writes one take *per action*, each start-zeroed, and **skips the
        scene-range take entirely** — so ``set_bake_animation_range`` cannot affect
        the file and independently-authored curves (a mesh's action vs.
        EmissiveGroups' staged weight proxies) land in separate takes, silently
        time-misaligned in the engine. One scene-range take is also what mayatk's
        FBX path produces, so it is the parity-correct shape; per-shot takes,
        replacing it, are the job of ``apply_declared_takes``, never an accident
        of the defaults.

        Same rule as :meth:`_force_carrier_readability`: this is a pipeline-owned
        property, so no preset may separate "export animation" from "export it in
        one coherent take" — including the stock-defaults ``default`` preset and any
        preset a user saves from Blender's own exporter. Mutates *fbx_options* in
        place; no-op when animation isn't being baked.

        The ``apply_declared_takes`` path *depends* on this invariant rather than
        bypassing it: ``FbxUtils`` realizes armed takes by splitting the written
        file's single scene-range AnimStack after the write, so the one extra
        repair takes armed demand is forcing ``bake_anim`` ON — a preset with
        animation off would ship a file with no stack to split, failing the
        takes the user asked for (the Maya twin forces bake-complex on the same
        way).

        DEBUG, not WARNING, precisely because the shipped ``default`` preset carries
        Blender's own values: this fires on every animated export under it, and the
        settings report already discloses the enforced values (the repair runs inside
        :meth:`_resolved_fbx_options`, before anything reads them)."""
        from blendertk.env_utils.fbx_utils import FbxUtils

        takes_armed = bool(FbxUtils._pending_takes)
        if takes_armed and not fbx_options.get("bake_anim"):
            fbx_options["bake_anim"] = True
            self.logger.info(
                "Animation takes are armed — forced bake_anim=True so the "
                "write carries the scene-range take they are cut from."
            )
        # The rule itself is FbxUtils' (every animated write it makes is one
        # scene-range take); applied here too so the settings report shows
        # what the write will use.
        repaired = FbxUtils.scene_range_take(fbx_options)
        if repaired:
            self.logger.debug(
                "Forced one scene-range animation take: "
                + ", ".join(f"{k}=False" for k in repaired)
                + "."
            )

    def verify_fbx_preset(self) -> dict:
        """Return (and log) the FBX export kwargs the next :meth:`perform_export` call will
        use -- the active preset's options merged over the built-in defaults, or the
        defaults alone when no preset is loaded. Mirrors mayatk's ``verify_fbx_preset``,
        which logs Maya's live global FBX-exporter settings the same way."""
        options = self._resolved_fbx_options()
        self._log_fbx_options(options)
        return options

    def _log_fbx_options(self, options: dict) -> None:
        """Report the FBX export settings the write will use.

        Split from :meth:`verify_fbx_preset` so ``perform_export`` can report AFTER
        :meth:`_force_carrier_readability` has run — that repair depends on the export
        set, so it cannot live in the merge, and reporting before it would disclose
        values the write then contradicts.
        """
        # ONE grouped record, mirroring the Maya twin: every log record is its
        # own paragraph in the output panel, so a line per option rendered
        # this dump as ~25 blank-line-separated sections.
        if options and self.logger.isEnabledFor(logging.INFO):
            self.logger.log_group(
                "FBX Export Settings",
                [f"{k:<34}: {v}" for k, v in sorted(options.items())],
            )


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    from blendertk.ui_utils.blender_ui_handler import BlenderUiHandler

    ui = BlenderUiHandler.instance().get("scene_exporter", reload=True)
    ui.show(pos="screen", app_exec=True)
