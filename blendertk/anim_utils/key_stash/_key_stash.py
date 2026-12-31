# !/usr/bin/python
# coding=utf-8
"""Key Stash — park keyframes outside the working animation, retrieve later (Blender).

Mirror of mayatk's ``anim_utils.key_stash`` (name + behavior; the mechanism is
Blender's).

**Storage.** One orphan :class:`bpy.types.Action` per clip, ``use_fake_user``
so it survives save/reload, holding a copy of the stashed keys in a slot per
object (``layers → strips → channelbag(slot)``).  An
action assigned to nothing is evaluated by nothing, and the FBX exporter is
run with ``bake_anim_use_all_actions`` off (``handoff_export`` /
``fbx_utils``), so a clip that is never retrieved has zero effect on the scene
or an export.  Verified live (Blender 5.1): evaluation identical to a plain
delete, one action in the FBX round-trip, none named after the stash.

**Record.** The clip manifest (:class:`pythontk.KeyStash`) rides the
``key_stash`` record on the private carrier through :class:`BlenderScenePersistence`,
beside the shot store's ``shot_store``.  Copy-before-cut: the manifest and the
stash action exist before a single live key is removed.  Objects are tracked
by NAME — Blender has no node UUID — so a renamed object orphans its record;
the clip stays and is retrieved onto a *target*.

**Preview.** Transient NLA tracks (:meth:`AnimUtils.create_preview_layer`):
in-context pushes the live action down under a REPLACE strip of the stash
action; isolated solos the stash strip.  Ending removes the tracks and hands
the live action back.

**Host.** The store is pythontk's, written once; :class:`BlenderKeyStashHost`
is what it asks of Blender (a :class:`pythontk.KeyStashHost`: the persistence,
the scene clock, the coalesced flush, the undo step, the reconcile, the script
jobs).  :class:`KeyStash` binds it and adds the scene operations; it overrides
nothing.
"""

import logging
import math
from typing import Any, ContextManager, Dict, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils, _AnimUtilsInternal
from blendertk.anim_utils.shots._shots import (
    BlenderScenePersistence,
    _SceneState,
    BlenderShotsHost,
)
from blendertk.core_utils._core_utils import CoreUtils

_log = logging.getLogger(__name__)


