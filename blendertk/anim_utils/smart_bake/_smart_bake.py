# !/usr/bin/python
# coding=utf-8
"""Smart Bake engine — mirror of mayatk's ``anim_utils.smart_bake._smart_bake`` at the
class/function-name level (``SmartBake``, ``BakeAnalysis``, ``BakeResult``).

Analyzes scene objects to detect what is fighting a plain keyframe bake:

- Constraints (any type — ``COPY_LOCATION``, ``CHILD_OF``, ``ARMATURE``, …).
- IK (a Blender IK-type constraint on a pose bone — see divergence notes below).
- Drivers (``obj.animation_data.drivers``).
- Shape-key weights driven by a driver, or already carrying their own action.

Auto-detects an optimal bake time range from each driven source's own animation, bakes it
non-destructively (:func:`SmartBake.bake`/:func:`SmartBake.execute`) by muting every identified
source instead of touching it, and can reverse the whole thing (:func:`SmartBake.restore`) via
the session engine in ``bake_session.py``.

Divergence from mayatk (by design, not a gap to fill in later):
    * No per-channel selectivity. ``bpy.ops.nla.bake`` (wrapped by
      ``anim_utils.bake_keys``) bakes an object's/bone's *whole* transform in one pass — there
      is no Blender equivalent of ``bakeResults(attribute=[...])`` picking individual channels.
      :class:`BakeAnalysis` therefore only decides **whether** an object needs baking and
      supplies data for time-range detection; it does not enumerate channels to bake.
    * No IK-handle object model. Blender's IK lives as an ``IK``-type constraint on a pose bone
      (``obj.pose.bones[i].constraints``) — treated as just another constraint bucket (tagged
      ``"ik"`` instead of ``"constraint"``), not a separate subsystem, since ``constraint.mute``
      already covers it uniformly. Analyzing an ``ARMATURE`` walks ``pose.bones[*].constraints``
      in addition to the object's own ``.constraints``.
    * No inherited-visibility bake pass. Maya's FBX exporter needs an ancestor-visibility bake
      hack because it does not evaluate inherited DAG visibility. Blender has no equivalent
      *animated* inheritance source at all: ``hide_viewport``/``hide_render`` are not inherited
      down a parent chain, and while collection visibility IS inherited (``Object.visible_get()``
      resolves it), ``Collection.hide_viewport``/``hide_render`` are **not animatable** —
      ``is_animatable=False``; both ``keyframe_insert`` and ``driver_add`` refuse (verified live,
      Blender 5.1, 2026-07-28 — this closes the question the 2026-07-28 parity audit re-opened).
      The only animatable visibility in Blender is the object's OWN hide flags, which
      ``AnimUtils.set_visibility_keys`` already covers. Permanent scope cut, matching the
      precedent set porting ``hierarchy_sync``.
    * A session holds its objects and actions by a pointer Blender keeps, not by a UUID. See
      ``bake_session.py``'s module docstring.
"""

import logging
import math
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, Union

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils

if TYPE_CHECKING:
    from blendertk.anim_utils.smart_bake.bake_session import RestoreResult

logger = logging.getLogger(__name__)


@dataclass
class BakeAnalysis:
    """Analysis result for one bake-relevant unit — either a whole object or one of its pose
    bones.

    ``object`` is the key used both as this analysis's identity and as the corresponding key in
    the ``Dict[str, BakeAnalysis]`` returned by :func:`SmartBake.analyze`:

    * A plain object name (e.g. ``"Cube"``) for an object-level source: the object's own
      ``.constraints`` and ``.animation_data.drivers``, and — for a ``MESH`` — its shape-key
      weights (source_type ``"blend_shape"``).
    * A composite ``"<armature_name>:<bone_name>"`` key (e.g. ``"Rig:Hand.L"``) for a pose-bone
      constraint/IK source. Split on the *first* ``:`` — a bone name containing ``:`` (rare;
      typically only seen on rigs imported with a namespace-style prefix) is not addressable this
      way and is skipped.
    """

    object: str
    """The bpy object name, or an ``"armature:bone"`` composite key (see class docstring)."""

    driven_sources: Dict[str, List[str]] = field(default_factory=dict)
    """Live (unmuted) sources keeping this unit from being a plain keyframe bake. Maps
    ``source_type`` (``"constraint"`` / ``"ik"`` / ``"driver"`` / ``"blend_shape"``) to a list of
    identifying names — constraint names for ``"constraint"``/``"ik"``, driver
    ``fcurve.data_path`` strings for ``"driver"``/``"blend_shape"``."""

    @property
    def requires_bake(self) -> bool:
        """True if any live source was found for this unit."""
        return bool(self.driven_sources)


