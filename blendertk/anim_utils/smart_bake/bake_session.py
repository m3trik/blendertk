# !/usr/bin/python
# coding=utf-8
"""Persistence and restore engine for SmartBake's nondestructive manifest — mirror of mayatk's
``anim_utils.smart_bake.bake_session`` at the class/function-name level (``BakeSessionStore``,
``RestoreResult``, ``restore_session``, ``node_ref``/``resolve_ref``). The restore *mechanism*
itself does not port mayatk's internals — it is reimplemented on Blender-native primitives, since
the Maya-only problems that machinery solves don't exist here.

A *bake session* is a JSON record of everything a ``SmartBake.bake()`` call changed, persisted as
the private ``smart_bake_sessions`` record (``node_utils.data_nodes.DataNodes``: the scene's
``data_internal`` property group) so it survives scene save/reopen without riding into an FBX
export — that carrier is ``data_export``, which this module never touches.

Divergence from mayatk (by design, not a gap to fill in later):
    * No curve stashing / driver-network reconnect machinery. ``bpy.ops.nla.bake`` never
      disconnects or deletes a constraint or driver (confirmed live) — there is nothing to rebuild
      on restore except *mute state*, and the transform each object and bone held: Blender's bake
      writes it over, keyed or not. A bake here is: swap in a fresh baked Action, mute the
      sources that would otherwise fight it every evaluation. Restore is the exact reverse: drop
      the baked Action, reassign the original one, unmute the sources back to their prior state.
    * A reference holds the object or the action itself, where mayatk's keeps a UUID: Blender has
      no id that outlives a session, so a pushed session's ``{"name", "kind"}`` gets the ``held``
      key it is found by (:class:`~blendertk.node_utils.held_blocks.HeldBlocks`), and its name is
      for the message. One with no key, a released version's, is read by its name. A bone has no
      pointer: it is found by its name in its armature, and one renamed since is said.
    * No separate IK-handle restore bucket. IK in Blender is an IK-type constraint on a pose
      bone; it restores through the same muted-constraint path as any other constraint.
    * Blend-shape (shape-key) drivers ARE destructively removed by the existing
      ``bake_blend_shapes()`` helper — a property can't carry both a live driver and independently
      keyed values the way a constraint and a baked action can coexist. This module lets the
      caller snapshot a driver (:func:`snapshot_blend_shape_driver`) before it's removed and
      best-effort rebuilds it on restore, scoped to the common case (a ``SCRIPTED`` driver whose
      variables are all ``SINGLE_PROP`` targeting an ``OBJECT``). Anything more exotic
      (``TRANSFORMS``/``ROTATION_DIFF`` variables, ``AVERAGE``/``SUM`` driver types) is recorded
      but marked non-rebuildable — restore warns instead of guessing.
    * A shape key already carrying its OWN action (no driver) has no driver to remove, but
      ``bake_blend_shapes()`` still densely resamples that SAME fcurve in place — there is no
      fresh Action datablock for this path the way the transform bake gets one. This module
      snapshots the pre-bake keyframes (:func:`snapshot_blend_shape_action`) and best-effort
      rebuilds them on restore by clearing the resampled fcurve and re-inserting the originals.
"""

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Object / action references (see the module docstring)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Blend-shape driver snapshotting (best-effort rebuild after bake_blend_shapes removes them)
# ---------------------------------------------------------------------------

_REBUILDABLE_DRIVER_TYPES = {"SCRIPTED"}
_REBUILDABLE_VAR_TYPES = {"SINGLE_PROP"}


# ---------------------------------------------------------------------------
# Blend-shape ACTION snapshotting — the no-driver case. ``bake_blend_shapes`` resamples this
# fcurve densely IN PLACE (same Action, no fresh datablock the way the transform bake gets one),
# so the only way back is recording every existing key and rebuilding them on restore.
# ---------------------------------------------------------------------------

#: A keyframe's settings recorded beside its point and handles, in the order a
#: restore sets them: the handle types before the handles they shape.
_KEY_PROPERTIES = (
    "interpolation",
    "easing",
    "back",
    "amplitude",
    "period",
    "type",
    "handle_left_type",
    "handle_right_type",
)

# ---------------------------------------------------------------------------
# Manifest store (JSON on data_internal)
# ---------------------------------------------------------------------------


