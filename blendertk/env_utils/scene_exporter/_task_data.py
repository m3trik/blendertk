# !/usr/bin/python
# coding=utf-8
"""Per-run state and the scope helpers every Scene Exporter task and check
shares -- the base of the phase mixins (``_task_scene``, ``_task_textures``,
``_task_animation``, ``_task_checks``). Mirror of mayatk's.
"""

import os
from typing import Any, Dict, List, Optional, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


_NEEDS_HIERARCHY_MANAGER = (
    "Not available yet: the scene-data sidecar (diff baseline + data_export "
    "snapshot) is written on export, but the exporter-side hierarchy diff "
    "check isn't wired yet. TODO(blender-parity)."
)

# Blender has no named-unit enum like Maya's currentUnit(linear=...) -- unit_settings is a
# (system, scale_length) pair: the system the host displays the unit in, and pythontk's
# meters per unit (``ptk.MathUtils.metres_per_unit``), so 1 scene unit == 1 of the named unit.
_LINEAR_UNIT_VALUES: Dict[str, Any] = {
    unit: (system, ptk.MathUtils.metres_per_unit(unit))
    for unit, system in (
        ("mm", "METRIC"),
        ("cm", "METRIC"),
        ("m", "METRIC"),
        ("km", "METRIC"),
        ("in", "IMPERIAL"),
        ("ft", "IMPERIAL"),
        ("yd", "IMPERIAL"),
        ("mi", "IMPERIAL"),
    )
}