@dataclass
class BakeResult:
    """Result container for ``SmartBake.bake()``."""

    baked: Dict[str, List[str]] = field(default_factory=dict)
    """Objects that were baked. Maps object name to the constraint/driver names that were muted
    (or removed by a ``delete_inputs`` Base Layer bake -- see ``deleted``) for it."""

    skipped: List[str] = field(default_factory=list)
    """Objects/keys analyzed but not baked (no live source, or the bake attempt failed). Every
    analysed key ends in ``baked`` or here, so nothing the bake was asked about goes
    unreported."""

    skip_reasons: Dict[str, str] = field(default_factory=dict)
    """Why each key in ``skipped`` was not baked, ``{key: reason}`` -- mirror of mayatk's;
    reasons from more than one phase are joined with ``"; "``."""

    time_range: Tuple[int, int] = (0, 0)
    """Time range used for baking (start, end)."""

    object_time_ranges: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    """The range each baked entry was sampled over -- mirror of mayatk's field.
    ``nla.bake`` samples every object over the one ``time_range``, so every
    entry carries it; mayatk narrows per object where its drivers allow."""

    muted_constraints: List[str] = field(default_factory=list)
    """Constraint names muted across the whole bake (report; see also ``baked``)."""

    muted_drivers: List[str] = field(default_factory=list)
    """Driver ``data_path`` strings muted across the whole bake (report; see also ``baked``)."""

    session_id: Optional[str] = None
    """Id of the restore-manifest session recorded for this bake (if ``restorable=True``). Pass
    to ``SmartBake.restore()`` to reverse the bake — the manifest persists on the
    ``data_internal`` carrier, so restore works even after scene save/reopen."""

    backup_path: Optional[str] = None
    """Path of the pre-bake ``.blend`` snapshot written when ``backup_file`` was truthy, or
    ``None`` (no backup requested, or the scene has never been saved). See
    ``SmartBake._save_backup``."""

    optimized: List[str] = field(default_factory=list)
    """Objects (or shape-key datablock owners) that had keys optimized via
    ``AnimUtils.optimize_keys()`` (when ``optimize_keys`` names a level)."""

    deleted: List[str] = field(default_factory=list)
    """Constraint names and driver ``data_path`` strings a ``delete_inputs`` Base Layer bake
    removed -- mirror of mayatk's ``deleted`` (its driver nodes)."""

    restorable: bool = False
    """Whether :meth:`SmartBake.restore` can fully reverse the session in ``session_id`` --
    mirror of mayatk's: ``False`` for a ``delete_inputs`` bake, whose session records what
    Unbake then reports it cannot rebuild."""

    def skip(self, key: str, reason: str) -> None:
        """Record *key* as skipped, and why -- the one way into ``skipped`` (mirror of
        mayatk's)."""
        self.skipped.append(key)
        prior = self.skip_reasons.get(key)
        if not prior:
            self.skip_reasons[key] = reason
        elif reason not in prior.split("; "):
            self.skip_reasons[key] = f"{prior}; {reason}"

    #: The reason prefix of a key skipped because it had nothing to bake -- an
    #: outcome, not a refusal (mirror of mayatk's reasons).
    NOTHING_TO_BAKE = "nothing to bake"

    @property
    def declined(self) -> Dict[str, str]:
        """``{key: reason}`` for what the bake REFUSED or failed to key --
        ``skipped`` minus the keys that had nothing to bake, which a report of
        refusals would only inflate (mirror of mayatk's).  A key skipped in
        several phases keeps only its refusal reasons."""
        out: Dict[str, str] = {}
        for key, reason in self.skip_reasons.items():
            parts = [
                p for p in reason.split("; ") if not p.startswith(self.NOTHING_TO_BAKE)
            ]
            if parts:
                out[key] = "; ".join(parts)
        return out

    @property
    def baked_count(self) -> int:
        """Number of objects successfully baked."""
        return len(self.baked)

    @property
    def success(self) -> bool:
        """True if any objects were baked."""
        return bool(self.baked)

    def describe(self) -> List[str]:
        """What the bake did, one line per fact, for a report (the Smart Bake panel's
        output) -- mirror of mayatk's: each baked key with the sources it bakes; what was
        declined and why (never what merely had nothing to bake); the constraints and drivers
        muted or deleted; the keys optimized; the backup. The session is the caller's to word
        (:attr:`session_id`, :attr:`restorable`).

        Returns:
            List[str]: The lines, in that order.
        """
        lines = [f"{key}: {', '.join(sources)}" for key, sources in self.baked.items()]
        lines.extend(f"Declined {key}: {reason}" for key, reason in self.declined.items())
        if self.muted_constraints:
            lines.append(f"Muted {len(self.muted_constraints)} constraint(s).")
        if self.muted_drivers:
            lines.append(f"Muted {len(self.muted_drivers)} driver(s).")
        if self.deleted:
            lines.append(f"Deleted {len(self.deleted)} constraint(s) / driver(s).")
        if self.optimized:
            lines.append(f"Optimized {len(self.optimized)} item(s).")
        if self.backup_path:
            lines.append(f"Backup saved: {self.backup_path}")
        return lines


# ---------------------------------------------------------------------------
# Module-level helpers — pure data lookups, no ``self`` needed.
# ---------------------------------------------------------------------------


