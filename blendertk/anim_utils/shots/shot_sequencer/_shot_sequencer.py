# !/usr/bin/python
# coding=utf-8
"""Blender shot sequencer engine — ripple editing + key motion over the shared planner.

Mirror of mayatk's ``ShotSequencer`` (name + behavior): manual definition,
auto-detection, per-object segment collection, the unified anim+audio
*sequence* model (``collect_shot_sequences`` / ``move_sequences_to_shot``),
fit/trim/extend, per-object key motion, ripple editing, reorder, respace,
gap application and serialization.  Every collision-safe multi-shot plan is
built by the pure pythontk planner (``shot_plan``) and committed by
``ShotApply.apply``; this class injects the two Blender writer strategies
(:meth:`_move_keys` for fcurve keys, :meth:`_shift_audio_envelope` for VSE
sound strips) and supplies the scene measures the planner cannot.

DCC swaps versus the Maya original (by design, not gaps):
    * **Keys move in place.** Maya needs ``keyframe option='over'`` and a
      tangent-preserving cut-and-recreate fallback; writing
      ``keyframe_point.co[0]`` has no neighbour clamp and the point's
      interpolation/handles travel with it, so :meth:`_commit_curve_move` /
      :meth:`recreate_curve_keys` collapse to one direct move.
    * **Audio = VSE sound strips.** Maya's keyed carrier tracks become strips
      (``AudioUtils.shift_clips_in_range``); a strip's position *is* its keyed
      state, so there is no batch/compositor re-sync to wrap.
    * **Gap holds** set the last key before each inter-shot gap to
      ``interpolation="CONSTANT"`` (Maya: ``step`` out-tangent).  Both are
      claimed in the shared edit ledger so they can be RELEASED again; an
      fcurve has no node name, so a claim is keyed by the curve's identity,
      ``"<action>|<slot handle>|<data_path>|<array_index>"`` (:meth:`_fc_key`).
    * **Reorder** goes through the pure ``plan_reorder`` + park/land apply
      (Maya hand-rolls the park loop; same result).
    * **Renames, not DAG paths, are reconciled.**  Blender object names are
      flat and unique, so there is no path to re-resolve -- but a rename
      leaves the store naming an object that is gone (members; ledger claims
      name the action), which :meth:`reconcile_all_shots` follows through
      ``ShotStore.follow_renames``.
    * **Undo pairing by serial, not by name.** mayatk tags each boundary
      restore point with the undo chunk its edit landed under and checks that
      name before an undo consumes the point.  Blender's undo exposes no step
      names, so ``ShotStore.scene_edit``'s host step
      (``BlenderShotsHost.undo_step``) stamps a scene serial inside the step
      and tags the point with it; memfile undo winds the serial with the
      steps, which is how the undo/redo handlers tell our step from any other
      (``BlenderShotsHost.step_crossed``, asked by
      ``ShotStore._native_step_crossed``).  A no-op edit cancels its step
      (``scene_edit``'s handle), the twin of Maya discarding an empty chunk.
"""

import bisect
import logging
import math
from typing import Any, Callable, Dict, List, Optional, Tuple

from pythontk import KeyCurve, ShotPlanner, ShotStore
from pythontk import ShotSequencer as _ShotSequencerCore
from pythontk.core_utils.engines.shots.shot_apply import ShotApply

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.shots._shots import BlenderShotsHost

_log = logging.getLogger(__name__)

_EPS = 1.0e-6
_SLOP = 1.0e-3  # matches mayatk's _ENVELOPE_SLOP so the window semantics agree
# ``AudioUtils.shift_clips_in_range`` inflates its window by ±1e-3; move the
# envelope's bound past that so a strip exactly on a shot boundary is never
# claimed by two envelopes (mirror of mayatk's margin).
_AUDIO_UPPER_MARGIN = 3.0e-3
# Two poses count as the same pose below this.  Used only to decide whether
# samples converging on one frame can merge losslessly or must be refused
# (mirror of mayatk's _POSE_TOL).
_POSE_TOL = 1.0e-4

# Interpolations whose segment between two equal-valued keys is constant no
# matter where the handles sit -- CONSTANT holds its value, LINEAR draws a
# straight line between the two and ignores handles entirely.  Blender's twin
# of mayatk's _STEP_TANGENTS, one entry wider for that reason: over there a
# linear plateau reports zero tangent angles and passes the angle test.
_FLAT_SPAN_INTERPOLATIONS = ("CONSTANT", "LINEAR")

# Handle types Blender re-computes on every ``fcurve.update()`` -- the twin of
# mayatk's derived tangents. Under the default auto smoothing (``CONT_ACCEL``)
# a run of keys auto on BOTH sides is solved together, so a new neighbour
# reshapes the whole run; a key that is not auto on both sides ends one.
_DERIVED_HANDLES = ("AUTO", "AUTO_CLAMPED")

# Every handle type a neighbour moving re-computes: the auto ones and VECTOR,
# which points at its neighbors.  What a freeze or a hold puts back.
_NEIGHBOUR_HANDLES = _DERIVED_HANDLES + ("VECTOR",)

# Handle types whose position Blender keeps as authored (VECTOR is re-derived
# from the neighbors on every update, like an auto handle).
_POSITIONED_HANDLES = ("FREE", "ALIGNED")

# Blender holds no two keys of an fcurve closer than this (frames): an insert
# within it REPLACES the key there -- writing the new value onto it, at ITS
# time -- and ``FCurve.update()`` merges two that close into one (measured on
# 5.1).  A key that near a frame is, to Blender, on it.
_KEY_MERGE = 0.01

# A handle offset that moved by less than this (frames / value units) did not
# really move: freezing it would only convert its type.
_HANDLE_MOVED_TOL = 1.0e-4


class _ShotSequencerInternal(object):
    """Internal helpers for ShotSequencer."""

    @staticmethod
    def _scene():
        try:
            import bpy
        except ImportError:
            return None
        return bpy.context.scene

    @staticmethod
    def _object(name: str):
        try:
            import bpy
        except ImportError:
            return None
        return bpy.data.objects.get(name)

    @staticmethod
    def _transform_fcurves(obj):
        return [
            fc
            for fc in AnimUtils.get_fcurves(obj)
            if BlenderShotsHost.is_transform_path(fc.data_path)
        ]

    @staticmethod
    def _curve_moves_in(
        fc, start, end, value_tolerance: float = 1e-4, evaluated: bool = False
    ) -> bool:
        """True when *fc* has keys inside ``[start, end]`` whose values vary by
        more than *value_tolerance* -- mayatk's ``Detection.curve_moves_in``:
        a key is not animation, a change of value is.  *evaluated* also reads
        the curve at the window's two ends (one key inside still required)."""
        times, values = AnimUtils.key_arrays(fc)
        i0, i1 = AnimUtils.window_indices(times, start - _EPS, end + _EPS)
        if i1 - i0 < (1 if evaluated else 2):
            return False
        window = list(values[i0:i1])
        if evaluated:
            window += [fc.evaluate(start), fc.evaluate(end)]
        return (max(window) - min(window)) > value_tolerance

    @staticmethod
    def _has_motion(
        obj, start, end, value_tolerance: float = 1e-4, evaluated: bool = False
    ) -> bool:
        """True when any transform channel of *obj* varies by > *value_tolerance* in ``[start, end]``."""
        return any(
            _ShotSequencerInternal._curve_moves_in(
                fc, start, end, value_tolerance, evaluated=evaluated
            )
            for fc in _ShotSequencerInternal._transform_fcurves(obj)
        )

    @staticmethod
    def _fc_key(obj_name: str, fc) -> str:
        """Stable ledger key for fcurve *fc* of object *obj_name*.

        Maya claims are keyed by animCurve NODE name; a Blender fcurve is not
        a node and has no name, so its identity stands in: the action and
        slot animating the object, plus the channel
        (``BlenderShotsHost.curve_key``) -- one key per curve, however many
        linked duplicates play it.  A rename of the action (or of a bone,
        which rewrites the path) is followed by re-keying the claims
        (``ShotStore.follow_renames``).
        """
        return BlenderShotsHost.curve_key(obj_name, fc.data_path, fc.array_index)

    @staticmethod
    def _fcurve_for_key(key: str):
        """Resolve a :meth:`_fc_key` back to a live fcurve, or ``None``."""
        return BlenderShotsHost.fcurve_for_key(key)

    @staticmethod
    def _key_index_at(fc, t: float, eps: float = _SLOP):
        """Index of *fc*'s keyframe point within *eps* of *t*, else ``None``."""
        times = AnimUtils.key_times(fc)
        i0, i1 = AnimUtils.window_indices(times, t - eps, t + eps)
        if i1 <= i0:
            return None
        return i0

    @staticmethod
    def _retime_fcurve(
        fc,
        lo,
        hi,
        old_start,
        old_end,
        new_start,
        new_end,
        ledger=None,
        key=None,
        hold=(),
    ) -> int:
        """``AnimUtils.remap_keys_in_window`` that carries the edit ledger along.

        A retime moves keys the shot system claims -- a pin on a bound, the
        seam key a gap hold made CONSTANT -- and each claim has to move with
        its key, or the next reconcile releases it and the sample reads as the
        animator's from then on (mirror of mayatk's
        ``_ShotApplyInternal._claims_follow``).  The keys in ``[lo, hi]`` are
        read BEFORE the remap and their claims remapped after it: claims
        travel by the keys moved -- the movers' rule, ``ledger.remap`` --
        never by the window.  An unclaimed curve, or no *ledger*, costs
        nothing.  A key on a time of *hold* is not moved, so neither is its
        claim.

        Returns the number of keys remapped.
        """
        moved = []
        if ledger is not None and key is not None and key in ledger.curves:
            moved = [
                t
                for t in AnimUtils.key_times(fc)
                if lo <= t <= hi and not any(abs(t - h) <= _SLOP for h in hold)
            ]
        n = AnimUtils.remap_keys_in_window(
            fc, lo, hi, old_start, old_end, new_start, new_end, hold=hold
        )
        if n and moved:
            scale = (new_end - new_start) / (old_end - old_start)
            ledger.remap(
                key, [(t, new_start + (t - old_start) * scale) for t in sorted(moved)]
            )
        return n

    @staticmethod
    def _has_keys(obj, start, end) -> bool:
        """True when any transform channel of *obj* carries a key in the range."""
        for fc in _ShotSequencerInternal._transform_fcurves(obj):
            times = AnimUtils.key_times(fc)
            i0, i1 = AnimUtils.window_indices(times, start - _EPS, end + _EPS)
            if i1 > i0:
                return True
        return False