class _KeyStashInternal(object):
    """Scene-side helpers for :class:`KeyStash`."""

    STASH_ACTION_PREFIX = "keyStash_"
    PREVIEW_NAME = "keyStashPreview"
    #: Retrieve modes (mirror of Maya's ``pasteKey -option`` subset).
    PASTE_OPTIONS = ("merge", "replace", "insert")
    _EPS = 1e-6

    # ---- objects / actions ------------------------------------------------

    @staticmethod
    def _as_object(obj):
        import bpy

        return bpy.data.objects.get(obj) if isinstance(obj, str) else obj

    @staticmethod
    def _live(obj, create: bool = False):
        """``(action, slot)`` the object animates through; created on demand."""
        ad = obj.animation_data
        if ad is not None and ad.action is not None:
            slot = ad.action_slot
            if slot is None and create:
                slots = ad.action.slots
                slot = slots[0] if len(slots) else slots.new(obj.id_type, obj.name)
                ad.action_slot = slot
            return ad.action, slot
        if not create:
            return None, None
        import bpy

        ad = ad or obj.animation_data_create()
        action = bpy.data.actions.new(f"{obj.name}Action")
        slot = action.slots.new(obj.id_type, obj.name)
        ad.action = action
        ad.action_slot = slot
        return action, slot

    @staticmethod
    def _slot_by_identifier(action, identifier: Optional[str]):
        for slot in action.slots:
            if slot.identifier == identifier:
                return slot
        return None

    @staticmethod
    def _ensure_channelbag(action, slot):
        """The channelbag of *slot* in *action*'s first keyframe strip (created on demand)."""
        for layer in action.layers:
            for strip in layer.strips:
                return strip.channelbag(slot, ensure=True)
        layer = action.layers.new("Layer")
        strip = layer.strips.new(type="KEYFRAME")
        return strip.channelbag(slot, ensure=True)

    @classmethod
    def _stash_channelbag(cls, action, rec: Dict[str, Any]):
        """The stash action's channelbag holding *rec*'s slot, or ``None``."""
        if action is None:
            return None
        slot = cls._slot_by_identifier(action, rec.get("slot"))
        if slot is None:
            return None
        for layer in action.layers:
            for strip in layer.strips:
                cb = strip.channelbag(slot)
                if cb is not None:
                    return cb
        return None

    @classmethod
    def _stash_fcurve(cls, action, rec: Dict[str, Any]):
        """``(channelbag, fcurve)`` of *rec* in the stash action, or ``(None, None)``."""
        cb = cls._stash_channelbag(action, rec)
        if cb is None:
            return None, None
        return cb, cb.fcurves.find(rec["data_path"], index=int(rec["array_index"]))

    # ---- keys -------------------------------------------------------------

    @classmethod
    def _copy_keys(
        cls, src_fc, dst_fc, times: Sequence[float], offset: float = 0.0
    ) -> int:
        """Insert *src_fc*'s keys at *times* into *dst_fc* shifted by *offset*; count."""
        keep = {round(float(t), 6) for t in times}
        n = 0
        for k in src_fc.keyframe_points:
            if round(k.co.x, 6) not in keep:
                continue
            kp = dst_fc.keyframe_points.insert(
                k.co.x + offset, k.co.y, options={"FAST"}
            )
            kp.interpolation = k.interpolation
            kp.easing = k.easing
            kp.type = k.type
            kp.handle_left_type = k.handle_left_type
            kp.handle_right_type = k.handle_right_type
            kp.handle_left = (k.handle_left.x + offset, k.handle_left.y)
            kp.handle_right = (k.handle_right.x + offset, k.handle_right.y)
            n += 1
        dst_fc.update()
        return n

    @classmethod
    def _remove_keys(cls, fc, times: Sequence[float]) -> None:
        keep = {round(float(t), 6) for t in times}
        for k in reversed([k for k in fc.keyframe_points if round(k.co.x, 6) in keep]):
            fc.keyframe_points.remove(k)
        fc.update()

    @classmethod
    def _remove_keys_in(cls, fc, lo: float, hi: float) -> None:
        for k in reversed(
            [k for k in fc.keyframe_points if lo - cls._EPS <= k.co.x <= hi + cls._EPS]
        ):
            fc.keyframe_points.remove(k)
        fc.update()

    @classmethod
    def _shift_keys_from(cls, fc, start: float, delta: float) -> None:
        for k in fc.keyframe_points:
            if k.co.x >= start - cls._EPS:
                k.co.x += delta
                k.handle_left.x += delta
                k.handle_right.x += delta
        fc.update()

    @staticmethod
    def _matches_attribute(fc, attributes: Sequence[str]) -> bool:
        return (
            fc.data_path in attributes
            or f"{fc.data_path}[{fc.array_index}]" in attributes
        )

    # ---- playback -----------------------------------------------------------

    @staticmethod
    def _capture_playback() -> List[Any]:
        import bpy

        scene = bpy.context.scene
        return [
            bool(scene.use_preview_range),
            int(scene.frame_preview_start),
            int(scene.frame_preview_end),
        ]

    @staticmethod
    def _restore_playback(payload: Dict[str, Any]) -> None:
        import bpy

        rng = payload.get("playback")
        if not rng or len(rng) != 3:
            return
        scene = bpy.context.scene
        scene.use_preview_range = bool(rng[0])
        scene.frame_preview_start = int(rng[1])
        scene.frame_preview_end = int(rng[2])

    @classmethod
    def _end_scene_preview(cls, payload: Dict[str, Any]) -> None:
        """Tear down the scene side of a preview whose record held *payload*:
        its NLA tracks, and the preview range it set."""
        AnimUtils.remove_preview_layer(payload.get("handle"))
        cls._restore_playback(payload)