class _BakeSessionStoreInternal(object):
    """Internal helpers for BakeSessionStore."""

    #: What an object or a bone holds of its own transform, in the order a restore sets it: a
    #: change of the mode turns the rotations.
    _HELD = ("rotation_mode", *CoreUtils._TRANSFORM)

    @staticmethod
    def _refs(record) -> Iterator[Dict[str, str]]:
        """Every :meth:`BakeSessionStore.node_ref` in *record*, a session or a part of one."""
        if isinstance(record, dict) and "kind" in record:
            yield record
        elif isinstance(record, (dict, list)):
            for part in record.values() if isinstance(record, dict) else record:
                yield from _BakeSessionStoreInternal._refs(part)

    @staticmethod
    def _missing(ref: Optional[Dict[str, str]]) -> str:
        """What a message says of *ref*, which resolves to nothing: the name it had when it was
        recorded, and why. After :meth:`_find_held`."""
        ref = ref or {}
        said = f"'{ref.get('name')}' not found"
        if "held" not in ref:
            return f"{said}."
        if ref["held"] and "block" not in ref:
            return f"{said}: its record came from another file."
        return f"{said}: it was deleted since the bake."

    @staticmethod
    def _find_held(session: dict) -> None:
        """Note on each ref of *session*, as loaded, the datablock held for it (``block``): in
        one pass, for :meth:`BakeSessionStore.resolve_ref`."""
        from blendertk.node_utils.held_blocks import HeldBlocks

        blocks = HeldBlocks.by_key()
        for ref in _BakeSessionStoreInternal._refs(session):
            if ref.get("held") in blocks:
                ref["block"] = blocks[ref["held"]]

    @staticmethod
    def _place(ref: Dict[str, Any]) -> str:
        """Where a message says the constraint or driver of *ref* is not found: its object, by
        its name now, and the bone; or that the object is not (:meth:`_missing`)."""
        obj = BakeSessionStore.resolve_ref(ref.get("object"))
        if obj is None:
            return _BakeSessionStoreInternal._missing(ref.get("object"))
        bone = f"bone '{ref['bone']}' of " if ref.get("bone") else ""
        return f"{bone}'{obj.name}' not found."

    @staticmethod
    def _held_transform(owner) -> Dict[str, Any]:
        """What *owner*, an object or a pose bone, holds of its own transform, less what is at
        rest: each value as the shortest number that gives its float again."""
        held = {}
        for name in _BakeSessionStoreInternal._HELD:
            value, rest = getattr(owner, name), owner.bl_rna.properties[name]
            if name == "rotation_mode":
                if value != rest.default:
                    held[name] = value
            elif tuple(value) != tuple(rest.default_array):
                held[name] = [float(f"{v:.9g}") for v in value]
        return held

    @staticmethod
    def _hold_transform(owner, held: Dict[str, Any]) -> None:
        """Give *owner* back what :meth:`_held_transform` read, what it left out at rest."""
        for name in _BakeSessionStoreInternal._HELD:
            rest = owner.bl_rna.properties[name]
            if name == "rotation_mode":
                value = held.get(name, rest.default)
                if getattr(owner, name) != value:
                    setattr(owner, name, value)
            else:
                setattr(owner, name, held.get(name, rest.default_array))

    @staticmethod
    def _restore_transforms(obj, record: Dict[str, Any], warnings: List[str]) -> None:
        """Put back what :meth:`BakeSessionStore.snapshot_transforms` recorded of *obj*; a bone
        that is no longer there by its name is said."""
        bones = obj.pose.bones if obj.pose else {}
        owners = [(obj, record.get("object", {}))]
        for name, held in record.get("bones", {}).items():
            if name in bones:
                owners.append((bones[name], held))
            else:
                warnings.append(
                    f"Bone '{name}' of '{obj.name}' not found: its transform was not put back, "
                    "and keys of its own play only under that name."
                )
        for owner, held in owners:
            try:
                _BakeSessionStoreInternal._hold_transform(owner, held)
            except Exception as error:  # noqa: BLE001 -- a restore never raises
                warnings.append(f"Could not put back the transform of '{obj.name}': {error}")
                return

    @staticmethod
    def _stands_at(obj, action) -> bool:
        """Whether *obj*, its bones with it, stands where *action*'s keys put it on some
        frame: left there by them, not placed since. One with no such key says yes."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        held = _BakeSessionStoreInternal._HELD
        curves = [fc for fc in AnimUtils._slot_fcurves(action) if fc.data_path.rpartition(".")[2] in held]
        try:
            now = [obj.path_resolve(fc.data_path)[fc.array_index] for fc in curves]
        except ValueError:  # it has no such bone: another object by the name
            return False
        keyed = {key.co.x for fc in curves for key in fc.keyframe_points} or {0.0}
        frames = keyed.union(range(int(min(keyed)), int(max(keyed))))
        return any(
            all(math.isclose(fc.evaluate(frame), value, rel_tol=1e-6, abs_tol=1e-4) for fc, value in zip(curves, now))
            for frame in frames
        )

    @staticmethod
    def _baked(session: dict) -> Dict[Any, str]:
        """What *session* baked, each with the name of its object: the objects, and the shape keys
        of those whose shapes it baked, which every object of the mesh plays."""
        _BakeSessionStoreInternal._find_held(session)
        found: Dict[Any, str] = {}
        for part in ("baked_objects", "blend_shape_drivers", "blend_shape_actions", "blend_shape_key_actions"):
            for entry in session.get(part, []):
                obj = BakeSessionStore.resolve_ref(entry.get("object"))
                if obj is None:
                    continue
                found[obj] = obj.name
                shapes = getattr(obj.data, "shape_keys", None)
                if shapes is not None and part != "baked_objects":
                    found[shapes] = obj.name
        return found

    @staticmethod
    def _baked_action(ad, entry: Dict[str, Any], original_action):
        """The Action the bake *entry* records made, or ``None``.

        An entry with no ``baked_action`` -- joined before the bake wrote, by one that
        then raised, or a shape key's of a released version -- names none: the Action
        on *ad* is it. The bake's is its owner's alone, so an Action that is still the
        original, or that anything else also uses, is never taken for it.
        """
        if "baked_action" in entry:
            return BakeSessionStore.resolve_ref(entry["baked_action"])
        current = getattr(ad, "action", None) if ad is not None else None
        if current is None or current == original_action:
            return None
        if current.users - int(current.use_fake_user) > 1:
            return None
        return current

    @staticmethod
    def _give_back(ad, original, bake, entry: Dict[str, Any], name: str, warnings: List[str], spent: set) -> None:
        """Have *ad*, the animation of *name*, play *original* again (``None``: nothing), and
        join *bake* to *spent*, to be removed, while it is still the bake's own: called what
        *entry* recorded, and used by nothing else. What a person kept of it (renamed, given a
        fake user, played by another object), or gave *name* since, stays in the file
        unassigned, by a fake user, and is said.
        """
        playing = getattr(ad, "action", None)
        if ad is not None:
            ad.action = original
            for track in list(ad.nla_tracks) if bake else ():
                pushed_down = [strip for strip in track.strips if strip.action == bake]
                for strip in pushed_down:
                    track.strips.remove(strip)
                if pushed_down and not track.strips:
                    ad.nla_tracks.remove(track)
        if playing not in (None, bake, original):
            playing.use_fake_user = True
            warnings.append(f"'{name}' was given '{playing.name}' since the bake: it is kept, unassigned.")
        if bake is None:
            return
        if not bake.users and bake.name == (entry.get("baked_action") or {}).get("name", bake.name):
            spent.add(bake)
            return
        bake.use_fake_user = True
        warnings.append(f"'{bake.name}', the bake of '{name}', is kept, unassigned: it was renamed, or is used.")

    @staticmethod
    def _slot_id(ad) -> Optional[str]:
        """The identifier of the slot *ad* animates through, or ``None``."""
        slot = ad.action_slot if ad is not None else None
        return slot.identifier if slot is not None else None

    @staticmethod
    def _select_slot(ad, action, identifier: Optional[str]) -> None:
        """Put *ad* back on *action*'s slot named *identifier*.

        Assigning an Action lets Blender pick the slot by the ID's last-used
        identifier, which anything assigned in between moves: measured, an
        object that browsed another Action before the restore came back with NO
        slot and stopped animating. A slot no longer on the Action is left to
        that pick.
        """
        if ad is None or action is None or not identifier:
            return
        for slot in action.slots:
            if slot.identifier == identifier:
                if ad.action_slot != slot:
                    ad.action_slot = slot
                return

    @staticmethod
    def _snapshot_key_action(obj, ad) -> Dict[str, Any]:
        """Record what a shape-key datablock's *ad* holds before a blend-shape bake.

        ``bake_blend_shapes`` keys each driven weight into the Key's Action --
        creating one when the Key has only drivers -- and the driver rebuilt on
        restore does not take those keys away. So the Action (or ``None``), its
        slot, its fcurves and the driven paths are recorded, and
        :meth:`_restore_key_action` puts exactly that back.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        action, slot = ad.action, ad.action_slot
        return {
            "object": BakeSessionStore.node_ref(obj),
            "action": BakeSessionStore.node_ref(action),
            "slot": _BakeSessionStoreInternal._slot_id(ad),
            "fcurves": [
                [fc.data_path, fc.array_index]
                for fc in (AnimUtils._slot_fcurves(action, slot) if action else [])
            ],
            "driven_paths": sorted({fc.data_path for fc in ad.drivers}),
        }

    @staticmethod
    def _restore_key_action(entry: dict, warnings: List[str], spent: set) -> None:
        """Put back what :meth:`_snapshot_key_action` recorded on a Key.

        The original, if any, is reassigned on its slot in place of the bake's
        Action (:meth:`_give_back`), and the fcurves the bake added to it for
        driven weights are removed.
        """
        from blendertk.anim_utils._anim_utils import AnimUtils

        obj = BakeSessionStore.resolve_ref(entry.get("object"))
        if obj is None:
            missing = _BakeSessionStoreInternal._missing(entry.get("object"))
            warnings.append(f"Blend-shape object {missing}")
            return
        shape_keys = getattr(obj.data, "shape_keys", None)
        ad = getattr(shape_keys, "animation_data", None) if shape_keys else None
        if ad is None:
            return  # nothing is animating the Key: nothing of the bake is left
        original = BakeSessionStore.resolve_ref(entry.get("action"))
        if entry.get("action") and original is None:
            missing = _BakeSessionStoreInternal._missing(entry["action"])
            warnings.append(f"'{obj.name}' shape keys' original action {missing}")
            return
        bake = _BakeSessionStoreInternal._baked_action(ad, entry, original)
        _BakeSessionStoreInternal._give_back(ad, original, bake, entry, obj.name, warnings, spent)
        if original is None:
            return
        _BakeSessionStoreInternal._select_slot(ad, original, entry.get("slot"))
        before = {(path, index) for path, index in entry.get("fcurves", [])}
        driven = set(entry.get("driven_paths", []))
        slot = ad.action_slot
        for fc in list(AnimUtils._slot_fcurves(original, slot)):
            if fc.data_path in driven and (fc.data_path, fc.array_index) not in before:
                AnimUtils._remove_fcurve(original, slot, fc)

    @staticmethod
    def _restore_blend_shape_driver(entry: dict, warnings: List[str]) -> Optional[str]:
        """Best-effort rebuild of one :func:`snapshot_blend_shape_driver` record.

        Returns ``"object.key_block"`` on success, or ``None`` (with a warning appended) when the
        object/key is missing or the snapshot was marked non-rebuildable.
        """
        obj = BakeSessionStore.resolve_ref(entry.get("object"))
        if obj is None:
            missing = _BakeSessionStoreInternal._missing(entry.get("object"))
            warnings.append(f"Blend-shape object {missing}")
            return None

        shape_keys = getattr(obj.data, "shape_keys", None)
        key_block = (
            shape_keys.key_blocks.get(entry.get("key_block")) if shape_keys else None
        )
        if key_block is None:
            warnings.append(
                f"Shape key '{entry.get('key_block')}' on '{obj.name}' not found — "
                "cannot rebuild its driver."
            )
            return None

        if not entry.get("rebuildable", False):
            warnings.append(
                f"Driver on '{obj.name}' shape key '{key_block.name}' was too complex to rebuild "
                "automatically (non-SCRIPTED type or a non-SINGLE_PROP/non-object variable) — "
                "recreate it manually if needed."
            )
            return None

        from blendertk.rig_utils._rig_utils import RigUtils

        # The user may have re-added a driver on this weight since the bake —
        # ``driver_add`` can raise over an existing one, breaking the documented
        # "never raises" restore contract. Their driver is newer intent than the
        # snapshot: warn and leave it in place rather than clobbering it.
        ad = getattr(shape_keys, "animation_data", None)
        driver_path = f'key_blocks["{key_block.name}"].value'
        if ad is not None and any(fc.data_path == driver_path for fc in ad.drivers):
            warnings.append(
                f"'{obj.name}' shape key '{key_block.name}' already has a driver "
                "(re-added since the bake) — left in place, snapshot not rebuilt."
            )
            return None

        try:
            fcurve = RigUtils._driver_add(key_block, "value")
        except RuntimeError as e:
            warnings.append(
                f"Could not rebuild driver on '{obj.name}' shape key "
                f"'{key_block.name}': {e}"
            )
            return None
        drv = fcurve.driver
        drv.type = entry.get("driver_type", "SCRIPTED")
        drv.expression = entry.get("expression", "")
        for var_entry in entry.get("variables", []):
            # Every variable reaching this loop is guaranteed SINGLE_PROP — snapshot_blend_shape_driver
            # only marks an entry rebuildable when ALL its variables are SINGLE_PROP/OBJECT-targeted.
            name = var_entry.get("name") or "var"
            target_obj = BakeSessionStore.resolve_ref(var_entry.get("target"))
            if target_obj is None:
                missing = _BakeSessionStoreInternal._missing(var_entry.get("target"))
                warnings.append(
                    f"Driver variable '{name}' of '{obj.name}' shape key '{key_block.name}' "
                    f"has no target: {missing}"
                )
                continue
            RigUtils.add_prop_var(
                fcurve, name, target_obj, var_entry.get("data_path", "")
            )
        return f"{obj.name}.{key_block.name}"

    @staticmethod
    def _restore_blend_shape_action(entry: dict, warnings: List[str]) -> Optional[str]:
        """Best-effort rebuild of one :func:`snapshot_blend_shape_action` record — clears the
        densely-resampled fcurve ``bake_blend_shapes`` produced and re-inserts the original keys.

        Returns ``"object.key_block"`` on success, or ``None`` (with a warning appended) when the
        object/key/fcurve is missing.
        """
        obj = BakeSessionStore.resolve_ref(entry.get("object"))
        if obj is None:
            missing = _BakeSessionStoreInternal._missing(entry.get("object"))
            warnings.append(f"Blend-shape object {missing}")
            return None

        shape_keys = getattr(obj.data, "shape_keys", None)
        key_block = (
            shape_keys.key_blocks.get(entry.get("key_block")) if shape_keys else None
        )
        if key_block is None:
            warnings.append(
                f"Shape key '{entry.get('key_block')}' on '{obj.name}' not found — "
                "cannot restore its original keys."
            )
            return None

        ad = getattr(shape_keys, "animation_data", None)
        action = getattr(ad, "action", None) if ad is not None else None
        if action is None:
            warnings.append(
                f"'{obj.name}' shape key '{key_block.name}' has no action to restore keys onto."
            )
            return None

        from blendertk.anim_utils._anim_utils import AnimUtils

        data_path = entry.get("data_path")
        array_index = entry.get("array_index", 0)
        fcurve = next(
            (
                fc
                for fc in AnimUtils._slot_fcurves(action)
                if fc.data_path == data_path and fc.array_index == array_index
            ),
            None,
        )
        if fcurve is None:
            warnings.append(
                f"Fcurve '{data_path}' on '{obj.name}' shape key '{key_block.name}' not found — "
                "cannot restore its original keys."
            )
            return None

        fcurve.keyframe_points.clear()
        for key_entry in entry.get("keys", []):
            x, y = key_entry.get("co", (0.0, 0.0))
            k = fcurve.keyframe_points.insert(x, y)
            for name in _KEY_PROPERTIES:  # a session older than one lacks it
                if name in key_entry:
                    setattr(k, name, key_entry[name])
            hl = key_entry.get("handle_left")
            if hl:
                k.handle_left.x, k.handle_left.y = hl
            hr = key_entry.get("handle_right")
            if hr:
                k.handle_right.x, k.handle_right.y = hr
        fcurve.update()
        return f"{obj.name}.{key_block.name}"