class _TaskDataMixin:
    """Per-run state and the scope helpers every task and check shares.

    The base of each phase mixin (``_task_scene``, ``_task_textures``,
    ``_task_animation``, ``_task_checks``) -- mirror of mayatk's: the run's
    modes, the markers one task leaves for a later one, the caches derived
    from the export set, and the texture-pass resolvers (container, size
    clamp, assessment) a task and its paired check judge through.
    """

    #: The modes of the run in flight -- adopted by :meth:`begin_run` from
    #: what ``perform_export`` parsed (``ptk.ExportRun.from_tasks``). A
    #: manager driven directly reads the defaults: no deliverable path, an
    #: FBX run, every pass at its off / staged setting.
    run: ptk.ExportRun = ptk.ExportRun()

    # Markers one task leaves for a later one (or for the post-write API),
    # declared with the value a fresh run has and reset by begin_run -- never
    # as a side effect of assigning ``objects``, which tasks do mid-run.
    #: The scene records ``export_data_node`` published this run (``None`` until
    #: a task publishes; ``apply_declared_takes`` publishes when none did).
    _scene_snapshot: Optional[Any] = None  # the ptk.ExportSnapshot this run published
    #: The lightmap manifest this run's GLB build corrected to what the GLB
    #: ships (``GlbPipeline.build``'s report), for the scene's record.
    _glb_lightmap_manifest: Optional[Dict[str, Any]] = None
    #: The frame spans claimed through ``_require_range_coverage``, which
    #: ``set_bake_animation_range`` widens to cover.
    _required_range_coverage: Optional[Tuple[float, float]] = None
    #: The delivery-only-container note's once-per-run throttle.
    _delivery_only_clamp_said: bool = False
    #: ``smart_bake``'s session manifest, undone by the restore the task stages.
    _bake_session_id: Optional[str] = None
    #: The NLA / data-level-animation advisory fires once per run, not once
    #: per check (``_warn_unseen_animation``).
    _unseen_anim_warned: bool = False
    #: Materials assigned to the export set; None = not computed this run.
    _cached_materials: Optional[List] = None
    #: This run's LOD plan (``prepare_lods``: ``ptk.LodChain.plan``). Per-run.
    _lod_plan: Optional[Dict[str, Any]] = None

    # -- report lines a plain logger can carry (mirror of mayatk's) ---------
    def _log_link(self, text: str, action: str, **params: str) -> str:
        """``logger.log_link`` where the logger builds links, else plain text:
        *text*, with the file a link would open."""
        build = getattr(self.logger, "log_link", None)
        if build is not None:
            return build(text, action, **params)
        return f"{text}: {params['filepath']}" if "filepath" in params else text

    @property
    def export_path(self) -> str:
        """The deliverable this run writes (``run.export_path``).

        Empty for a manager driven directly, which every reader treats as
        "nothing durable to stage beside".
        """
        return self.run.export_path

    def begin_run(self, run: ptk.ExportRun) -> None:
        """Adopt *run*'s modes and reset every per-run marker -- the ONE reset.

        ``perform_export`` calls this after resolving the output path and
        before seeding the export set, so a run with no task checked still
        starts clean: left standing, a previous run's claimed frame spans
        would widen this run's bake range. Mirror of mayatk's.
        """
        self.run = run
        self._scene_snapshot = None
        self._glb_lightmap_manifest = None
        self._required_range_coverage = None
        self._delivery_only_clamp_said = False
        self._bake_session_id = None
        self._unseen_anim_warned = False
        self._cached_materials = None
        self._lod_plan = None

    def _live_objects(self) -> List:
        """``self.objects`` re-resolved to the objects that still exist.

        Tasks can remove members of the export set from the file (a bake that
        replaces a driver Empty, a producer that rebuilds its carrier), and a
        dead datablock reference raises ``ReferenceError`` on its first
        attribute read -- from whichever bulk consumer touches it first, with
        a message that names no object. Mutating tasks refresh ``self.objects``
        themselves; this is the read-side guard for everything downstream
        (mirror of mayatk's ``_live_objects``).
        """
        live = []
        for obj in self.objects or []:
            try:
                obj.name  # a removed datablock raises here
            except ReferenceError:
                continue
            live.append(obj)
        return live

    def _shipped_objects(self) -> List:
        """:meth:`_live_objects` as the file holds them: no data node where the
        run leaves it out (mirror of mayatk's)."""
        from blendertk.node_utils.data_nodes import DataNodes

        live = self._live_objects()
        return [o for o in live if not DataNodes.is_carrier(o.name)] if self.run.plain else live

    def _scene_safe_output_type(self, path, template):
        """The container the optimization pass may write for *path* under
        *template* — clamped to what a scene image can read (mirror of
        mayatk's).

        A template's per-map-type :class:`~pythontk.OutputSpec` can name a
        delivery-only container (:attr:`~pythontk.ImgUtils.DELIVERY_ONLY_FORMATS`
        — KTX2, WebP) that no FBX importer reads — those stay with the GLB
        carrier pass. Returns the source's own extension to pin the container in
        that case, None otherwise (an explicit ``output_type`` outranks the
        profile's, so None lets the profile drive).
        """
        map_type = ptk.MapFactory.resolve_map_type(path, key=True)
        spec_ext = (
            (ptk.OutputTemplates.resolve(map_type, template).ext or "")
            .lower()
            .lstrip(".")
        )
        if spec_ext in ptk.ImgUtils.DELIVERY_ONLY_FORMATS:
            return self._source_container(path)
        return None

    @staticmethod
    def _source_container(path):
        """*path*'s own container — what "keep what the scene can already read"
        resolves to, for both the template and the Texture File Type dial."""
        return os.path.splitext(path)[1].lower().lstrip(".") or None

    def _resolved_output_type(self, path, template):
        """The container the optimization pass writes for *path* (mirror of
        mayatk's).

        Binds the per-run ``run.texture_file_type`` mode (the Texture File Type
        combo, stamped by ``perform_export`` — never a dispatched task) to the
        shared rule: :meth:`pythontk.OutputTemplates.resolve_selection` owns
        "a concrete container outranks the profile's template", so naming a
        file type here writes every map as that, while the template still
        supplies the budget and bit depth. Falsy (Original) defers to
        :meth:`_scene_safe_output_type`.
        """
        _, chosen = ptk.OutputTemplates.resolve_selection(
            template, self.run.texture_file_type
        )
        if chosen:
            # A delivery-only container (KTX2, WebP) gets the same clamp a
            # template's would: no scene image or FBX importer reads it, so the
            # scene's own maps keep their container and that choice lands on the
            # GLB carrier instead (``ExportRun.glb_texture_params``). WebP is clamped
            # here even though BLENDER itself reads it (4.x+): the constraint is
            # the FBX's consumers, not the authoring app -- a Maya `file` node
            # reports a .webp as 0x0 (measured 2026-08-25) and a shipped
            # webp-textured FBX binds nothing anywhere. Said once per run.
            if chosen in ptk.ImgUtils.DELIVERY_ONLY_FORMATS:
                if not self._delivery_only_clamp_said:
                    self._delivery_only_clamp_said = True
                    self.logger.info(
                        f"{chosen.upper()} is a delivery-only container: no DCC "
                        f"texture node or FBX importer reads it, so the scene's "
                        f"own maps keep their container"
                        + (
                            " (the GLB still carries it)."
                            if chosen in ptk.MeshConvert.GLB_IMAGE_FORMATS
                            else "."
                        )
                    )
                return self._source_container(path)
            return chosen
        return self._scene_safe_output_type(path, template) if template else None

    #: Texture File Type token for KTX2 PLUS a core-readable PNG/JPEG twin of
    #: every map (``optimize_glb_textures(ktx2_fallback=True)``). The export
    #: parses it into the ``ktx2`` container and the per-run ``run.ktx2_fallback``
    #: flag, so no other consumer ever compares it. Mirrors mayatk.
    KTX2_WITH_FALLBACK = ptk.ExportRun.KTX2_WITH_FALLBACK

    # The GLB half of the texture rows -- the container, the ceiling and the
    # two GLB-only rows, resolved against the shared web delivery policy --
    # is ``ptk.ExportRun.glb_texture_params``: ONE method both Scene
    # Exporters and the WebXR preview call, so the same rows make the same
    # images wherever the GLB is built (``create_glb`` passes this run's).

    #: ``run.texture_max_size`` sentinel: clamp to the active template's own
    #: :class:`~pythontk.DeliveryBudget` (``enforce_budget``) rather than to a
    #: pixel ceiling. Aliases the shared resolver's own sentinel so the combo
    #: row, the exporter and the optimizer cannot drift apart on its value —
    #: and so this cannot drift from mayatk's twin either.
    TEXTURE_MAX_SIZE_TEMPLATE = ptk.MapOptimizer.SIZE_CLAMP_TEMPLATE

    def _texture_size_clamp(self, template) -> Dict[str, Any]:
        """The resize rule the optimization pass applies under *template*
        (mirror of mayatk's).

        Binds the per-run ``run.texture_max_size`` mode (the Optimize Textures
        combo's size half, stamped by ``perform_export`` — never a dispatched
        task) to the shared resolver, which owns the rule: see
        :meth:`pythontk.MapOptimizer.resolve_size_clamp` for the modes and
        why the budget's POT flag is deliberately not adopted.

        Returns:
            dict of keyword arguments for ``MapOptimizer.assess`` /
            ``optimize_map``. Empty when no clamp applies.
        """
        return ptk.MapOptimizer.resolve_size_clamp(
            self.run.texture_max_size, template, logger=self.logger
        )

    def _texture_size_clamp_desc(self, template) -> str:
        """Human-readable form of :meth:`_texture_size_clamp` for log lines."""
        return ptk.MapOptimizer.describe_size_clamp(
            self.run.texture_max_size, template, logger=self.logger
        )

    def _assess_optimization(self, path, template):
        """What the optimization pass would do to *path* (mirror of mayatk's).

        The one criterion the task (skip already-optimal sources) and the
        check (name residuals) share, via
        ``ptk.MapOptimizer.assess``: the per-map-type pass (mode / bit depth),
        plus the *template*'s per-map-type container when one is active, plus
        the size ceiling when one is set
        (:meth:`_texture_size_clamp`). Without a clamp the template's
        :class:`~pythontk.DeliveryBudget` stays ADVISORY — assess reports it in
        ``warnings`` and nothing here plans a resample.

        Returns:
            None when the file cannot be read (missing / unreadable is
            :meth:`check_valid_paths`' domain); else a dict with ``needed``
            (bool), ``reasons`` (list[str], including a container change the
            plan itself does not model), ``warnings`` (list[str]),
            ``output_type``, and ``predicted_name`` (the basename
            ``optimize_map`` would write, so a collision can be decided before
            any file is written).
        """
        output_type = self._resolved_output_type(path, template)
        result = ptk.MapOptimizer.assess(
            path,
            output_profile=template,
            output_type=output_type,
            optimize_bit_depth=True,
            **self._texture_size_clamp(template),
        )
        if result.get("error"):
            return None
        reasons = list(result["reasons"])
        src_ext = os.path.splitext(path)[1].lower().lstrip(".")
        new_ext = (result["predicted"].get("ext") or src_ext).lower().lstrip(".")
        if new_ext != src_ext:
            reasons.append(f"Container: {src_ext} -> {new_ext} (template)")
        return {
            "needed": bool(reasons),
            "reasons": reasons,
            "warnings": list(result["warnings"]),
            "output_type": output_type,
            "predicted_name": os.path.basename(result["predicted"].get("path") or path),
        }

    @staticmethod
    def _is_tiled_path(path: str) -> bool:
        """Does *path* name a tile/frame SET? The exporter's name for the
        shared classifier (``ptk.TiledPath.has_token``).

        It listed ``<udim>|<f>|<uvtile>`` privately, so ``<u>_<v>`` and
        ``<frame>`` arrived untiled, skipped the representative collapse, and
        left the budget scan without a word.
        """
        return ptk.TiledPath.has_token(os.path.basename(path or ""))

    @staticmethod
    def _tiled_representative(resolved: str) -> Optional[str]:
        """One concrete file standing in for a tiled/sequence texture *resolved*
        path (mirror of mayatk's): ``ptk.TiledPath.representative``.

        ``<udim>`` resolves to its first tile, ``1001``; ``<uvtile>`` /
        ``<u>_<v>`` to THEIR OWN first tile, ``u1_v1`` -- UDIM and UV-tile
        numbering are not interchangeable. A frame token (``<f>`` /
        ``<frame>``) has no fixed "first" value, so it globs for the first
        frame file actually on disk.

        Returns:
            str | None: The representative path (for the fixed tokens it may
            not exist -- the caller's own ``os.path.isfile`` check is what
            gates that), or ``None`` when a frame token's glob finds no file
            (distinct from the fixed-token miss).
        """
        return ptk.TiledPath.representative(resolved)

    def _export_texture_sources(
        self, include_tiled: bool = False
    ) -> Dict[str, Dict[str, Any]]:
        """Deduplicated shipping textures: ``{key: {"path", "images", "tiled"}}``.

        The Blender counterpart of mayatk's file-node walk: image datablocks
        feeding the export materials, read from their CURRENT stored paths so
        post-task callers (checks) see what a prior task staged, deduped by
        normcased absolute path.

        Skips — each logged so the skip is auditable — packed images (they
        ship embedded from memory; there is no on-disk file to optimize),
        library-linked images (their datablocks are read-only, so a repath
        cannot be applied), and paths that do not resolve to a file (missing
        files are :meth:`check_valid_paths`' domain). Tiled/UDIM images are
        skipped by default (the optimizer is single-file); with
        ``include_tiled=True`` they are included, resolved to a single
        representative tile/frame (see :meth:`_tiled_representative`) — the
        budget check wants to MEASURE a tiled set it cannot fix, so an
        oversized one fails aloud instead of slipping past the gate.
        """
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        sources: Dict[str, Dict[str, Any]] = {}
        skipped: Dict[str, List[str]] = {}
        for img in self._get_export_images():
            if getattr(img, "packed_file", None):
                skipped.setdefault("packed", []).append(img.name)
                continue
            if getattr(img, "library", None):
                skipped.setdefault("library-linked", []).append(img.name)
                continue
            tiled = getattr(img, "source", "") == "TILED" or self._is_tiled_path(
                img.filepath
            )
            if tiled and not include_tiled:
                skipped.setdefault("tiled (<UDIM>)", []).append(img.name)
                continue
            resolved = _MatUtilsInternal._abspath(img)
            if tiled and resolved:
                # <udim>/<uvtile>/<u>_<v> resolve to their own first tile,
                # <f>/<frame> glob for the first frame actually on disk
                # (mirror of mayatk's).
                representative = self._tiled_representative(resolved)
                if representative is None:
                    skipped.setdefault("frame not found on disk", []).append(img.name)
                    continue
                resolved = representative
            if not resolved or not os.path.isfile(resolved):
                continue
            key = os.path.normcase(os.path.normpath(resolved))
            entry = sources.setdefault(
                key, {"path": resolved, "images": [], "tiled": tiled}
            )
            entry["images"].append(img)
        for reason, names in skipped.items():
            self.logger.info(
                f"{len(names)} {reason} image(s) skipped — not optimized: "
                f"{', '.join(sorted(names))}"
            )
        return sources

    @property
    def _has_keyframes(self) -> bool:
        from blendertk.anim_utils._anim_utils import AnimUtils

        objects = self._live_objects()
        if not objects:
            return False
        return any(fc.keyframe_points for fc in AnimUtils.get_fcurves(objects))

    def _protect_scene_animation(self, keeps_edits: bool = True) -> bool:
        """Swap copies of the export set's actions in so the write can edit them.

        The Animation Output gate's whole mechanism (mirror of mayatk's): every
        task that edits keys calls this FIRST, the edits land on the copies and
        the write reads them, and one deferred restore (post-write, so the FBX
        and any GLB conversion both see the edited curves) hands the scene its
        own animation back.

        The mechanism is the mirror image of mayatk's. A Maya curve's identity
        is a UUID a stash can take back, so mayatk edits the live curves and
        swaps a duplicate back in afterwards. A Blender action's identity is
        the ID itself -- what NLA strips, other objects on the same slot and
        every Python reference hold -- so here the ORIGINAL is never edited:
        each export object's active action is swapped for ``action.copy()``
        (one copy per action, on the same slot identifier), the key tasks edit
        the copy, and the restore assigns the original and its slot back and
        deletes the copy. Measured 2026-09-27: the action and every fcurve come
        back as the same pointers, and a Smart Bake session (staged before
        this, so unwound after it) composes with it.

        Idempotent by construction rather than by a flag: staging is keyed and
        first-wins (:meth:`stage_deferred_restore`), so every key task calling
        this takes ONE swap, before the first of them edits anything.

        An object in NLA tweak mode keeps its action (the tweaked strip's
        action cannot be reassigned), so its key edits stay in the scene: they
        are recorded as kept and named in a warning.

        Parameters:
            keeps_edits: Whether the caller's key edits stay in the scene in
                write-back mode, and so are recorded as kept there
                (``TaskFactory.record_kept_edit``).

        Returns:
            True when the animation is protected -- either because this call
            staged the swap or because an earlier task already did. False in
            write-back mode, where the edits are the point.
        """
        if self.run.animation_write_back:
            if keeps_edits:
                self.record_kept_edit("key edits")
            return False
        if "animation" in self._deferred_restores:
            return True  # an earlier task already swapped the copies in
        from blendertk.anim_utils._anim_utils import AnimUtils

        swaps, copies, locked = [], {}, []
        for obj in self._live_objects():
            ad = getattr(obj, "animation_data", None)
            action, slot = AnimUtils._animating(ad)
            if action is None:
                continue  # nothing animates it: the key tasks never see it
            if ad.use_tweak_mode:
                locked.append(obj.name)
                continue
            key = action.as_pointer()
            if key not in copies:
                copies[key] = action.copy()
            identifier = slot.identifier if slot is not None else None
            self._assign_action(ad, copies[key], identifier)
            swaps.append((obj, action, identifier))
        if locked:
            self.record_kept_edit("key edits")
            self.logger.warning(
                f"Animation Output: {len(locked)} object(s) in NLA tweak mode keep "
                f"the export's key edits (their action cannot be swapped): "
                f"{', '.join(sorted(locked))}."
            )
        self.stage_deferred_restore(
            "animation",
            lambda: self._restore_animation(swaps, list(copies.values())),
        )
        self.logger.debug(
            f"Animation Output: {len(copies)} action(s) copied for the write; the "
            "scene's own are handed back after it."
        )
        return True

    @staticmethod
    def _assign_action(ad, action, identifier) -> None:
        """Make *action* active on *ad* through the slot named *identifier*."""
        ad.action = action
        if identifier is None:
            return
        for slot in getattr(action, "slots", None) or ():
            if slot.identifier == identifier:
                ad.action_slot = slot
                return

    def _restore_animation(self, swaps, copies) -> None:
        """Hand every swapped object its own action back, then drop the copies.

        An object whose animation data was cleared since (a key task emptied
        its copy, and the empty went with the data: ``AnimUtils.optimize_keys``)
        gets the data again to hold its action. A copy whose object could not
        take its action back stays (it is that object's animation now) and is
        named, rather than deleted from under it.
        """
        import bpy

        restored, stranded = 0, set()
        for obj, action, identifier in swaps:
            try:
                ad = obj.animation_data
            except ReferenceError:
                continue  # deleted since: its copy goes with the rest
            current = None  # the copy it holds, once read
            try:
                if ad is None:  # cleared since, with the copy it emptied
                    ad = obj.animation_data_create()
                current = ad.action
                self._assign_action(ad, action, identifier)
                restored += 1
            except (ReferenceError, RuntimeError, AttributeError) as error:
                if current is not None:
                    stranded.add(current.as_pointer())
                self.logger.warning(
                    f"Animation Output: could not hand '{obj.name}' its own action "
                    f"back: {error}"
                )
        for copy in copies:
            try:
                if copy.as_pointer() not in stranded:
                    bpy.data.actions.remove(copy)
            except ReferenceError:
                continue  # already removed
        if restored:
            self.logger.info(
                f"Restored the animation of {restored} object(s) — the export's key "
                "edits were made on copies for the write only (Animation Output: "
                "Export Copies)."
            )

    def _get_all_materials(self) -> List:
        """Materials assigned to ``self.objects`` (cached; invalidated on ``objects`` reassign)."""
        from blendertk.mat_utils._mat_utils import MatUtils

        if self._cached_materials is None:
            self._cached_materials = MatUtils.get_mats(self._live_objects())
        return self._cached_materials

    def _get_export_images(self, materials=None) -> List:
        """Deduplicated image datablocks feeding ``materials`` (default: :meth:`_get_all_materials`).

        The Blender analog of mayatk's ``_get_export_file_nodes`` (Maya ``file`` nodes).
        """
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        materials = materials if materials is not None else self._get_all_materials()
        seen = []
        for mat in materials:
            if mat is None:
                continue
            for _node, img in _MatUtilsInternal._material_image_nodes(mat):
                if img not in seen:
                    seen.append(img)
        return seen

    @staticmethod
    def _workspace_dir() -> str:
        """The saved .blend's directory -- the Blender analog of Maya's workspace root."""
        import bpy

        return os.path.dirname(bpy.data.filepath) if bpy.data.filepath else ""

    @staticmethod
    def _scene():
        """The active scene, resolved through the package's context accessor.

        Routed via ``CoreUtils._active_view_layer`` (whose ``id_data`` is the
        owning scene) rather than read straight off ``bpy.context``: the panel
        runs from tentacle's Qt event-pump timer, a context where
        ``bpy.context.window`` is ``None`` and parts of the context are unset.
        That accessor is the one place in blendertk that knows the fallback
        chain, so scene reads here inherit it instead of re-deriving it. It
        falls back to ``bpy.context.scene`` itself, so this is never worse than
        the direct read -- unlike ``selected_objects`` / ``active_object``,
        which are *proven* empty in that context (``test_core_utils.py``).
        """
        import bpy

        vl = CoreUtils._active_view_layer()
        return vl.id_data if vl is not None else bpy.context.scene
