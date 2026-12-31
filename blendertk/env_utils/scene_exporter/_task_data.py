# !/usr/bin/python
# coding=utf-8
"""Per-run state and the scope helpers every Scene Exporter task and check
shares -- the base of the phase mixins (``_task_scene``, ``_task_textures``,
``_task_animation``, ``_task_checks``). Mirror of mayatk's.
"""

import os
from typing import Any, Dict, List, Optional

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
    ``_task_animation``, ``_task_checks``) -- mirror of mayatk's: the markers
    one task leaves for a later one and the caches derived from the export
    set. What names no Blender is ``ptk.SceneTasksBase``'s, which the manager
    is.
    """

    # Markers one task leaves for a later one (or for the post-write API),
    # declared with the value a fresh run has and reset by _reset_run -- never
    # as a side effect of assigning ``objects``, which tasks do mid-run.
    #: ``smart_bake``'s session manifest, undone by the restore the task stages.
    _bake_session_id: Optional[str] = None
    #: The NLA / data-level-animation advisory fires once per run, not once
    #: per check (``_warn_unseen_animation``).
    _unseen_anim_warned: bool = False
    #: Materials assigned to the export set; None = not computed this run.
    _cached_materials: Optional[List] = None
    #: This run's LOD plan (``prepare_lods``: ``ptk.LodChain.plan``). Per-run.
    _lod_plan: Optional[Dict[str, Any]] = None

    def _reset_run(self) -> None:
        """Reset this host's per-run markers (``SceneTasksBase.begin_run``)."""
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

    def _export_texture_sources(
        self, include_tiled: bool = False, say: bool = True
    ) -> Dict[str, Dict[str, Any]]:
        """Deduplicated shipping textures: ``{key: {"path", "users", "tiled"}}``.

        The Blender counterpart of mayatk's file-node walk: image datablocks
        feeding the export materials, read from their CURRENT stored paths so
        post-task callers (checks) see what a prior task staged, deduped by
        normcased absolute path.

        Skips — each logged so the skip is auditable — packed images (they
        ship embedded from memory; there is no on-disk file to optimize),
        library-linked images (their files are another file's to optimize), and
        paths that do not resolve to a file (missing
        files are :meth:`check_valid_paths`' domain). Tiled/UDIM images are
        skipped by default (the optimizer is single-file); with
        ``include_tiled=True`` they are included, resolved to a single
        representative tile/frame (see :meth:`_tiled_representative`) — the
        budget check wants to MEASURE a tiled set it cannot fix, so an
        oversized one fails aloud instead of slipping past the gate. *say* off
        is for a pass that only reads the names (``name_textures_apart``): it
        leaves the notes out, which are the optimizer's, and a library's images
        in, which ship in the one file as any other.
        """
        from blendertk.mat_utils._mat_utils import _MatUtilsInternal

        sources: Dict[str, Dict[str, Any]] = {}
        skipped: Dict[str, List[str]] = {}
        for img in self._get_export_images():
            if getattr(img, "packed_file", None):
                skipped.setdefault("packed", []).append(img.name)
                continue
            if say and getattr(img, "library", None):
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
                key, {"path": resolved, "users": [], "tiled": tiled}
            )
            entry["users"].append(img)
        for reason, names in skipped.items() if say else ():
            self._info_once(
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
        for slot in action.slots:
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
        """Materials of ``self.objects`` and of what they show
        (``MaterialRecords.shown_with``); cached, invalidated on ``objects`` reassign."""
        from blendertk.env_utils.material_records import MaterialRecords
        from blendertk.mat_utils._mat_utils import MatUtils

        if self._cached_materials is None:
            self._cached_materials = MatUtils.get_mats(
                MaterialRecords.shown_with(self._live_objects())
            )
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