class BakeSessionStore(_BakeSessionStoreInternal):
    """LIFO stack of bake-session manifests in the scene's ``data_internal`` group."""

    ATTR = ptk.SceneRecords.SMART_BAKE_SESSIONS.key
    SCHEMA_VERSION = 1

    @classmethod
    def load(cls) -> List[dict]:
        """Return all persisted sessions (oldest first)."""
        from blendertk.node_utils.data_nodes import DataNodes

        spec = ptk.SceneRecords.SMART_BAKE_SESSIONS
        if not spec.is_present(DataNodes):
            return []
        sessions = spec.load(DataNodes)
        if sessions is None:
            logger.warning("SmartBake: session manifest is corrupt; ignoring.")
            return []
        return sessions if isinstance(sessions, list) else []

    @classmethod
    def save(cls, sessions: List[dict]) -> None:
        from blendertk.node_utils.data_nodes import DataNodes

        ptk.SceneRecords.SMART_BAKE_SESSIONS.save(DataNodes, sessions)

    @classmethod
    def push(cls, session: dict) -> None:
        """Save *session* on top, each object and action it names held for the restore, and the
        scene it is on, which a copy's is not (:meth:`elsewhere`)."""
        import bpy
        from blendertk.node_utils.held_blocks import HeldBlocks

        keys: Dict[tuple, Optional[str]] = {}
        for ref in cls._refs(session):
            which = (ref["kind"], ref["name"])
            if which not in keys:
                block = cls.resolve_ref(ref)  # by name: nothing has renamed it yet
                keys[which] = HeldBlocks.hold(block) if block else None
            ref["held"] = keys[which]  # None: gone already, a bake the key tasks emptied
        session["scene"] = HeldBlocks.hold(bpy.context.scene)
        sessions = cls.load()
        sessions.append(session)
        cls.save(sessions)

    @classmethod
    def peek(cls, session_id: Optional[str] = None) -> Optional[dict]:
        """Return the latest session (or the one matching *session_id*;
        ``ptk.SceneRecords.peek_entry``)."""
        return ptk.SceneRecords.peek_entry(cls.load(), session_id)

    @classmethod
    def pop(cls, session_id: Optional[str] = None) -> Optional[dict]:
        """Remove and return the latest session (or the matching one;
        ``ptk.SceneRecords.pop_entry``), saving only when one was taken, and let go of what
        only it held."""
        from blendertk.node_utils.held_blocks import HeldBlocks

        sessions = cls.load()
        count = len(sessions)
        session = ptk.SceneRecords.pop_entry(sessions, session_id)
        if len(sessions) != count:
            cls.save(sessions)
            HeldBlocks.prune()
        return session

    @classmethod
    def last_here(cls) -> Optional[dict]:
        """The latest session to restore in this scene, past those that are restored elsewhere and
        what they baked again; the latest of all where none is."""
        sessions = cls.load()
        here = (s for s in reversed(sessions) if not (cls.elsewhere(s) or cls.baked_since(s)))
        return next(here, sessions[-1] if sessions else None)

    @classmethod
    def elsewhere(cls, session: dict) -> Optional[str]:
        """Where *session* is to be restored instead, for a message; ``None``: in this scene, which
        it was made in, or which has its very objects, those deleted since apart (a linked copy).
        Any other copy, full or appended, came with a record of the first scene's objects. An older
        session holds no scene: it is restored in one that has any of its objects."""
        import bpy
        from blendertk.node_utils.held_blocks import HeldBlocks

        scene, blocks = bpy.context.scene, HeldBlocks.by_key()
        baked = {block for block in cls._baked(session) if isinstance(block, bpy.types.Object)}
        if "scene" in session:
            first = blocks.get(session["scene"])
        else:
            first = next((s for s in (scene, *bpy.data.scenes) if baked & set(s.objects)), scene)
        if first == scene or (baked and baked <= set(scene.objects)):
            return None
        if first:
            return f"'{first.name}'"
        return "the scene it was made in, deleted since" if session["scene"] in blocks else "the file it came from"

    @classmethod
    def baked_since(cls, session: dict) -> Optional[Tuple[str, str]]:
        """The newest session that baked an object of *session* again, or its mesh's shapes
        through another, by its id, and that object's name; ``None`` where *session* is the
        latest bake of each."""
        mine = cls._baked(session)
        for later in reversed(cls.load()):
            if later.get("id") == session.get("id"):
                break
            again = mine.keys() & cls._baked(later).keys()
            if again:
                return later.get("id"), min(mine[block] for block in again)
        return None

    @classmethod
    def tweaked(cls, session: dict) -> Optional[str]:
        """The name of an object *session* baked that plays a strip in Tweak Mode, itself or in
        its shape keys: Blender lets no action be given to it then. ``None`` where none does."""
        for block, name in cls._baked(session).items():
            if block.animation_data is not None and block.animation_data.use_tweak_mode:
                return name
        return None

    @classmethod
    def list_ids(cls) -> List[str]:
        return [s.get("id") for s in cls.load() if s.get("id")]

    @classmethod
    def new_session_id(cls) -> str:
        """A fresh, collision-safe session id.

        Derived from the PERSISTED session count (``len(load())``), not a process-local
        ``itertools.count()`` — a module counter resets to 0 on every fresh Blender launch and
        could collide with an id already sitting in a reopened scene's manifest. Millisecond
        timestamp precision covers the remaining edge case (pop-then-push within the same second
        landing on the same count).
        """
        return f"sb_{int(time.time() * 1000)}_{len(cls.load())}"

    @staticmethod
    def node_ref(obj_or_action) -> Optional[Dict[str, str]]:
        """Return a reference ``{"name", "kind"}`` for a live object or action, held once its
        session is pushed (:meth:`push`).

        ``kind`` is ``"action"`` for a ``bpy.types.Action``, else ``"object"``. Every reference this
        system records points at a local datablock (never a linked-library one), so until then a name
        lookup against ``bpy.data.objects``/``bpy.data.actions`` is unambiguous. Returns ``None`` for
        ``None``.
        """
        if obj_or_action is None:
            return None
        import bpy

        kind = "action" if isinstance(obj_or_action, bpy.types.Action) else "object"
        return {"name": obj_or_action.name, "kind": kind}

    @staticmethod
    def snapshot_transforms(obj) -> Dict[str, Any]:
        """The transform *obj* and each of its bones holds, before a bake writes over it: that
        of one with no key of it is held nowhere else. ``{"object": values, "bones": {name:
        values}}``, less what is at rest."""
        held = _BakeSessionStoreInternal._held_transform
        record = {"object": held(obj)}
        if obj.pose:
            record["bones"] = {bone.name: held(bone) for bone in obj.pose.bones}
        return record

    @staticmethod
    def resolve_ref(ref: Optional[Dict[str, str]]):
        """Resolve a :func:`node_ref` back to a live ``bpy.types.Object``/``Action``: the one held,
        whatever its name, or ``None``. One that was never held, a released version's, by name."""
        if not ref:
            return None
        if "block" in ref:
            return ref["block"]
        if "held" in ref:
            from blendertk.node_utils.held_blocks import HeldBlocks

            try:
                return HeldBlocks.find(ref["held"]) if ref["held"] else None
            except KeyError:  # another file's record: a name could be another object's here
                return None
        import bpy

        name = ref.get("name")
        if not name:
            return None
        collection = (
            bpy.data.actions if ref.get("kind") == "action" else bpy.data.objects
        )
        return collection.get(name)

    @staticmethod
    def constraint_ref(obj, constraint, bone: Optional[str] = None) -> Dict[str, Any]:
        """Reference a constraint on ``obj`` (or, for an armature, on pose bone ``bone``)."""
        ref: Dict[str, Any] = {
            "object": BakeSessionStore.node_ref(obj),
            "name": constraint.name,
        }
        if bone is not None:
            ref["bone"] = bone
        return ref

    @staticmethod
    def resolve_constraint(ref: Optional[Dict[str, Any]]):
        """Resolve a :func:`constraint_ref` back to a live ``bpy.types.Constraint``, or ``None``."""
        if not ref:
            return None
        obj = BakeSessionStore.resolve_ref(ref.get("object"))
        if obj is None:
            return None
        bone = ref.get("bone")
        try:
            constraints = obj.pose.bones[bone].constraints if bone else obj.constraints
        except (KeyError, AttributeError):
            return None
        return constraints.get(ref.get("name"))

    @staticmethod
    def driver_ref(obj, fcurve) -> Dict[str, Any]:
        """Reference a driver ``fcurve`` on ``obj.animation_data.drivers``."""
        return {
            "object": BakeSessionStore.node_ref(obj),
            "data_path": fcurve.data_path,
            "array_index": fcurve.array_index,
        }

    @staticmethod
    def resolve_driver(ref: Optional[Dict[str, Any]]):
        """Resolve a :func:`driver_ref` back to a live driver ``FCurve``, or ``None``."""
        if not ref:
            return None
        obj = BakeSessionStore.resolve_ref(ref.get("object"))
        ad = getattr(obj, "animation_data", None) if obj is not None else None
        if ad is None:
            return None
        data_path = ref.get("data_path")
        array_index = ref.get("array_index", 0)
        for fc in ad.drivers:
            if fc.data_path == data_path and fc.array_index == array_index:
                return fc
        return None

    @staticmethod
    def snapshot_blend_shape_driver(obj, key_block, fcurve) -> Dict[str, Any]:
        """Serialize a shape-key driver before ``bake_blend_shapes`` removes it.

        Call this once per driven ``key_block`` on ``obj``'s shape keys, before
        ``AnimUtils.bake_blend_shapes()`` runs — it deletes the driver, so this is the only chance to
        capture it. Restricted to the common case: a ``SCRIPTED`` driver whose variables are all
        ``SINGLE_PROP`` targeting an ``OBJECT``. Anything else is still recorded (for traceability) but
        marked ``rebuildable=False``; :func:`restore_session` warns instead of guessing at it.
        """
        drv = fcurve.driver
        rebuildable = drv.type in _REBUILDABLE_DRIVER_TYPES
        variables = []
        for var in drv.variables:
            entry: Dict[str, Any] = {"name": var.name, "type": var.type}
            if var.type in _REBUILDABLE_VAR_TYPES:
                target = var.targets[0]
                if target.id_type == "OBJECT" and target.id is not None:
                    entry["target"] = BakeSessionStore.node_ref(target.id)
                    entry["data_path"] = target.data_path
                else:
                    rebuildable = False
            else:
                rebuildable = False
            variables.append(entry)
        return {
            "object": BakeSessionStore.node_ref(obj),
            "key_block": key_block.name,
            "driver_type": drv.type,
            "expression": drv.expression,
            "variables": variables,
            "rebuildable": rebuildable,
        }

    @staticmethod
    def snapshot_blend_shape_action(obj, key_block, fcurve) -> Dict[str, Any]:
        """Serialize a shape-key's own (non-driver) keyframes before ``bake_blend_shapes`` resamples
        them in place. Call once per key_block whose weight is animated by its OWN action (no
        driver) — see :func:`SmartBake._shape_key_block_for_fcurve` / the ``elif ad.action`` branch
        of ``_smart_bake._analyze_blend_shapes``. Each key whole: its point, handles,
        interpolation and its easing, back, amplitude, period and type."""
        keys = []
        for k in fcurve.keyframe_points:
            key = {
                "co": (k.co.x, k.co.y),
                "handle_left": (k.handle_left.x, k.handle_left.y),
                "handle_right": (k.handle_right.x, k.handle_right.y),
            }
            key.update({name: getattr(k, name) for name in _KEY_PROPERTIES})
            keys.append(key)
        return {
            "object": BakeSessionStore.node_ref(obj),
            "key_block": key_block.name,
            "data_path": fcurve.data_path,
            "array_index": fcurve.array_index,
            "keys": keys,
        }

    @staticmethod
    def restore_session(session: dict) -> "RestoreResult":
        """Reverse everything recorded in *session*. See module docstring. Never raises — per-item
        issues are collected in ``RestoreResult.warnings``, matching mayatk's restore philosophy."""
        result = RestoreResult(session_id=session.get("id"))

        if not session.get("restorable", True):
            msg = (
                f"Bake session '{result.session_id}' was destructive (constraints were deleted, not "
                "muted) and cannot be rebuilt from the manifest."
            )
            result.warnings.append(msg)
            logger.warning(msg)
            return result

        import bpy

        found = _BakeSessionStoreInternal._baked(session)
        #: The objects that keep their bake, and what it muted; the bakes to delete.
        left, spent = set(), set()
        # 1. Swap each baked object's action back.
        for entry in session.get("baked_objects", []):
            obj = BakeSessionStore.resolve_ref(entry.get("object"))
            if obj is None:
                missing = _BakeSessionStoreInternal._missing(entry.get("object"))
                result.warnings.append(f"Baked object {missing}")
                continue
            ad = getattr(obj, "animation_data", None)
            original_action = BakeSessionStore.resolve_ref(entry.get("original_action"))
            baked_action = _BakeSessionStoreInternal._baked_action(ad, entry, original_action)
            plays_bake = baked_action is not None and getattr(ad, "action", None) == baked_action
            if entry.get("original_action") and not original_action:
                missing = _BakeSessionStoreInternal._missing(entry["original_action"])
                if plays_bake:  # all that is left of the motion, which what it muted would add to
                    left.add(obj)
                    result.warnings.append(
                        f"'{obj.name}' keeps its bake '{baked_action.name}', and what that muted "
                        f"stays muted. Its own action {missing}"
                    )
                    continue
                result.warnings.append(f"'{obj.name}' has no action to go back to: {missing}")
            # Another object by the name, or this one freed of the bake's keys and placed
            # since: where it stands is the person's. A bake the key tasks emptied is gone
            # altogether.
            theirs = baked_action is not None and not plays_bake
            theirs = theirs and not _BakeSessionStoreInternal._stands_at(obj, baked_action)
            if ad is None and original_action is not None:
                # Cleared since, with a bake the key tasks emptied
                # (``AnimUtils.optimize_keys``): the original needs the data back.
                ad = obj.animation_data_create()
            _BakeSessionStoreInternal._give_back(
                ad, original_action, baked_action, entry, obj.name, result.warnings, spent
            )
            if ad is not None:
                _BakeSessionStoreInternal._select_slot(
                    ad, original_action, entry.get("original_slot")
                )
                result.restored_actions.append(obj.name)
            if "transforms" in entry and not theirs:  # an older session has none
                _BakeSessionStoreInternal._restore_transforms(
                    obj, entry["transforms"], result.warnings
                )
            if (
                original_action is not None
                and "original_action_prior_fake_user" in entry
            ):
                # bake() force-set use_fake_user=True to protect the original action from GC while
                # it wasn't the active action — revert to the value it had before the bake so a
                # restored action doesn't stay permanently pinned against orphans_purge.
                original_action.use_fake_user = entry["original_action_prior_fake_user"]

        # 2. Unmute constraints to their recorded prior state (may already have been muted before the
        # bake for unrelated reasons — restoring the recorded value, not forcing False, honors that).
        for entry in session.get("muted_constraints", []):
            ref = entry.get("ref") or {}
            if BakeSessionStore.resolve_ref(ref.get("object")) in left:
                continue
            constraint = BakeSessionStore.resolve_constraint(ref)
            if constraint is None:
                result.warnings.append(
                    f"Constraint '{ref.get('name')}' on {_BakeSessionStoreInternal._place(ref)}"
                )
                continue
            constraint.mute = entry.get("prior_mute", False)
            result.unmuted_constraints.append(constraint.name)

        # 3. Unmute drivers to their recorded prior state.
        for entry in session.get("muted_drivers", []):
            ref = entry.get("ref") or {}
            if BakeSessionStore.resolve_ref(ref.get("object")) in left:
                continue
            fcurve = BakeSessionStore.resolve_driver(ref)
            if fcurve is None:
                result.warnings.append(
                    f"Driver '{ref.get('data_path')}' on {_BakeSessionStoreInternal._place(ref)}"
                )
                continue
            fcurve.mute = entry.get("prior_mute", False)
            result.unmuted_drivers.append(fcurve.data_path)

        # 4. Best-effort rebuild of blend-shape drivers bake_blend_shapes removed.
        rebuilt = set()
        for entry in session.get("blend_shape_drivers", []):
            shape = getattr(BakeSessionStore.resolve_ref(entry.get("object")), "data", None), entry.get("key_block")
            if shape[0] is not None and shape in rebuilt:
                continue  # each object of one mesh recorded it
            rebuilt.add(shape)
            restored = _BakeSessionStoreInternal._restore_blend_shape_driver(
                entry, result.warnings
            )
            if restored:
                result.blend_shapes_restored.append(restored)

        # 5. Best-effort restore of blend-shape keyframes bake_blend_shapes densely resampled in
        # place (the "own action, no driver" case — nothing to swap, so we rebuild the raw keys).
        for entry in session.get("blend_shape_actions", []):
            restored = _BakeSessionStoreInternal._restore_blend_shape_action(
                entry, result.warnings
            )
            if restored:
                result.blend_shapes_restored.append(restored)

        # 6. Put back what each shape-key datablock's animation held: the bake keyed
        # every driven weight into its Action (a new one for a driver-only Key),
        # and the drivers rebuilt in step 4 do not take those keys away.
        for entry in session.get("blend_shape_key_actions", []):
            _BakeSessionStoreInternal._restore_key_action(entry, result.warnings, spent)

        # 7. Delete the actions the bake made, together: two objects of one mesh name one.
        bpy.data.batch_remove(spent)
        own = {BakeSessionStore.resolve_ref(entry.get("object")) for entry in session.get("baked_objects", [])} - left
        result.success = any(block in own or isinstance(block, bpy.types.Key) for block in found)
        return result


# ---------------------------------------------------------------------------
# Restore engine
# ---------------------------------------------------------------------------


@dataclass
class RestoreResult:
    """Result container for ``SmartBake.restore()``."""

    success: bool = False
    """True if the session was found, restorable, and anything of it was restored."""

    session_id: Optional[str] = None
    """The session that was restored (or attempted)."""

    warnings: List[str] = field(default_factory=list)
    """Per-item issues (missing objects, un-rebuildable drivers). Restore continues past these —
    they flag partial fidelity, not failure."""

    restored_actions: List[str] = field(default_factory=list)
    """Object names whose original (pre-bake) action was reassigned."""

    unmuted_constraints: List[str] = field(default_factory=list)
    """Constraint names restored to their pre-bake ``.mute`` state."""

    unmuted_drivers: List[str] = field(default_factory=list)
    """Driver data paths restored to their pre-bake ``.mute`` state."""

    blend_shapes_restored: List[str] = field(default_factory=list)
    """``"object.key_block"`` entries whose driver was rebuilt from a snapshot."""


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