class _SmartBakeInternal(object):
    """Internal helpers for SmartBake."""

    @staticmethod
    def _resolve_analysis_key(key: str):
        """Resolve a :attr:`BakeAnalysis.object` key back to live Blender data.

        Returns ``(object, bone_name)`` — ``bone_name`` is ``None`` for a plain object key, or the
        pose-bone name for an ``"armature:bone"`` composite key. ``(None, None)`` when nothing
        resolves.
        """
        import bpy

        if ":" in key:
            arm_name, _, bone_name = key.partition(":")
            arm = bpy.data.objects.get(arm_name)
            if arm is not None and arm.type == "ARMATURE":
                return arm, bone_name
        return bpy.data.objects.get(key), None

    @staticmethod
    def _constraints_for(obj, bone_name: Optional[str]):
        """The constraints collection a :func:`_resolve_analysis_key` ``(obj, bone_name)`` pair maps
        to — a pose bone's own when ``bone_name`` is given (an armature bone-level source), else the
        object's own ``.constraints``. Shared by :func:`SmartBake.get_time_range` and
        :func:`SmartBake.bake` so both always agree on which collection a given source lives in."""
        return obj.pose.bones[bone_name].constraints if bone_name else obj.constraints

    @staticmethod
    def _object_key_range(obj) -> Optional[Tuple[float, float]]:
        """(min, max) keyframe frame across ``obj``'s own action, or ``None`` when keyless."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        return AnimUtils._key_range(AnimUtils.get_fcurves([obj]))

    @staticmethod
    def _lineage_key_frames(obj) -> List[float]:
        """The key ranges of ``obj`` and of every parent above it: an animated
        parent carries a target past its own keys, so the bake range has to
        cover the parent's too (mayatk reads the same lineage)."""
        frames: List[float] = []
        seen = set()
        while obj is not None and id(obj) not in seen:
            seen.add(id(obj))
            rng = _SmartBakeInternal._object_key_range(obj)
            if rng:
                frames.extend(rng)
            obj = getattr(obj, "parent", None)
        return frames

    @staticmethod
    def _driver_variable_target_frames(ad, data_paths: List[str]) -> List[float]:
        """Keyframe frames from every object a driver on ``ad`` (matching one of ``data_paths``)
        reads through its variables — the driver's own "source animation" range."""
        frames: List[float] = []
        if ad is None:
            return frames
        for fc in ad.drivers:
            if fc.data_path not in data_paths:
                continue
            for var in fc.driver.variables:
                for target in var.targets:
                    if target.id is not None:
                        frames.extend(
                            _SmartBakeInternal._lineage_key_frames(target.id)
                        )
        return frames

    @staticmethod
    def _blend_shape_source_frames(sk, data_paths: List[str]) -> List[float]:
        """Driving-animation frames for a shape-keys datablock's driven/animated weights: driver
        variable targets for live drivers, plus the shape-keys' own action key range (a
        directly-keyed weight IS its own driving animation). Both contribute — a datablock can
        carry drivers on some keys AND an action keying others, so neither may shadow the other."""
        frames: List[float] = []
        ad = getattr(sk, "animation_data", None) if sk is not None else None
        if ad is None:
            return frames
        if ad.drivers:
            frames.extend(
                _SmartBakeInternal._driver_variable_target_frames(ad, data_paths)
            )
        if ad.action is not None:
            from blendertk.anim_utils._anim_utils import AnimUtils

            own = AnimUtils._key_range(AnimUtils._slot_fcurves(ad.action))
            if own:
                frames.extend(own)
        return frames

    @staticmethod
    def _shape_key_block_for_fcurve(sk, fc):
        """The key_block a shape-keys datablock ``sk``'s driver/action fcurve ``fc`` targets (e.g.
        ``key_blocks["Key 1"].value`` -> the ``"Key 1"`` key_block), or ``None`` if it doesn't
        resolve. Shared by the driver- and action-snapshot branches of :func:`SmartBake.bake`."""
        container_path = fc.data_path.rsplit(".", 1)[0] if "." in fc.data_path else ""
        try:
            return sk.path_resolve(container_path) if container_path else None
        except Exception:
            return None

    @staticmethod
    def _collect_constraint_sources(
        constraints, bucket: str, sources: Dict[str, List[str]]
    ) -> None:
        """Append every live (unmuted) constraint's name into ``sources[bucket]`` — ``"IK"``-type
        constraints go into the ``"ik"`` bucket regardless of ``bucket``."""
        for c in constraints:
            if c.mute:
                continue
            key = "ik" if c.type == "IK" else bucket
            sources.setdefault(key, []).append(c.name)

    @staticmethod
    def _copy_outside_range_keys(
        original_action,
        original_slot,
        baked_action,
        baked_slot,
        time_range: Tuple[float, float],
    ) -> None:
        """Copy every ``keyframe_point`` on ``original_action`` that lies outside what ``baked_action``
        actually ended up covering onto the matching (same ``data_path`` + ``array_index``) fcurve of
        ``baked_action`` — the mechanism behind ``SmartBake(preserve_outside_keys=True)`` (the
        default).

        ``bake_keys`` (``nla.bake`` with ``use_current_action=False``) always produces a brand-new
        Action containing ONLY the baked range (confirmed live: the pre-bake action's own fcurves are
        never touched), so anything hand-keyed outside that range would otherwise be silently dropped
        the moment the object swaps onto the new action. Only channels present on BOTH actions count
        as a "corresponding channel" — mirrors mayatk's own ``preserveOutsideKeys`` semantics of
        extending the SAME curve being baked rather than inventing new ones for untouched channels.

        The "outside" boundary is taken from the corresponding baked fcurve's OWN first/last sampled
        frame, not the nominal ``time_range`` passed in. Confirmed live: ``nla.bake``'s ``step`` (the
        ``sample_by`` option) walks ``frame_start`` upward in fixed increments and does not force a
        final sample exactly at ``frame_end`` when the range isn't evenly divisible by it — e.g.
        ``step=3`` over ``(5, 10)`` bakes only frames ``5, 8`` and never touches ``10``. Comparing
        against the nominal ``end`` in that case would misclassify a hand-key sitting anywhere in the
        ``8..10`` gap as "inside" (silently discarding it) even though the baked curve never actually
        reached that far — using the baked curve's real extent instead means anything past its last
        real sample is correctly treated as reduced and gets preserved. Falls back to ``time_range``
        only for the (should not happen via ``nla.bake``) case of a baked fcurve with zero keys.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        fallback_start, fallback_end = time_range
        baked_by_channel = {
            (fc.data_path, fc.array_index): fc
            for fc in AnimUtils._slot_fcurves(baked_action, baked_slot)
        }
        if not baked_by_channel:
            return

        for src_fc in AnimUtils._slot_fcurves(original_action, original_slot):
            dst_fc = baked_by_channel.get((src_fc.data_path, src_fc.array_index))
            if dst_fc is None:
                continue
            baked_frames = [k.co.x for k in dst_fc.keyframe_points]
            start, end = (
                (min(baked_frames), max(baked_frames))
                if baked_frames
                else (fallback_start, fallback_end)
            )
            outside = [
                k for k in src_fc.keyframe_points if k.co.x < start or k.co.x > end
            ]
            if not outside:
                continue
            for k in outside:
                new_kf = dst_fc.keyframe_points.insert(k.co.x, k.co.y)
                new_kf.interpolation = k.interpolation
                new_kf.easing = k.easing
                new_kf.back = k.back
                new_kf.amplitude = k.amplitude
                new_kf.period = k.period
                new_kf.handle_left_type = k.handle_left_type
                new_kf.handle_right_type = k.handle_right_type
                new_kf.handle_left = k.handle_left.copy()
                new_kf.handle_right = k.handle_right.copy()
            dst_fc.update()


class SmartBake(_SmartBakeInternal):
    """Intelligent bake+restore with automatic detection of what needs baking.

    Analyzes objects/pose bones to find live constraints (including IK), drivers, and
    driven/animated shape-key weights, auto-detects the optimal bake time range from that
    animation, and (in a later stage of this port) bakes with either a non-destructive
    mute-and-restore path or a destructive delete-sources path.

    Example:
        >>> baker = SmartBake()
        >>> analysis = baker.analyze()
        >>> start, end = baker.get_time_range(analysis)
    """

    def __init__(
        self,
        objects: Optional[List[Any]] = None,
        sample_by: int = 1,
        preserve_outside_keys: bool = True,
        delete_inputs: bool = False,
        optimize_keys: Union[bool, str, None] = False,
        bake_blend_shapes: bool = True,
        use_override_layer: bool = True,
        mute_drivers: bool = False,
        backup_file: Any = None,
        restorable: bool = True,
    ):
        """Initialize SmartBake with configuration.

        Parameters:
            objects: Objects to analyze/bake. If None, uses every ``MESH``/``EMPTY``/
                ``ARMATURE`` object in the current scene (excluding the ``data_internal`` /
                ``data_export`` carriers).
            sample_by: Keyframe sample interval forwarded to ``AnimUtils.bake_keys()``'s
                ``nla.bake`` step (1 = every frame).
            use_override_layer: mayatk's bake target (default: True, an override layer
                there). Blender has no animation layers, so either way ``bake()`` bakes each
                object into a brand-new Action (``bake_keys(..., use_current_action=False)``)
                while the original stays alive via ``Action.use_fake_user``, and mutes every
                source :func:`analyze` found (a live constraint or driver evaluates over the
                baked action); ``restore()`` swaps the original action back in and unmutes
                everything to its recorded prior state. As in mayatk, ``False`` (Base Layer)
                is what lets ``delete_inputs`` act.
            delete_inputs: Remove the identified constraints/drivers outright instead of
                muting them -- mayatk's keyword and precedence: a Base Layer bake only
                (ignored with ``use_override_layer``), and ``mute_drivers`` wins over it.
                That portion of the session is recorded non-restorable, as mayatk's is; the
                removed sources are listed in :attr:`BakeResult.deleted`.
            mute_drivers: mayatk's keyword. The sources are muted whenever they are not
                removed, so here it only keeps a ``delete_inputs`` bake from removing them,
                as it does in mayatk.
            bake_blend_shapes: Analyze and bake driven/animated shape-key weights via
                ``AnimUtils.bake_blend_shapes()``. Required for Unity/FBX export when shape keys
                are driven, since ``nla.bake`` only bakes object/pose transforms.
            preserve_outside_keys: Keep keyframe_points that existed on an object's/armature's
                pre-bake action OUTSIDE the detected/baked time range (default: True). Since
                ``bake_keys`` (``nla.bake`` with ``use_current_action=False``) always produces a
                brand-new Action containing ONLY the baked range (confirmed live — nla.bake never
                touches the pre-existing Action under ``use_current_action=False``), anything
                hand-keyed outside that range on the pre-bake action would otherwise be silently
                dropped once the object swaps onto the new one; this copies each such key onto the
                matching channel (same ``data_path`` + ``array_index``) of the new baked action
                before the swap is finalized. ``False`` leaves the new action containing only the
                freshly baked range — mirrors mayatk's own ``preserve_outside_keys=False``
                semantics of discarding anything outside the bake window.
            optimize_keys: Optimization level for the baked output — the objects, and driven
                shape-key datablocks, that were actually baked — run through
                ``AnimUtils.optimize_keys()``. A key of ``AnimUtils.OPTIMIZE_LEVELS``
                (``"static"``, ``"flat"``, ``"simplify"``, ``"extremes"``); ``True`` selects the
                default level and anything falsy is OFF (default: False). An unknown level
                raises here, before the scene is touched, rather than mid-bake. Mirrors
                mayatk's ``optimize_keys`` key-for-key; see :attr:`BakeResult.optimized`
                for which objects were touched.
            restorable: Record a restore-manifest session on the ``data_internal`` carrier
                (default: True) so ``SmartBake.restore()`` can reverse the bake, even after a
                scene save/reopen.
            backup_file: Save a pre-bake ``.blend`` snapshot before any destructive edits (mirrors
                mayatk's ``EnvUtils.save_scene_backup`` precedent) — ``True`` auto-generates an
                ``"<scene>_prebake.blend"`` path in the scene's incremental-save folder
                (``<blend dir>/incrementalSave/<blend file>/``, ``ptk.Workspace.backup_dir``,
                shared with mayatk), or pass an explicit
                path string. ``None`` (default) auto-resolves to ``True`` only for a
                ``delete_inputs`` Base Layer bake (the one non-restorable path) — mayatk's
                auto-backup rule. No-op (returns ``None``, warns) if the scene has never been saved —
                there is no folder of its own to write the backup into.
        """
        self.objects = objects
        self.sample_by = sample_by
        self.use_override_layer = use_override_layer
        self.delete_inputs = delete_inputs
        self.mute_drivers = mute_drivers
        self.bake_blend_shapes = bake_blend_shapes
        self.preserve_outside_keys = preserve_outside_keys
        self.optimize_keys = optimize_keys
        # Resolve NOW, not at the call site: an unknown level is a config error and must
        # fail before the first scene mutation, not after N objects have been baked.
        # Falsy resolves to None, which is what the optimization pass tests.
        from blendertk.anim_utils._anim_utils import AnimUtils

        self._optimize_kwargs = AnimUtils.resolve_optimize_level(optimize_keys)
        self.restorable = restorable
        if backup_file is None:
            backup_file = bool(delete_inputs and not use_override_layer)
        self.backup_file = backup_file

    @property
    def _deletes_inputs(self) -> bool:
        """Whether :meth:`bake` removes the identified sources rather than muting them --
        mayatk's rule: ``delete_inputs`` on a Base Layer bake (``use_override_layer=False``),
        unless ``mute_drivers`` keeps them."""
        return bool(
            self.delete_inputs and not self.use_override_layer and not self.mute_drivers
        )

    # -------------------------------------------------------------------------
    # Analysis
    # -------------------------------------------------------------------------

    def _get_objects(self) -> List[Any]:
        """Objects to analyze, defaulting to every scene MESH/EMPTY/ARMATURE object."""
        if self.objects:
            return list(self.objects)

        import bpy
        from blendertk.node_utils.data_nodes import DataNodes

        carriers = {DataNodes.INTERNAL, DataNodes.EXPORT}
        return [
            o
            for o in bpy.context.scene.objects
            if o.type in ("MESH", "EMPTY", "ARMATURE") and o.name not in carriers
        ]

    def analyze(self) -> Dict[str, BakeAnalysis]:
        """Analyze objects to determine what needs baking.

        Returns:
            Dict mapping :attr:`BakeAnalysis.object` keys to their analysis (see
            :class:`BakeAnalysis` for the key format).
        """
        results: Dict[str, BakeAnalysis] = {}
        objects = self._get_objects()
        if not objects:
            return results

        for obj in objects:
            self._analyze_object(obj, results)

        if self.bake_blend_shapes:
            self._analyze_blend_shapes(objects, results)

        return results

    def _analyze_object(self, obj, results: Dict[str, BakeAnalysis]) -> None:
        """Analyze one object's own constraints/drivers, plus (for an ARMATURE) each pose bone's
        constraints as separate composite-keyed entries."""
        own_sources: Dict[str, List[str]] = {}
        _SmartBakeInternal._collect_constraint_sources(
            obj.constraints, "constraint", own_sources
        )

        ad = getattr(obj, "animation_data", None)
        if ad is not None:
            for fc in ad.drivers:
                if fc.mute:
                    continue
                own_sources.setdefault("driver", []).append(fc.data_path)

        if own_sources:
            results[obj.name] = BakeAnalysis(
                object=obj.name, driven_sources=own_sources
            )

        if obj.type == "ARMATURE":
            for bone in obj.pose.bones:
                bone_sources: Dict[str, List[str]] = {}
                _SmartBakeInternal._collect_constraint_sources(
                    bone.constraints, "constraint", bone_sources
                )
                if bone_sources:
                    key = f"{obj.name}:{bone.name}"
                    results[key] = BakeAnalysis(object=key, driven_sources=bone_sources)

    def _analyze_blend_shapes(
        self, objects: List[Any], results: Dict[str, BakeAnalysis]
    ) -> None:
        """Detect the shape-key weights the bake keys: each key's value a live
        driver or the animating slot's curves move (``AnimUtils._moving_key_blocks``,
        the targets ``AnimUtils.bake_blend_shapes()`` picks, reused rather than
        re-derived), so the analysis, the time range and the result name what the
        bake does. A driver on anything else, such as a slider's range, is no target.
        Unlike the constraint/driver buckets above, mute state is not checked here —
        ``bake_blend_shapes()`` destructively removes a weight's driver outright regardless of
        mute (there is no mute-and-restore path for this bucket; see ``bake_session.py``)."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        for obj in objects:
            if obj.type != "MESH":
                continue
            sk = getattr(obj.data, "shape_keys", None)
            names = list(AnimUtils._moving_key_blocks(sk).values())
            if not names:
                continue

            entry = results.get(obj.name)
            if entry is None:
                entry = BakeAnalysis(object=obj.name)
                results[obj.name] = entry
            entry.driven_sources.setdefault("blend_shape", []).extend(names)

    # -------------------------------------------------------------------------
    # Time Range Detection
    # -------------------------------------------------------------------------

    def get_time_range(
        self, analysis: Optional[Dict[str, BakeAnalysis]] = None
    ) -> Tuple[int, int]:
        """Determine the optimal bake time range from driver/constraint-target animation.

        Walks each driven source's own animation: a constraint's ``.target`` object, or a
        driver's variable targets (directly, or — for ``"blend_shape"`` — via the shape-keys
        datablock), each with the parents above it, whose animation carries it. Falls back to
        the scene's playback range when no driving animation is found.

        Parameters:
            analysis: Pre-computed analysis dict. If None, runs :func:`analyze`.

        Returns:
            Tuple of (start_frame, end_frame) as integers.
        """
        if analysis is None:
            analysis = self.analyze()

        all_frames: List[float] = []

        for key, data in analysis.items():
            obj, bone_name = _SmartBakeInternal._resolve_analysis_key(key)
            if obj is None:
                continue

            for source_type, names in data.driven_sources.items():
                if source_type in ("constraint", "ik"):
                    constraints = _SmartBakeInternal._constraints_for(obj, bone_name)
                    for name in names:
                        c = constraints.get(name)
                        target = getattr(c, "target", None) if c is not None else None
                        if target is not None:
                            all_frames.extend(
                                _SmartBakeInternal._lineage_key_frames(target)
                            )
                elif source_type == "driver":
                    ad = getattr(obj, "animation_data", None)
                    all_frames.extend(
                        _SmartBakeInternal._driver_variable_target_frames(ad, names)
                    )
                elif source_type == "blend_shape":
                    sk = (
                        getattr(obj.data, "shape_keys", None)
                        if obj.type == "MESH"
                        else None
                    )
                    all_frames.extend(
                        _SmartBakeInternal._blend_shape_source_frames(sk, names)
                    )

        if all_frames:
            return math.floor(min(all_frames)), math.ceil(max(all_frames))

        import bpy

        scene = bpy.context.scene
        return int(scene.frame_start), int(scene.frame_end)

    # -------------------------------------------------------------------------
    # Baking
    # -------------------------------------------------------------------------

    def _save_backup(self) -> Optional[str]:
        """Save a pre-bake ``.blend`` snapshot when ``self.backup_file`` is truthy, without
        disturbing the active document identity.

        Blender's ``wm.save_as_mainfile(copy=True)`` ("Save Copy") writes to *path* but leaves
        ``bpy.data.filepath`` pointing at the original file — unlike mayatk's ``EnvUtils.
        save_scene_backup``, which has to rename-save-then-rename-back since Maya's ``cmds.file``
        has no copy-only save, no restore step is needed here.

        Returns:
            The backup path, or ``None`` (backup not requested, or the scene has never been
            saved — there is no folder of its own to write it into).
        """
        if not self.backup_file:
            return None

        import bpy

        scene_path = bpy.data.filepath
        if not scene_path:
            logger.warning(
                "SmartBake: cannot save a backup — the scene has not been saved yet."
            )
            return None

        if isinstance(self.backup_file, str):
            final_path = self.backup_file
        else:
            # The scene's incremental-save folder, where mayatk's backups of a
            # scene go too (``ptk.Workspace.backup_dir``) -- never beside it.
            base, ext = os.path.splitext(os.path.basename(scene_path))
            try:
                folder = ptk.Workspace.backup_dir(scene_path, create=True)
            except OSError as e:
                logger.warning(f"SmartBake: failed to save backup: {e}")
                return None
            final_path = os.path.join(folder, f"{base}_prebake{ext or '.blend'}")

        try:
            bpy.ops.wm.save_as_mainfile(filepath=final_path, copy=True)
            return final_path
        except RuntimeError as e:
            logger.warning(f"SmartBake: failed to save backup: {e}")
            return None

    #: The bake in progress, ``(result, session)``, from its first change until
    #: :meth:`bake` returns: what :meth:`_roll_back` reverses when a phase raises
    #: (mirror of mayatk's). A stop before that changed nothing, and says nothing.
    _in_flight: Optional[Tuple[BakeResult, Optional[Dict[str, Any]]]] = None

    #: The ``progress_callback`` :meth:`bake` was given, for :meth:`_step`.
    _progress_callback: Optional[Callable[..., object]] = None

    def _step(self, done: int, total: int, text: str) -> None:
        """A checkpoint between the bake's passes (``ptk.CancelScope.report``):
        Esc, or a ``False`` from the caller's ``progress_callback``, stops it
        here, and :meth:`bake` rolls it back. ``nla.bake`` is one call, which
        no checkpoint can enter: the one after it sees an Esc held during it."""
        ptk.CancelScope.report(self._progress_callback, done, total, text)

    @CoreUtils.undoable
    def bake(
        self,
        analysis: Optional[Dict[str, BakeAnalysis]] = None,
        time_range: Optional[Tuple[int, int]] = None,
        progress_callback: Optional[Callable[..., object]] = None,
    ) -> BakeResult:
        """Bake every driven source :func:`analyze` found.

        Transactional (mirror of mayatk's): each phase records what it changes in
        the session manifest BEFORE changing it, so a phase that raises is reversed
        from that manifest (:meth:`_roll_back`) and its error re-raised -- the
        scene is handed back as the bake found it: the pre-bake Actions and their
        ``use_fake_user``, the sources' mute state, the shape-key snapshots. A
        non-restorable bake (``restorable=False``, or a ``delete_inputs`` one) records
        nothing it could reverse, so its partial state is left and named in a
        warning.

        Transform sources (``"constraint"``/``"ik"``/``"driver"``) are baked together per
        object/armature via ``AnimUtils.bake_keys(..., use_current_action=False)`` — this creates
        a brand-new Action (confirmed live: ``nla.bake`` never touches an existing Action under
        ``use_current_action=False``) while the pre-bake action, if any, is kept alive via
        ``Action.use_fake_user`` so :func:`restore` can swap it back in. Once an object's new
        action is in place, every constraint/driver :func:`analyze` identified for it is muted,
        or removed outright by a ``delete_inputs`` Base Layer bake (``use_override_layer=False``,
        without ``mute_drivers`` -- mayatk's precedence; destructive, and that portion of the
        session is recorded non-restorable, as mayatk's is). The removed sources are listed in
        :attr:`BakeResult.deleted`.

        Blend-shape (shape key) sources go through the separate
        ``AnimUtils.bake_blend_shapes()`` pass, which resamples each driven/animated key in
        place — snapshotted first so restore can reverse it, since there is no mute-and-restore
        path for shape keys (see module docstring / ``bake_session.py``): a live driver is
        snapshotted via ``bake_session.snapshot_blend_shape_driver`` (``bake_blend_shapes``
        deletes it outright), and a key already carrying its own action — no driver — has its
        existing keyframes snapshotted via ``bake_session.snapshot_blend_shape_action``, since
        ``bake_blend_shapes`` densely resamples that SAME fcurve in place with no fresh Action
        datablock to fall back on.

        A restore-manifest session (``bake_session.BakeSessionStore``) is only pushed when
        ``self.restorable`` and the bake actually changed something — a no-op analysis leaves no
        session to restore, matching mayatk's precedent.

        Parameters:
            analysis: Pre-computed analysis. If None, runs :func:`analyze`.
            time_range: Custom time range. If None, auto-detects via :func:`get_time_range`.
            progress_callback: Called ``(current, total, message)`` before each pass
                (the transforms, the shape keys, the optimize), once the transforms
                are baked, and at each frame the shape keys are sampled. Its ``False`` cancels
                the bake there, as Esc does in a panel's armed ``ptk.CancelScope``.

        Returns:
            BakeResult with ``baked``/``skipped``/``time_range``/``muted_constraints``/
            ``muted_drivers``/``session_id``/``backup_path`` populated.

        Raises:
            ptk.OperationCancelled: The callback returned ``False``, or the ambient
                scope was canceled; after the rollback.
            Whatever a phase raised, after the rollback.
        """
        self._in_flight = None
        self._progress_callback = progress_callback
        try:
            return self._bake(analysis, time_range)
        except BaseException:
            if self._in_flight is not None:
                self._roll_back(*self._in_flight)
            raise
        finally:
            self._in_flight = None
            self._progress_callback = None

    @staticmethod
    def _roll_back(result: BakeResult, session: Optional[Dict[str, Any]]) -> None:
        """Reverse a bake that raised part-way, from the manifest it had built.

        Every phase records its change before making it, so the session holds
        whatever ran, and :meth:`BakeSessionStore.restore_session` reverses it --
        including an object ``nla.bake`` gave a fresh Action before the raise:
        its entry, written ahead of the bake, names only the original, and the
        restore takes the Action the object holds now for the baked one.

        Never raises: the caller re-raises the bake's own error, which a rollback
        failure must not mask. A session it could not reverse is persisted
        instead, so ``SmartBake.restore('<id>')`` can finish it.
        """
        from blendertk.anim_utils.smart_bake.bake_session import BakeSessionStore

        if session is None or not session.get("restorable", True):
            ways = "Ctrl+Z reverts it"
            if result.backup_path:
                ways += f", or open the backup saved before it: {result.backup_path}"
            logger.warning(
                "SmartBake: the bake stopped part-way and was not rolled back -- it "
                "recorded no restorable session (restorable=False or "
                f"delete_inputs). Baked so far: {sorted(result.baked) or 'nothing'}; "
                f"{ways}."
            )
            return
        try:
            restored = BakeSessionStore.restore_session(session)
            for warning in restored.warnings:
                logger.warning(f"SmartBake rollback: {warning}")
        except Exception as error:  # noqa: BLE001 -- never masks the bake's error
            try:
                BakeSessionStore.push(session)
            except Exception as push_error:  # noqa: BLE001 -- see above
                logger.warning(
                    f"SmartBake: rolling back a failed bake failed ({error}), and "
                    f"its session could not be saved either ({push_error})."
                )
                return
            logger.warning(
                f"SmartBake: rolling back a failed bake failed ({error}); its "
                f"session is saved -- finish it with "
                f"SmartBake.restore('{session['id']}')."
            )

    def _bake(
        self,
        analysis: Optional[Dict[str, BakeAnalysis]],
        time_range: Optional[Tuple[int, int]],
    ) -> BakeResult:
        """:meth:`bake`'s phases, run under its rollback."""
        if analysis is None:
            analysis = self.analyze()
        if time_range is None:
            time_range = self.get_time_range(analysis)

        result = BakeResult(time_range=time_range)

        transform_keys = {
            key: data
            for key, data in analysis.items()
            if any(st in data.driven_sources for st in ("constraint", "ik", "driver"))
        }
        blend_shape_keys = {
            key: data
            for key, data in analysis.items()
            if "blend_shape" in data.driven_sources
        }

        if not transform_keys and not blend_shape_keys:
            for key in analysis:
                result.skip(key, "nothing to bake: no live source")
            return result

        result.backup_path = self._save_backup()

        from blendertk.anim_utils import _anim_utils
        from blendertk.anim_utils.smart_bake import bake_session

        session: Optional[Dict[str, Any]] = None
        if self.restorable:
            session = {
                "version": bake_session.BakeSessionStore.SCHEMA_VERSION,
                "id": bake_session.BakeSessionStore.new_session_id(),
                "restorable": not self._deletes_inputs,
                "time_range": list(time_range),
                "baked_objects": [],
                "muted_constraints": [],
                "muted_drivers": [],
                "blend_shape_drivers": [],
                "blend_shape_actions": [],
                "blend_shape_key_actions": [],
            }

        # ---- Phase 1: transform bake (constraints/IK/drivers) ----
        objects_to_bake = []
        seen = set()
        for key in transform_keys:
            obj, _bone = _SmartBakeInternal._resolve_analysis_key(key)
            if obj is not None and obj.name not in seen:
                seen.add(obj.name)
                objects_to_bake.append(obj)

        baked_names = set()
        baked_objects_actual: List[Any] = []
        if objects_to_bake:
            self._step(0, 4, f"Baking {len(objects_to_bake)} object(s)")
            # The first change is below: from here on a raise is reversed from
            # `session` (bake's rollback), which every phase writes BEFORE it
            # changes the scene.
            self._in_flight = (result, session)
            pre_bake_actions = {}
            pre_bake_slots = {}
            prior_fake_user = {}
            # use_fake_user before the FIRST flip, per Action: objects sharing one
            # would otherwise record the value an earlier object's flip just set,
            # and the restore (walking the records in order) left it pinned.
            unflipped: Dict[int, bool] = {}
            entries: Dict[str, Dict[str, Any]] = {}
            for obj in objects_to_bake:
                ad = getattr(obj, "animation_data", None)
                original_action = ad.action if ad is not None else None
                if original_action is not None:
                    unflipped.setdefault(
                        original_action.as_pointer(), original_action.use_fake_user
                    )
                if session is not None:
                    # Joined BEFORE this object's first mutation (the keep-alive
                    # flip below, then the fresh Action nla.bake assigns): a raise
                    # from here on finds it in the session (bake's rollback), whose
                    # restore takes the object's current Action for the baked one
                    # until ``baked_action`` is recorded. An object the bake then
                    # skips is taken back out.
                    entry = {
                        "object": bake_session.BakeSessionStore.node_ref(obj),
                        "original_action": bake_session.BakeSessionStore.node_ref(
                            original_action
                        ),
                        "transforms": bake_session.BakeSessionStore.snapshot_transforms(
                            obj
                        ),
                    }
                    if original_action is not None:
                        entry["original_action_prior_fake_user"] = unflipped[
                            original_action.as_pointer()
                        ]
                        # The slot it animated through: restore re-selects it
                        # rather than trust Blender's last-used pick.
                        entry["original_slot"] = bake_session.BakeSessionStore._slot_id(
                            ad
                        )
                    session["baked_objects"].append(entry)
                    entries[obj.name] = entry
                if original_action is not None and session is not None:
                    # The keep-alive flip exists solely so restore() can swap the
                    # original action back in — only flip it when a session will
                    # record the prior value (a non-restorable bake has no restore
                    # path, so pinning the action against orphans_purge would leak).
                    prior_fake_user[obj.name] = unflipped[original_action.as_pointer()]
                    original_action.use_fake_user = True
                pre_bake_actions[obj.name] = original_action
                pre_bake_slots[obj.name] = ad.action_slot if ad is not None else None

            _anim_utils.AnimUtils.bake_keys(
                objects_to_bake,
                frame_range=time_range,
                step=self.sample_by,
                visual_keying=True,
                # NEVER forward delete_inputs here: nla.bake's own clear_constraints wipes an
                # object's/bone's ENTIRE constraint collection unconditionally, not just the
                # ones analyze() identified — deletion of identified sources only happens in the
                # scoped per-source loop below.
                clear_constraints=False,
                use_current_action=False,
            )

            for obj in objects_to_bake:
                ad = getattr(obj, "animation_data", None)
                baked_action = ad.action if ad is not None else None
                original_action = pre_bake_actions.get(obj.name)
                entry = entries.get(obj.name)
                if baked_action is None or baked_action is original_action:
                    # Skipped: the bake produced no new action, so its session
                    # entry records nothing to reverse -- undo the keep-alive flip
                    # here and drop the entry, or the prior use_fake_user value is
                    # silently lost (and a no-op bake would leave a record).
                    if original_action is not None and obj.name in prior_fake_user:
                        original_action.use_fake_user = prior_fake_user[obj.name]
                    if entry is not None:
                        session["baked_objects"].remove(entry)
                    continue
                if entry is not None:
                    entry["baked_action"] = bake_session.BakeSessionStore.node_ref(
                        baked_action
                    )
                baked_names.add(obj.name)
                baked_objects_actual.append(obj)
                if self.preserve_outside_keys and original_action is not None:
                    _SmartBakeInternal._copy_outside_range_keys(
                        original_action,
                        pre_bake_slots.get(obj.name),
                        baked_action,
                        ad.action_slot,
                        time_range,
                    )

        # ---- Mute (or delete) every identified constraint/IK/driver source ----
        # A live source evaluates over the baked action, so each one is muted (recorded, and
        # unmuted by restore) unless a delete_inputs Base Layer bake removes it.
        delete = self._deletes_inputs
        muted_constraints: List[str] = []
        muted_drivers: List[str] = []
        for key, data in transform_keys.items():
            obj, bone_name = _SmartBakeInternal._resolve_analysis_key(key)
            if obj is None or obj.name not in baked_names:
                continue

            constraint_names = list(data.driven_sources.get("constraint", [])) + list(
                data.driven_sources.get("ik", [])
            )
            if constraint_names:
                constraints = _SmartBakeInternal._constraints_for(obj, bone_name)
                for name in constraint_names:
                    c = constraints.get(name)
                    if c is None:
                        continue
                    if delete:
                        constraints.remove(c)
                        result.deleted.append(name)
                        continue
                    if session is not None:
                        session["muted_constraints"].append(
                            {
                                "ref": bake_session.BakeSessionStore.constraint_ref(
                                    obj, c, bone=bone_name
                                ),
                                "prior_mute": c.mute,
                            }
                        )
                    c.mute = True
                    muted_constraints.append(name)

            driver_paths = data.driven_sources.get("driver", [])
            if driver_paths:
                ad = getattr(obj, "animation_data", None)
                if ad is not None:
                    for fc in list(ad.drivers):
                        path = fc.data_path  # read first: a removed fcurve is gone
                        if path not in driver_paths:
                            continue
                        if delete:
                            ad.drivers.remove(fc)
                            result.deleted.append(path)
                            continue
                        if session is not None:
                            session["muted_drivers"].append(
                                {
                                    "ref": bake_session.BakeSessionStore.driver_ref(
                                        obj, fc
                                    ),
                                    "prior_mute": fc.mute,
                                }
                            )
                        fc.mute = True
                        muted_drivers.append(path)

            result.baked[key] = constraint_names + list(driver_paths)
            result.object_time_ranges[key] = tuple(time_range)

        if objects_to_bake:
            # nla.bake is one call, which no checkpoint can enter: this one,
            # after it and its sources' mute, sees an Esc held during it.
            self._step(1, 4, f"Baked {len(baked_names)} object(s)")

        # ---- Phase 2: blend-shape bake (sample, snapshot, then write) ----
        baked_bs_objects: List[Any] = []
        if blend_shape_keys and self.bake_blend_shapes:
            self._step(2, 4, "Baking shape keys")
            bs_objects = []
            seen_bs = set()
            for key in blend_shape_keys:
                obj, _bone = _SmartBakeInternal._resolve_analysis_key(key)
                if obj is not None and obj.name not in seen_bs:
                    seen_bs.add(obj.name)
                    bs_objects.append(obj)

            # Sampled first: it changes nothing, so a stop there (each frame is a
            # checkpoint) has nothing to reverse, and the snapshots below are
            # only ever of a change about to be made.
            targets, samples = _anim_utils.AnimUtils._sample_blend_shapes(
                bs_objects, time_range, self.sample_by, self._progress_callback
            )
            self._in_flight = (result, session)
            if session is not None:
                for obj, sk in targets:
                    ad = sk.animation_data
                    # The weights the write keys and takes the drivers off:
                    # only those are recorded, so restore rebuilds nothing else.
                    moving = set(
                        _anim_utils.AnimUtils._moving_key_blocks(sk).values()
                    )
                    # What the Key's animation_data holds before the bake keys
                    # its driven weights: the Action (none, for a driver-only
                    # Key -- the bake then creates one), its slot, and its
                    # fcurves, so restore puts exactly that back.
                    session["blend_shape_key_actions"].append(
                        bake_session.BakeSessionStore._snapshot_key_action(obj, ad)
                    )
                    # Independent ifs, NOT if/elif — a datablock can carry drivers AND
                    # an action at once (drivers on some keys, hand-keys on others),
                    # and bake_blend_shapes() touches both, so restore needs BOTH
                    # snapshots to rebuild the pre-bake state.
                    if ad.drivers:
                        for fc in list(ad.drivers):
                            if fc.data_path not in moving:
                                continue
                            key_block = _SmartBakeInternal._shape_key_block_for_fcurve(
                                sk, fc
                            )
                            if key_block is not None:
                                session["blend_shape_drivers"].append(
                                    bake_session.BakeSessionStore.snapshot_blend_shape_driver(
                                        obj, key_block, fc
                                    )
                                )
                    if ad.action is not None:
                        # This key's weight is animated by its OWN action, which
                        # bake_blend_shapes() resamples densely IN PLACE (same fcurve, no
                        # fresh Action datablock the way the transform bake gets one). The
                        # only way back is recording every existing key so restore can
                        # clear the dense resample and rebuild the originals.
                        for fc in _anim_utils.AnimUtils._slot_fcurves(ad.action):
                            if fc.data_path not in moving:
                                continue
                            key_block = _SmartBakeInternal._shape_key_block_for_fcurve(
                                sk, fc
                            )
                            if key_block is not None:
                                session["blend_shape_actions"].append(
                                    bake_session.BakeSessionStore.snapshot_blend_shape_action(
                                        obj, key_block, fc
                                    )
                                )

            baked_bs_objects = _anim_utils.AnimUtils._write_blend_shapes(
                targets, samples
            )
            if session is not None:
                for entry, (_, sk) in zip(session["blend_shape_key_actions"], targets):
                    # Keyed into the Key's own Action, else into one the bake made.
                    entry["baked_action"] = None if entry["action"] else bake_session.BakeSessionStore.node_ref(
                        getattr(sk.animation_data, "action", None)
                    )
            for obj in baked_bs_objects:
                data = blend_shape_keys.get(obj.name)
                names = data.driven_sources.get("blend_shape", []) if data else []
                result.baked.setdefault(obj.name, [])
                result.baked[obj.name].extend(names)
                result.object_time_ranges[obj.name] = tuple(time_range)

        # ---- Optimize keys on everything actually baked (transform + blend-shape) ----
        if self._optimize_kwargs and result.baked:
            optimize_targets: List[Any] = []
            optimized_names: List[str] = []
            for obj in baked_objects_actual:
                optimize_targets.append(obj)
                optimized_names.append(obj.name)
            for obj in baked_bs_objects:
                sk = getattr(obj.data, "shape_keys", None)
                if sk is not None:
                    optimize_targets.append(sk)
                    if obj.name not in optimized_names:
                        optimized_names.append(obj.name)
            if optimize_targets:
                self._step(3, 4, "Optimizing the baked keys")
                _anim_utils.AnimUtils.optimize_keys(
                    optimize_targets, **self._optimize_kwargs
                )
                result.optimized = sorted(optimized_names)

        result.muted_constraints = muted_constraints
        result.muted_drivers = muted_drivers

        for key, data in analysis.items():
            if key not in result.baked:
                result.skip(
                    key,
                    "its bake keyed nothing"
                    if data.requires_bake
                    else "nothing to bake: no live source",
                )

        if session is not None and result.baked:
            bake_session.BakeSessionStore.push(session)
            result.session_id = session["id"]
            result.restorable = bool(session["restorable"])

        return result

    def execute(
        self, progress_callback: Optional[Callable[..., object]] = None
    ) -> BakeResult:
        """High-level entry point: :func:`analyze` then :func:`bake` in one call
        (*progress_callback*: see :func:`bake`)."""
        analysis = self.analyze()
        return self.bake(analysis, progress_callback=progress_callback)

    # -------------------------------------------------------------------------
    # Restore
    # -------------------------------------------------------------------------

    @classmethod
    def list_sessions(cls) -> List[str]:
        """Ids of restorable bake sessions recorded on this scene's ``data_internal`` carrier,
        oldest first; none without a Blender runtime (a Qt-only load of the Smart Bake panel,
        whose Unbake button reads this as it opens)."""
        try:
            import bpy  # noqa: F401
        except ImportError:
            return []
        from blendertk.anim_utils.smart_bake.bake_session import BakeSessionStore

        return BakeSessionStore.list_ids()

    @classmethod
    @CoreUtils.undoable
    def restore(cls, session_id: Optional[str] = None) -> "RestoreResult":
        """Reverse a bake session recorded by ``bake(restorable=True)``.

        Restores from the manifest persisted on the ``data_internal`` carrier, so this works in a
        later Blender session after a scene save/reopen: swaps each baked object's action back
        (deleting the baked Action datablock, unless a person renamed or uses it), unmutes
        constraints/drivers to their recorded prior state, and best-effort rebuilds any blend-shape
        driver ``bake_blend_shapes()`` removed. An object whose own action was deleted since keeps
        its bake.

        Parameters:
            session_id: Session to restore. None (default) restores the most recent (LIFO) of this
                scene. An older one is refused, nothing changed, while a later bake of one of its
                objects stands: that is restored first; and any is while one plays a strip in Tweak
                Mode, which has to be left first. So is one of another scene, such as the one this is a
                full or an appended copy of: it is restored where it was made, or in a linked copy,
                which has its very objects. The session is removed from the manifest only AFTER the restore pass
                completes — an unexpected failure mid-restore leaves it in place, retryable.

        Returns:
            RestoreResult with the success flag (``False``: not found, refused, not
            restorable, or nothing left to restore), per-category restore lists, and warnings.
        """
        from blendertk.anim_utils.smart_bake.bake_session import (
            BakeSessionStore,
            RestoreResult,
        )

        session = BakeSessionStore.peek(session_id) if session_id else BakeSessionStore.last_here()
        elsewhere = BakeSessionStore.elsewhere(session) if session and session.get("restorable", True) else None
        since = BakeSessionStore.baked_since(session) if session else None
        tweaked = BakeSessionStore.tweaked(session) if session else None
        if session is None or elsewhere or since or tweaked:
            result = RestoreResult(session_id=session_id)
            if elsewhere:
                msg = (
                    f"Bake session '{session.get('id')}' was not restored, nothing is changed: what it baked is "
                    f"in another scene, and in a copy of that one the bake stays as keys. Restore it in {elsewhere}."
                )
            elif since:
                msg = (
                    f"Bake session '{session_id}' was not restored, nothing is changed: '{since[1]}' "
                    f"was baked again in session '{since[0]}'. Restore that one first."
                )
            elif tweaked:
                msg = (
                    f"Bake session '{session.get('id')}' was not restored, nothing is changed: '{tweaked}' "
                    f"is in Tweak Mode. Leave it (Tab in the Nonlinear Animation editor), then restore."
                )
            elif session_id is None:
                msg = "No bake session found to restore."
            else:
                msg = f"Bake session '{session_id}' not found."
            result.warnings.append(msg)
            logger.warning(f"SmartBake: {msg}")
            return result

        result = BakeSessionStore.restore_session(session)
        # Pop only after the restore pass completes — an unexpected failure mid-restore leaves
        # the session in place so it can be retried.
        BakeSessionStore.pop(session.get("id"))
        for warning in result.warnings:
            logger.warning(f"SmartBake restore: {warning}")
        return result

    @classmethod
    @contextmanager
    def session(cls, **kwargs):
        """Context manager: bake on enter, restore on exit.

        The scene returns to its pre-bake state even if the body raises — made for export
        workflows::

            with SmartBake.session(objects=meshes) as result:
                export_fbx(...)
            # actions swapped back, constraints/drivers unmuted

        Parameters:
            **kwargs: Forwarded to ``SmartBake.__init__`` (``restorable`` is forced True — the
                exit restore depends on the manifest).

        Yields:
            BakeResult from the enter-time bake.
        """
        kwargs["restorable"] = True
        result = cls(**kwargs).execute()
        try:
            yield result
        finally:
            if result.session_id:
                cls.restore(result.session_id)

    @classmethod
    def run(cls, **kwargs) -> BakeResult:
        """Quick entry point for a one-shot bake: ``cls(**kwargs).execute()``.

        Example:
            >>> result = SmartBake.run()
            >>> result = SmartBake.run(
            ...     objects=[cube], use_override_layer=False, delete_inputs=True
            ... )
            >>> if result.success:
            ...     print(f"Baked {result.baked_count} objects")
        """
        return cls(**kwargs).execute()


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