class BlenderKeyStashHost(object):
    """Blender's half of the key stash: the :class:`pythontk.KeyStashHost` the
    one :class:`pythontk.KeyStash` asks about the file (:attr:`KeyStash.HOST`).
    Each member answers the pure default without ``bpy``.  Mirror of mayatk's
    ``MayaKeyStashHost``.
    """

    #: Blender keys live in frames and stay put when the frame rate changes,
    #: so the store records the new rate and moves no stashed time (Maya's
    #: keys keep real time: its twin rescales).
    keys_keep_time = False

    @staticmethod
    def persistence(store_cls: type) -> Optional[BlenderScenePersistence]:
        """A :class:`BlenderScenePersistence` on *store_cls*'s private record,
        or ``None`` without ``bpy``."""
        try:
            import bpy  # noqa: F401
        except ImportError:
            return None
        return BlenderScenePersistence(attr_name=store_cls.ATTR_NAME, store_cls=store_cls)

    @staticmethod
    def store_state() -> _SceneState:
        """A new store's scene and pending-write flag (:class:`_SceneState`)."""
        return _SceneState()

    @staticmethod
    def scene_fps() -> float:
        """The scene's effective frame rate (the shot store's reading)."""
        return BlenderShotsHost.scene_fps()

    @staticmethod
    def schedule_flush(store) -> None:
        """Coalesce rapid mutations into one deferred write -- the shot store's
        coalescer, its flag on the store's ``host_state``."""
        BlenderShotsHost.schedule_flush(store)

    @staticmethod
    def undo_chunk(name: str) -> ContextManager[Any]:
        """One Blender undo step (:meth:`CoreUtils.undo_chunk`)."""
        return CoreUtils.undo_chunk(name)

    @staticmethod
    def save_in_step(backend, data: Dict[str, Any]) -> bool:
        """``False``: the record is a scene property, which Blender's undo step
        restores with the scene, so the ordinary save already writes it into
        the step."""
        return False

    @staticmethod
    def reconcile(store) -> List[int]:
        """Drop the clips whose stash action is gone and end a recorded
        preview's tracks (``KeyStash.reconcile``); nothing without ``bpy``."""
        try:
            import bpy
        except ImportError:
            return []
        return store._reconcile_with(
            lambda rec: bpy.data.actions.get(rec.get("action") or ""),
            _KeyStashInternal._end_scene_preview,
        )

    @staticmethod
    def script_jobs():
        """Blender's ``ScriptJobManager`` (``undo_post`` / ``redo_post`` behind
        ``Undo`` / ``Redo``; without bpy it only books subscriptions)."""
        from blendertk.core_utils.script_job_manager import ScriptJobManager

        return ScriptJobManager.instance()