# The helper base goes FIRST: listed after pythontk's class, anything it defines
# under a hook name is shadowed by the no-op default (test_shot_sequencer_hooks.py).
class ShotSequencer(_ShotSequencerInternal, _ShotSequencerCore):
    """Manages a :class:`ShotStore` and provides ripple editing and
    keyframe manipulation on top of it.

    The timeline operations themselves are the DCC-free
    :class:`pythontk.ShotSequencer` orchestration, shared with mayatk; this
    class supplies the Blender scene I/O it reaches through hooks (fcurve key
    movers, VSE strips, gap holds, the boundary-sample ledger, content scans).

    Parameters:
        shots: Initial shot list (creates an internal store).
        store: Existing store to wrap.  Takes precedence over *shots*.
    """

    #: The Blender store: scene persistence plus the Blender acquisition hooks.
    STORE_CLASS = ShotStore

    def __init__(self, shots=None, store=None):
        if store is None and isinstance(shots, ShotStore):
            # ``ShotSequencer(store)`` — the positional form the Blender tests
            # and earlier callers use; mayatk's signature is (shots, store).
            shots, store = None, shots
        super().__init__(shots, store)

    # ---- scene hooks (the pythontk ShotSequencer contract) ----------------

    def _scene_available(self) -> bool:
        """A Blender scene is reachable (``bpy`` importable); else bounds only."""
        return _ShotSequencerInternal._scene() is not None

    def _curve_for_key(self, key: str):
        """The live fcurve a ledger key names (:meth:`_fcurve_for_key`); without
        a scene nothing is known gone, so the key stands."""
        return self._fcurve_for_key(key) if self._scene_available() else key

    def _keyed_curves(self, objects) -> list:
        """``(ledger key, fcurve)`` of *objects*, linked duplicates' shared
        ones once (:meth:`_named_fcurves`)."""
        return [
            (self._fc_key(name, fc), fc)
            for name, fc in self._named_fcurves(sorted(objects or ()))
        ]

    def _object_curves(self, obj: str, attr: Optional[str] = None) -> list:
        """:meth:`_fcurves_of`, each beside its ledger key."""
        return [(self._fc_key(obj, fc), fc) for fc in self._fcurves_of(obj, attr)]

    def _content_curves(self, obj: str) -> list:
        """*obj*'s transform channels, each beside its ledger key."""
        o = self._object(obj)
        curves = [] if o is None else self._transform_fcurves(o)
        return [(self._fc_key(obj, fc), fc) for fc in curves]

    @staticmethod
    def _curve_label(key: str, fc) -> str:
        """``<action>.<data path>``: the ledger's key names a slot by number."""
        return f"{getattr(fc.id_data, 'name', '?')}.{fc.data_path}"

    def _object_key_times(self, obj: str, window=None) -> List[float]:
        return sorted(
            {
                round(t, 6)
                for fc in self._fcurves_of(obj, None)
                for t in self._key_times(fc, window)
            }
        )

    @staticmethod
    def _points_in(fc, lo: float, hi: float) -> list:
        """*fc*'s keyframe points inside ``[lo, hi]``, those alone read: a baked
        curve holds thousands."""
        points = fc.keyframe_points
        first = bisect.bisect_left(points, lo, key=lambda k: k.co.x)
        last = bisect.bisect_right(points, hi, key=lambda k: k.co.x)
        return [points[i] for i in range(first, last)]

    @classmethod
    def _key_times(cls, fc, window=None) -> List[float]:
        if window is None:
            return AnimUtils.key_times(fc)
        return [kp.co.x for kp in cls._points_in(fc, *window)]

    @classmethod
    def _key_values(cls, fc, lo: float, hi: float) -> List[float]:
        return [kp.co.y for kp in cls._points_in(fc, lo, hi)]

    @classmethod
    def _key_shapes(cls, fc, lo: float, hi: float) -> List[Tuple[bool, str, str]]:
        """A half is level by where its handle sits, whatever its type; an AUTO
        / AUTO_CLAMPED handle is Blender's derived tangent."""

        def half(kp, side: str) -> str:
            if abs(getattr(kp, side)[1] - kp.co[1]) <= _POSE_TOL:
                return "level"
            derived = getattr(kp, f"{side}_type") in _DERIVED_HANDLES
            return "derived" if derived else "set"

        return [
            (
                kp.interpolation in _FLAT_SPAN_INTERPOLATIONS,
                half(kp, "handle_left"),
                half(kp, "handle_right"),
            )
            for kp in cls._points_in(fc, lo, hi)
        ]

    @staticmethod
    def _holds_past(fc, last: bool) -> bool:
        """CONSTANT extrapolation: one setting for both sides."""
        return fc.extrapolation == "CONSTANT"

    @staticmethod
    def _repeats_keys(fc) -> bool:
        """A Cycles modifier that is on and cycles on a side: the one modifier
        that plays the keys again."""
        return any(
            m.type == "CYCLES"
            and not m.mute
            and (m.mode_before != "NONE" or m.mode_after != "NONE")
            for m in fc.modifiers
        )

    @staticmethod
    def _plays(fc, frames: List[float]) -> List[float]:
        return [float(fc.evaluate(t)) for t in frames]

    @staticmethod
    def _open_curves(curves) -> list:
        """Not one whose action is linked from another file: Blender moves no
        key of it, and the next load takes back whatever else was written there."""
        return [fc for fc in curves if fc.id_data.is_editable]

    @staticmethod
    def _cut_keys(fc, lo: float, hi: float) -> bool:
        if ShotSequencer._keeps_keys(fc):
            return False
        times = AnimUtils.key_times(fc)
        i0, i1 = AnimUtils.window_indices(times, lo, hi)
        cut = False
        for i in range(i1 - 1, i0 - 1, -1):
            try:
                fc.keyframe_points.remove(fc.keyframe_points[i])
                cut = True
            except (RuntimeError, TypeError):
                break  # locked or library-linked curve -- leave it as it was
        if cut:
            fc.update()
        return cut

    def _copy_keys(self, key: str, fc, times: list, delta: float) -> int:
        """Whole records (:attr:`_COPIED_KEY_PROPS`: value, both handles and
        their types, interpolation, easing, key type)."""
        wanted = set(times)
        records = [
            self._key_record(kp) for kp in fc.keyframe_points if kp.co[0] in wanted
        ]
        self._clear_destination(fc, times, delta, ledger=self.ledger, ledger_key=key)
        for rec in records:
            kp = self._insert_in_place(fc, rec["co"][0] + delta, rec["co"][1])
            self._write_record(kp, rec, delta)
        fc.update()
        return len(records)

    @classmethod
    def _write_record(cls, kp, rec: dict, delta: float = 0.0) -> None:
        """Give *kp* what *rec* (:meth:`_key_record`) read, *delta* frames on."""
        for name in cls._COPIED_KEY_PROPS[3:]:
            setattr(kp, name, rec[name])
        # Types before positions: a positioned (FREE / ALIGNED) handle
        # keeps what is written to it, a derived one re-derives.
        for side in cls._COPIED_KEY_PROPS[:3]:
            setattr(kp, side, (rec[side][0] + delta, rec[side][1]))

    def _remember_keys(self, fc, _beside):
        """Every key's: one put in frees the curve's derived handles first."""
        props = self._COPIED_KEY_PROPS
        was = {name: AnimUtils._key_array(fc, name) for name in props}

        def as_it_was() -> None:
            times = AnimUtils.key_times(fc)
            at = [self._nearest_index(times, t, _KEY_MERGE) for t in was["co"][:, 0]]
            there = [i for i, j in enumerate(at) if j is not None]
            for name in props:
                now = AnimUtils._key_array(fc, name)
                now[[at[i] for i in there]] = was[name][there]
                fc.keyframe_points.foreach_set(name, now.ravel())
            fc.update()

        return as_it_was

    def _insert_pins(self, wanted) -> Tuple[List[Tuple[str, float]], int]:
        """The respace pin's writer (:meth:`_insert_shape_keys`), called only
        for a curve with a frame it can pin (:meth:`_pinnable`): it freezes the
        curve's derived handles first, which a curve already pinned must not
        pay on every edit.  A key within Blender's merge distance of a frame is
        put ON it, as the respace pin does (BTK-SHOTS-7).  An eased segment
        cannot be split: it is keyed, and each part takes the ease that plays
        nearest it (:meth:`_keep_ease`)."""
        inserted: List[Tuple[str, float]] = []
        moved = 0
        for key, fc, frames in wanted:
            poses, parts = self._ease_parts(fc, AnimUtils.key_times(fc), frames)
            for frame, value in poses.items():  # an ease is keyed, not split
                times = AnimUtils.key_times(fc)
                if self._key_held_pose(fc, frame, None, times, None, value):
                    inserted.append((key, frame))
            for part in parts:
                self._keep_ease(fc, *part)
            frames = [t for t in frames if self._pinnable(fc, t)]
            if not frames:
                continue
            before = AnimUtils.key_times(fc)
            new = self._insert_shape_keys(
                fc, frames, ledger=self.ledger, ledger_key=key
            )
            inserted.extend((key, t) for t in new)
            if not new and AnimUtils.key_times(fc) != before:
                moved += 1
        return inserted, moved

    def _motion_segments(
        self, nodes, shot, ignore, motion_rate, ignore_holds
    ) -> List[Dict[str, Any]]:
        """:class:`~blendertk.SegmentKeys`, the port of Maya's."""
        from blendertk.anim_utils.segment_keys import SegmentKeys

        return SegmentKeys.collect_segments(
            nodes,
            split_static=True,
            ignore=ignore,
            time_range=(shot.start, shot.end),
            ignore_holds=ignore_holds,
            ignore_visibility_holds=True,
            motion_only=True,
            motion_rate=motion_rate,
        )

    def _audio_events(self) -> dict:
        """The VSE sound strips."""
        from blendertk.audio_utils._audio_utils import AudioUtils

        return AudioUtils.read_all_events()

    def _is_gap_hold(self, fc, t: float, claim) -> bool:
        """Still ``CONSTANT``, on the key the claim describes (by value and
        left handle; a format-1 claim by its easing)."""
        kp = self._key_at(fc, t)
        return kp.interpolation == "CONSTANT" and self.ledger.is_same_key(
            claim, kp.easing, kp.co[1], in_half=self._handle_snapshot(kp)[2]
        )

    def _take_back_hold(self, fc, t: float, claim) -> None:
        """The interpolation as it was, and derived handles free to derive
        again: no longer a seam, nothing holds them (format 2, maintainer
        2026-10-11)."""
        kp = self._key_at(fc, t)
        kp.interpolation = self._own_interpolation(claim[1])
        held = str(claim[0]).split("|")
        if claim.in_half is not None and len(held) == 2:
            if any(kind in _NEIGHBOUR_HANDLES for kind in held):
                kp.handle_left_type, kp.handle_right_type = held
        fc.update()

    def _move_audio_sequence(self, seq: Dict[str, Any], delta: float) -> None:
        """Shift one VSE sound strip (a strip's position IS its keyed state)."""
        from blendertk.audio_utils._audio_utils import AudioUtils

        AudioUtils.shift_clips_in_range(
            seq["start"], seq["end"], delta, names=[seq["obj"]]
        )

    def _curves_keyed_in(self, objects, window) -> list:
        """``(object, times, plays)`` for each fcurve of *objects* the animator
        keyed inside *window*: those key times, and the value it plays at a
        frame (mirror of mayatk's)."""
        if _ShotSequencerInternal._scene() is None:
            return []
        out = []
        for name, fc in self._named_fcurves(sorted(objects or ())):
            times = self._animator_key_times(self._fc_key(name, fc), fc, window)
            if times:
                out.append((name, times, fc.evaluate))
        return out

    # ---- Blender-specific behavior (differs from mayatk; kept deliberately) --

    def split_shot(
        self,
        shot_id: int,
        at_frame: float,
        name: Optional[str] = None,
        gap: float = 0.0,
    ):
        """Cut a shot in two at *at_frame*, leaving its content where it is.

        The shared orchestration (:meth:`pythontk.ShotSequencer.split_shot`)
        with one Blender difference in validation order: an explicit *name*
        the store refuses is reported BEFORE the frame check, and a generated
        tail name is not re-validated (mayatk checks the tail name, explicit
        or generated, after the frame check).  Either way nothing is trimmed
        before a refusal.

        Raises:
            ValueError: If *shot_id* does not exist, *at_frame* is not
                strictly inside it, or the store refuses *name*.
        """
        shot = self.shot_by_id(shot_id)
        if shot is None:
            raise ValueError(f"No shot with id {shot_id}")
        error = self.store.name_error(name) if name else None
        if error:
            raise ValueError(error)
        at = self.store.snap(float(at_frame))
        if not (shot.start + _EPS < at < shot.end - _EPS):
            raise ValueError(
                f"Split frame {at:g} is not inside {shot.name} "
                f"[{shot.start:g}-{shot.end:g}]"
            )
        tail_name = name or self._tail_name(shot)  # its family's next (pythontk)
        return self._split_at(shot, at, tail_name, shot.end, gap)

    # ---- helpers ---------------------------------------------------------

    @staticmethod
    def _find_keyed_transforms(
        start,
        end,
        value_tolerance: float = 1e-4,
        require_motion: bool = True,
        evaluated: bool = False,
    ) -> List[str]:
        """Names of transforms that MOVE in ``[start, end]``.

        Only content channels count (``is_transform_path``: the transform
        channels and the render-effect properties) — any other custom
        property is ignored so marker objects don't register as scene content.

        Membership needs motion: a transform channel whose values vary by
        more than *value_tolerance* inside the range.  Keys alone are not
        content -- a baked rig carries a key on every frame of every shot and
        holds still through most of them (mayatk measured 531 of 603
        memberships on a production assembly as flat-keyed proxy joints).
        Discovery used to accept any key in range so a hold-only object would
        not be stranded when its shot moved; the movers now carry the whole
        keyed content of an envelope whatever the list says
        (:meth:`_content_objects`), so that guarantee no longer needs the
        list.  ``require_motion=False`` is the old rule, on request.
        *evaluated* reads each curve at the range's ends too (the frames a
        bound hands over; see mayatk's ``Detection.curve_moves_in``).
        """
        scene = _ShotSequencerInternal._scene()
        if scene is None:
            return []
        result: List[str] = []
        for obj in scene.objects:
            if require_motion:
                hit = _ShotSequencerInternal._has_motion(
                    obj, start, end, value_tolerance, evaluated=evaluated
                )
            else:
                hit = _ShotSequencerInternal._has_keys(obj, start, end)
            if hit:
                result.append(obj.name)
        return sorted(set(result))

    @staticmethod
    def _shot_nodes(shot) -> list:
        """Return the shot's object names that still exist in the file.

        Blender names are flat and unique, so no ambiguity resolution is
        needed (Maya's twin disambiguates same-named DAG nodes here).
        """
        if not shot.objects:
            return []
        return [
            n for n in shot.objects if _ShotSequencerInternal._object(n) is not None
        ]

    def reconcile_all_shots(self) -> bool:
        """Follow objects renamed since they were stored, NEVER dropping one.

        Mirror of mayatk's: Blender names are flat, so there are no DAG paths
        to re-resolve, but a RENAME leaves the store naming an object that is
        no longer there -- members, the hidden / pinned / locked sets and the
        edit claims (``<object>|<path>|<index>``) alike.  The store follows it
        (``ShotStore.follow_renames``: by ``session_uid``, and across
        sessions by what the file's save held); a name that resolves to nothing is
        kept as stored (``assess`` surfaces deletions).

        Returns ``True`` if anything was re-pointed.
        """
        return self._follow_store_renames()

    def _follow_store_renames(self) -> bool:
        """``store.follow_renames()``: the store's host follows what it can (a
        store on the pure host follows nothing)."""
        return bool(self.store.follow_renames())

    def _follow_unresolved_claims(self, keys) -> bool:
        """Follow renames when a claim among *keys* names what a rename left.

        The passes that FORGET a claim they cannot resolve
        (:meth:`_release_gap_holds`, :meth:`_reconcile_boundary_keys`) call
        this first, so a renamed action's (or bone's) claims -- and a
        format-1 claim still naming its object -- are re-keyed instead of
        lost.  Only a name test per key (``BlenderShotsHost._key_stale``), so
        a pass with nothing renamed pays nothing more.  Returns ``True`` if
        anything was re-pointed.
        """
        try:
            import bpy  # noqa: F401
        except ImportError:
            return False
        keys = list(keys)
        owners = BlenderShotsHost._slot_owners() if keys else None
        for key in keys:
            if BlenderShotsHost._key_stale(key, owners):
                return self._follow_store_renames()
        return False

    # ---- automatic shot detection ----------------------------------------

    def detect_shots(
        self,
        objects: Optional[List[str]] = None,
        gap_threshold: float = 5.0,
        ignore: Optional[str] = None,
        motion_rate: float = 1e-3,
        min_duration: float = 2.0,
    ) -> List[Dict[str, Any]]:
        """Detect shot boundaries from existing animation (delegates to ``Detection``).

        Returns candidate dicts with ``"name"``, ``"start"``, ``"end"``,
        ``"objects"`` — suitable for :meth:`define_shot`.
        """
        from blendertk.anim_utils.shots._detection import Detection

        return Detection.detect_shot_regions(
            objects=objects,
            gap_threshold=gap_threshold,
            ignore=ignore,
            motion_rate=motion_rate,
            min_duration=min_duration,
        )

    # ---- key motion primitives -------------------------------------------

    def _move_keys(
        self,
        objects,
        env_lo: float,
        env_hi: float,
        delta: float,
        over: bool = False,
        lo_open: bool = False,
        hi_closed: bool = False,
    ) -> None:
        """Shift the keys of *objects* inside a time window by *delta* frames.

        The ``move_keys`` strategy ``ShotApply.apply`` calls: translate every
        keyframe point (and both bezier handles) whose time falls in the window,
        then ``fcurve.update()``.  Each bound is deflated by :data:`_SLOP` to
        exclude a sample sitting exactly on it and inflated to include one,
        per the fencepost flags: contiguous shots share a sample and it
        belongs to the PRECEDING shot (``hi_closed`` on that shot,
        ``lo_open`` on the next).  With a gap both bounds deflate — the old
        half-open ``[env_lo, env_hi)``.  ``over`` is advisory: a direct
        ``co[0]`` write has no neighbour clamp, so keys always pass.
        """
        if not objects or abs(delta) < _EPS:
            return
        lo = (env_lo + _SLOP) if lo_open else (env_lo - _SLOP)
        hi = (env_hi + _SLOP) if hi_closed else (env_hi - _SLOP)
        led = self.ledger
        for name, fc in self._named_fcurves(objects):
            times = AnimUtils.key_times(fc)
            i0, i1 = AnimUtils.window_indices(times, lo, hi, hi_closed)
            if i1 <= i0:
                continue
            AnimUtils.shift_keys_in_window(fc, lo, hi, delta, inclusive_hi=hi_closed)
            # A claim is a (curve, time) pair, so it travels with the KEYS
            # that moved -- exactly those, never a bound sample the
            # fencepost rule left in place (a window shift, inflated by
            # the ledger's own epsilon, reached it; mirrors mayatk).
            led.remap(
                _ShotSequencerInternal._fc_key(name, fc),
                [(t, t + delta) for t in times[i0:i1]],
            )

    @staticmethod
    def _shift_audio_envelope(
        env_lo: float, env_hi: float, delta: float, lo_open: bool = False
    ) -> None:
        """``shift_audio`` strategy for ``ShotApply.apply`` (half-open envelope).

        ``env_hi`` extends to the next shot's current start, so strips sitting in
        the trailing gap travel with the preceding shot (mirror of the keyframe
        fade-tail rule); the upper bound is deflated by
        :data:`_AUDIO_UPPER_MARGIN` so a strip exactly on a shot boundary can't be
        claimed by two envelopes.
        """
        if abs(delta) < _EPS:
            return
        hi = env_hi if env_hi < ShotPlanner.UNBOUNDED else env_lo + 1.0e7
        hi -= _AUDIO_UPPER_MARGIN
        lo = env_lo + _AUDIO_UPPER_MARGIN if lo_open else env_lo
        if hi <= lo:
            return
        from blendertk.audio_utils._audio_utils import AudioUtils

        AudioUtils.shift_clips_in_range(lo, hi, delta)

    @staticmethod
    def _keyed_transform_times() -> dict:
        """Map every object's name to the first and last key time of each of
        its transform channels (mirror of mayatk's).

        Content channels only (``is_transform_path``: transform channels
        and the render-effect properties), so a marker's custom property
        never makes it look like scene content.
        """
        scene = _ShotSequencerInternal._scene()
        if scene is None:
            return {}
        keyed: dict = {}
        for obj in scene.objects:
            times = [
                fc.keyframe_points[i].co.x
                for fc in _ShotSequencerInternal._transform_fcurves(obj)
                if len(fc.keyframe_points)
                for i in (0, -1)
            ]
            if times:
                keyed[obj.name] = times
        return keyed

    @staticmethod
    def _named_fcurves(names) -> list:
        """``[(object_name, fcurve), ...]`` for the named objects, in *names*
        order, each fcurve ONCE.

        Linked duplicates share an action slot, so an op walking owner by
        owner moved, scaled or pinned one curve once per sharer; the first
        owner carries it.  The owner comes along because an fcurve knows
        its action, not the slot its ledger key names (:meth:`_fc_key`).
        """
        out: list = []
        seen: set = set()
        for name in names or ():
            obj = _ShotSequencerInternal._object(name)
            if obj is None:
                continue
            for fc in AnimUtils.get_fcurves(obj):
                ptr = fc.as_pointer()
                if ptr not in seen:
                    seen.add(ptr)
                    out.append((name, fc))
        return out

    @staticmethod
    def _handle_snapshot(kp) -> tuple:
        """``(left type, right type, left offset, right offset)`` of point *kp*,
        offsets relative to the point -- what a split carries to its copy."""
        co = kp.co
        return (
            kp.handle_left_type,
            kp.handle_right_type,
            (kp.handle_left[0] - co[0], kp.handle_left[1] - co[1]),
            (kp.handle_right[0] - co[0], kp.handle_right[1] - co[1]),
        )

    @classmethod
    def _hold_split_handles(
        cls, fc, frame: float, original: float, handles, shared: bool = True
    ) -> None:
        """Both shots play on as they did around a split seam (mirror of
        mayatk's ``_hold_split_tangent``; BACKLOG 2026-09-07).

        The key at *frame* -- the copy, or the carried sample itself when the
        preceding shot does not animate the curve (*shared* False) -- opens
        the following shot with the original's handle types, and an AUTHORED
        handle sits where the original's did. Inserted plain it took the
        default AUTO_CLAMPED handles: a VECTOR seam played 1.152 off.

        A DERIVED handle (:data:`_DERIVED_HANDLES`) cannot simply be put back:
        under the default ``CONT_ACCEL`` auto smoothing a run of auto keys is
        solved together, so the new neighbour reshapes the run on both sides
        of the seam -- measured on a seam on a slope (``probe_split_freeze.py``),
        AUTO_CLAMPED played 0.437 off before it and 0.718 after, AUTO 0.332 and
        0.932. When either shot-facing half moved, both are put back at the
        offsets they had while shared -- the copy's right handle and, where it
        stays (*shared*), the left one of the original at *original* -- and
        their keys are frozen ``FREE``. A key that is not auto on both sides
        ends a smoothing run, so each shot's run is solved against the boundary
        it had before and plays exactly as it did. The half facing the new gap
        keeps the handle Blender just derived for its new neighbour, frozen
        with it rather than left auto: an auto half keeps its key in Blender's
        handle solve, and AUTO_CLAMPED's overshoot guard re-aligned the frozen
        half to it (measured: a carried sample's 0.500 came back 0.444, the
        shot 0.025 off). A seam the split did not move (an AUTO_CLAMPED
        extremum) keeps its types.
        """
        ltype, rtype, loff, roff = handles
        try:
            copy = cls._key_at(fc, frame)
            if copy is None:
                return
            copy.handle_left_type, copy.handle_right_type = ltype, rtype
            co = copy.co
            if ltype not in _DERIVED_HANDLES:
                copy.handle_left = (co[0] + loff[0], co[1] + loff[1])
            if rtype not in _DERIVED_HANDLES:
                copy.handle_right = (co[0] + roff[0], co[1] + roff[1])
            fc.update()
            # An authored one too: an ALIGNED handle turns with a derived one.
            facing = [(frame, "handle_right", roff)]
            if shared:
                facing.append((original, "handle_left", loff))
            if not any(cls._handle_moved(fc, t, side, off) for t, side, off in facing):
                return
            cls._free_handles(
                fc,
                [
                    (kp, off, None) if side == "handle_left" else (kp, None, off)
                    for t, side, off in facing
                    if (kp := cls._key_at(fc, t)) is not None
                ],
            )
        except (RuntimeError, TypeError, ValueError, AttributeError):
            pass  # a locked or linked curve keeps what the split gave it

    @staticmethod
    def _free_handles(fc, points) -> int:
        """Set each ``(point, left offset, right offset)`` of *points* FREE at
        those offsets from its key (``None``: that side stays where it is),
        then update *fc* once.  Every type first, every position after:
        typing a side re-derives the other.  The ONE handle hold of the shot
        system -- a freeze, a split's facing halves, a plan's moved runs.
        Returns the number of points set."""
        for kp, _left, _right in points:
            kp.handle_left_type = kp.handle_right_type = "FREE"
        for kp, left, right in points:
            co = kp.co
            if left is not None:
                kp.handle_left = (co[0] + left[0], co[1] + left[1])
            if right is not None:
                kp.handle_right = (co[0] + right[0], co[1] + right[1])
        if points:
            fc.update()
        return len(points)

    @classmethod
    def _handle_moved(cls, fc, t: float, side: str, offset) -> bool:
        """True when *side* of *fc*'s key at *t* no longer sits at *offset*."""
        kp = cls._key_at(fc, t)
        if kp is None:
            return False
        handle = getattr(kp, side)
        return (
            abs(handle[0] - kp.co[0] - offset[0]) > _HANDLE_MOVED_TOL
            or abs(handle[1] - kp.co[1] - offset[1]) > _HANDLE_MOVED_TOL
        )

    @classmethod
    def _insert_in_place(cls, fc, frame: float, value: float):
        """``fc.keyframe_points.insert`` without reshaping the neighbors.

        Blender inserts INTO the segment: it subdivides the bezier there so
        the curve keeps its shape, shortening the facing handle of the key on
        either side. A derived or vector handle is re-derived on the next
        update anyway, but a FREE or ALIGNED one keeps the cut -- measured: a
        split left the following shot's second key with a left handle 4.30
        long instead of 6.67, and the shot played 0.431 off. The shot system
        inserts a pose, not a subdivision (Maya's ``setKeyframe`` leaves a
        fixed tangent alone too), so those handles are put back.  Callers
        never insert within :data:`_KEY_MERGE` of a key: Blender would write
        the pose onto THAT key instead.

        Returns the new keyframe point.
        """
        times = AnimUtils.key_times(fc)
        i0, i1 = AnimUtils.window_indices(times, frame - _SLOP, frame + _SLOP)
        kps = fc.keyframe_points
        kept = []
        if i0 > 0 and kps[i0 - 1].handle_right_type in _POSITIONED_HANDLES:
            kept.append(
                (times[i0 - 1], "handle_right", tuple(kps[i0 - 1].handle_right))
            )
        if i1 < len(times) and kps[i1].handle_left_type in _POSITIONED_HANDLES:
            kept.append((times[i1], "handle_left", tuple(kps[i1].handle_left)))
        kp = kps.insert(frame, value)
        for t, side, point in kept:
            neighbour = cls._key_at(fc, t)
            if neighbour is not None:
                setattr(neighbour, side, point)
        return kp

    @classmethod
    def _key_at(cls, fc, t: float, eps: float = _SLOP):
        """The keyframe point of *fc* within *eps* of *t*, or ``None``."""
        i = cls._key_index_at(fc, t, eps)
        return None if i is None else fc.keyframe_points[i]

    @classmethod
    def _merge_handles(cls, merges, held_steps=None) -> list:
        """``[(fcurve, frame, left offset, right offset, interpolation), ...]``
        a lossless merge puts on the key it keeps, for each ``(key,
        fcurve, frame, movers, still)`` of *merges*: the left handle of the EARLIEST key
        landing on the frame, the right handle and interpolation (the segment
        after it) of the LATEST, read before anything moves (mirror of
        mayatk's ``_merge_halves``, which carries the measurements).  The
        surviving mover's own handles face the gap it crossed; the shot on
        each side plays the handle its own key had there.  A survivor a gap
        hold claims (*held_steps*: ``(ledger key, time) -> bool``) is left to
        the hold's own release."""
        held: list = []
        for key, fc, dest, movers, still in merges:
            if held_steps is not None and held_steps(key, movers[0]):
                continue
            times = movers + still
            first, last = cls._key_at(fc, min(times)), cls._key_at(fc, max(times))
            if first is None or last is None:
                continue
            left = cls._handle_snapshot(first)[2]
            right = cls._handle_snapshot(last)[3]
            held.append((fc, dest, left, right, last.interpolation))
        # A run of auto keys is solved together: freed where they sit, the
        # curve's other keys play on around the merge.
        for fc in {key: fc for key, fc, *_rest in merges}.values():
            cls._freeze_derived_handles(fc)
        return held

    def _retime_closing_gaps(self, retimes) -> int:
        """The pythontk hook behind a slide's closed gap: the shrink stage
        of :meth:`_retime_gaps` over the scene's content, before anything
        moves (mirror of mayatk's)."""
        if _ShotSequencerInternal._scene() is None or not retimes:
            return 0
        return self._retime_gaps(retimes, self._content_objects(), after_move=False)

    def _reconcile_boundaries(self, plan, retimes=()):
        """Keep fencepost samples whole across boundaries *plan* changes.

        Contiguous shots share one sample — the preceding shot's closing
        pose IS the following shot's opening pose, on the same frame — so a
        plan that changes a gap has to split that sample in two or merge two
        into one.  A split captures the pose before anything moves and
        re-keys it at the following shot's new start (only on curves that
        shot animates past the boundary), with the handles it had while
        shared (:meth:`_hold_split_handles`); a merge cuts the loser so the
        destination is clear, unless the two poses disagree, in which case
        the operation is refused (:class:`ShotBoundaryConflict`) before it
        writes anything.  Mirrors mayatk — see that docstring for the full
        rationale.

        Every stage reads the curves the writer moves -- the whole keyed
        content (:meth:`_content_objects`), not the moving shots' members:
        a collision is predicted for every key inside a moving window, and
        that only matches what the writer does over the same set.  (It once
        read the members, back-filled with everything keyed in the window;
        the back-fill went and the narrower read stayed, 2026-10-11.)

        Returns a callable to invoke after the plan has been applied.
        """
        from pythontk import ShotBoundaryConflict

        def _noop():
            return None

        # The first scene hook of every whole-shot move: the claims it reads --
        # and the moves after it remap -- are keyed by object name, so a rename
        # is followed first.
        self._follow_store_renames()
        windows = ShotPlanner.move_windows(plan)
        if not windows:
            return _noop

        # ---- merges: detect every conflict BEFORE cutting anything -------
        conflicts, merges = self._pose_collisions(plan, retimes)
        if conflicts:
            raise ShotBoundaryConflict(conflicts)
        merged = self._merge_handles(merges, self.ledger.owns_step)

        # ---- keyless seams: pin the preceding shot's own pose first --------
        # (mirror of mayatk's): a seam the split opens with NO key on it is a
        # segment both shots share; pinned, the capture below copies it.
        pins = self._pin_keyless_seams(self._opened_seams(plan))

        # ---- splits: capture while the shared sample still exists ---------
        # Over every content fcurve, not the following shot's members (mirror
        # of mayatk's): a shot PLAYS a segment it keys nothing of.
        captures: list = []
        content_fcurves = None
        for prev_id, shot_id, boundary, new_start in ShotPlanner.boundary_splits(
            self.store, plan
        ):
            shot = self.shot_by_id(shot_id)
            prev_shot = self.shot_by_id(prev_id)
            if shot is None or prev_shot is None:
                continue
            # The shared sample is the preceding shot's, so it moves with that
            # shot's content -- by its delta, or not at all (mirror of mayatk).
            prev_move = plan.moves.get(prev_id)
            prev_delta = (
                prev_move.delta if prev_move is not None and prev_move.moves else 0.0
            )
            # A following shot's window reaching back over the seam takes the
            # sample with it (mirror of mayatk's).
            next_move = plan.moves.get(shot_id)
            if next_move is not None and not next_move.moves:
                next_move = None
            if content_fcurves is None:
                content_fcurves = self._named_fcurves(self._content_objects())
            parted = self._parted(plan, prev_id, shot_id)
            for obj_name, fc in content_fcurves:
                kp = self._key_at(fc, boundary)
                if kp is None:
                    continue  # this curve has no pose on the shared sample
                if next_move is not None and ShotPlanner.in_window(
                    float(kp.co[0]),
                    next_move.env_start,
                    next_move.env_end,
                    next_move.env_lo_open,
                    next_move.env_hi_closed,
                    _SLOP,
                ):
                    continue  # it rides the following shot's own window
                times = AnimUtils.key_times(fc) or []
                before = any(t < boundary - _SLOP for t in times) or self._runs_past(fc, False)
                after = any(t > boundary + _SLOP for t in times) or self._runs_past(fc, True)
                if not (after or (parted and before)):
                    continue  # nothing after: the curve holds the pose on
                # Shared wherever the PRECEDING shot plays into it -- a key
                # before it, however far back (mirror of mayatk's, the one
                # rule).  With nothing before it the sample was never shared
                # -- it is the following shot's opening pose alone, so it
                # travels with that shot instead of being duplicated and left
                # behind on a curve its neighbour has no stake in -- unless the
                # two part: then both play it (:meth:`_parted`).
                shared = before or parted
                key = _ShotSequencerInternal._fc_key(obj_name, fc)
                key_t = float(kp.co[0])
                if shared and self.ledger.owns_key(key, key_t):
                    # It stays the preceding shot's closing pose, so a claim on
                    # it serves THAT shot's end from here (mirror of mayatk's).
                    stays = self.ledger.key_stays(key, key_t)
                    self.ledger.release_key(key, key_t)
                    self.ledger.record_key(key, key_t, prev_id, "end", stays=stays)
                captures.append(
                    (
                        fc,
                        float(new_start),
                        float(kp.co[1]),
                        kp.interpolation,
                        shared,
                        key,
                        shot_id,
                        key_t + prev_delta,
                        self._handle_snapshot(kp),
                        # A copy is the system's; a carried sample stays whose
                        # it was (mirror of mayatk's).
                        shared or self.ledger.owns_key(key, key_t),
                    )
                )
                # A carried sample is NOT cut here with the merge losers: it
                # rides the move and leaves its old frame only once the new
                # start holds its pose (``_finish`` / ``_cut_carried_sample``,
                # mirror of mayatk) -- cut first, a failed re-key (a locked
                # curve) lost the opening pose outright.

        # Never empty a curve: keep at least one key so the fcurve survives.
        # A cut key's claims go with it: the move remaps only the keys it
        # finds, so a claim left on the frame is inherited by whatever lands
        # there next (mirror of mayatk's).
        for key, fc, t in self._pins_landed_on(plan, pins) + self._merge_losers(merges):
            self._cut_sample(fc, t, self.ledger, key, keep=1)

        if not captures and not merged:
            return _noop

        led = self.ledger

        def _finish():
            # A merged key closes the earlier side and opens the later one.
            for fc, dest, left, right, interp in merged:
                kp = self._key_at(fc, dest)
                if kp is not None:
                    kp.interpolation = interp
                    self._free_handles(fc, [(kp, left, right)])
            for (
                fc,
                frame,
                value,
                interp,
                shared,
                key,
                owner,
                original,
                handles,
                claim,
            ) in captures:
                keyed = self._key_at(fc, frame) is not None  # already landed
                # A key a hair off the frame, inside Blender's merge distance,
                # would TAKE the insert: the pose written onto it, at its own
                # time.  Left as it is, as a refused re-key is -- and so is
                # the carried sample, which is cut only once a key holds it.
                if not keyed and self._key_at(fc, frame, _KEY_MERGE) is None:
                    try:
                        kp = self._insert_in_place(fc, frame, value)
                        kp.interpolation = interp
                        fc.update()
                    except (RuntimeError, TypeError, ValueError):
                        pass  # locked/linked curve — the move still stands
                    else:
                        keyed = True
                        # Claimed for the shot bound it opens, so it follows
                        # that bound from here rather than being left behind
                        # by it -- unless it is the animator's own pose,
                        # carried.
                        if claim:
                            led.record_key(key, frame, owner, "start")
                        self._hold_split_handles(fc, frame, original, handles, shared)
                if not shared and keyed:
                    # Only now does a carried sample leave its old frame, and
                    # only once the new start holds a pose (mirror of mayatk).
                    self._cut_carried_sample(key, fc, original, value)

        return _finish

    def _apply_plan(self, plan, retime_gaps: bool = False) -> None:
        """Commit *plan* with the Blender key + audio writers.

        Every envelope moves the scene's whole keyed content (see
        :meth:`_content_objects`) so no shot moves while leaving part of its
        animation behind -- and no member list is written to -- and shared
        samples are reconciled around the write (see
        :meth:`_reconcile_boundaries`).

        *retime_gaps* (``respace`` asks for it) adds mayatk's two stages for a
        plan that changes any GAP's width, since a rigid move is only lossless
        while every gap keeps its width:

        1. every shot is PINNED -- a key on both of its bounds, inserted so the
           curve plays exactly as before (:meth:`_pin_shot_bounds`) -- so
           nothing outside a shot can change what plays inside it;
        2. each changed gap's content is RETIMED into its new width
           (:meth:`_retime_gaps`), shrinking gaps before the moves and growing
           ones after them.

        Both are no-ops for a pure translation.  The order is mayatk's and is
        load-bearing: the pin is lossless so it runs before the boundary
        check (and is what lets the check see a collapsed gap's conflict at
        all); the retime is not, so it runs after the check, which refuses a
        collapse before anything is written.
        """
        retimes = ShotPlanner.plan_gap_retimes(self.store, plan) if retime_gaps else []
        content = self._content_objects()
        if content and retimes:
            bound_owner: dict = {}
            for shot in self.store.sorted_shots():
                bound_owner.setdefault(float(shot.start), (shot.shot_id, "start"))
                bound_owner.setdefault(float(shot.end), (shot.shot_id, "end"))
            # Claimed as inserted: a pin is the system's own sample, so it is
            # carried with its bound (or cleaned up), never left behind.
            for name, fc, frame in self._pin_shot_bounds(content):
                owner, edge = bound_owner.get(float(frame), (-1, ""))
                self.ledger.record_key(
                    _ShotSequencerInternal._fc_key(name, fc), frame, owner, edge
                )
        hold_slopes = self._hold_moved_slopes(plan, content)
        finish = self._reconcile_boundaries(plan, retimes)
        if retimes:
            self._retime_gaps(retimes, content, after_move=False)
        ShotApply.apply(
            plan,
            self.store,
            move_keys=self._move_keys,
            shift_audio=self._shift_audio_envelope,
            objects_for=(lambda _sid: content) if content else None,
        )
        finish()
        if retimes:
            self._retime_gaps(retimes, content, after_move=True)
        hold_slopes()

    def _hold_moved_slopes(self, plan, content):
        """Snapshot the derived handles of every fcurve a run *plan* moves
        has derived handles on its ends, and return the restore, which puts
        back -- FREE, where they sat relative to their keys -- every handle of
        a curve on which one came out re-derived.

        Mirror of mayatk's ``_hold_moved_slopes`` (the plan writer's
        form of the drag's tangent hold): a shot moved away from a key it does
        not take along re-derives the handle facing its own content (measured
        2026-10-11 on a production curve, Maya: "B06_1" 0.003 to 0.1 off over
        46 frames).  Compared after the whole plan, so a neighbour moved by
        the same delta (every ripple) leaves nothing changed
        (:meth:`_held_handles`, :meth:`_put_back_handles`).

        Returns the restore; it returns the number of points put back.
        """
        windows = [w for w in ShotPlanner.move_windows(plan) if abs(w[4]) >= 1e-6]
        if not windows or not content:
            return lambda: 0
        spans = [
            (
                lo + _SLOP if lo_open else lo - _SLOP,
                hi + _SLOP if hi_closed else hi - _SLOP,
                d,
            )
            for lo, hi, lo_open, hi_closed, d in windows
        ]

        held: list = []
        for name, fc in self._named_fcurves(content):
            key = _ShotSequencerInternal._fc_key(name, fc)
            snap = self._held_handles(fc, spans, self.ledger.step_times(key))
            if snap:
                held.append((key, snap))

        def _restore() -> int:
            return sum(
                self._put_back_handles(fc, snap)
                for key, snap in held
                if (fc := _ShotSequencerInternal._fcurve_for_key(key)) is not None
            )

        return _restore

    @classmethod
    def _held_handles(cls, fc, spans, steps=(), whole: bool = True) -> list:
        """``[(landing time, left offset, right offset), ...]`` for the points
        of *fc* with a neighbour-derived handle (:data:`_NEIGHBOUR_HANDLES`),
        read before a move of the runs in *spans* (``(lo, hi, delta)``) --
        and only when one of those runs has such a handle on an end, the
        halves a move away from a neighbour re-derives.  *whole*: every such
        point of the curve, since a run of auto keys may be solved together
        (:meth:`_freeze_derived_handles`); else the runs' own points only.
        With *whole*, the keys a run leaves behind count too, a lone key's
        included: they re-derive from where it went (mayatk's still halves;
        2026-10-12, the shot after a one-key shot played 0.06 off).  Keys at
        *steps* (a gap hold's) are left alone (BACKLOG 2026-10-11, the held
        tail).  What :meth:`_put_back_handles` restores."""
        derived = cls._derived_points(fc)
        if not len(derived):
            return []
        times = AnimUtils.key_times(fc)
        kps = fc.keyframe_points
        ends = []
        for a, b, _d in spans:
            i0, i1 = AnimUtils.window_indices(times, a, b)
            if i1 - i0 >= 2:
                ends += [kps[i0].handle_right_type, kps[i1 - 1].handle_left_type]
            if whole and i1 > i0:
                if i0 > 0:
                    ends.append(kps[i0 - 1].handle_left_type)
                if i1 < len(times):
                    ends.append(kps[i1].handle_right_type)
        if not any(kind in _NEIGHBOUR_HANDLES for kind in ends):
            return []
        held = []
        for i in derived:
            kp, t = kps[i], times[i]
            delta = next((d for a, b, d in spans if a <= t <= b), None)
            if delta is None and not whole:
                continue
            if not any(abs(t - s) <= _SLOP for s in steps):
                held.append((t + (delta or 0.0),) + cls._handle_snapshot(kp)[2:])
        return held

    @classmethod
    def _put_back_handles(cls, fc, held) -> int:
        """Put every point of *held* (:meth:`_held_handles`) back FREE where
        its handles sat relative to it (:meth:`_free_handles`) once any handle
        still derived no longer does -- a handle set outright since (a pin's
        split) is its own.  Returns the number of points put back."""
        times, kps = AnimUtils.key_times(fc), fc.keyframe_points
        points = [
            (kps[i], left, right)
            for t, left, right in held
            if (i := cls._nearest_index(times, t, _SLOP)) is not None
        ]
        if not any(
            max(
                abs(a - b)
                for a, b in zip(sum(cls._handle_snapshot(kp)[2:], ()), left + right)
            )
            > _HANDLE_MOVED_TOL
            for kp, left, right in points
            if kp.handle_left_type in _NEIGHBOUR_HANDLES
            or kp.handle_right_type in _NEIGHBOUR_HANDLES
        ):
            return 0
        return cls._free_handles(fc, points)

    def _pin_shot_bounds(self, content) -> list:
        """Give every shot a key on both of its bounds, changing nothing.

        Mirror of mayatk's ``ShotApply.pin_shot_bounds``: a shot's content is
        only its own while a key sits on each end of it -- otherwise the
        segment spanning a bound is shared with the other side, and moving
        that neighbour reshapes frames that never moved.  Every bound of every
        shot (mayatk's: the gap hold that follows steps each gap's last key,
        and it is the key on the NEXT shot's start that stops the hold).
        Shape-preserving and idempotent (:meth:`_insert_shape_keys`).

        Returns ``[(object name, fcurve, frame), ...]`` for the keys inserted.
        """
        bounds = sorted(
            {float(b) for shot in self.store.shots for b in (shot.start, shot.end)}
        )
        pinned: list = []
        if not bounds:
            return pinned
        for name, fc in self._named_fcurves(content):
            times = AnimUtils.key_times(fc)
            if len(times) < 2 or not any(times[0] < b < times[-1] for b in bounds):
                # No bound crosses it: the curve moves rigidly with one shot,
                # or scales whole inside one gap -- nothing re-derives, so it
                # keeps its auto handles.
                continue
            pinned.extend(
                (name, fc, t)
                for t in self._insert_shape_keys(
                    fc,
                    bounds,
                    ledger=self.ledger,
                    ledger_key=_ShotSequencerInternal._fc_key(name, fc),
                )
            )
        return pinned

    def _pin_bound_poses(
        self, objects, window, pins, attr=None, crossing=False, cut=False, moving=False
    ) -> int:
        """Key the pose each of *objects*' (*attr*'s) fcurves plays on every
        bound frame *pins* names (``[(frame, shot_id, edge), ...]``), on the
        fcurves keyed inside *window* -- content about to LEAVE a shot, so the
        shots beside it keep what it gave them (the pythontk hook behind
        ``ShotSequencer._hold_neighbour_poses``).  Mirror of mayatk's: the
        respace pin's writer where the curve has shape on the bound
        (:meth:`_insert_shape_keys`), the held or extrapolated pose keyed
        outright where it has none (:meth:`_key_held_pose`; an end's too where
        *cut*, the keys inside *window* about to be deleted, takes the key
        that closes its hold), every key claimed for its bound, ``stays``.
        Returns the number of keys put in.
        """
        lo, hi = window
        pinned = 0
        seen: set = set()  # each curve once: linked duplicates share one
        for obj in objects or ():
            for fc in self._fcurves_of(obj, attr):
                if fc.as_pointer() in seen:
                    continue
                seen.add(fc.as_pointer())
                times = AnimUtils.key_times(fc)
                if not any(lo <= t <= hi for t in times) and not (
                    crossing and times and times[0] < lo and times[-1] > hi
                ):
                    continue  # nothing of this curve leaves, nor runs across
                if moving and (self._plays_one_pose(fc, times) or self._keeps_keys(fc)):
                    continue  # one pose whatever moves, or none of its keys do
                key = _ShotSequencerInternal._fc_key(obj, fc)
                steps = self.ledger.step_times(key)
                poses, parts = self._ease_parts(fc, times, [float(p[0]) for p in pins])
                for frame, shot_id, edge in pins:
                    frame = float(frame)
                    times = AnimUtils.key_times(fc)
                    if any(abs(t - frame) <= _KEY_MERGE for t in times):
                        # Keyed: the pose is its own, but its derived handles
                        # re-derive from whatever replaces the keys leaving --
                        # frozen where they sit (mirror of mayatk's; a gap
                        # hold's stepped key excepted, BACKLOG 2026-10-11).
                        if not any(abs(frame - t) <= _SLOP for t in steps):
                            self._freeze_derived_handles(fc)
                        continue
                    last = max([t for t in times if t < frame], default=frame)
                    if moving and edge == "end" and any(abs(last - t) <= _SLOP for t in steps):
                        continue  # the gap's hold keeps it, wherever the shot goes
                    put = bool(
                        self._pinnable(fc, frame)
                        and self._insert_shape_keys(
                            fc, [frame], ledger=self.ledger, ledger_key=key
                        )
                    ) or self._key_held_pose(
                        fc,
                        frame,
                        None if moving else edge,
                        times,
                        window if cut else None,
                        poses.get(frame),
                    )
                    if put:
                        self.ledger.record_key(key, frame, shot_id, edge, stays=True)
                        pinned += 1
                for part in parts:
                    self._keep_ease(fc, *part)
        return pinned

    def _freeze_left_behind(self, objects, window, attr=None) -> int:
        """Hold the derived handles of the keys a run inside *window* leaves
        behind, on each of *objects*' (*attr*'s) fcurves keyed there (the
        pythontk hook behind Move to Shot; mirror of mayatk's).  Under the
        default ``CONT_ACCEL`` smoothing a run of auto keys is solved
        together, so the whole curve's derived handles are frozen where they
        sit (:meth:`_freeze_derived_handles`) -- a gap hold's stepped key
        excepted (BACKLOG 2026-10-11, the held tail).  Returns the points
        frozen."""
        lo, hi = window
        held = 0
        seen: set = set()  # each curve once: linked duplicates share one
        for obj in objects or ():
            for fc in self._fcurves_of(obj, attr):
                if fc.as_pointer() in seen:
                    continue
                seen.add(fc.as_pointer())
                if not any(lo <= t <= hi for t in AnimUtils.key_times(fc)):
                    continue  # nothing of this curve leaves
                key = _ShotSequencerInternal._fc_key(obj, fc)
                steps = self.ledger.step_times(key)
                held += self._free_handles(
                    fc,
                    [
                        (kp,) + self._handle_snapshot(kp)[2:]
                        for kp in fc.keyframe_points
                        if (
                            kp.handle_left_type in _NEIGHBOUR_HANDLES
                            or kp.handle_right_type in _NEIGHBOUR_HANDLES
                        )
                        and not any(abs(kp.co[0] - s) <= _SLOP for s in steps)
                    ],
                )
        return held

    @classmethod
    def _hold_loses_its_end(cls, fc, frame: float, times: list, cut) -> bool:
        """Whether the hold *fc* plays at *frame*, between two of its keys
        *times*, is one no longer once the keys inside the window *cut* are
        deleted: its far key is among them, its near key does not step, and
        the next key left is not on the same level (mirror of mayatk's), or
        none is and the curve goes on past its last in a line."""
        i = bisect.bisect_right(times, frame) - 1
        left = bisect.bisect_right(times, cut[1])
        if not cut[0] <= times[i + 1] <= cut[1]:
            return False
        if left == len(times):
            steps = fc.keyframe_points[i].interpolation == "CONSTANT"
            return not steps and not cls._holds_past(fc, True)
        return not cls._is_hold(
            fc.keyframe_points[i], fc.keyframe_points[left], _POSE_TOL
        )

    @classmethod
    def _key_held_pose(
        cls,
        fc,
        frame: float,
        edge: Optional[str],
        times: list,
        cut=None,
        eased: Optional[float] = None,
    ) -> bool:
        """Key on *fc* at *frame* the value it holds there with no shape to
        split -- a hold, or the level or line it goes on in past an end -- for a
        ``"start"`` bound inside or past its keys, or an ``"end"`` bound before
        its first, or inside a hold the window *cut* takes the far key of;
        ``None``: either bound (mirror of mayatk's).  *eased*: the value inside
        an eased segment, keyed for any (:meth:`_ease_parts`).  True when a key
        went in."""
        if not times:
            return False
        before = [i for i, t in enumerate(times) if t < frame]
        end = None  # the end key it goes on from
        if eased is not None:
            pass
        elif times[0] < frame < times[-1]:
            if edge == "end":
                if cut is None or not cls._hold_loses_its_end(fc, frame, times, cut):
                    return False
                # It goes on past the bound as the last key cut did.
                before = [i for i, t in enumerate(times) if t <= cut[1]]
        elif edge == ("end" if before else "start") or cls._repeats_keys(fc):
            return False  # its own tail or head, or a cycle
        else:
            end = times[-1] if before else times[0]
        value = cls._keyed_value(fc, frame) if eased is None else eased
        slope = 0.0 if end is None else (value - cls._keyed_value(fc, end)) / (frame - end)
        # It goes on as the hold did: a linear one made a curve would take the
        # next key's handle, which it had ignored.
        kind = fc.keyframe_points[before[-1]].interpolation if before else "BEZIER"
        cls._freeze_derived_handles(fc)  # every other key keeps its slopes
        try:
            kp = cls._insert_in_place(fc, frame, value)
        except (RuntimeError, TypeError):
            return False  # locked or library-linked curve -- left as it was
        back, on = (-1.0, -slope), (1.0, slope)
        points = [(kp, back, on)]
        if end is not None:
            # Straight from the end key: its handle on that side was never read,
            # so it may point anywhere, and an ease would bend a line.
            key = cls._key_at(fc, end)
            if slope:
                if before and kind not in cls._SPLITTABLE:
                    key.interpolation = "LINEAR"
                # By its own slope: a linear end key goes on from the key before it.
                kind = "BEZIER"
            points.append((key, None, on) if before else (key, back, None))
        kp.interpolation = kind
        cls._free_handles(fc, points)
        return True

    @staticmethod
    def _keyed_value(fc, t: float) -> float:
        """What *fc*'s keys alone play at *t*: keyed with what its modifiers add,
        a pose would have them added twice."""
        on = [m for m in fc.modifiers if not m.mute]
        for m in on:
            m.mute = True
        try:
            return float(fc.evaluate(t))
        finally:
            for m in on:
                m.mute = False

    @classmethod
    def _ease_parts(cls, fc, times: list, frames: list) -> tuple:
        """What *fc*, keyed at *times*, plays in each eased segment that keys at
        *frames* cut, read before the first goes in: ``({frame: value}, [(from,
        to, handles, [(frame, value), ...]), ...])``, one part for each stretch
        between two keys (:meth:`_keep_ease`)."""
        poses, parts, cuts = {}, [], {}
        for t in sorted(set(frames)):
            i = bisect.bisect_left(times, t) - 1
            if not 0 <= i < len(times) - 1:
                continue
            if min(t - times[i], times[i + 1] - t) > _KEY_MERGE:
                cuts.setdefault(i, []).append(t)
        for i, inside in cuts.items():
            a, b = fc.keyframe_points[i], fc.keyframe_points[i + 1]
            if (
                a.interpolation in ("CONSTANT", *cls._SPLITTABLE)
                or abs(a.co[1] - b.co[1]) <= _POSE_TOL
            ):
                continue
            poses.update((t, cls._keyed_value(fc, t)) for t in inside)
            for lo, hi in zip([times[i], *inside], [*inside, times[i + 1]]):
                whole = range(math.floor(lo) + 1, math.ceil(hi))
                played = [(t, cls._keyed_value(fc, t)) for t in whole]
                parts.append((lo, hi, cls._rest_of_ease(fc, lo, hi), played))
        return poses, parts

    @classmethod
    def _keep_ease(cls, fc, lo: float, hi: float, rest: tuple, played: list) -> None:
        """Between two keys, *lo* and *hi*, one of them just put into an eased
        segment, which cannot be split: the ease over that part alone, eased at
        whichever end, or one curve, with its handles as they are or *rest*: what
        stays nearest what the segment *played* there (``[(frame, value),
        ...]``)."""

        def write(kind, easing, *ends) -> float:
            # Looked up again each time: an update moves the points in memory,
            # and a point held over it is written to no one's.
            a, b = cls._key_at(fc, lo), cls._key_at(fc, hi)
            a.interpolation, a.easing = kind, easing
            (a.handle_right_type, a.handle_right), (b.handle_left_type, b.handle_left) = ends
            fc.update()
            return max((abs(cls._keyed_value(fc, t) - v) for t, v in played), default=0.0)

        a, b = cls._key_at(fc, lo), cls._key_at(fc, hi)
        if a is None or b is None:
            return  # a locked curve took no key
        kind, easing = a.interpolation, a.easing
        ends = (
            (a.handle_right_type, tuple(a.handle_right)),
            (b.handle_left_type, tuple(b.handle_left)),
        )
        ways = [(kind, way, *ends) for way in (easing, "EASE_IN", "EASE_OUT", "EASE_IN_OUT")]
        ways += [("BEZIER", easing, *ends), ("BEZIER", easing, *(("FREE", at) for at in rest))]
        off = [write(*way) for way in ways]
        write(*ways[off.index(min(off))])

    @classmethod
    def _rest_of_ease(cls, fc, lo: float, hi: float) -> tuple:
        """The handles, right of *lo* and left of the key at *hi*, of one curve
        that plays about what the eased segment they are in does from *lo* on:
        its slopes at both ends, each two thirds of the way to where they
        meet."""
        step = 0.01
        a, a1, b1, b = (cls._keyed_value(fc, t) for t in (lo, lo + step, hi - step, hi))
        leaves, lands = (a1 - a) / step, (b - b1) / step
        span, bend = hi - lo, leaves - lands
        meet = (b - a - lands * span) / bend if abs(bend) > 1e-9 else 0.0
        if not 0.0 < meet < span:
            meet = span / 2.0  # an S, or a line: a third of the way each
        out, back = 2.0 * meet / 3.0, 2.0 * (span - meet) / 3.0
        return (lo + out, a + leaves * out), (hi - back, b - lands * back)

    @classmethod
    def _pinnable(cls, fc, t: float, tol: float = 1e-4) -> bool:
        """Whether :meth:`_insert_shape_keys` has a key to put at *t* on *fc*:
        strictly inside its key range, no key already on it, and the span it
        falls in splittable and not a hold."""
        times = AnimUtils.key_times(fc)
        if len(times) < 2 or not times[0] + tol < t < times[-1] - tol:
            return False
        i0, i1 = AnimUtils.window_indices(times, t - _SLOP, t + _SLOP)
        if i1 > i0:
            return False  # already keyed on the bound
        i = max(j for j, k in enumerate(times) if k < t)
        a, b = fc.keyframe_points[i], fc.keyframe_points[i + 1]
        return a.interpolation in cls._SPLITTABLE and not cls._is_hold(a, b, tol)

    @classmethod
    def _freeze_derived_handles(cls, fc, tol: float = 1e-6) -> int:
        """Turn *fc*'s derived handles into FREE ones where they already sit.

        The Blender form of mayatk's ``_hold_interior_tangents`` for an edit
        that changes the distance between keys (a gap retime): an AUTO /
        AUTO_CLAMPED / VECTOR handle is re-derived from its neighbors, so a
        bound key's handle follows the gap key beside it as that key is
        retimed, and the shot it bounds plays differently.  Under the default
        ``CONT_ACCEL`` smoothing a run of auto keys is solved TOGETHER, so
        freezing only the keys next to a bound would re-solve the rest of the
        run -- the whole curve is frozen, which leaves it playing exactly as
        it did (every handle stays where it was computed).  Called by
        :meth:`_insert_shape_keys`, so only for a curve a shot bound crosses.
        Returns the number of points frozen.
        """
        at = cls._derived_points(fc)
        if len(at):
            sides = ("handle_left", "handle_right")
            where = {side: AnimUtils._key_array(fc, side) for side in sides}
            for side in sides:
                kinds = AnimUtils._key_array(fc, side + "_type")
                kinds[at] = cls._handle_kind("FREE")
                fc.keyframe_points.foreach_set(side + "_type", kinds)
            for side in sides:
                fc.keyframe_points.foreach_set(side, where[side].ravel())
            fc.update()
        return len(at)

    @staticmethod
    def _handle_kind(name: str) -> int:
        """The number a bulk read gives the handle type *name*."""
        import bpy

        kinds = bpy.types.Keyframe.bl_rna.properties["handle_left_type"].enum_items
        return kinds[name].value

    @classmethod
    def _derived_points(cls, fc):
        """The indices of *fc*'s points with a neighbour-derived handle
        (:data:`_NEIGHBOUR_HANDLES`), read in bulk: a curve frozen once has none,
        and every key put in asks."""
        import numpy as np

        derived = [cls._handle_kind(name) for name in _NEIGHBOUR_HANDLES]
        left, right = (
            np.isin(AnimUtils._key_array(fc, f"handle_{side}_type"), derived)
            for side in ("left", "right")
        )
        return np.flatnonzero(left | right)

    #: Interpolations a key can be inserted INTO without changing the curve:
    #: a bezier splits exactly (de Casteljau), a straight line trivially.  An
    #: eased segment (SINE, BOUNCE, ...) is shaped relative to its own two
    #: keys and cannot be split, so it is left unpinned.
    _SPLITTABLE = ("BEZIER", "LINEAR")

    @classmethod
    def _insert_shape_keys(
        cls, fc, times, tol: float = 1e-4, ledger=None, ledger_key: str = ""
    ) -> list:
        """Insert keys at *times* WITHOUT changing what *fc* evaluates to.

        The twin of mayatk's ``AnimUtils.insert_keys`` (Maya's ``setKeyframe
        -insert``), under its rules: only times strictly inside the curve's
        key range (outside, the curve holds -- no shape to preserve), never
        on an existing key (idempotent), never inside a HOLD (a segment that
        plays one value end to end: a step, or equal values with level facing
        handles -- a key planted there is clutter to carry and explain).

        Exact because nothing re-derives: the curve's derived handles are
        frozen where they sit first (:meth:`_freeze_derived_handles` -- which
        a gap retime needs anyway, a bound key's AUTO handle otherwise
        following the retimed key beside it), and a bezier segment is then
        split exactly (:meth:`_split_segment`).

        A key within :data:`_SLOP` of a time already sits on it, as every
        window reads a bound.  One a little further off but inside Blender's
        merge distance (:data:`_KEY_MERGE`) cannot have a key beside it -- an
        insert wrote the pin onto it: the split's handles, the curve's value
        at the bound, and a claim on a frame no key held -- and to Blender it
        IS on the bound, so it is put there exactly (its handles travel with
        it).  That moves the curve by no more than that sub-frame shift, where
        leaving it off the bound left the segment it opens to the gap retime
        beside it (measured: a key 0.005 before a bound played its shot's
        first frames 2.1 off).  It stays the animator's key, unclaimed; a
        claim it carries in *ledger* (under *ledger_key*) moves with it.

        Returns the frames inserted at.
        """
        if len(fc.keyframe_points) < 2:
            return []
        cls._freeze_derived_handles(fc)
        times_now = AnimUtils.key_times(fc)
        first, last = times_now[0], times_now[-1]
        kps = fc.keyframe_points
        inserted: list = []
        snapped = False
        for t in sorted({float(x) for x in times}):
            if not first + tol < t < last - tol:
                continue
            times_now = AnimUtils.key_times(fc)
            i0, i1 = AnimUtils.window_indices(times_now, t - _KEY_MERGE, t + _KEY_MERGE)
            if i1 > i0:
                near = min(range(i0, i1), key=lambda j: abs(times_now[j] - t))
                if abs(times_now[near] - t) > _SLOP:
                    kp = kps[near]
                    d = t - kp.co[0]
                    kp.co[0] = t
                    kp.handle_left[0] += d
                    kp.handle_right[0] += d
                    snapped = True
                    if ledger is not None and ledger_key:
                        ledger.remap(ledger_key, [(times_now[near], t)])
                continue
            i = max(j for j, k in enumerate(times_now) if k < t)
            a, b = kps[i], kps[i + 1]
            if a.interpolation not in cls._SPLITTABLE or cls._is_hold(a, b, tol):
                continue
            if cls._split_segment(fc, i, t, tol):
                inserted.append(t)
        if inserted or snapped:
            fc.update()
        return inserted

    @staticmethod
    def _is_hold(a, b, tol: float) -> bool:
        """True when the segment from point *a* to *b* plays one value."""
        if a.interpolation == "CONSTANT":
            return True
        if abs(a.co[1] - b.co[1]) > tol:
            return False
        if a.interpolation == "LINEAR":
            return True
        return (
            abs(a.handle_right[1] - a.co[1]) <= tol
            and abs(b.handle_left[1] - b.co[1]) <= tol
        )

    @classmethod
    def _split_segment(cls, fc, i: int, t: float, tol: float) -> bool:
        """Insert a key at *t* into the segment after point *i*, exactly.

        For a curve whose handles are FREE (:meth:`_insert_shape_keys` freezes
        them): the new key and the two neighbors' facing handles are written
        where the de Casteljau split puts them.  Returns ``False`` (inserting
        nothing) when that split would not reproduce the curve's own value at
        *t* -- the segment is shaped by something this cannot model, and a pin
        that changed the curve would defeat its purpose.
        """
        kps = fc.keyframe_points
        a, b = kps[i], kps[i + 1]
        if a.interpolation == "LINEAR":
            kp = kps.insert(t, cls._keyed_value(fc, t))
            kp.interpolation = "LINEAR"
            kp.handle_left_type = kp.handle_right_type = "VECTOR"
            return True
        p0, p1 = tuple(a.co), tuple(a.handle_right)
        p2, p3 = tuple(b.handle_left), tuple(b.co)
        u = cls._bezier_param_at(p0[0], p1[0], p2[0], p3[0], t)
        if u is None:
            return False

        def lerp(m, n):
            return (m[0] + (n[0] - m[0]) * u, m[1] + (n[1] - m[1]) * u)

        q01, q12, q23 = lerp(p0, p1), lerp(p1, p2), lerp(p2, p3)
        r0, r1 = lerp(q01, q12), lerp(q12, q23)
        split = lerp(r0, r1)  # left half P0 q01 r0 S, right half S r1 q23 P3
        if abs(split[1] - cls._keyed_value(fc, t)) > max(tol, 1e-3):
            return False
        a_t, b_t = float(p0[0]), float(p3[0])
        kp = kps.insert(t, split[1])  # stales a / b: re-found by time below
        kp.interpolation = "BEZIER"
        kp.handle_left_type = kp.handle_right_type = "FREE"
        kp.handle_left, kp.handle_right = r0, r1
        # Blender subdivides on insert itself; the exact split is written
        # either way.
        cls._key_at(fc, a_t).handle_right = q01
        cls._key_at(fc, b_t).handle_left = q23
        return True

    @staticmethod
    def _bezier_param_at(x0, x1, x2, x3, t):
        """The parameter ``u`` in ``[0, 1]`` where the cubic's x equals *t*
        (``KeyCurve.bezier_parameter``: bisection on the x polynomial, which
        is monotonic for a well-formed fcurve segment); ``None`` when *t* is
        outside ``[x0, x3]``.
        """
        if not (min(x0, x3) - 1e-9 <= t <= max(x0, x3) + 1e-9):
            return None
        return KeyCurve.bezier_parameter(t, x0, x1, x2, x3)

    def _retime_gaps(self, retimes, content, after_move: bool) -> int:
        """Scale each changed gap's content into the width the plan gives it.

        Mirror of mayatk's ``ShotApply.retime_gaps``: called twice around the
        shot moves -- SHRINKING gaps before them (the content compresses
        toward the gap's left edge, inside the gap it is already in) and
        GROWING gaps after them (by then the content has traveled with the
        preceding shot and the following one has opened the room).  Only the
        keys strictly inside the gap move, so a shot's own bookend is never
        touched, and their claims travel with them.  A gap collapsed to zero
        width is REFUSED, not applied: its keys stay where they are and the
        count is reported -- stacking them on the bound, or cutting them,
        would discard the animator's keys.  *content* is the scene's keyed
        content, not a shot's member list (mayatk's docstring has why).

        Returns the number of curves moved.
        """
        named = self._named_fcurves(content)
        moved = stranded = 0
        for gap in retimes:
            if gap.grows is not after_move:
                continue
            lo = gap.lo + (gap.left_delta if after_move else 0.0)
            hi = lo + gap.width
            wlo, whi = lo + _SLOP, hi - _SLOP
            if whi <= wlo:
                continue
            scale = gap.scale
            for name, fc in named:
                times = AnimUtils.key_times(fc)
                i0, i1 = AnimUtils.window_indices(times, wlo, whi)
                if i1 <= i0:
                    continue
                if scale <= 0.0:
                    stranded += 1
                    continue
                inside = list(times[i0:i1])
                AnimUtils.remap_keys_in_window(
                    fc, wlo, whi, lo, hi, lo, lo + (hi - lo) * scale
                )
                self.ledger.remap(
                    _ShotSequencerInternal._fc_key(name, fc),
                    [(t, lo + (t - lo) * scale) for t in inside],
                )
                moved += 1
        if stranded:
            _log.warning(
                "Respace: %d curve(s) have keys in a gap that collapsed to zero "
                "width. They were left where they are rather than cut -- use a "
                "gap of at least 1 frame to keep them between the shots.",
                stranded,
            )
        return moved

    @classmethod
    def _hold_interior_tangents(
        cls,
        fc,
        times: list,
        delta: float,
        eps: float = _SLOP,
        ledger=None,
        ledger_key: Optional[str] = None,
    ) -> Callable[[], int]:
        """The run's derived handles, held as the plan writer's are: a run slid
        away from a key it leaves behind re-derives its end handles, and under
        ``CONT_ACCEL`` smoothing the run with them.  An earlier note judged
        that residue unmeasurable (seven of eight shapes byte-identical, the
        eighth 0.016 off); on a production curve a shot slid alone 4 frames
        played 0.0009 off with no smoothing and 0.0001 with ``CONT_ACCEL``
        (2026-10-11), where the plan path, holding, was exact.  The run's own
        points only (:meth:`_held_handles`), a gap hold's left alone.
        """
        held = cls._held_handles(
            fc,
            [(min(times) - eps, max(times) + eps, delta)],
            ledger.step_times(ledger_key) if ledger is not None and ledger_key else (),
            whole=False,
        )
        return lambda: cls._put_back_handles(fc, held)

    @classmethod
    def _commit_curve_move(
        cls,
        crv,
        times: list,
        delta: float,
        eps: float = _SLOP,
        ledger=None,
        ledger_key: str = "",
    ) -> bool:
        """Each point moves in place, its handles with it."""
        kt = AnimUtils.key_times(crv)
        idx: set = set()
        for t in times:
            i0, i1 = AnimUtils.window_indices(kt, t - eps, t + eps)
            idx.update(range(i0, i1))
        if not idx:
            return False
        moved_times = [kt[i] for i in sorted(idx)]
        lo_i, hi_i = min(idx), max(idx)
        if len(idx) == hi_i - lo_i + 1:
            # Contiguous run — one bulk window shift.
            AnimUtils.shift_keys_in_window(crv, kt[lo_i], kt[hi_i], delta)
        else:
            # Sparse selection inside a span: move the named points only.
            # ``_clear_destination`` leaves a sparse set alone, so a point
            # landing on a stationary key replaces it below.
            moved_pts = [crv.keyframe_points[i] for i in sorted(idx)]
            for kp in moved_pts:
                kp.co[0] += delta
                kp.handle_left[0] += delta
                kp.handle_right[0] += delta
            cls._overwrite_landed(crv, moved_pts, ledger, ledger_key)
            crv.update()
        if ledger is not None and ledger_key:
            ledger.remap(ledger_key, [(t, t + delta) for t in moved_times])
        return True

    @staticmethod
    def _overwrite_landed(crv, moved, ledger=None, ledger_key: str = "") -> int:
        """Remove the stationary points of *crv* that a point in *moved* landed on.

        mayatk's sparse move recreates each key with ``setKeyframe``, which
        OVERWRITES a key already on the frame (the Graph Editor's behavior);
        a direct ``co`` write here would otherwise leave two points on one
        frame.  The replaced key's claims go with it -- ALL of them, as with
        every key the system cuts: its step and a behavior's authored claim
        too, which ``remap`` would otherwise hand to the key that landed there
        (the next Build's ``release_authored`` then deleted the animator's
        key).  Returns the count.
        """
        removed = AnimUtils._merge_onto_moved(crv, moved, eps=_SLOP)
        if ledger is not None and ledger_key:
            for t in removed:
                ledger.release(ledger_key, t)
        return len(removed)

    @classmethod
    def recreate_curve_keys(
        cls,
        crv,
        pairs: list,
        eps: float = _SLOP,
        ledger=None,
        ledger_key: str = "",
    ) -> bool:
        """Move the keys named by ``[(old_time, new_time), ...]`` on *crv*.

        Two-pass (match against PRE-move positions, then write) so a later pair
        can never grab a key an earlier pair just moved; the point's
        interpolation and handles travel with it — no cut-and-recreate.
        """
        pairs = sorted(p for p in pairs if abs(p[1] - p[0]) >= _EPS)
        if not pairs:
            return False
        kt = AnimUtils.key_times(crv)
        targets = []
        claimed: set = set()
        for old_t, new_t in pairs:
            i0, i1 = AnimUtils.window_indices(kt, old_t - eps, old_t + eps)
            for i in range(i0, i1):
                if i in claimed:
                    continue
                claimed.add(i)
                targets.append((crv.keyframe_points[i], old_t, new_t))
                break
        for kp, _old_t, new_t in targets:
            d = new_t - kp.co[0]
            kp.co[0] = new_t
            kp.handle_left[0] += d
            kp.handle_right[0] += d
        if targets:
            landed = [kp for kp, _old_t, _new_t in targets]
            cls._overwrite_landed(crv, landed, ledger, ledger_key)
            crv.update()
            if ledger is not None and ledger_key:
                ledger.remap(ledger_key, [pair for _kp, *pair in targets])
        return bool(targets)

    # ---- per-object keyframe editing -------------------------------------

    def _fcurves_of(self, obj: str, attr: Optional[str]) -> list:
        """The fcurves driving ``obj.attr``, or every one on *obj*."""
        o = _ShotSequencerInternal._object(obj)
        if o is None:
            return []
        if attr:
            from blendertk.anim_utils.shots.shot_sequencer.sequencer_host import (
                SequencerHost,
            )

            return list(SequencerHost.curves_for_attr(obj, attr))
        return list(AnimUtils.get_fcurves(o))

    #: What a copied key carries: its position and handles (offset by the
    #: copy), then every setting -- written in this order.
    _COPIED_KEY_PROPS = (
        "co",
        "handle_left",
        "handle_right",
        "interpolation",
        "easing",
        "back",
        "amplitude",
        "period",
        "type",
        "handle_left_type",
        "handle_right_type",
    )

    @classmethod
    def _key_record(cls, kp) -> dict:
        """*kp*'s :attr:`_COPIED_KEY_PROPS`, its vectors as tuples: a point's
        own vectors change under it as the curve is edited."""
        rec = {name: getattr(kp, name) for name in cls._COPIED_KEY_PROPS}
        for name in cls._COPIED_KEY_PROPS[:3]:
            rec[name] = tuple(rec[name])
        return rec

    def _scale_keys(
        self, objects, old_start, old_end, new_start, new_end, hold_looks=False
    ) -> None:
        """Linearly remap each object's keys in ``[old_start, old_end]`` onto ``[new_start, new_end]``.

        The Blender analog of Maya's ``scaleKey``; bezier handles are remapped
        the same way so tangents scale with the clip.  *hold_looks* leaves
        the keys a behavior wrote on their frames, with their claims
        (:meth:`scale_object_keys`).
        """
        span = old_end - old_start
        if abs(span) < _EPS:
            return
        scale = (new_end - new_start) / span
        if abs(scale - 1.0) < _EPS and abs(new_start - old_start) < _EPS:
            return

        lo, hi = old_start - _SLOP, old_end + _SLOP
        looks = self.ledger.authored_in(old_start, old_end) if hold_looks else {}
        # Each curve once (_named_fcurves): a linked duplicate's shared one
        # was scaled once per sharer.
        for name, fc in self._named_fcurves(objects):
            key = _ShotSequencerInternal._fc_key(name, fc)
            # The claims ride with the keys (_retime_fcurve): mirror of
            # mayatk's scale_object_keys.
            _ShotSequencerInternal._retime_fcurve(
                fc,
                lo,
                hi,
                old_start,
                old_end,
                new_start,
                new_end,
                ledger=self.ledger,
                key=key,
                hold=[t for t, _ in looks.get(key, ())],
            )

    def scale_object_keys(
        self,
        obj: str,
        old_start: float,
        old_end: float,
        new_start: float,
        new_end: float,
    ) -> None:
        """Scale one object's keys from ``[old_start, old_end]`` into ``[new_start, new_end]``.

        A key a behavior wrote stays on its frame: one object's retime leaves
        the takes where they are, and its build places it over one
        (``ShotSequencer.looks_on``).  A shot's pass (:meth:`scale_shot_keys`)
        carries it, its takes scaling with it.
        """
        self._scale_keys(
            [obj], old_start, old_end, new_start, new_end, hold_looks=True
        )

    # ---- system-authored edits (ledger-backed) ---------------------------
    #
    # Mirror of mayatk's contract: the two writes this system makes on the
    # animator's curves — a gap hold and a boundary sample — are claimed in
    # ``store.edit_ledger`` as they are made, so they can be RELEASED when
    # the boundary that justified them moves.  A hold the animator put in is
    # never claimed and therefore never taken back.

    #: Blender's keyframe interpolations: what a hold's claim restores.
    _INTERPOLATIONS = (
        "CONSTANT", "LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "QUART",
        "QUINT", "EXPO", "CIRC", "BACK", "BOUNCE", "ELASTIC",
    )  # fmt: skip

    @classmethod
    def _own_interpolation(cls, recorded: Optional[str]) -> str:
        """The interpolation a released hold restores, from the type its claim
        recorded.  A claim can come from Maya: ``ShotTransfer`` carries the
        ledger verbatim, so a pulled scene's holds name Maya tangent types --
        written straight onto ``kp.interpolation``, ``"auto"`` raised
        TypeError on the first edit that moved a seam (2026-10-11, SOL pulled
        through the bridge).  A foreign type maps by kind: a step holds
        (CONSTANT), linear stays LINEAR, every derived or authored slope is a
        BEZIER segment."""
        if recorded in cls._INTERPOLATIONS:
            return recorded
        kind = str(recorded or "").lower()
        if kind in ("step", "stepnext"):
            return "CONSTANT"
        return "LINEAR" if kind == "linear" else "BEZIER"

    def _apply_gap_holds(self, seams: Dict[str, list]) -> int:
        """Hold every seam that is not already held.

        A key that is ALREADY ``CONSTANT`` is left alone and not claimed: it
        is either this system's own hold from an earlier pass (already
        claimed) or the animator's, which must never be taken back.
        """
        led = self.ledger
        held = 0
        for key, times in seams.items():
            fc = _ShotSequencerInternal._fcurve_for_key(key)
            if fc is None:
                continue
            touched = False
            for t in times:
                idx = _ShotSequencerInternal._key_index_at(fc, t)
                if idx is None:
                    continue
                kp = fc.keyframe_points[idx]
                if kp.interpolation == "CONSTANT":
                    continue
                if idx == 0 and self._key_lead_in(fc, key, t):
                    idx = _ShotSequencerInternal._key_index_at(fc, t)
                    kp = fc.keyframe_points[idx]
                # Ledger format 2 (maintainer 2026-10-11): derived handles are
                # frozen where they sit -- the left one re-derived from the
                # next shot's every move and re-shaped the held shot's last
                # segment (BACKLOG 2026-10-11, the held tail), and a key not
                # auto on both sides ends the CONT_ACCEL run there.  The claim
                # records both handles' types ("LEFT|RIGHT") and offsets, and
                # knows its key by value + left handle, not by easing (a
                # paste copies the easing: BACKLOG 2026-10-10).
                ltype, rtype, loff, roff = self._handle_snapshot(kp)
                if ltype in _NEIGHBOUR_HANDLES or rtype in _NEIGHBOUR_HANDLES:
                    self._free_handles(fc, [(kp, loff, roff)])
                    kp = fc.keyframe_points[idx]
                led.record_step(
                    key,
                    t,
                    f"{ltype}|{rtype}",
                    kp.interpolation,
                    kp.co[1],
                    in_half=loff,
                    out_half=roff,
                )
                kp.interpolation = "CONSTANT"
                touched = True
                held += 1
            if touched:  # one re-evaluation per curve, not per key
                fc.update()
        return held

    def _key_lead_in(self, fc, key: str, t: float) -> bool:
        """Key the start of the shot *fc*'s first key, at *t*, is in, where the
        curve runs up to that key in a line: Blender goes on before a first key
        that steps in a level, in that shot and every one before it.  True when a
        key went in."""
        shot = [s for s in self.sorted_shots() if s.start < t - _KEY_MERGE][-1:]
        if not shot or not self._runs_past(fc, False):
            return False
        start = float(shot[0].start)
        put = self._key_held_pose(fc, start, None, AnimUtils.key_times(fc))
        if put:
            self.ledger.record_key(key, start, shot[0].shot_id, "start", stays=True)
        return put

    def scale_shot_keys(
        self,
        old_start: float,
        old_end: float,
        new_start: float,
        new_end: float,
    ) -> None:
        """Retime every key inside ``[old_start, old_end]`` into the new span.

        Acts on the scene's keyed CONTENT (:meth:`_content_objects`), not on
        a shot's member list: membership is a label, and a retime that read
        the list left every unlisted object's keys where they were.  Measured (mayatk)
        on the production assembly: a Shift-drag of "Step 6" to 2145 scaled
        nothing on ``DA1_LOC``, whose highlight pulse the saved list never
        named.  The one retime under :meth:`resize_shot` and the gap
        handles' Shift drag.
        """
        content = self._content_objects()
        restore = self._hold_retimed_bounds(
            content, old_start, old_end, new_start, new_end
        )
        # One pass over the content, each curve once: a linked duplicate's
        # shared curve, retimed per sharer, landed scaled twice.
        self._scale_keys(content, old_start, old_end, new_start, new_end)
        restore()

    def _hold_retimed_bounds(self, objects, old_start, old_end, new_start, new_end):
        """Before a retime of ``[old_start, old_end]``: what the neighbors
        play across its bounds, to put back once it is done (mirror of
        mayatk's, which carries the measurements).  The key on each bound
        faces OUT of the shot with one handle -- the next shot's opening on
        its end (with its interpolation), the previous shot's closing on its
        start -- and the remap scaled it with the shot's own.  A neighbour's
        copy already sitting where the shot's own sample lands (the ripple
        split the seam) is cut first, its handle the one put back.  A gap
        hold's stepped key is the hold's.  The curve's derived handles are
        freed where they sit first: ``CONT_ACCEL`` solves an auto run
        together.  Returns the restore."""
        held: list = []
        for name, fc in self._named_fcurves(objects):
            key = _ShotSequencerInternal._fc_key(name, fc)
            steps = self.ledger.step_times(key)
            times = AnimUtils.key_times(fc)
            inside = [t for t in times if old_start - _SLOP <= t <= old_end + _SLOP]
            for bound, dest, side in (
                (old_end, new_end, "right"),
                (old_start, new_start, "left"),
            ):
                own = next((t for t in inside if abs(t - bound) <= _SLOP), None)
                if own is None or any(abs(own - s) <= _SLOP for s in steps):
                    continue
                src = self._key_at(fc, own)
                stack = next(
                    (t for t in times if abs(t - dest) <= _SLOP and t not in inside),
                    None,
                )
                other = self._key_at(fc, stack) if stack is not None else None
                use_stack = (
                    other is not None and abs(other.co[1] - src.co[1]) <= _POSE_TOL
                )
                if use_stack:
                    src = other
                snap = self._handle_snapshot(src)
                offset = snap[3] if side == "right" else snap[2]
                held.append((fc, dest, side, offset, src.interpolation))
                self._freeze_derived_handles(fc)
                if use_stack:
                    self._cut_sample(fc, stack, self.ledger, key, keep=1)

        def restore() -> int:
            done = 0
            for fc, dest, side, offset, interp in held:
                kp = self._key_at(fc, dest)
                if kp is None:
                    continue
                if side == "right":
                    kp.interpolation = interp
                    self._free_handles(fc, [(kp, None, offset)])
                else:
                    self._free_handles(fc, [(kp, offset, None)])
                done += 1
            return done

        return restore