class KeyStash(ptk.KeyStash, _KeyStashInternal):
    """:class:`pythontk.KeyStash` bound to Blender (:class:`BlenderKeyStashHost`),
    plus Blender's scene operations.

    ``KeyStash.active()`` auto-installs :class:`BlenderScenePersistence` on the
    ``key_stash`` channel, loads any clips saved in the ``.blend``, prunes
    records whose stash action is gone and tears down a preview left over from
    a save made mid-preview.

    Every scene operation — :meth:`stash`, :meth:`retrieve`, :meth:`drop`,
    :meth:`preview`, :meth:`end_preview` — is ONE undo step that carries the
    record, and :meth:`active` re-reads a record an undo or redo moved.
    """

    HOST = BlenderKeyStashHost()
    #: The sources :meth:`stash_from` reads -- mirror of mayatk's (the Key
    #: Stash panel's Source combo).
    STASH_SOURCES = ("selected_keys", "timeline_selection", "playback_range")

    # ---- scene-record crossings (``DataNodes.OWNERS``) -----------------

    @classmethod
    def discard_carrier(cls, carriers, other, ctx) -> None:
        """Another file's parked clips were dropped: remove their stash
        actions, which nothing references any more.  Mirror of mayatk's."""
        import bpy

        stash = other.get(ptk.SceneRecords.KEY_STASH) or {}
        names = {
            rec.get("action")
            for clip in stash.get("clips") or []
            for rec in clip.get("curves") or []
        }
        # Only what the other file BROUGHT: action names are global to a
        # .blend, and a name the move could not map unambiguously (an object
        # kept it while the action became `.001`) arrives as spelled -- which
        # may be this file's own action of that name, in use.  The crossing
        # says which actions came from the library (``library_actions``);
        # without that fact, only an action nothing uses may go.
        origin = ctx.adapter("library_actions")
        removed = 0
        for name in filter(None, names):
            action = bpy.data.actions.get(name)
            if action is None:
                continue
            if origin is not None:
                if action not in origin:
                    continue
            elif action.users:
                continue
            bpy.data.actions.remove(action)
            removed += 1
        if removed:
            ctx.note(
                f"Key Stash: {removed} parked action(s) of the other file removed."
            )

    # ---- operations ----------------------------------------------------

    def stash(
        self,
        objects=None,
        time_range: Optional[Tuple[float, float]] = None,
        selected_keys: bool = False,
        attributes: Optional[Sequence[str]] = None,
        fcurves=None,
        label: Optional[str] = None,
        source_shot_id: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None,
        targets: Optional[Sequence[Tuple[str, Any, float, float]]] = None,
    ) -> Optional[ptk.StashedClip]:
        """Move keys off the working animation into a stored clip.

        Three selection sources, as in mayatk, all producing ONE clip:

        * *targets* — ``(object, fcurves, start, end)`` scopes, each resolved
          on its own and merged, for a caller that already knows the exact
          curves and spans it wants and wants them stored as one thing rather
          than one clip per channel.  ``fcurves`` may be ``None`` for every
          curve on the object.  (mayatk's twin names channels by attribute;
          this fork takes curves, exactly as ``fcurves=`` does above.)

        * ``selected_keys=True`` — the Graph Editor / Dope Sheet key selection,
          per fcurve (optionally narrowed to *objects*).
        * otherwise *objects* (default: the selected objects) and *time_range* —
          every key inside the inclusive range, optionally only on *attributes*
          (``"location"`` or ``"location[0]"`` forms) or only the given
          *fcurves* (Blender-idiomatic: the sequencer already knows its curves).

        The gap the keys leave is left as-is (neighbors interpolate across it).

        Returns:
            The new clip, or ``None`` when the source held no keys.

        Raises:
            ValueError: Range mode without a range, or nothing to stash from.
        """
        import bpy

        entries: List[Tuple[Any, Any, List[float]]] = []
        if targets:
            # Every target carries its own object, channels and span, so a
            # set of unrelated scopes still resolves to ONE clip.  Keyed per
            # fcurve because two targets can legitimately name the same curve
            # over spans that touch or overlap.
            merged: Dict[Any, Any] = {}
            for obj, curves, start, end in targets:
                o = self._as_object(obj)
                if o is None:
                    continue
                lo, hi = float(start), float(end)
                cands = (
                    list(curves)
                    if curves is not None
                    else list(AnimUtils.get_fcurves(o))
                )
                for fc in cands:
                    times = {
                        k.co.x
                        for k in fc.keyframe_points
                        if lo - self._EPS <= k.co.x <= hi + self._EPS
                    }
                    if not times:
                        continue
                    key = (o.name, fc.data_path, fc.array_index)
                    if key in merged:
                        merged[key][2].update(times)
                    else:
                        merged[key] = (o, fc, set(times))
            entries = [(o, fc, sorted(ts)) for o, fc, ts in merged.values()]
        elif selected_keys:
            objs = (
                [self._as_object(o) for o in objects]
                if objects
                else [
                    o
                    for o in bpy.data.objects
                    if o.animation_data is not None
                    and o.animation_data.action is not None
                ]
            )
            for o in objs:
                if o is None:
                    continue
                for fc in AnimUtils.get_fcurves(o):
                    times = sorted(
                        {k.co.x for k in fc.keyframe_points if k.select_control_point}
                    )
                    if times:
                        entries.append((o, fc, times))
        else:
            objs = (
                [self._as_object(o) for o in objects]
                if objects
                else list(CoreUtils.selected_objects())  # absent windowless
            )
            objs = [o for o in objs if o is not None]
            if not objs:
                raise ValueError("stash: no objects given or selected")
            if time_range is None:
                raise ValueError("stash: time_range is required unless selected_keys")
            lo, hi = float(time_range[0]), float(time_range[1])
            for o in objs:
                cands = (
                    list(fcurves)
                    if fcurves is not None
                    else list(AnimUtils.get_fcurves(o))
                )
                if attributes:
                    cands = [
                        fc for fc in cands if self._matches_attribute(fc, attributes)
                    ]
                for fc in cands:
                    times = sorted(
                        {
                            k.co.x
                            for k in fc.keyframe_points
                            if lo - self._EPS <= k.co.x <= hi + self._EPS
                        }
                    )
                    if times:
                        entries.append((o, fc, times))
        if not entries:
            return None

        with self._undo_step("Store Keys"):
            action = bpy.data.actions.new(f"{self.STASH_ACTION_PREFIX}{self._next_id}")
            action.use_fake_user = True
            slots: Dict[str, Any] = {}
            records: List[Dict[str, Any]] = []
            owners: List[str] = []
            for o, fc, times in entries:
                slot = slots.get(o.name)
                if slot is None:
                    slot = slots[o.name] = action.slots.new(o.id_type, o.name)
                cb = self._ensure_channelbag(action, slot)
                dst = cb.fcurves.find(fc.data_path, index=fc.array_index)
                if dst is None:
                    dst = cb.fcurves.new(fc.data_path, index=fc.array_index)
                self._copy_keys(fc, dst, times)
                records.append(
                    {
                        "times": [float(t) for t in times],
                        "object": o.name,
                        "data_path": fc.data_path,
                        "array_index": int(fc.array_index),
                        "action": action.name,
                        "slot": slot.identifier,
                    }
                )
                if o.name not in owners:
                    owners.append(o.name)
            clip = self.add_clip(
                owners,
                records,
                label=label,
                source_shot_id=source_shot_id,
                metadata=metadata,
            )
            # Copy-before-cut: manifest + stash action exist before a live key goes.
            self._save_in_step()
            for o, fc, times in entries:
                self._remove_keys(fc, times)
                if not len(fc.keyframe_points):
                    live_action, live_slot = self._live(o)
                    if live_action is not None:
                        _AnimUtilsInternal._remove_fcurve(live_action, live_slot, fc)
        return clip

    def key_curves(self, clip_id: int) -> List[Tuple[str, str, int, ptk.KeyCurve]]:
        """The keys of the clip *clip_id*, still stored: ``(object's name, data path, index,
        curve)`` of each (``AnimUtils.get_key_curves``)."""
        import bpy

        out = []
        for rec in getattr(self.get_clip(clip_id), "curves", ()):
            fcurve = self._stash_fcurve(bpy.data.actions.get(rec.get("action") or ""), rec)[1]
            for curve in AnimUtils.get_key_curves([fcurve] if fcurve is not None else ()):
                out.append((rec["object"], rec["data_path"], int(rec["array_index"]), curve))
        return out

    def park(
        self,
        actions: Mapping[Any, Any],
        label: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        created: str = "",
        source_shot_id: Optional[int] = None,
    ) -> Optional[ptk.StashedClip]:
        """Park keys a file brought beside what plays: *actions*, ``{object: the action
        that holds its keys}``, each whole, as one clip; the actions go. What each object
        plays is as it was. The rest is :meth:`stash`'s, and *created*, when the keys were
        first parked. ``None`` where the actions hold no key."""
        import bpy

        held = []
        for obj, action in actions.items():
            ad = obj.animation_data or obj.animation_data_create()
            held.append((obj, ad.action, ad.action_slot))
            ad.action, ad.action_slot = action, action.slots[0]
        try:
            clip = self.stash(
                targets=[(obj, None, *action.frame_range) for obj, action in actions.items()],
                label=label,
                metadata=metadata,
                source_shot_id=source_shot_id,
            )
        finally:
            for obj, action, slot in held:
                obj.animation_data.action = action
                if action is not None and slot is not None:
                    obj.animation_data.action_slot = slot
        for action in actions.values():
            bpy.data.actions.remove(action)
        if clip is not None and created:
            clip.created = created
            self.mark_dirty()
        return clip

    def retrieve(
        self,
        clip_id: int,
        at: Optional[float] = None,
        mode: str = "merge",
        target: Optional[str] = None,
    ) -> int:
        """Put a stored clip's keys back and forget the clip.

        Parameters:
            clip_id: The clip.
            at: Frame the clip's first key lands on; ``None`` = original frames.
            mode: ``"merge"`` (a key already at a pasted frame is replaced),
                ``"replace"`` (existing keys inside the pasted range go first),
                ``"insert"`` (keys at or after the paste point shift right by the
                clip's length).
            target: Object name to paste onto instead of the recorded one.

        Returns:
            Number of keys restored.  Records whose object no longer exists stay
            in the clip so it can be retrieved onto a *target*.

        Raises:
            KeyError: Unknown *clip_id*.  ValueError: unknown *mode*.
        """
        import bpy

        clip = self.get_clip(clip_id)
        if clip is None:
            raise KeyError(f"no stashed clip {clip_id}")
        if mode not in self.PASTE_OPTIONS:
            raise ValueError(f"mode must be one of {self.PASTE_OPTIONS}, got {mode!r}")
        if self.is_previewing(clip_id):
            self.end_preview()
        offset = self.offset_for(clip, at)
        restored = 0
        remaining: List[Dict[str, Any]] = []
        problems: List[str] = []
        actions_touched = {rec.get("action") for rec in clip.curves}
        with self._undo_step("Retrieve Stored Keys"):
            for rec in clip.curves:
                action = bpy.data.actions.get(rec.get("action") or "")
                cb_src, src = self._stash_fcurve(action, rec)
                if src is None:
                    problems.append(
                        f"stash curve for {rec.get('object')}.{rec.get('data_path')} is gone"
                    )
                    continue
                obj = bpy.data.objects.get(target or rec.get("object") or "")
                if obj is None:
                    remaining.append(rec)
                    problems.append(
                        f"object {rec.get('object')!r} no longer exists — record kept; "
                        "retrieve onto a target"
                    )
                    continue
                live_action, live_slot = self._live(obj, create=True)
                cb = self._ensure_channelbag(live_action, live_slot)
                dst = cb.fcurves.find(rec["data_path"], index=int(rec["array_index"]))
                if dst is None:
                    dst = cb.fcurves.new(
                        rec["data_path"], index=int(rec["array_index"])
                    )
                times = [float(t) for t in rec.get("times", ())]
                if times:
                    lo, hi = min(times) + offset, max(times) + offset
                    if mode == "replace":
                        self._remove_keys_in(dst, lo, hi)
                    elif mode == "insert":
                        self._shift_keys_from(dst, lo, (hi - lo) or 1.0)
                    restored += self._copy_keys(src, dst, times, offset)
                cb_src.fcurves.remove(
                    src
                )  # consumed; _gc_actions drops an emptied action
            if remaining:
                clip.curves = remaining
                self.mark_dirty()
            else:
                self.remove_clip(clip_id, kind="retrieved")
            self._gc_actions(actions_touched)
        for msg in problems:
            _log.warning("KeyStash.retrieve: %s", msg)
        return restored

    def drop(self, clip_id: int) -> None:
        """Discard a stored clip and delete its stash action.

        Raises:
            KeyError: Unknown *clip_id*.
        """
        clip = self.get_clip(clip_id)
        if clip is None:
            raise KeyError(f"no stashed clip {clip_id}")
        if self.is_previewing(clip_id):
            self.end_preview()
        actions = {rec.get("action") for rec in clip.curves}
        with self._undo_step("Drop Stored Keys"):
            self.remove_clip(clip_id, kind="dropped")
            self._gc_actions(actions)

    def _gc_actions(self, names) -> None:
        """Delete the stash actions in *names* that no remaining record references."""
        import bpy

        referenced = {rec.get("action") for c in self.clips for rec in c.curves}
        for name in names:
            if name and name not in referenced:
                action = bpy.data.actions.get(name)
                if action is not None:
                    bpy.data.actions.remove(action)

    def stash_from(self, source: str) -> Optional[ptk.StashedClip]:
        """:meth:`stash` the keys one of :attr:`STASH_SOURCES` names, read
        from the file as it stands -- mirror of mayatk's (the Key Stash
        panel's Store Keys).

        * ``"selected_keys"`` -- the Graph Editor / Dope Sheet key selection.
        * ``"timeline_selection"`` -- the selected objects' keys inside the
          timeline's preview range (Blender has no drag-selected slider range;
          :meth:`AnimUtils.get_timeline_selection`).
        * ``"playback_range"`` -- theirs inside the scene frame range.

        Returns:
            The new clip, or ``None`` when the source held no keys.

        Raises:
            ValueError: An unknown *source*, or one the file can't answer yet
                (nothing selected, no preview range), worded for the user.
        """
        if source not in self.STASH_SOURCES:
            raise ValueError(
                f"stash_from: source must be one of {self.STASH_SOURCES}, got {source!r}"
            )
        if source == "selected_keys":
            return self.stash(selected_keys=True)
        objects = list(CoreUtils.selected_objects())  # absent windowless
        if not objects:
            raise ValueError("Select the object(s) whose keys to store.")
        if source == "timeline_selection":
            time_range = AnimUtils.get_timeline_selection()
            if time_range is None:
                raise ValueError("Set a preview range (P) on the timeline first.")
        else:
            import bpy

            scene = bpy.context.scene
            time_range = (scene.frame_start, scene.frame_end)
        return self.stash(objects=objects, time_range=time_range)

    def select_clip_objects(self, clip_id: int) -> List[str]:
        """Select a stored clip's objects that still exist, replacing the
        selection, the first one active -- mirror of mayatk's (the Key Stash
        panel's double-click on a clip).

        Returns:
            The names of the objects selected; empty, and the selection
            untouched, when none of them exists.

        Raises:
            KeyError: Unknown *clip_id*.
        """
        import bpy

        clip = self.get_clip(clip_id)
        if clip is None:
            raise KeyError(f"no stashed clip {clip_id}")
        present = [o for o in map(bpy.data.objects.get, clip.objects) if o is not None]
        if present:
            CoreUtils.select(present)
        return [o.name for o in present]

    # ---- preview -------------------------------------------------------

    def preview(
        self,
        clip_id: int,
        in_context: bool = True,
        set_playback_range: bool = True,
    ) -> Dict[str, Any]:
        """Play a stored clip on its objects without retrieving it.

        Parameters:
            clip_id: The clip.
            in_context: The scene animation plays outside the clip's range and
                the clip takes over inside it.  ``False`` solos the clip and holds
                its end poses outside its keys.
            set_playback_range: Set the timeline's preview range to the clip
                (restored by :meth:`end_preview`).

        Returns:
            The preview handle (also kept in :attr:`active_preview`).

        Raises:
            KeyError: Unknown *clip_id*.  RuntimeError: none of the clip's
            objects are in the scene.
        """
        import bpy

        clip = self.get_clip(clip_id)
        if clip is None:
            raise KeyError(f"no stashed clip {clip_id}")
        if self.active_preview:
            self.end_preview()
        sources: Dict[str, Tuple[Any, Any]] = {}
        for rec in clip.curves:
            name = rec.get("object")
            if name in sources or bpy.data.objects.get(name or "") is None:
                continue
            action = bpy.data.actions.get(rec.get("action") or "")
            slot = self._slot_by_identifier(action, rec.get("slot")) if action else None
            if action is not None and slot is not None:
                sources[name] = (action, slot)
        if not sources:
            raise RuntimeError("preview: none of the clip's objects are in the scene")
        payload: Dict[str, Any] = {"in_context": bool(in_context)}
        with self._undo_step("Preview Stored Keys"):
            handle = AnimUtils.create_preview_layer(
                sources,
                gate=self.gate_range(clip) if in_context else None,
                name=self.PREVIEW_NAME,
            )
            payload["handle"] = handle
            if set_playback_range and clip.start is not None:
                payload["playback"] = self._capture_playback()
                scene = bpy.context.scene
                scene.use_preview_range = True
                scene.frame_preview_start = int(math.floor(clip.start))
                scene.frame_preview_end = int(math.ceil(clip.end))
            self.set_preview(clip_id, payload)
        return handle

    def end_preview(self) -> bool:
        """Tear the preview tracks down and restore the preview range.

        Returns:
            ``True`` if a preview was active.
        """
        if not self.active_preview:
            return False
        with self._undo_step("End Stored Keys Preview"):
            self._end_scene_preview(self.clear_preview())
        return True
