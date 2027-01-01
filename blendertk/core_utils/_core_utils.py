# !/usr/bin/python
# coding=utf-8
"""Core blendertk utilities — the cross-cutting decorators and context helpers.

Mirrors the mayatk ``CoreUtils`` public surface (``btk.undoable`` ↔ ``mtk.undoable``) so the
shared tentacle slots stay branch-free; the environment info is ``EnvUtils.get_env_info``, as
mayatk's is.

``import bpy`` is deferred into the call bodies so importing this module (and resolving
the package surface) never requires a running Blender — matching the ecosystem's
no-import-side-effects rule.
"""

import builtins
import inspect
import keyword
import math
import os
import re
from contextlib import contextmanager, nullcontext, suppress
from functools import wraps
from typing import Any, Callable, Iterator, List, Optional, Set, Tuple

import pythontk as ptk

_DUP_SUFFIX_RE = re.compile(r"\.\d{3,}$")


# NOTE: ``export_selection_fbx`` moved to ``env_utils/fbx_utils.py`` (consolidated into
# ``FbxUtils`` with ``import_fbx``, mirroring mayatk's FBX home). Reached as
# ``btk.FbxUtils.export_selection_fbx`` (class-only — a generic ``export`` would collide flat).


class _CoreUtilsInternal(object):
    """Internal helpers for CoreUtils."""

    #: ``{import_name: module}`` that PROVES an ensured package imports, for a package
    #: whose top level imports fine while its compiled core does not. Pillow's
    #: ``PIL/__init__`` is pure Python and ``PIL.Image`` loads ``_imaging``: a wheel
    #: built for another CPython (a 4.x profile carried to 5.1 by *Load Previous
    #: Settings*) imports ``PIL`` and fails ``PIL.Image``. Every other name is proven
    #: by importing it: ``cv2`` / ``numpy`` load their binaries in ``__init__``.
    _IMPORT_PROBES = {"PIL": "PIL.Image"}

    #: Environment variable naming the on-demand install dir in place of the
    #: profile's ``scripts/addons/modules`` (:meth:`_engine_install_dirs`).
    PACKAGES_DIR_ENV = "BLENDERTK_PACKAGES_DIR"

    #: Set once :meth:`CoreUtils.undo_push` has warned that a push failed (once per session).
    _undo_push_warned = False

    #: The handles of the open :meth:`CoreUtils.undo_chunk` blocks: only the outermost one's push counts.
    _undo_chunks: list = []
    #: What :meth:`_delete_object` set aside in a preview's pass, ``(object, its name)``; None outside one.
    _set_aside: Any = None
    #: How many steps :meth:`CoreUtils.undo_push` has pushed.
    _undo_pushed = 0

    @staticmethod
    def _in_sculpt_mode() -> bool:
        """Whether Blender is in Sculpt Mode, asked of the window: with none in context, as in
        a panel's slot, ``bpy.context.mode`` says OBJECT whatever the mode is."""
        import bpy

        with CoreUtils.window_context_override():
            return bpy.context.mode == "SCULPT"

    @staticmethod
    def _undo_ahead(name: str) -> None:
        """Take the step an undo of the edit *name* goes back to, for one that no
        :meth:`CoreUtils.undo_chunk` can stand around: it lasts over several events, or
        leaves Sculpt Mode before its chunk opens. Inside a chunk, and in any other mode, it
        needs none."""
        if not _CoreUtilsInternal._undo_chunks and _CoreUtilsInternal._in_sculpt_mode():
            CoreUtils.undo_push(f"Before {name}")

    @staticmethod
    def _slot_fcurves(action, slot=None):
        """The fcurves of ``action``, all of them or the ones ``slot`` holds: the kernel's, so
        every layer reads an action the one way (``AnimUtils`` builds on it). They live in
        per-slot channelbags (``layers → strips → channelbag(slot)``), those of a file saved
        before actions had slots too: Blender gives each a slot as it opens the file."""
        return [fc for bag in _CoreUtilsInternal._channelbags(action, slot) for fc in bag.fcurves]

    @staticmethod
    def _channelbags(action, slot=None):
        """The channelbags of ``action``, or only those of ``slot``."""
        strips = [strip for layer in action.layers for strip in layer.strips]
        if slot is None:
            return [bag for strip in strips for bag in strip.channelbags]
        return [bag for bag in (strip.channelbag(slot) for strip in strips) if bag is not None]

    @staticmethod
    def _remove_fcurve(action, slot, fc):
        """Remove ``fc`` from ``action``, out of ``slot``'s channelbags or any: the kernel's
        remover, beside its reader (``AnimUtils`` builds on it).

        Returns ``True`` when the curve was found and removed, ``False`` when it was
        not there: a caller reporting "did anything change" has to tell those apart,
        and a bare ``return`` cannot.
        """
        for bag in _CoreUtilsInternal._channelbags(action, slot):
            if fc in list(bag.fcurves):
                bag.fcurves.remove(fc)
                return True
        return False

    #: The channels of an object's own transform.
    _TRANSFORM = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")

    @staticmethod
    def new_action(held, take, plays=True):
        """A new action of the data-block *held* for *take* (named ``<held>|<take>``), and the
        channelbag that holds its curves.

        Parameters:
            held: An object, or any other data-block that can be animated.
            take (str): The take's name.
            plays (bool): Make it the action *held* plays.

        Returns:
            tuple: ``(action, channelbag)``.
        """
        import bpy
        from bpy_extras import anim_utils

        action = bpy.data.actions.new(f"{held.name}|{take}")
        action.use_fake_user = True
        slot = action.slots.new(held.id_type, "Slot")
        if plays:
            data = held.animation_data or held.animation_data_create()
            data.action, data.action_slot = action, slot
        return action, anim_utils.action_ensure_channelbag_for_slot(action, slot)

    @staticmethod
    def bag_of(held, take=""):
        """The channelbag of the action that plays the data-block *held*, its curves: its
        own, or that of a new action (:meth:`new_action`).

        Parameters:
            held: An object, or any other data-block that can be animated.
            take (str): The take a new action is named for (by default, a Maya scene's own).
        """
        from bpy_extras import anim_utils

        data = held.animation_data
        if data is not None and data.action is not None and data.action_slot is not None:
            return anim_utils.action_ensure_channelbag_for_slot(data.action, data.action_slot)
        return CoreUtils.new_action(held, take or ptk.MaNodes.TAKE)[1]

    @staticmethod
    def _animating(ad):
        """``(action, slot)`` that animates the ID owning *ad*, or ``(None, None)``.

        An action animates an ID only through the slot assigned to it. Assigning
        an action whose slots all belong to other IDs leaves the new holder with
        NO slot, and Blender does not animate it -- so reading "no slot" as
        "every channelbag" (what :meth:`_slot_fcurves` does for an action-wide
        read) reached other IDs' channels: key edits through the holder moved
        the owner's keys.
        An action with no slot at all, a new one, is the holder's to fill.
        """
        action = ad.action if ad is not None else None
        if action is None or (ad.action_slot is None and len(action.slots)):
            return None, None
        return action, ad.action_slot

    @staticmethod
    def _resolve_prop_container(obj, data_path):
        """``(container, prop_name)`` for an fcurve's ``data_path`` on ``obj`` — resolves nested
        paths (``pose.bones["Bone"].location``) via ``path_resolve``, a custom property by its
        name in its brackets (``["amount"]``). Shared by :func:`_get_path_value` /
        :func:`_set_path_value`."""
        if data_path.endswith('"]') and '["' in data_path:
            container_path, _open, prop = data_path.rpartition('["')
            return (obj.path_resolve(container_path) if container_path else obj), f'["{prop}'
        if "." in data_path:
            container_path, prop = data_path.rsplit(".", 1)
            return obj.path_resolve(container_path), prop
        return obj, data_path

    @staticmethod
    def _get_path_value(obj, data_path, array_index):
        """Read ``obj``'s CURRENT property value at ``data_path``/``array_index`` (an fcurve's
        addressing pair) — the read-side mirror of :func:`_set_path_value`, used by
        ``AnimUtils.transfer_keyframes``'s relative mode to snapshot a target's own pose before it's
        overwritten. Returns ``None`` for an exotic/unresolvable path or a property that doesn't
        exist on ``obj`` (e.g. a custom attribute present on the source only)."""
        try:
            container, prop = _CoreUtilsInternal._resolve_prop_container(obj, data_path)
            current = container.path_resolve(prop)
            if array_index >= 0 and hasattr(current, "__len__") and not isinstance(current, str):
                return current[array_index]
            return current
        except Exception:
            return None

    @staticmethod
    def _set_path_value(obj, data_path, array_index, value):
        """Write ``value`` to ``obj``'s property at ``data_path``/``array_index`` (an fcurve's
        addressing pair). Resolves nested paths (``pose.bones["Bone"].location``) and array indices
        via ``path_resolve``. Returns True on success, False for an exotic/unresolvable path."""
        try:
            from bpy.utils import unescape_identifier

            container, prop = _CoreUtilsInternal._resolve_prop_container(obj, data_path)
            current = container.path_resolve(prop)
            if array_index >= 0 and hasattr(current, "__len__") and not isinstance(current, str):
                current[array_index] = value
            elif prop.startswith("["):
                container[unescape_identifier(prop[2:-2])] = value
            else:
                setattr(container, prop, value)
            return True
        except (
            Exception
        ):  # exotic / unresolvable data path — leave the caller's fallback in place
            return False

    @staticmethod
    def _nla_fcurves(owner) -> list:
        """``(strip, fcurve)`` of each curve that the NLA strips of the data-block *owner* play, one that a
        meta strip holds too, those of a muted track or strip left out."""
        ad = getattr(owner, "animation_data", None)
        strips = [strip for track in (ad.nla_tracks if ad is not None else ()) if not track.mute for strip in track.strips]
        found = []
        for strip in strips:  # what a meta strip holds joins the list as it is read
            action, slot = _CoreUtilsInternal._animating(strip)
            if strip.mute:
                continue
            strips += strip.strips
            if action is not None:
                found += [(strip, fc) for fc in _CoreUtilsInternal._slot_fcurves(action, slot)]
        return found

    #: A step of a data path: a name, or what stands in brackets.
    _PATH_STEP = re.compile(r'\w+|\["(?:[^"\\]|\\.)*"\]|\[\d+\]')

    @staticmethod
    def _property_at(owner, path: str) -> tuple:
        """``(what holds the property that the data *path* of the data-block *owner* leads to, its name there,
        the data-blocks the path goes through)``: a part of the property (``.x``, ``[3][0]``) is the property,
        and a custom property's name keeps its brackets. The name is empty where *path* ends at no property."""
        import bpy

        holder, name, blocks = owner, "", [owner]
        for step in _CoreUtilsInternal._PATH_STEP.finditer(path):
            try:
                found = owner.path_resolve(path[: step.end()])
            except ValueError:  # none such, or what is no step of Blender's own
                found = None
            if isinstance(found, bpy.types.bpy_struct):
                holder, name = found, ""
                blocks += [found.id_data] if found.id_data not in blocks else []
            else:
                name = name or step.group()
        return holder, name, blocks

    @staticmethod
    def _is_set_alone(holder, name: str) -> bool:
        """Whether nothing but a person, a key or a driver sets the property *name* of *holder*, so one that
        neither plays is still. A place, a matrix, a size and a point of a shape are worked out as the scene
        is, and of what is not known the same is said."""
        import bpy

        if name.startswith("["):  # a custom property
            return True
        kept = (bpy.types.ID, bpy.types.PoseBone, bpy.types.Constraint, bpy.types.Modifier, bpy.types.ShapeKey, bpy.types.Node, bpy.types.NodeSocket)
        known = holder.bl_rna.properties.get(name) if isinstance(holder, kept) else None
        return known is not None and known.is_animatable and not (known.is_readonly or known.is_runtime or known.type not in ("BOOLEAN", "INT", "FLOAT", "ENUM") or known.subtype == "MATRIX")

    #: Whether a frame is being evaluated again until it is settled (:meth:`_settler`).
    _settling = False

    @staticmethod
    def _number_at(owner, path: str) -> Optional[tuple]:
        """The number that the property at *path* of the data-block *owner* holds: ``(type, least, most,
        whether it is an array, its name where it is stored)``, the last None where it is set as any
        property is. None of a choice or a text.

        Raises:
            ValueError: Nothing is there.
        """
        from bpy.utils import unescape_identifier

        container, name = CoreUtils._resolve_prop_container(owner, path)
        if name.startswith("["):  # a custom property
            name = unescape_identifier(name[2:-2])
            value, limits = container.get(name), {}
            if value is None:
                raise ValueError(path)
            array = hasattr(value, "__len__") and not isinstance(value, str)
            kind = type(value[0] if array and len(value) else value)
            with suppress(AttributeError, KeyError, TypeError):
                limits = container.id_properties_ui(name).as_dict()
            low, high, stored = limits.get("min"), limits.get("max"), name
        else:
            known = container.bl_rna.properties.get(name)
            if known is None:
                raise ValueError(path)
            array, kind = getattr(known, "is_array", False), {"FLOAT": float, "INT": int, "BOOLEAN": bool}.get(known.type)
            low, high = getattr(known, "hard_min", None), getattr(known, "hard_max", None)
            stored = name if known.is_runtime else None  # an add-on's, whose update function a plain write runs
        if kind not in (float, int, bool):
            return None
        return kind, -math.inf if low is None else low, math.inf if high is None else high, array, stored

    @staticmethod
    def _set_ahead(owner, paths, at: float, every: bool) -> bool:
        """Give each of the properties *paths* of the data-block *owner* (``{path: its number}``, as
        :meth:`_number_at` tells it) what its key curves say at frame *at*, with *every* one that holds the
        value already too. Whether one is left as it is: NLA strips play it, which no one curve says, or it
        is no number (to write a rotation mode turns the rotation)."""
        ad = owner.animation_data
        mixed = ad is not None and ad.use_nla and any(len(track.strips) for track in ad.nla_tracks)
        if ad is None or ad.action is None and not mixed:
            return False
        played = CoreUtils.animating_fcurves(owner)
        if mixed:
            return any(fc.data_path in paths for fc in (*played, *(fc for _strip, fc in CoreUtils._nla_fcurves(owner))))
        said, left = {}, False
        for fc in played:
            if (path := fc.data_path) in paths and not fc.mute and fc.is_valid and not fc.is_empty:
                said.setdefault(path, {})[fc.array_index] = fc.evaluate(at)
        for path, values in said.items():  # a property whole: each write has Blender update what holds it
            if paths[path] is None:
                left = True
                continue
            kind, low, high, array, stored = paths[path]
            try:
                container, name = CoreUtils._resolve_prop_container(owner, path)
                now = container.path_resolve(name)
            except ValueError:  # gone since, a constraint say
                continue
            for index, value in values.items():  # as Blender reads a curve for one
                values[index] = value >= 1.0 if kind is bool else kind(min(max(value, low), high))
            now = list(now) if array else now
            whole = [values.get(index, held) for index, held in enumerate(now)] if array else next(iter(values.values()))
            if not every and whole == now:
                continue
            if stored is None:
                setattr(container, name, whole)
                continue
            if not name.startswith("["):
                container = container.bl_system_properties_get()
            if container is None or stored not in container:  # never set, or an add-on's own function sets it
                left = True
                continue
            container[stored] = whole
            owner.update_tag()
        return left

    @staticmethod
    def _evaluations(path: str) -> int:
        """How many times a frame is evaluated until what a driver gives the property at *path* stands, where
        another driver of its data-block writes the held values back: once where it waits for that."""
        if path.startswith("["):
            return CoreUtils.SETTLED_CUSTOM
        return CoreUtils.SETTLED if path.startswith("pose.bones[") else 1

    @staticmethod
    def _settler(scene, apart: bool = False) -> Optional[Callable[..., None]]:
        """The ``frame_change_pre`` handler under which each frame of *scene* reads as that frame
        (:meth:`CoreUtils.frame_player` says why), or None where nothing in it is driven. *apart* as
        :meth:`CoreUtils.frames_settled` takes it. Its ``early`` are the data-blocks it evaluates a frame again
        for; those that are ``alone`` in a scene, its ``aside``, are settled there, and the frame evaluated once."""
        import bpy

        graphs = [layer.depsgraph for layer in scene.view_layers if layer.depsgraph is not None]
        elsewhere = {  # another scene's keep that scene's frame, but for those this one evaluates
            obj  # each asked: what a constraint alone brings in is not in Depsgraph.ids
            for obj in {obj for other in bpy.data.scenes if other != scene for obj in other.objects} - {*scene.objects}
            if not any(obj.evaluated_get(graph).is_evaluated for graph in graphs)
        }
        driven, early = {}, {}  # {what may be read too early: how many times it is evaluated}
        for held in CoreUtils.all_ids():
            for owner in (held, getattr(held, "node_tree", None)) if held not in elsewhere else ():
                ad = getattr(owner, "animation_data", None)
                if ad is None or not len(ad.drivers):
                    continue
                driven[owner] = known = {}
                for path in {fc.data_path for fc in ad.drivers}:
                    with suppress(ValueError):
                        known[path] = CoreUtils._number_at(owner, path)
                # A property of its own, or a bone's, that a driver works out, and something else that has a driver,
                # were it of what is gone since: a constraint that was cleared leaves its driver behind.
                times = max((CoreUtils._evaluations(fc.data_path) for fc in ad.drivers if not fc.mute and fc.data_path in known), default=1)
                if times > 1 and any(CoreUtils._evaluations(fc.data_path) == 1 for fc in ad.drivers):
                    early[owner] = times
        if not driven:
            return None
        every = True

        def settle(stepped, *_):
            nonlocal every
            at = stepped.frame_current_final
            if _CoreUtilsInternal._settling or stepped != scene or at == settle.settled:
                return
            settle.settled, left = at, dict(early)
            for owner, paths in driven.items():
                try:
                    if _CoreUtilsInternal._set_ahead(owner, paths, at, every):
                        left.setdefault(owner, CoreUtils.SETTLED)
                except ReferenceError:  # removed since
                    continue
            every = False
            now, aside = (stepped.frame_current, stepped.frame_subframe), settle.aside
            alone = {owner: left.pop(owner) for owner in settle.alone if owner in left}
            _CoreUtilsInternal._settling = True
            try:
                for _ in range(max(alone.values(), default=0)):
                    aside.frame_set(now[0], subframe=now[1])
                for owner in alone:  # what is written back over the driver's is what the object held: the frame's own now
                    with suppress(ReferenceError):  # removed since
                        owner.update_tag(refresh={"OBJECT"})
                if not left:
                    return
                stepped.frame_set(now[0], subframe=now[1])
                for turn in range(2, max(left.values())):  # Blender evaluates it once more, after this
                    CoreUtils._evaluate_again(stepped, [owner for owner, times in left.items() if times > turn])
            finally:
                _CoreUtilsInternal._settling = False
            for owner in left if apart else ():  # the copy it evaluates starts from what is settled here
                with suppress(ReferenceError):
                    owner.update_tag()

        settle.early, settle.aside, settle.alone = early, None, ()
        return settle

    @staticmethod
    def _player(scene, settle, again) -> Callable[..., None]:
        """``go(frame, subframe=0.0)``, which takes *scene* to a frame between the handlers *settle*
        (:meth:`_settler`) and *again* (:meth:`_bent_again`)."""

        def go(frame, subframe: float = 0.0) -> None:
            with CoreUtils._round_each_frame(settle, again):
                scene.frame_set(frame, subframe=subframe)

        return go

    @staticmethod
    def _evaluate_again(scene, owners) -> None:
        """Have Blender work out what plays of the data-blocks *owners*, and what follows them, once more at the
        frame *scene* is at, and nothing else of it."""
        import bpy

        for owner in owners:
            with suppress(ReferenceError):  # removed since
                owner.update_tag(**({"refresh": {"TIME"}} if isinstance(owner, bpy.types.Object) else {}))
        for layer in scene.view_layers:  # not by ViewLayer.update, which has a scene no window shows write to the originals
            if layer.depsgraph is not None:
                layer.depsgraph.update()

    @staticmethod
    def _bent_again(scene) -> Optional[Callable[..., None]]:
        """The ``frame_change_post`` handler under which each mesh that hangs under a lattice by the parent
        type that bends it is drawn, at each frame of *scene*, from where it stands at that frame
        (:meth:`CoreUtils.frame_player` says why), or None where there is none."""
        import bpy

        bent = [obj for obj in bpy.data.objects if obj.parent_type == "LATTICE" and obj.parent is not None]

        def again(stepped, *_):
            for obj in bent if stepped == scene else ():
                with suppress(ReferenceError):  # removed since
                    obj.update_tag(refresh={"DATA"})  # Blender works out what is tagged here before the frame is read

        return again if bent else None

    @staticmethod
    def _played_values() -> dict:
        """``{(data-block, path, index): value}`` of all that keys, NLA strips and drivers play, the strips'
        own settings and the camera a scene's markers cut to among it (``None``: a person took it away), and
        of what stands beside it (:meth:`_beside_played`), whole (-1)."""
        import bpy

        found = {}
        for held in CoreUtils.all_ids():
            for owner in (held, getattr(held, "node_tree", None)):
                ad = getattr(owner, "animation_data", None)
                if ad is not None:
                    played = (*CoreUtils.animating_fcurves(owner), *(fc for _strip, fc in CoreUtils._nla_fcurves(owner)), *ad.drivers)
                    said = [(fc.data_path, fc.array_index) for fc in played]
                    for strip in (strip for track in ad.nla_tracks for strip in track.strips if len(strip.fcurves)):
                        said += [(f"{strip.path_from_id()}.{fc.data_path}", fc.array_index) for fc in strip.fcurves]
                    for path, index in said:
                        if (value := CoreUtils._get_path_value(owner, path, index)) is not None:
                            found[owner, path, index] = value
                    found.update({(owner, path, -1): value for path, value in CoreUtils._beside_played(owner)})
        found.update({(scene, "camera", -1): scene.camera for scene in bpy.data.scenes if any(marker.camera for marker in scene.timeline_markers)})
        return found

    @staticmethod
    def _beside_played(owner):
        """``(path, value)`` of what Blender's glTF writer sets of an animated data-block besides what plays:
        an object's own channels (it puts the place back in the world's terms, a constraint's part with it),
        those of a skeleton's bones and each shape's value (it rests them between two actions)."""
        import bpy

        if isinstance(owner, bpy.types.Object):
            for where, held in (("", owner), *((f"{bone.path_from_id()}.", bone) for bone in (owner.pose.bones if owner.pose else ()))):
                yield from ((where + name, tuple(getattr(held, name))) for name in CoreUtils._TRANSFORM)
        elif isinstance(owner, bpy.types.Key):
            yield from ((f"{block.path_from_id()}.value", block.value) for block in owner.key_blocks)

    @staticmethod
    @contextmanager
    def _round_each_frame(before: Optional[Callable[..., None]], after: Optional[Callable[..., None]]):
        """Blender runs *before* and *after*, where there is one, before and after it evaluates a frame, while
        the block runs."""
        import bpy

        if before is not None:
            before.settled = None  # Blender asks once for each view layer of a frame
        run = ((bpy.app.handlers.frame_change_pre, before), (bpy.app.handlers.frame_change_post, after))
        for handlers, handler in run:
            if handler is not None:
                handlers.append(handler)
        try:
            yield
        finally:
            for handlers, handler in run:
                if handler in handlers:
                    handlers.remove(handler)

    @staticmethod
    def _silence(owner, paths) -> Callable[[], None]:
        """Mute what sets any of the plain properties *paths* of the data-block *owner*: its keys, those of
        its NLA strips, its drivers. What is returned has them speak again."""
        ad = getattr(owner, "animation_data", None)
        if ad is None:
            return lambda: None
        keyed = [*CoreUtils.animating_fcurves(owner), *(fc for _strip, fc in CoreUtils._nla_fcurves(owner))]
        muted = [fc for fc in keyed if fc.data_path in paths and not fc.mute]
        driven = [path for path in paths if (fc := ad.drivers.find(path)) is not None and not fc.mute]
        for fc in (*muted, *map(ad.drivers.find, driven)):
            fc.mute = True

        def speak() -> None:
            for fc in muted:
                try:
                    fc.mute = False
                except ReferenceError:
                    continue
            for path in driven:  # found again: the work between may have removed one
                try:
                    fc = owner.animation_data.drivers.find(path) if owner.animation_data else None
                except ReferenceError:
                    return
                if fc is not None:
                    fc.mute = False

        return speak

    @staticmethod
    def _own_action(held) -> None:
        """Give the data-block *held* an action of its own where another plays its keys too, or a library
        holds them: a copy, the slot kept. What writes keys over those *held* has calls it first."""
        ad = held.animation_data
        action, slot = _CoreUtilsInternal._animating(ad)
        if slot is None or action.is_editable and all(user == held for user in slot.users()):
            return
        ad.action = action.copy()
        ad.action_slot = ad.action.slots[slot.identifier]

    @staticmethod
    def _recompile_drivers(objects=None):
        """Force-recompile the drivers on *objects* (default: every object carrying one).

        A script-built driver caches a stale compile until its expression is re-assigned in a
        step separate from its creation, after the depsgraph has settled its relations -- and
        an undo push re-stales it. The one definition behind ``RigUtils.refresh_drivers`` and
        :meth:`CoreUtils.undo_checkpoint`.
        """
        import bpy

        if objects is None:
            objects = [o for o in bpy.data.objects if o.animation_data]
        # A target's evaluated copy holds what it had at its last update, and
        # a custom property set from Python tags nothing: a driver reading one
        # a rig just added read it as missing, divided by zero and stayed
        # invalid (measured: a wheel rig's height). Tagged, the update below
        # brings each target's copy current.
        for obj in objects:
            ad = getattr(obj, "animation_data", None)
            for d in ad.drivers if ad else ():
                for var in d.driver.variables:
                    for target in var.targets:
                        if target.id is not None:
                            target.id.update_tag()
        bpy.context.view_layer.update()  # settle new drivers + relations first
        for obj in objects:
            ad = getattr(obj, "animation_data", None)
            for d in ad.drivers if ad else ():
                d.driver.expression = d.driver.expression  # re-assign -> recompile

    @staticmethod
    def _object_mode(fn):
        """Run ``fn`` in OBJECT mode, restoring the caller's prior mode afterward.

        Blender's object operators (``transform_apply``, ``origin_set``, ``modifier_apply``) require
        OBJECT mode and raise from a component/edit context. This guard makes the helpers that wrap
        them safe to call from anywhere. Shared by ``xform_utils`` and ``edit_utils``.

        The whole body runs under :func:`window_context_override`: the guarded helpers (and the
        ``mode_set`` calls here) invoke operators whose poll/exec read *screen-context* members
        (``edit_object``, ``selected_editable_objects``), which are dead when tentacle drives a slot
        from its Qt event-pump timer (``bpy.context.window`` is ``None``) — the mode switch itself
        poll-failed from Edit Mode in exactly that state. The override is a no-op when a window is
        already active, so decorated helpers stay headless-safe.

        The objects given are evaluated first (:meth:`_evaluate_given`), so ``fn`` reads where they
        stand and how large they are now. A block that is no function of its own: :meth:`_in_object_mode`.
        """

        @wraps(fn)
        def wrapper(*args, **kwargs):
            with _CoreUtilsInternal._in_object_mode((*args, *kwargs.values())):
                return fn(*args, **kwargs)

        return wrapper

    @staticmethod
    @contextmanager
    def _in_object_mode(given=()):
        """Run a block as :meth:`_object_mode` runs a function, *given* its arguments."""
        import bpy

        with CoreUtils.window_context_override():
            view_layer = bpy.context.view_layer
            active = view_layer.objects.active
            prior = getattr(active, "mode", "OBJECT")
            if prior == "EDIT":
                with _CoreUtilsInternal._edits_left():
                    _CoreUtilsInternal._evaluate_given(given)
                    yield
                return
            if prior != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            try:
                _CoreUtilsInternal._evaluate_given(given)
                yield
            finally:
                if prior != "OBJECT" and active is not None:
                    # The block may have re-activated one of its targets (the helpers select what
                    # they operate on); mode_set acts on the ACTIVE object, so restore the caller's
                    # active first or the wrong object ends up in edit mode.
                    try:
                        view_layer.objects.active = active
                        bpy.ops.object.mode_set(mode=prior)
                    except (RuntimeError, ReferenceError):
                        pass  # active was deleted by the block, or the mode no longer applies

    @staticmethod
    @contextmanager
    def _edits_left():
        """Run a block with no object of the window's view layer in Edit Mode, what was edited in
        the data of each; each that was, and no other, is in it again after.

        ``mode_set`` goes by the active object alone: it takes out what is of that one's type, and
        takes in all that is selected beside it, whoever was in before. So each goes in by itself,
        nothing selected, a hidden one shown meanwhile (:meth:`CoreUtils.visible_override`). What is
        selected stays the block's; what is active too, but where it was one of those edited."""
        import bpy

        with CoreUtils.window_context_override():
            layer = bpy.context.view_layer
            active = layer.objects.active
            edited = [obj for obj in _CoreUtilsInternal._layer_objects(layer) if obj.mode == "EDIT"]
            keep = active if active in edited else None
            for obj in edited:
                if obj.mode == "EDIT":  # not taken out with another of its type
                    layer.objects.active = obj
                    bpy.ops.object.mode_set(mode="OBJECT")
            if edited:
                layer.objects.active = active
            try:
                yield
            finally:
                if edited:
                    _CoreUtilsInternal._edit_again(layer, edited, keep)

    @staticmethod
    def _edit_again(layer, edited, active) -> None:
        """Have the objects *edited* of the view *layer* in Edit Mode, and *active* the active one
        (``None``: the one that is); one that was removed, or cannot be, is passed over."""
        import bpy

        now = layer.objects.active
        chosen = [obj for obj in _CoreUtilsInternal._layer_objects(layer) if obj.select_get(view_layer=layer)]
        for obj in chosen:
            obj.select_set(False, view_layer=layer)
        for obj in edited:
            with suppress(ReferenceError, RuntimeError):
                layer.objects.active = obj
                shown = bpy.ops.object.mode_set.poll() and obj.visible_get(view_layer=layer)
                with nullcontext() if shown else CoreUtils.visible_override(obj):
                    bpy.ops.object.mode_set(mode="EDIT")
        for obj in chosen:
            obj.select_set(True, view_layer=layer)
        with suppress(ReferenceError):
            layer.objects.active = now
            if active is not None:
                layer.objects.active = active

    @staticmethod
    def _with_children(objects) -> list:
        """*objects*, each followed by all beneath it, once each: the order of ``children_recursive``,
        which walks the whole file a call."""
        import bpy

        beneath = {}
        for obj in bpy.data.objects:
            beneath.setdefault(obj.parent, []).append(obj)
        found, left = {}, list(objects)[::-1]
        while left:
            obj = left.pop()
            if obj not in found:
                found[obj] = None
                left += beneath.get(obj, ())[::-1]
        return list(found)

    @staticmethod
    def _evaluate_given(arguments) -> None:
        """Bring the objects among *arguments* (each alone or in a list) up to date.

        ``matrix_world`` and the bounds of one just moved or edited are the old ones until the next
        evaluation. And Blender evaluates nothing it shows in no view (*Disable in Viewports*, an excluded
        collection): ``matrix_world`` and the bounds are what they last were, or nothing at all
        after an undo or a file is opened, and a tool that reads them works on another place.
        Shown for one evaluation, the object holds the right ones from then on.
        """
        import bpy

        layer = _CoreUtilsInternal._active_view_layer()
        given, unseen = False, []
        for argument in arguments:
            for item in argument if isinstance(argument, (list, tuple, set)) else (argument,):
                try:
                    if isinstance(item, bpy.types.Object):
                        given = True
                        if not item.visible_get(view_layer=layer):
                            unseen.append(item)
                except ReferenceError:  # removed
                    continue
        if given:
            layer.update()
        if unseen:  # an eye that is closed hides an object from the view alone
            depsgraph = _CoreUtilsInternal._evaluated_depsgraph()
            unseen = [obj for obj in unseen if not obj.evaluated_get(depsgraph).is_evaluated]
        if unseen:
            with CoreUtils.visible_override(unseen):
                layer.update()

    @staticmethod
    def _delete_object(obj) -> None:
        """Delete *obj*, and its data and its action where nothing else uses them. A tool deletes a person's object by this:
        in a preview's pass it only leaves the scene and its name, so that a rollback has all of it back,
        what refers to it too, and the commit ends it."""
        import bpy

        aside = _CoreUtilsInternal._set_aside
        if aside is not None:
            aside.append((obj, obj.name))
            obj.name = f".previewed {obj.name}"
            for home in list(obj.users_collection):
                home.objects.unlink(obj)
            return
        held = (obj.data, obj.animation_data and obj.animation_data.action)
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.batch_remove([one for one in held if one is not None and one.users == 0])

    @staticmethod
    def _is_there(held) -> bool:
        """Whether *held*, a data-block or ``None``, is still in the file: a reference outlives what it names."""
        try:
            return held is not None and bool(held.name)
        except ReferenceError:
            return False

    @staticmethod
    def _editable(objects, tool, data=False) -> list:
        """Those of *objects* that are this file's own, with *data* what they draw too. What a library
        holds is read from it again at each opening and no undo restores it, so a change made here
        would be lost: such an object is left out, and *tool* says so."""

        def own(obj):
            return obj.is_editable and not (data and obj.data and not obj.data.is_editable)

        theirs = [obj.name for obj in objects if not own(obj)]
        if theirs:
            print(f"[{tool}] Skipped {', '.join(theirs)}: linked from a library.")
        return [obj for obj in objects if own(obj)]

    @staticmethod
    def _is_flat(obj) -> bool:
        """Whether a scale of *obj* is zero, which leaves no way back from the world to its own points."""
        return min(map(abs, obj.matrix_world.to_scale())) < 1e-9

    @staticmethod
    @contextmanager
    def _operating_on(objects, tool, data=True, read=()):
        """Yield *objects* selected alone, the first active: what an object operator acts on.

        An operator passes over an object that takes no select (hidden, in a collection that is),
        and says nothing; one in an excluded collection raises as it is selected. Such objects are
        shown while the block runs (:meth:`CoreUtils.visible_override`). One that takes no select
        even then is left out, and *tool* says so; so is what a
        library holds (:meth:`_editable`, *data* where the operator writes the objects' data), but
        not one among *read*, which the operator only reads.

        Yields:
            list: The objects selected, in the order given; empty when there is none, the selection
            left as it is.
        """
        objects = list(dict.fromkeys(o for o in objects if o is not None))
        written = _CoreUtilsInternal._editable([o for o in objects if o not in read], tool, data)
        objects = [o for o in objects if o in read or o in written]
        if not objects:
            yield []
            return
        with CoreUtils.window_context_override():
            taken = CoreUtils.select(objects)
            unseen = [o for o in objects if o not in set(taken)]
            with CoreUtils.visible_override(unseen):
                if unseen:
                    _CoreUtilsInternal._active_view_layer().update()
                    taken = CoreUtils.select(objects)
                    left = [o.name for o in objects if o not in set(taken)]
                    if left:
                        print(f"[{tool}] Skipped {', '.join(left)}: cannot be selected.")
                yield taken

    @staticmethod
    def _blender_python_exe():
        """Blender's *bundled* Python interpreter (``sys.executable`` is the Blender binary, not a
        python — so it can't be driven with ``-m pip``). Looks in ``<sys.prefix>/bin`` for the
        python launcher; falls back to ``sys.executable``. The one copy: the Qt bootstrap
        (``QtBootstrap`` / ``QtRuntime``) and ``EnvUtils.python_executable`` call it."""
        import sys

        for name in ("python.exe", "python3.exe", "python", "python3"):
            exe = os.path.join(sys.prefix, "bin", name)
            if os.path.isfile(exe):
                return exe
        return sys.executable

    @staticmethod
    def _engine_install_dirs():
        """(target, legacy) provisioning dirs for on-demand installs, from ``bpy``.

        *target* is ``<user scripts>/addons/modules`` — Blender puts it on
        ``sys.path`` natively (even before it exists) **after** the bundled
        site-packages, so nothing provisioned there can ever shadow a dist
        Blender ships (probed 2026-08-24: idx 11 vs bundled idx 9). *legacy* is
        the old ``<user scripts>/modules`` target — that one sits at ``sys.path``
        index 0, AHEAD of the bundled site-packages, which is exactly the
        shadowing hazard the move exists to close.

        ``BLENDERTK_PACKAGES_DIR`` names *target* instead (created): a test run
        (``tests/run_tests.py``) points it into its temp root, so provisioning
        under test never writes the user's profile -- what the profile already
        holds stays on ``sys.path``, read-only.

        Raises whatever ``bpy`` raises outside Blender — callers gate on that.
        """
        import os
        import bpy

        legacy = os.path.join(bpy.utils.user_resource("SCRIPTS"), "modules")
        pinned = os.environ.get(_CoreUtilsInternal.PACKAGES_DIR_ENV)
        if pinned:
            os.makedirs(pinned, exist_ok=True)
            return os.path.normpath(pinned), os.path.normpath(legacy)
        target = bpy.utils.user_resource("SCRIPTS", path="addons/modules", create=True)
        return os.path.normpath(target), os.path.normpath(legacy)

    @staticmethod
    def _ensure_packages(pkgs, add_to_path=True):
        """Install any of ``{pip_spec: import_name}`` that is not importable.

        Blender's provisioning policy, package-agnostic: resolver-aware install
        into the per-version ``addons/modules`` dir (natively on ``sys.path`` at
        TAIL precedence — see :meth:`_engine_install_dirs`), driven against
        Blender's **bundled** interpreter via
        :meth:`pythontk.PackageManager.install_targeted` — pip's own resolver
        plans against the bundled site-packages, so a dep Blender already ships
        (numpy) is never re-downloaded or duplicated the way a raw
        ``pip install --target`` would. Then re-resolve importability.
        Backs both :meth:`CoreUtils.ensure_packages` and the Pillow-specific
        :meth:`CoreUtils.ensure_image_deps`.
        """
        import os
        import re
        import sys
        import shutil
        import logging
        import importlib
        import importlib.util

        def _importable(imp):
            # Proven by IMPORTING, not ``find_spec``: a package can be found and still
            # not import (see ``_IMPORT_PROBES``), which read as available and so was
            # never provisioned.
            try:
                importlib.import_module(_CoreUtilsInternal._IMPORT_PROBES.get(imp, imp))
                return True
            except Exception:
                return False

        def _available():
            return [imp for imp in pkgs.values() if _importable(imp)]

        def _found_at(imp):
            """Where the top-level package is found, or None."""
            try:
                spec = importlib.util.find_spec(imp.split(".")[0])
            except (ImportError, ValueError):
                return None
            if spec is None:
                return None
            return spec.origin or next(
                iter(spec.submodule_search_locations or []), None
            )

        available = _available()
        missing = [spec for spec, imp in pkgs.items() if imp not in available]
        if not missing:
            return available

        try:
            install_dir, legacy_dir = _CoreUtilsInternal._engine_install_dirs()
        except Exception:
            # Not in Blender — the caller's interpreter must supply these.
            return available

        log = logging.getLogger(__name__)
        try:
            if any(n.endswith(".dist-info") for n in os.listdir(legacy_dir)):
                # Installs from the pre-2026-08 policy: they sit AHEAD of the
                # bundled site-packages and can shadow dists Blender ships.
                log.warning(
                    f"[ensure_packages] pip-installed content found in the legacy "
                    f"top-precedence dir {legacy_dir!r}; it can shadow Blender's "
                    f"bundled packages — consider moving it to {install_dir!r}."
                )
        except OSError:
            pass

        # Found but not importable: while its dist-info sits in the install dir, pip's
        # plan reads it as satisfied and installs nothing. Drop that dist-info so the
        # plan installs this interpreter's build, whose --upgrade apply replaces the
        # package folder. Only in OUR dir: a copy elsewhere is reported, not touched.
        broken = {}
        for spec, imp in pkgs.items():
            where = _found_at(imp) if spec in missing else None
            if not where:
                continue
            broken[spec] = imp
            if not ptk.FileUtils.is_under(where, install_dir):
                log.warning(
                    f"[ensure_packages] {imp!r} is found at {where!r} but does not "
                    "import (built for another Python?); it lies outside "
                    f"{install_dir!r}, so it is left for you to remove."
                )
                continue
            dist = re.sub(
                r"[-_.]+", "_", re.match(r"\s*([\w.-]+)", spec).group(1)
            ).lower()
            try:
                entries = os.listdir(install_dir)
            except OSError:
                entries = []
            for entry in entries:
                name = entry[: -len(".dist-info")].rpartition("-")[0]
                if (
                    entry.endswith(".dist-info")
                    and re.sub(r"[-_.]+", "_", name).lower() == dist
                ):
                    log.info(
                        f"[ensure_packages] {imp!r} does not import; reinstalling "
                        f"({entry} dropped)."
                    )
                    shutil.rmtree(os.path.join(install_dir, entry), ignore_errors=True)

        pm = ptk.PackageManager(python_path=_CoreUtilsInternal._blender_python_exe())
        try:
            pm.install_targeted(missing, install_dir)
        except Exception as error:
            # The actual install is reported by the importability re-check
            # below, so a pip-layer complaint is debug-level.
            log.debug(f"[ensure_packages] pip note for {missing!r}: {error}")

        # Trust the import, not the exit code: make the dir importable and re-resolve.
        # APPEND, never insert(0): the bundled site-packages must keep import
        # precedence over anything provisioned here.
        # normcase as well as normpath: Windows paths differing only in case are the
        # same dir, and appending a second spelling would shadow-by-duplicate.
        if add_to_path:
            seen = {os.path.normcase(os.path.normpath(q)) for q in sys.path}
            if os.path.normcase(install_dir) not in seen:
                sys.path.append(install_dir)
        # The failed import left the broken package half-imported; a stale module
        # (its version stamp, say) would fail the fresh build's own checks.
        for top in {imp.split(".")[0] for imp in broken.values()}:
            for name in [n for n in sys.modules if n == top or n.startswith(top + ".")]:
                del sys.modules[name]
        importlib.invalidate_caches()
        return _available()

    @staticmethod
    def _rebind_pil_globals():
        """Re-bind PIL globals in pythontk's already-imported image modules.

        pythontk's image modules do ``try: from PIL import Image …; except: Image = None`` *at import
        time*. In Blender ``import pythontk`` runs at startup — before :func:`ensure_image_deps` can
        provision Pillow — so those modules cache ``Image = None`` and the already-loaded
        ``ImgUtils`` / ``MapFactory`` classes keep seeing "no PIL" even once it's installed and on
        ``sys.path``. Patch the un-provisioned names in place (never clobbering a working binding) —
        surgical, and avoids a fragile module reload that would desync the cached ``ptk.MapFactory``
        reference.

        Two passes, because there are two un-provisioned states:

        * **``None``** — the guard created the name. Repaired across *every* loaded ``pythontk``
          module, not a hand-listed few: six modules carry such a guard today (``_img_utils``,
          ``_map_factory``, ``processor``, ``map_optimizer``, ``mask_generator``,
          ``ktx2_encoder``) and a list would go stale the next time one is added. Only a name the
          module itself set to ``None`` is touched, so this can't reach anything it shouldn't.
        * **absent** — the guard imported the name but never bound it (a pre-2026-08-21 pythontk
          assigns only ``Image = None`` for a six-name import). An undefined name is a ``NameError``
          at its call site that the ``None`` pass can never reach — it is what stopped the Material
          Converter packing Metallic/Smoothness *with Pillow installed*. pythontk binds them all now;
          blendertk runs against whatever pythontk the user has, so repair it here too, for the
          modules known to have carried that shape.
        """
        import sys

        try:
            from PIL import (
                Image,
                ImageOps,
                ImageEnhance,
                ImageFilter,
                ImageChops,
                ImageDraw,
                ImageMode,
            )
        except Exception:
            return
        names = {
            "Image": Image,
            "PILImage": Image,
            "ImageOps": ImageOps,
            "ImageEnhance": ImageEnhance,
            "ImageFilter": ImageFilter,
            "ImageChops": ImageChops,
            "ImageDraw": ImageDraw,
            "ImageMode": ImageMode,
        }
        # Both passes read ``mod.__dict__`` rather than ``getattr``: that is the exact
        # question being asked (did this module itself bind the name?), and it cannot be
        # answered by a lazy ``__getattr__`` — which pythontk's package roots DO install
        # (``bootstrap_package(allow_getattr=True)``), so a getattr sweep would run their
        # resolver once per miss per module, and this helper promises never to raise.
        # Pass 1 — every loaded pythontk module, None-valued names only.
        for modname, mod in list(sys.modules.items()):
            if mod is None or not (
                modname == "pythontk" or modname.startswith("pythontk.")
            ):
                continue
            globals_ = mod.__dict__
            for name, obj in names.items():
                # Bound BY THIS MODULE and bound to None -- an absent name is pass
                # 2's case, and binding it here would inject PIL names into modules
                # that never imported them.
                if name in globals_ and globals_[name] is None:
                    setattr(mod, name, obj)
        # Pass 2 — the multi-name guards, whose unbound names pass 1 cannot see.
        for modname in (
            "pythontk.img_utils._img_utils",
            "pythontk.core_utils.engines.textures.map_factory._map_factory",
            "pythontk.core_utils.engines.textures.map_factory.processor",
        ):
            mod = sys.modules.get(modname)
            if mod is None:
                continue
            for name, obj in names.items():
                if name not in mod.__dict__:
                    setattr(mod, name, obj)

    @staticmethod
    def _layer_objects(vl) -> list:
        """*vl*'s objects, resynced and free of ``None``.

        Reading the active object resyncs the layer; iterating ``objects`` does not.
        Measured: an object whose collection links changed (visible_override's temporary
        master link) was missing from the iteration, and after ``bpy.data.objects.remove``
        a stale entry read ``None``.
        """
        if vl is None:
            return []
        _ = vl.objects.active  # the resync
        return [o for o in vl.objects if o is not None]

    @staticmethod
    def _active_view_layer():
        """The active view layer, resolved **without** depending on a context *window*.

        ``bpy.context.selected_objects`` / ``active_object`` are *screen-context* members: they are
        populated only when ``bpy.context.window`` is non-``None``. tentacle drives the Blender slots
        from Qt events delivered inside a ``bpy.app.timers`` callback (see
        ``QtRuntime.start_pump``) — a context whose ``window`` is frequently ``None`` (proven:
        with ``window=None`` those members return ``[]`` / ``None`` while a cube is selected). The view
        layer is window-independent, so reading selection through ``view_layer.objects`` is correct from
        that context. Falls back to the scene's first view layer if even ``context.view_layer`` is unset.

        Resolved under :func:`CoreUtils.window_context_override`, so it is BY CONSTRUCTION the layer
        every operator run under that override acts on. Without a window, ``context.view_layer`` is
        the scene's *default* layer, not the one the window shows (measured: a two-layer scene read
        the default layer's selection while the override's operators acted on the window's). The
        override is a no-op when a window is in context, so this is ``context.view_layer`` there.
        """
        import bpy

        with CoreUtils.window_context_override():
            vl = getattr(bpy.context, "view_layer", None)
        if vl is not None:
            return vl
        scene = getattr(bpy.context, "scene", None)
        view_layers = getattr(scene, "view_layers", None) if scene else None
        return view_layers[0] if view_layers else None

    @staticmethod
    def _world_triangles(mesh, matrix):
        """The Mesh *mesh* moved by *matrix* (numpy, ``(4, 4)``, a row each), as numpy arrays:
        its points ``(n, 3)``, the three vertices of each triangle ``(m, 3)`` and the polygon
        each is of ``(m,)``. A mirrored one's are wound to face as it is drawn."""
        import numpy as np

        local = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", local)
        points = local.reshape(-1, 3).astype(float) @ matrix[:3, :3].T + matrix[:3, 3]
        mesh.calc_loop_triangles()
        triangles = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", triangles)
        triangles = triangles.reshape(-1, 3)
        if np.linalg.det(matrix[:3, :3]) < 0:  # mirrored: drawn and exported facing out, wound facing in
            triangles = triangles[:, ::-1]
        faces = np.empty(len(mesh.loop_triangles), dtype=np.int32)
        mesh.loop_triangles.foreach_get("polygon_index", faces)
        return points, triangles, faces

    @staticmethod
    def _evaluated_depsgraph():
        """The evaluated depsgraph of the view layer the window shows (see
        :func:`_active_view_layer`).

        Windowless, ``bpy.context.evaluated_depsgraph_get()`` is the scene's DEFAULT
        layer's depsgraph, and a collection excluded there is never evaluated in it:
        ``evaluated_get`` then returns the ORIGINAL object, so a modifier stack reads as
        its base mesh (measured: a subdivided cube counted 12 triangles, not 48). Taken
        under :func:`CoreUtils.window_context_override`, the same override every
        operator runs under; the depsgraph outlives the override (the scene owns it).
        """
        import bpy

        with CoreUtils.window_context_override():
            return bpy.context.evaluated_depsgraph_get()

    @staticmethod
    def _mesh_face_counts(mesh) -> tuple[int, int]:
        """Fan-triangle and ngon counts for one mesh datablock, in a single C-level fetch.

        The naive form (``sum(max(len(p.vertices) - 2, 0) for p in me.polygons)``) pays a
        Python-level RNA property read per polygon and was reimplemented at five call sites.
        ``polygons.foreach_get("loop_total", buf)`` pulls every per-face corner count in ONE
        call, so the arithmetic vectorizes: measured 6-12x faster on 10k-100k-poly meshes
        (see the fan-count parity test in ``tests/test_core_utils.py``).

        The counts are exactly those of the loop form: a polygon fan-triangulates into
        ``n - 2`` triangles, and a face with more than four corners is an ngon.

        Parameters:
            mesh: A ``bpy.types.Mesh`` datablock (``obj.data``). ``None``, an object with no
                ``polygons``, or an empty mesh yields ``(0, 0)``. A non-bpy sequence (test
                double) falls back to the per-face read.

        Returns:
            ``(triangles, ngons)``.
        """
        polys = getattr(mesh, "polygons", None)
        if polys is None:
            return 0, 0
        count = len(polys)
        if not count:
            return 0, 0
        foreach_get = getattr(polys, "foreach_get", None)
        if foreach_get is None:  # mock/test double -- no RNA buffer protocol
            totals = [len(getattr(p, "vertices", ())) for p in polys]
            return sum(max(n - 2, 0) for n in totals), sum(1 for n in totals if n > 4)

        import numpy as np

        totals = np.empty(count, dtype=np.int32)
        foreach_get("loop_total", totals)
        return int(np.maximum(totals - 2, 0).sum()), int((totals > 4).sum())


class _UndoChunkHandle:
    """What :meth:`CoreUtils.undo_chunk` yields: ``cancel()`` skips the step's push,
    ``begin()`` says that the scene is changed from here on, and ``begun`` whether it was
    said."""

    __slots__ = ("cancelled", "begun", "_ahead")

    def __init__(self, ahead=None):
        self.cancelled = self.begun = False
        self._ahead = ahead

    def cancel(self) -> None:
        """Push no undo step for this chunk (its body changed nothing)."""
        self.cancelled = True

    def begin(self) -> None:
        """Take what an undo of this chunk needs from before its first change (a step of its
        own, in Sculpt Mode, which stays should the chunk be canceled after). Once is
        enough."""
        self.begun = True
        ahead, self._ahead = self._ahead, None
        if ahead is not None and not self.cancelled:
            ahead()


class CoreUtils(ptk.CoreUtils, _CoreUtilsInternal):
    """Blender ``CoreUtils`` — extends pythontk's DCC-agnostic ``CoreUtils`` (mirrors
    ``mayatk.CoreUtils(ptk.CoreUtils, ...)``), inheriting the shared helpers and adding the
    Blender-specific ones rather than duplicating logic (SSoT).

    The Blender helpers are also exposed module-level (``btk.undoable``) so slots can call
    either form, matching mayatk.
    """

    @staticmethod
    def strip_dup_suffix(name: str) -> str:
        """Strip Blender's ``.NNN`` name-collision suffix (``Cube.001`` -> ``Cube``).

        Blender appends ``.001``/``.002``/… when a new datablock's name collides with an existing
        one (``.1000`` past ``.999``, measured on 5.1); this returns the base name. The single
        SSoT for that convention across blendertk (used by the scene exporter's duplicate-name
        guard and the hierarchy sync's pull matching).
        """
        return _DUP_SUFFIX_RE.sub("", name)

    @staticmethod
    def node_tree_of(idblock, create: bool = False):
        """The node tree the material, world or light *idblock* renders through, or ``None``
        for no datablock, one of a kind that has none, or a light whose library file is
        missing: for a part below ``mat_utils`` too (whose ``MatUtils.get_node_tree`` is this
        one). Every other material, world and light has its tree, one opened or linked from
        an old file with its nodes off included, so ``use_nodes`` (which only warns, and
        leaves in 6.0) is never read or written, and *create*, which says the caller writes
        to the tree, has nothing left to make."""
        return getattr(idblock, "node_tree", None)

    #: A Cycles modifier's ``mode_before`` / ``mode_after`` -> ``ptk.KeyCurve``'s infinity.
    CURVE_CYCLES = {"REPEAT": "cycle", "REPEAT_OFFSET": "cycle_offset", "MIRROR": "oscillate"}

    @staticmethod
    def animating_fcurves(owner) -> list:
        """The fcurves animating *owner* (an object, a node tree, any ID with
        ``animation_data``): its action's, through the slot assigned to it;
        empty when nothing animates it.
        The kernel's reader, for a part below ``anim_utils`` (``AnimUtils.get_fcurves``
        reads many owners and passes fcurves through)."""
        action, slot = _CoreUtilsInternal._animating(getattr(owner, "animation_data", None))
        return _CoreUtilsInternal._slot_fcurves(action, slot) if action is not None else []

    #: What a driver's expression names that no frame changes, beside its variables: Blender's own
    #: functions, those of ``math`` and Python's.
    _STILL_NAMES = frozenset({"clamp", "lerp", "smoothstep", *dir(math), *dir(builtins), *keyword.kwlist})
    #: What an object has that says where it stands.
    _STANDS = ("matrix_world", "matrix_local", "matrix_basis")

    @classmethod
    def plays(cls, owner, path: str = "", _seen=frozenset()) -> bool:
        """Whether anything the scene plays may change the property at the data *path* of the data-block
        *owner* (``location`` or a part of one; ``data.shape_keys...`` leads into another block, whose it
        is), or with no path where *owner* stands. A key does, a clip's too, whatever its keys say, and a
        driver that reads what plays (:meth:`driver_plays`); where one stands, a constraint too, and
        anything of what it hangs from. False only of what is shown to be still: a property that is worked
        out from others (a bone's head, a matrix, a size) plays."""
        import bpy

        if owner is None:
            return False
        holder, name, blocks = cls._property_at(owner, path)
        if isinstance(holder, bpy.types.Object) and name in cls._STANDS:
            path, name, blocks = "", "", [holder]
        elif path and not cls._is_set_alone(holder, name):
            return True
        if (holder, name) in _seen:
            return False
        seen = _seen | {(holder, name)}
        # Some numbers of a modifier, say, are told from others of it; none of an object's or a bone's are.
        alone = name.startswith("[") or isinstance(holder, (bpy.types.Object, bpy.types.PoseBone))

        def sets(block, fc) -> bool:
            if fc.mute or not path:  # a custom property says nothing of where one stands but by what reads it
                return not fc.mute and not fc.data_path.endswith("]")
            its, said, _blocks = cls._property_at(block, fc.data_path)
            return its == holder and (said == name or not alone and not said.startswith("["))

        for block in blocks:
            if any(sets(block, fc) for fc in (*cls.animating_fcurves(block), *(fc for _strip, fc in cls._nla_fcurves(block)))):
                return True
            anim = getattr(block, "animation_data", None)
            if any(sets(block, fc) and cls.driver_plays(fc, seen) for fc in (anim.drivers if anim is not None else ())):
                return True
        return not path and isinstance(holder, bpy.types.Object) and cls._led(holder, seen)

    @classmethod
    def _led(cls, obj, _seen) -> bool:
        """Whether *obj* may be moved by what is no key or driver of its own (:meth:`plays`)."""
        bones = obj.pose.bones if obj.pose is not None else ()
        if obj.rigid_body is not None or any(len(one.constraints) for one in (obj, *bones)) or bones and cls.plays(obj.data, "", _seen):
            return True
        on, by_shape = obj.parent, obj.parent_type in ("VERTEX", "VERTEX_3")  # a corner goes where its mesh is bent
        return on is not None and (by_shape or getattr(on.data, "use_path", False) or cls.plays(on, "", _seen))

    @classmethod
    def driver_plays(cls, fc, _seen=frozenset()) -> bool:
        """Whether the driver *fc* gives another value as the scene plays, as far as what it reads
        does (:meth:`plays`): one that names the frame, or a function of a person's, may."""
        driver, reads = fc.driver, fc.driver.variables
        named = set(re.findall(r"\b[^\W\d]\w*", driver.expression)) if driver.type == "SCRIPTED" else set()
        if driver.use_self or named - cls._STILL_NAMES - {var.name for var in reads}:
            return True
        return any(var.type == "CONTEXT_PROP" or any(cls.plays(end.id, end.data_path if var.type == "SINGLE_PROP" else "", _seen) for end in var.targets) for var in reads)

    @staticmethod
    def remove_animating_fcurve(owner, fc) -> bool:
        """Remove *fc* from the action animating *owner*, through the slot
        assigned to it (as :meth:`animating_fcurves` reads it). The kernel's
        remover, for a part below ``anim_utils``.

        Returns:
            True when the curve was there and is gone, False when it was not
            (or nothing animates *owner*).
        """
        action, slot = _CoreUtilsInternal._animating(getattr(owner, "animation_data", None))
        return action is not None and _CoreUtilsInternal._remove_fcurve(action, slot, fc)

    @staticmethod
    def all_ids(library=None) -> list:
        """Every datablock in the file, each once, across every ID collection -- or
        only those still linked from *library* when given (``make_library_local``
        empties it pass by pass; the scene-data read removes what it linked).
        """
        import bpy

        found = []
        for attr in dir(bpy.data):
            coll = getattr(bpy.data, attr, None)
            if getattr(coll, "rna_type", None) is None or not hasattr(coll, "__iter__"):
                continue
            try:
                items = list(coll)
            except TypeError:
                continue
            found.extend(
                db
                for db in items
                if hasattr(db, "session_uid")
                and (library is None or getattr(db, "library", None) == library)
            )
        return list(dict.fromkeys(found))  # 5.2+ lists them all again in one collection

    @staticmethod
    @contextmanager
    def suspended_refresh():
        """Hold the viewport still for a bulk operation (mirror of mayatk's
        ``CoreUtils.suspended_refresh``). Blender never redraws mid-script -- a Python call
        holds the UI until it returns -- so there is nothing to suspend: the block runs as it
        is, and a caller shared with Maya wraps it unchanged."""
        yield

    @staticmethod
    @contextmanager
    def undo_chunk(name: str = "", may_cancel: bool = False):
        """Collapse every change made inside the block into ONE Blender undo step.

        Context-manager mirror of mayatk's ``CoreUtils.undo_chunk`` (name + behavior,
        not mechanism) so the shared tentacle slots — and controllers ported from
        mayatk — can wrap a mutation sequence with ``with undo_chunk():`` unchanged.

        Blender exposes no Python-callable "begin/end undo group" bracket (``bpy.ops.ed``
        has ``undo``/``undo_history``/``undo_push``/``undo_redo`` only — verified live).
        The documented technique for collapsing a mixed raw-``bpy.data`` + operator-call
        sequence into one step is to toggle ``bpy.context.preferences.edit.use_global_undo``
        off for the duration (which suppresses the steps nested operators would each push,
        without disabling the operators) and push exactly one consolidated step on exit.
        A no-op outside Blender (headless import / no ``bpy``).

        Yields a handle whose ``cancel()`` skips that push -- the twin of Maya discarding an
        EMPTY chunk, which Blender never does on its own: an edit that turns out to have
        changed nothing calls it so no empty step lands in the user's history.  Only for
        a body that really changed nothing; anything it did change would ride into the
        next step instead.  ``with undo_chunk():`` callers that ignore the handle are
        unaffected.

        In Sculpt Mode a step is pushed before the body too: the steps Blender takes there
        hold the sculpted mesh alone, and an undo back to one of those left all that the
        body did (measured on 5.1; no other mode does that). One more undo then shows
        nothing. No step can be taken back unseen, so a chunk that may be canceled says so,
        and says when it changes the scene.

        Parameters:
            name: The step's name in Edit > Undo History.
            may_cancel: The body may ``cancel()`` the handle: it calls ``begin()`` right
                before its first change, or opens a plain chunk inside around that. Without
                either, an undo in Sculpt Mode leaves what it did.
        """
        try:
            import bpy
        except Exception:
            bpy = None
        prefs = None
        prior_global_undo = None
        if bpy is not None:
            try:
                prefs = bpy.context.preferences.edit
                prior_global_undo = prefs.use_global_undo
            except Exception:
                prefs = None
        open_chunks = _CoreUtilsInternal._undo_chunks
        ahead = None
        if open_chunks:
            ahead = open_chunks[-1].begin  # up to the outermost, whose step it is
        elif prefs is not None and _CoreUtilsInternal._in_sculpt_mode():

            def ahead():
                """The step that an undo of this one goes back to."""
                _CoreUtilsInternal._undo_chunks = []
                prefs.use_global_undo = prior_global_undo
                try:
                    CoreUtils.undo_push(f"Before {name or 'blendertk op'}")
                finally:
                    prefs.use_global_undo = False
                    _CoreUtilsInternal._undo_chunks = open_chunks

        handle = _UndoChunkHandle(ahead)
        open_chunks.append(handle)
        if prefs is not None:
            prefs.use_global_undo = False
        try:
            if not may_cancel:
                handle.begin()
            yield handle
        finally:
            open_chunks.remove(handle)
            if prefs is not None:
                try:
                    prefs.use_global_undo = prior_global_undo
                except Exception:
                    pass
            if bpy is not None and not handle.cancelled:
                CoreUtils.undo_push(name)

    @staticmethod
    def undo_push(message: str = "") -> bool:
        """Push ONE Blender undo step from whatever context the caller runs in.

        The one push every blendertk undo goes through (:meth:`undo_chunk`, :meth:`undoable`,
        :meth:`undo_checkpoint` and the panels). ``ed.undo_push`` polls for a window, and a Qt
        panel's slot runs inside GHOST's native message dispatch -- the way Qt input reaches
        it -- where ``bpy.context.window`` and ``screen`` are ``None``. The push failed its
        poll there, every caller swallowed it, and the edit took no step: one Ctrl+Z reverted
        the user's previous operation along with it and Redo dropped the edit (measured, GUI
        Blender 5.1). Pushing under :meth:`window_context_override` lands the step; a context
        that already has a window is left as it is.

        In Edit Mode a step of Blender's holds the edited data alone, so what a tool did to an
        object (moved its origin, froze it) stayed after an undo. A step pushed here holds both.

        Parameters:
            message (str): The step's name in Edit > Undo History.

        Returns:
            bool: ``True`` if the step was pushed, ``False`` inside an :meth:`undo_chunk`, whose
            own step holds it. A push that fails (no window at all, undo unavailable) warns once
            per session rather than passing silently.
        """
        try:
            import bpy
        except ImportError:
            return False
        if _CoreUtilsInternal._undo_chunks:
            return False
        try:
            with CoreUtils.window_context_override():
                if bpy.context.mode.startswith("EDIT"):
                    # Blender writes the whole file ahead of an Edit Mode step only when a
                    # datablock was made or removed since it last did.
                    bpy.data.meshes.remove(bpy.data.meshes.new("undo"))
                bpy.ops.ed.undo_push(message=message or "blendertk op")
            _CoreUtilsInternal._undo_pushed += 1
            return True
        except Exception as error:  # RuntimeError: poll failed, no window at all
            if not _CoreUtilsInternal._undo_push_warned:
                _CoreUtilsInternal._undo_push_warned = True
                import logging

                logging.getLogger(__name__).warning(
                    f"Undo step {message!r} was not recorded ({error}); edits made "
                    "outside a window context may not be undoable this session."
                )
            return False

    @staticmethod
    def reveal(held) -> None:
        """Switch the object, or the collection, *held* on in the viewport, to be evaluated at the next
        update.

        An object a key or a driver of its hide flag hid as the frame changed, whose mesh plays a
        property of its own at that frame, is evaluated from what is no longer there once it is only
        shown again: Blender goes down with it (5.1). Its data is told to be made anew."""
        held.hide_viewport = False
        if getattr(held, "data", None) is not None:
            held.data.update_tag()

    @staticmethod
    @contextmanager
    def visible_override(objects):
        """Yield with *objects* temporarily visible, selectable and renderable.

        Hiding is not a property an object-processing operator should have an
        opinion about, but Blender makes it one: ``bpy.ops.object.mode_set``
        refuses a hidden object outright (``poll() ... Cannot edit hidden
        object``), and ``bpy.ops.object.bake`` silently returns an empty image
        for one carrying ``hide_render``. So a single hidden mesh anywhere in a
        batch either kills the whole run or -- worse -- ships a black map for
        itself. Both are wrong: a mesh hidden for authoring convenience (or by
        the visibility manifest the Maya bridge replays, where hiding may be
        *animated* and the object is on screen at some other frame) is still
        part of the export set and still needs its unwrap and its lightmap.

        Scoped deliberately narrow -- the caller reveals ONE object for the
        duration of that object's own operation. Revealing a whole batch would
        let geometry the scene hides start occluding and bouncing light into
        every other object's bake, which is a lighting change, not a fix.

        A collection's own hide flags override the object's, so clearing the
        object's alone is not enough (measured: with the parent collection
        hidden, an object whose every own flag is clear stays out of the
        depsgraph entirely). The remedy is NOT to clear the collection's flags
        -- measured too, and it reveals every OTHER member of that collection,
        which is the contamination this scoping exists to prevent. Instead the
        object is temporarily linked into the scene's master collection, which
        reveals it and nothing else, and unlinked again on the way out.

        What sets a flag it clears (a key, a driver) is muted meanwhile: a driver hid the
        object again before the operator looked, and a render works the scene out anew.

        Restores every flag it cleared and every link it added, and tolerates
        an object removed inside the block.

        Parameters:
            objects: Object refs (or a single object) to reveal.

        Example:
            >>> with CoreUtils.visible_override(obj):
            ...     bpy.ops.object.mode_set(mode="EDIT")
        """
        import bpy

        restore = []
        linked = []
        silenced = []
        # The eye is per VIEW LAYER, and the caller's operator may evaluate either of
        # two: windowless, ``context.view_layer`` is the scene's default layer while
        # an operator run under window_context_override evaluates the window's. So
        # both are cleared (one layer when they coincide, as they do with a window).
        view_layers = []
        for layer in (
            getattr(bpy.context, "view_layer", None),
            _CoreUtilsInternal._active_view_layer(),
        ):
            if layer is not None and layer not in view_layers:
                view_layers.append(layer)
        master = getattr(getattr(bpy.context, "scene", None), "collection", None)
        for obj in ptk.make_iterable(objects):
            if obj is None:
                continue
            hidden = [flag for flag in ("hide_viewport", "hide_render", "hide_select") if getattr(obj, flag, False)]
            if hidden:
                silenced.append(CoreUtils._silence(obj, hidden))
            for flag in hidden:
                restore.append((obj, flag, None))
                setattr(obj, flag, False)
            if hidden:
                CoreUtils.reveal(obj)
            # A visible path to the object, without touching what else its
            # collections hold. Unconditional rather than conditional on a
            # visibility probe, because no cheap probe covers every case:
            # `visible_get` answers for the VIEWPORT, so a collection carrying
            # only `hide_render` excludes the object from the bake while
            # reading as visible -- and `users_collection` names only the DIRECT
            # parents, so a hidden grandparent would be missed either way. A
            # link/unlink pair is nothing beside a Cycles bake.
            if master is not None and obj.name not in master.objects:
                try:
                    master.objects.link(obj)
                    linked.append(obj)
                except (RuntimeError, ReferenceError):
                    pass
            # The view-layer "eye" is a separate axis from hide_viewport and is
            # the one FBX/USD imports usually set. Cleared AFTER the link, so it
            # also covers the layer-collection entry the link just created.
            for layer in view_layers:
                try:
                    if obj.hide_get(view_layer=layer):
                        restore.append((obj, "hide_get", layer))
                        obj.hide_set(False, view_layer=layer)
                except (RuntimeError, ReferenceError):
                    pass
        try:
            yield
        finally:
            for obj in linked:
                try:
                    master.objects.unlink(obj)
                except (RuntimeError, ReferenceError):
                    pass
            for holder, flag, layer in reversed(restore):
                try:
                    if flag == "hide_get":
                        holder.hide_set(True, view_layer=layer)
                    else:
                        setattr(holder, flag, True)
                except (RuntimeError, ReferenceError, AttributeError):
                    pass
            for speak in silenced:
                speak()

    @staticmethod
    @contextmanager
    def evaluable_override(objects):
        """Yield with *objects* evaluated by the depsgraph at ANY frame: revealed
        (:meth:`visible_override`) and the keys (an NLA strip's too) and drivers on their
        ``hide_viewport`` / ``hide_render`` muted, then the view layer updated once.

        Blender does not evaluate a hidden object, so its ``matrix_world``
        freezes at the last frame it was seen -- and a static reveal alone is
        undone by the next ``frame_set``, because the hide keys (or drivers)
        write the flag back. Measured on a production pull: every rig record "diverged" by
        exactly its own travel, on three runs, whatever the constraint was,
        because the rig internals are hidden with keyed visibility. Wrap any
        per-frame sampling of objects that may be hidden in this, and
        :meth:`preserved_frame` INSIDE it: once hidden again, an object does not
        follow the frame back.

        Parameters:
            objects: Object refs (or a single object).

        Example:
            >>> with CoreUtils.evaluable_override([driven, space]):
            ...     CoreUtils.frame_player()(10)
            ...     point = driven.matrix_world.translation
        """
        import bpy

        objects = [o for o in ptk.make_iterable(objects) if o is not None]
        silenced = [CoreUtils._silence(obj, ("hide_viewport", "hide_render")) for obj in CoreUtils.get_objects(objects)]
        try:
            with CoreUtils.visible_override(objects):
                bpy.context.view_layer.update()
                yield
        finally:
            for speak in silenced:
                speak()

    @staticmethod
    def undoable(fn=None, *, name: str = ""):
        """Wrap ``fn`` so its changes collapse into a single Blender undo step.

        Decorator form of :func:`undo_chunk` — an operator, or an explicit
        ``bpy.ops.ed.undo_push``, marks a restore point; a raw ``bpy.data``/``bmesh``
        edit pushes nothing on its own, but a nested ``bpy.ops`` call (e.g. ``nla.bake``,
        ``bl_options={'REGISTER', 'UNDO'}``) pushes its OWN step the moment it finishes.
        So ``fn`` mixing raw edits with operator calls would otherwise leave several
        separate undo-stack entries instead of one.  Delegates to :func:`undo_chunk`
        so the toggle-and-push technique has a single definition.

        The step is named *name* -- what Edit > Undo History reads, the phrase
        mayatk's twin gives Maya's Edit menu (``@CoreUtils.undoable(name="Bake
        Lightmaps")``) -- else for ``fn``.
        """

        def decorate(func):
            @wraps(func)
            def wrapper(*args, **kwargs):
                with CoreUtils.undo_chunk(
                    name or getattr(func, "__name__", "blendertk op")
                ):
                    return func(*args, **kwargs)

            return wrapper

        return decorate(fn) if fn is not None else decorate

    @staticmethod
    def undo_checkpoint(fn):
        """Like :func:`undoable` -- ``fn`` is ONE undo step -- for a body that builds **drivers**.

        A script-built driver only compiles correctly once its expression is re-assigned as
        the *last* driver op (see ``RigUtils.refresh_drivers``), and an undo push re-stales it
        (measured: refresh-then-push reads 0, push-then-refresh works). So the step is pushed
        after ``fn`` -- nested steps folding into it, as in :func:`undo_chunk` -- and the
        drivers are recompiled after the push.

        The push used to come BEFORE ``fn``, so no step held the build. One Undo then re-read
        only the datablocks that differed between two steps, and a tube rig's bind -- the
        parent and Armature modifier ``parent_set`` put on the EXISTING mesh -- survived it
        while the armature it pointed at was freed (measured 2026-10-17: the tube parented
        to a freed object; a later pass crashed Blender). Redo could not bring a build back
        either.
        """

        @wraps(fn)
        def wrapper(*args, **kwargs):
            with CoreUtils.undo_chunk(getattr(fn, "__name__", "blendertk op")):
                result = fn(*args, **kwargs)
            try:
                CoreUtils._recompile_drivers()
            except ImportError:  # no Blender: nothing was built
                pass
            return result

        return wrapper

    @staticmethod
    def ensure_packages(packages, add_to_path=True):
        """Make arbitrary pip packages importable in Blender's Python.

        The general form of :meth:`ensure_image_deps` — same provisioning policy
        (install into Blender's per-version *user-modules* dir, which is already
        on ``sys.path``, driven against Blender's **bundled** interpreter), with
        no assumption about what is being installed. Used for any optional
        distribution a panel needs in-session.

        Args:
            packages: ``{pip_spec: import_name}`` to ensure.
            add_to_path: Prepend the install dir to ``sys.path`` (default True).

        Returns:
            list[str]: the import names importable after the call.

        Idempotent and Blender-gated: a no-op outside Blender, or when
        everything already imports. Never raises.
        """
        return _CoreUtilsInternal._ensure_packages(packages, add_to_path)

    @staticmethod
    def ensure_image_deps(packages=None, add_to_path=True):
        """Make image-processing libraries importable in Blender's Python (default: Pillow → ``PIL``).

        Blender bundles numpy but **not** Pillow/cv2, which the shared pythontk texture factory
        (:class:`pythontk.ImgUtils` / :class:`pythontk.MapFactory`) needs for the material/texture
        tools (Material Converter, Map Converter/Packer, bridge map-staging). This pip-installs the
        missing wheels into Blender's per-version *user-modules* dir (already on ``sys.path``) via
        :class:`pythontk.PackageManager`, driven against Blender's **bundled** interpreter — the same
        on-demand model ``QtBootstrap`` uses for Qt, owned here so the provisioning *policy* lives in
        the Blender library layer (blendertk), not the entry point.

        Args:
            packages: ``{pip_spec: import_name}`` to ensure. Defaults to ``{"Pillow": "PIL"}``.
                (e.g. add ``{"opencv-python-headless": "cv2"}`` for EXR/float ops.)
            add_to_path: Prepend the install dir to ``sys.path`` after installing (default True).

        Returns:
            list[str]: the import names importable after the call (a subset of ``packages`` values).

        Idempotent and Blender-gated: a no-op outside Blender, or when everything already imports.
        Never raises — a failed install logs a warning and the caller falls back to its own handling.
        """
        pkgs = dict(packages) if packages is not None else {"Pillow": "PIL"}
        result = _CoreUtilsInternal._ensure_packages(pkgs, add_to_path)
        if "PIL" in result:  # make sure pythontk's globals saw the new import
            _CoreUtilsInternal._rebind_pil_globals()
        return result

    @staticmethod
    def user_config_path(filename, base=None):
        """Absolute path of ``filename`` in Blender's user ``CONFIG`` dir (where Blender keeps
        ``userpref.blend`` / ``recent-files.txt`` — the home of every blendertk sidecar that
        must outlive a session), or None when it cannot be resolved (no ``bpy``, no config
        dir). ``base`` overrides the dir (tests sandbox their sidecars with it).
        """
        if base is None:
            try:
                import bpy

                base = bpy.utils.user_resource("CONFIG")
            except Exception:
                return None
        return os.path.join(base, filename) if base else None

    @staticmethod
    def purge_unused_data(recursive=True, linked=True):
        """Purge the data-blocks nothing uses -- meshes, materials, images and the
        rest -- with Blender's own ``bpy.data.orphans_purge`` (File > Clean Up >
        Purge Unused Data); local ones always: what Scene Cleanup and Optimize both
        run. No undo step: Blender's undo does not hold purged data-blocks.

        Parameters:
            recursive (bool): Also purge what only the purged data-blocks used.
            linked (bool): Also purge unused data-blocks linked from libraries.

        Returns:
            int: How many data-blocks were removed.
        """
        import bpy

        return bpy.data.orphans_purge(
            do_local_ids=True, do_linked_ids=linked, do_recursive=recursive
        )

    @staticmethod
    def selected(func: Callable) -> Callable:
        """Pass the selection (:meth:`selected_objects`) to *func*'s target parameter
        when it is ``None``; with nothing selected, return ``[]`` without calling it.

        The target is the first *non-receiver* parameter: index 0 for static
        methods, index 1 for instance / class methods. The receiver is detected by
        introspecting the wrapped callable's signature (``functools.wraps`` exposes
        ``__wrapped__``, so the real parameter names are visible even through an
        inner wrapper) rather than guessing from the runtime type of the first
        argument, which misidentifies a data-bearing first positional argument as
        ``self``. A target given by keyword is found by name.
        """
        # Resolved once, at decoration: the wrapped callable's signature never changes.
        try:
            params = list(inspect.signature(func).parameters.values())
            has_receiver = bool(params) and params[0].name in ("self", "cls")
        except (TypeError, ValueError):
            params, has_receiver = [], False
        target = 1 if has_receiver else 0
        name = params[target].name if len(params) > target else None

        @wraps(func)
        def wrapped(*args, **kwargs) -> Any:
            if name in kwargs:
                if kwargs[name] is None:
                    selection = CoreUtils.selected_objects()
                    if not selection:
                        return []
                    kwargs = {**kwargs, name: selection}
            elif len(args) <= target or args[target] is None:
                selection = CoreUtils.selected_objects()
                if not selection:
                    return []
                args = args[:target] + (selection,) + args[target + 1 :]
            return func(*args, **kwargs)

        return wrapped

    @staticmethod
    def active_view_layer():
        """The active view layer, resolved without depending on a context window
        (``bpy.context.window`` is ``None`` where tentacle's Qt pump runs the
        slots); ``None`` when there is none. Selection read and written through
        it agrees with the operators run under :func:`window_context_override`.
        """
        return _CoreUtilsInternal._active_view_layer()

    @staticmethod
    def layer_collections(layer=None) -> Iterator[Any]:
        """What the view layer *layer* (default: the active one) has for each collection of its
        scene (Blender's ``LayerCollection``: its eye, whether it is left out), the scene's own
        first and each before those in it. A collection linked in two places has two."""
        layer = layer if layer is not None else CoreUtils.active_view_layer()
        going = [layer.layer_collection] if layer is not None else []
        while going:
            yield (held := going.pop(0))
            going += held.children

    @staticmethod
    def layer_collection(collection, layer=None):
        """The first of :meth:`layer_collections` that is of *collection*; ``None`` where *layer* has none.

        Example:
            >>> CoreUtils.layer_collection(bpy.data.collections["Props"]).exclude = True
        """
        return next((held for held in CoreUtils.layer_collections(layer) if held.collection == collection), None)

    @staticmethod
    def get_objects(objects) -> list:
        """The objects *objects* holds, each an Object or its name, in order: a name no
        object has is left out, and anything that is not a name (an Object, an fcurve)
        comes back as given. What a function that takes names resolves them through --
        an operation's arguments arrive as JSON, so as names.

        Parameters:
            objects: An object, a name, or an iterable of them; ``None`` is none.
        """
        import bpy

        found = []
        for item in ptk.make_iterable(objects):
            if isinstance(item, str):
                item = bpy.data.objects.get(item)
            if item is not None:
                found.append(item)
        return found

    @staticmethod
    def leaf_name(node) -> str:
        """*node*'s name as shown (mirror of mayatk's ``CoreUtils.leaf_name``, a DAG path's
        leaf there): Blender's names are flat, so an object, bone or datablock gives its
        ``name`` and a string comes back as it is -- a Maya-style ``|`` path handed in is
        cut to its leaf. A removed object raises ``ReferenceError``, as reading it does."""
        name = node if isinstance(node, str) else getattr(node, "name", None)
        return str(node if name is None else name).rsplit("|", 1)[-1]

    @staticmethod
    def selected_objects():
        """The current object selection, filtered of ``None`` (mirror of Maya's
        ``cmds.ls(selection=True)`` idiom that the slots use).

        Read from ``view_layer.objects.selected`` rather than ``bpy.context.selected_objects``: the
        latter is empty whenever ``bpy.context.window`` is ``None`` — exactly the state the Qt event-pump
        timer runs the slots in, which surfaced as "many operations report *nothing selected* although an
        object is selected". See :func:`_active_view_layer`.

        What tentacle's shared tool Slots read through ``self.tk`` (curtain / mirror /
        duplicate …), so blendertk answers the selection without any dependency on tentacle.
        """
        vl = _CoreUtilsInternal._active_view_layer()
        if vl is None:
            return []
        return [o for o in vl.objects.selected if o]

    @staticmethod
    def select(objects, mode: str = "replace") -> list:
        """Set the object selection (Blender's counterpart of ``cmds.select``).

        On the window's view layer (:func:`_active_view_layer`), whatever the context, by
        ``Object.select_set`` -- which works in any mode, where ``object.select_all``
        poll-fails outside Object Mode. Objects the layer can't select (another scene, an
        excluded collection) are skipped, not raised on.

        Parameters:
            objects (iterable): The objects; ``None`` entries are skipped.
            mode (str): ``"replace"`` (the default), ``"add"`` or ``"remove"``. Replace and add
                make the first selected object active; replace with nothing selectable
                clears the active object too.

        Returns:
            (list): The objects whose selection state was set (a hidden or
                select-disabled object takes no select and is left out).
        """
        if mode not in ("replace", "add", "remove"):
            raise ValueError(f"mode must be 'replace', 'add' or 'remove', not {mode!r}")
        vl = _CoreUtilsInternal._active_view_layer()
        if vl is None:
            return []
        objs = [o for o in objects if o is not None]
        if mode == "replace":
            for o in _CoreUtilsInternal._layer_objects(vl):
                o.select_set(False, view_layer=vl)
        done = []
        for o in objs:
            try:
                o.select_set(mode != "remove", view_layer=vl)
            except RuntimeError:  # not in this view layer
                continue
            # an unselectable object (hidden, select-disabled) takes no select
            if o.select_get(view_layer=vl) == (mode != "remove"):
                done.append(o)
        if mode != "remove" and (done or mode == "replace"):
            vl.objects.active = done[0] if done else None
        return done

    @staticmethod
    def active_object():
        """The active object, resolved window-independently (``view_layer.objects.active``).

        The Blender companion to :func:`selected_objects`: ``bpy.context.active_object`` is a
        screen-context member that returns ``None`` when ``bpy.context.window`` is ``None`` (the Qt
        event-pump timer context), so the slots read the active object through the view layer instead.
        Returns ``None`` when nothing is active.
        """
        vl = _CoreUtilsInternal._active_view_layer()
        return vl.objects.active if vl is not None else None

    @staticmethod
    def ensure_component_mode(object_type="mesh", component=None):
        """Put an object of *object_type* into Edit Mode -- Maya's component mode --
        optionally setting the mesh component mask. Mirror of mayatk's
        ``CoreUtils.ensure_component_mode``: what a tool calls before it works on
        components. The mode stays (:func:`edit_mode` is the bracket that restores).

        The active object is preferred; else the first selected object of the type
        becomes active, since Maya's component tools act on the *selection* (a curve
        tool must work on a selected curve that is not the active one;
        ``TargetWeld.activate`` falls back the same way). ``mode_set`` then enters
        every selected object of that type, as Maya edits every hilited one. Runs
        under :func:`window_context_override`: ``mode_set``'s poll reads the active
        object from screen context, dead in the Qt-pump state, and windowless
        ``context.view_layer`` is the scene's default layer, not the window's.

        Parameters:
            object_type (str): ``"mesh"`` or ``"curve"`` -- any ``Object.type``,
                case-insensitive (``"MESH"``).
            component (str, optional): ``"vertex"``, ``"edge"`` or ``"face"``
                (Blender's ``"VERT"`` / ``"EDGE"`` / ``"FACE"`` too): the mesh
                select mode to set.

        Returns:
            The object in Edit Mode, or None when no active or selected object is
            of the type, or it cannot enter Edit Mode (hidden, linked). The message
            is the caller's: the useful wording differs per tool.
        """
        import bpy

        kind = object_type.upper()
        obj = CoreUtils.active_object()
        if obj is None or obj.type != kind:
            # selected_objects reads the window's view layer, which is what makes the
            # ``active`` assignment below safe (an object outside it raises).
            candidates = [o for o in CoreUtils.selected_objects() if o.type == kind]
            if not candidates:
                return None
            obj = candidates[0]
        select_mode = None
        if component:
            select_mode = {"vertex": "VERT"}.get(component.lower(), component.upper())
        with CoreUtils.window_context_override():
            bpy.context.view_layer.objects.active = obj  # no-op when already active
            if obj.mode != "EDIT":
                try:
                    bpy.ops.object.mode_set(mode="EDIT")
                except RuntimeError:  # hidden / linked: not editable
                    return None
            if select_mode:
                bpy.ops.mesh.select_mode(type=select_mode)
        return obj

    @staticmethod
    def ensure_object_mode():
        """Leave Edit (or any other) Mode for Object Mode -- Maya's object mode.
        Mirror of mayatk's ``CoreUtils.ensure_object_mode``: what object-level work
        calls first (data-block reassignment, ``transform_apply`` and ``origin_set``
        reject or poll-fail on an object in Edit Mode, and a panel is reachable
        mid-edit). Unlike ``_object_mode`` the prior mode is not restored; a no-op
        in Object Mode. ``mode_set`` runs under :func:`window_context_override`
        (its poll reads screen context, dead in the Qt-pump state).

        Returns:
            bool: ``True``, in Object Mode.

        Raises:
            RuntimeError: Blender refused to leave the mode (its report).
        """
        import bpy

        active = CoreUtils.active_object()
        if active is not None and active.mode != "OBJECT":
            with CoreUtils.window_context_override():
                bpy.ops.object.mode_set(mode="OBJECT")
        return True

    @staticmethod
    @contextmanager
    def preserved_selection():
        """Restore the viewport selection after a scene-mutating block — mirror of
        ``mtk.CoreUtils.preserved_selection``.

        Selecting what an operator acts on (``join``, an exporter's ``use_selection``,
        ``data_transfer``) or creating objects leaves the block's objects selected, so a
        tool that runs it mid-operation hands the user's next action the wrong scope.
        Blender keeps an ACTIVE object apart from the selection, and it comes back too.
        Objects the block removed are dropped from the restore; an empty selection comes
        back empty. Captured and restored on the window's view layer
        (:func:`_active_view_layer`), whatever the context of the block. The restore is
        guarded -- logged, never raised (``ptk.CoreUtils.teardown_guard``): it runs in a
        ``finally``, where a raise would mask the body's own result.

        Yields:
            (list): The captured selection.

        Example:
            >>> with CoreUtils.preserved_selection():
            ...     bpy.ops.object.join()
        """
        import logging

        layer_objects = _CoreUtilsInternal._layer_objects

        def alive(obj):
            try:
                return obj is not None and obj.name is not None
            except ReferenceError:  # removed by the block
                return False

        vl = _CoreUtilsInternal._active_view_layer()
        selection = [o for o in layer_objects(vl) if o.select_get(view_layer=vl)]
        active = vl.objects.active if vl else None
        try:
            yield selection
        finally:
            with ptk.CoreUtils.teardown_guard(logging.getLogger(__name__), "selection"):
                keep = {o.as_pointer() for o in selection if alive(o)}
                for obj in layer_objects(vl):
                    try:
                        obj.select_set(obj.as_pointer() in keep, view_layer=vl)
                    except RuntimeError:  # no longer selectable in the layer
                        continue
                if vl is not None and (active is None or alive(active)):
                    try:
                        vl.objects.active = active
                    except RuntimeError:  # left the layer inside the block
                        pass

    @staticmethod
    def frame_step(note: Callable[[Any], None]) -> bool:
        """Step the scene one frame and back, handing *note* the dependency graph Blender
        evaluates the step with (``frame_change_post``; ``None`` where it gives none), so it
        can read what changed with the frame alone. The step starts from the current frame
        made current again, so a pending edit is no change of the frame's, and what a person set
        and did not key is theirs again after (:meth:`preserved_unkeyed`).

        Returns:
            bool: Whether *note* was handed anything: a graph that cannot be asked was not.
        """
        import bpy

        scene = bpy.context.scene
        here, part = scene.frame_current, scene.frame_subframe
        called: List[bool] = []

        def handler(_scene, depsgraph=None):
            called.append(True)
            note(depsgraph)

        with CoreUtils.preserved_unkeyed():
            scene.frame_set(here, subframe=part)  # current before the step that is measured
            bpy.app.handlers.frame_change_post.append(handler)
            try:
                scene.frame_set(here + 1, subframe=part)
            finally:
                bpy.app.handlers.frame_change_post.remove(handler)
                scene.frame_set(here, subframe=part)
        return bool(called)

    @staticmethod
    def scene_reads_time() -> bool:
        """Whether anything in the scene changes with the frame: Blender's own answer,
        the data-blocks its dependency graph re-evaluates when only the frame moves (a
        keyed channel, a driver that reads the frame, a simulation, a cache, a modifier
        that runs on time).

        A constraint, a driver between two properties and an armature with no key are
        not among them: where nothing reads time each holds one pose, and a write of
        the scene is a still, however long its playback range (a bake of a skinned rig
        with no key keyed every bone, 90 curves on 10 joints). It steps one frame and
        returns (:meth:`frame_step`). A graph that cannot be asked counts as moving.
        """
        seen: List[int] = []
        asked = CoreUtils.frame_step(lambda graph: seen.append(len(graph.updates) if graph is not None else 1))
        return not asked or any(seen)

    @staticmethod
    def keyed_range() -> Optional[Tuple[int, int]]:
        """The first and the last frame of every key and strip that plays in the file; ``None``
        where nothing is keyed.

        Example:
            >>> CoreUtils.keyed_range()  # an object is keyed at 200 and 350
            (200, 350)
        """
        import bpy

        ends: List[float] = []
        for owner in {user for users in bpy.data.user_map(subset=set(bpy.data.actions)).values() for user in users} if bpy.data.actions else ():
            for held in (owner, getattr(owner, "node_tree", None)):
                ad = getattr(held, "animation_data", None)
                if ad is None:
                    continue
                action, slot = CoreUtils._animating(ad)
                for curve in CoreUtils._slot_fcurves(action, slot) if action is not None else ():
                    if len(curve.keyframe_points) and not curve.mute:
                        ends.extend(curve.range())
                for track in ad.nla_tracks if ad.use_nla else ():
                    ends += [end for strip in track.strips if not (track.mute or strip.mute) for end in (strip.frame_start, strip.frame_end)]
        return (math.floor(min(ends)), math.ceil(max(ends))) if ends else None

    @staticmethod
    def played_range(scene=None) -> Tuple[int, int]:
        """The first and the last frame at which something in *scene* (default: the context's) may
        change by a key: its own range, and every key and strip that plays beyond it
        (:meth:`keyed_range`). A person narrows a range to work on a part, and what is keyed
        outside it plays on there.

        Example:
            >>> scene.frame_start, scene.frame_end = 1, 24  # an object is keyed at 200 and 350
            >>> CoreUtils.played_range(scene)
            (1, 350)
        """
        import bpy

        scene = scene if scene is not None else bpy.context.scene
        ends = (scene.frame_start, scene.frame_end, *(CoreUtils.keyed_range() or ()))
        return min(ends), max(ends)

    @staticmethod
    def frame_rate(scene=None) -> float:
        """The frames a second *scene* (default: the context's) plays at. Blender keeps it as two
        numbers, a whole ``fps`` over an ``fps_base``: 29.97 is 30 over 1.001. Where there is no
        scene to ask (outside Blender), the 24 a new one has.

        Example:
            >>> CoreUtils.set_frame_rate(29.97)
            >>> round(CoreUtils.frame_rate(), 3)
            29.97
        """
        if scene is None:
            try:
                import bpy
            except ImportError:
                return 24.0
            scene = bpy.context.scene
        return float(scene.render.fps) / float(scene.render.fps_base) if scene is not None else 24.0

    @staticmethod
    def set_frame_rate(fps: float, scene=None) -> None:
        """Have *scene* (default: the context's) play at *fps* frames a second (:meth:`frame_rate`)."""
        import bpy

        render = (scene if scene is not None else bpy.context.scene).render
        render.fps = max(1, int(round(fps)))
        render.fps_base = render.fps / fps

    #: How often a data-block is evaluated at a frame where a driven property of it may be read too
    #: early (:meth:`frame_player`). Measured in Blender 5.1.2 over a million reads each: once left
    #: 1,689 of a million a frame behind, twice 6, three times none; on a busy machine, in files
    #: Blender's exporters wrote, once left about 2 of a hundred and three times 7 of 144,000. In a rig
    #: of 100 driven bones, in 5.3.1: once left some 23 bones behind in a hundred frames, twice 3 in
    #: 10,000, three times none in 5,500.
    SETTLED = 3
    #: The same for a driven custom property, which slips more the faster the machine evaluates. In
    #: 5.3.1 on 16 threads once left 7 reads of a hundred a frame behind, and each time more a tenth
    #: of those: three times 222 of 320,000, four times 13 of 256,000, six times none of 192,000.
    SETTLED_CUSTOM = 6

    @staticmethod
    def frame_player(scene=None) -> Callable[..., None]:
        """How a sampler takes *scene* (default: the context's) to a frame: ``go(frame,
        subframe=0.0)``. What reads evaluated values frame by frame steps by it, not by
        ``Scene.frame_set``; what steps the frames itself runs in :meth:`frames_settled`.

        Blender evaluates on several threads, and leaves two orders open
        (``upstream_patches.KEYED_AND_DRIVEN``, ``DRIVEN_APART``, ``BENT_BEFORE_PLACED``), so a value
        may be the frame before's:

        - A property that has keys and a driver, muted or not: Blender writes the value it
          holds back over the one the keys just gave. Each number is given its curve's value
          before the frame is evaluated, so what is written back is the frame's own.
        - A driven custom property, or a driven property of a bone, of an object with a driver on
          anything else (its place, its visibility), muted or not: Blender writes the value it
          holds back over the one the driver just gave. That data-block is evaluated again at
          the same frame, with what follows it, :attr:`SETTLED` times in all, :attr:`SETTLED_CUSTOM`
          where a custom property of its own is among them: each time the held value is more likely
          the frame's own. So is one of which NLA strips, or keys of what is no number (a rotation
          mode), play a property that has a driver, as nothing says their value ahead.
        - A mesh that hangs under a lattice by the parent type that bends it: Blender bends it
          from where it stood a frame before. It is bent again once the frame is evaluated.

        What has a driver, and what a lattice bends so, is asked here and not at each frame: take a
        new one after adding or unmuting drivers.

        Example:
            >>> with CoreUtils.preserved_frame():
            ...     go = CoreUtils.frame_player()
            ...     for frame in frames:
            ...         go(frame)
        """
        import bpy

        scene = scene if scene is not None else bpy.context.scene
        return CoreUtils._player(scene, CoreUtils._settler(scene), CoreUtils._bent_again(scene))

    @staticmethod
    @contextmanager
    def frames_played(scene=None):
        """Yield :meth:`frame_player`'s ``go`` for a run of frames; the frame *scene* was at is back after
        (:meth:`preserved_frame`).

        An object that is evaluated until a driven property of it is settled is so in a scene that holds it
        alone, there while the block runs (:meth:`scene_apart`), and *scene* once a frame: of 8,195 objects one
        was such, and a frame took 1.15 seconds for 0.31. One that is hidden at any frame, which that scene would
        show all the while, and one it would play otherwise, are settled in *scene*. To make that scene has Blender
        order all it evaluates anew, some five frames' worth: for a frame or two take a :meth:`frame_player`.

        Example:
            >>> with CoreUtils.frames_played() as go:
            ...     for frame in frames:
            ...         go(frame)
        """
        import bpy

        scene = scene if scene is not None else bpy.context.scene
        settle, again = CoreUtils._settler(scene), CoreUtils._bent_again(scene)
        early = [owner for owner in settle.early if isinstance(owner, bpy.types.Object) and not owner.hide_viewport and not CoreUtils.plays(owner, "hide_viewport")] if settle is not None else []
        theirs = CoreUtils._by_their_scene(early)
        early = [owner for owner in early if owner not in theirs]
        with CoreUtils.preserved_frame(scene), CoreUtils.scene_apart(early, written=True) if early else nullcontext() as aside:
            if early:
                settle.aside, settle.alone = aside, early
            yield CoreUtils._player(scene, settle, again)

    @staticmethod
    @contextmanager
    def frames_settled(scene=None, apart: bool = False):
        """While the block runs, whatever steps the frames of *scene* (default: the context's),
        one of Blender's exporters say, reads each as a sampler does by :meth:`frame_player`. What
        a person set and did not key is theirs again after (:meth:`preserved_unkeyed`).

        Parameters:
            scene: The scene whose frames are stepped.
            apart: What steps them evaluates the scene apart from its windows (Blender's USD
                writer).

        Example:
            >>> with CoreUtils.frames_settled():
            ...     bpy.ops.export_scene.fbx(filepath=path)
        """
        import bpy

        scene = scene if scene is not None else bpy.context.scene
        settle, again = CoreUtils._settler(scene, apart), CoreUtils._bent_again(scene)
        with CoreUtils.preserved_unkeyed(), CoreUtils._round_each_frame(settle, again):
            yield

    @staticmethod
    @contextmanager
    def preserved_unkeyed():
        """Put back what a person set of what something plays (keys, strips, drivers) and did not
        key, after a block that walks the timeline: a frame set gives each the value it plays, and
        the frame set back gives that again, not theirs. With it all else of an animated object's
        place, pose and shapes, which Blender's glTF writer sets. Around :meth:`preserved_frame`, or
        what sets the frame back itself; where a tool that only reads or writes a file begins, as a
        decorator too. Not around one that changes keys for good: what they played is put back.

        Example:
            >>> with CoreUtils.preserved_unkeyed(), CoreUtils.preserved_frame():
            ...     CoreUtils.frame_player()(10)
        """
        import bpy

        stood = CoreUtils._played_values()
        try:
            yield
        finally:
            bpy.context.view_layer.update()  # what the block left to play (an NLA switched) would undo it
            for (owner, path, index), value in stood.items():
                now = CoreUtils._get_path_value(owner, path, index)
                if (tuple(now) if isinstance(value, tuple) and now is not None else now) != value:
                    CoreUtils._set_path_value(owner, path, index, value)

    @staticmethod
    @contextmanager
    def preserved_frame(scene=None):
        """Put the scene's current frame back after a block that walks the timeline --
        mirror of ``mtk.CoreUtils.preserved_frame``.

        Sampling over frames moves the playhead, and a tool that leaves it moved has changed
        the user's scene for nothing -- a block that raises part-way too, so the frame comes
        back from ``finally``, its subframe with it. It is set again only when the block left
        it elsewhere: every ``frame_set`` re-evaluates the scene. The restore is guarded --
        logged, never raised -- as :meth:`preserved_selection`'s is. Decorates a function too
        (``@CoreUtils.preserved_frame()``).

        Parameters:
            scene: The scene whose frame is kept (default: the context's).

        Yields:
            (int): The captured frame.

        Example:
            >>> with CoreUtils.preserved_frame():
            ...     go = CoreUtils.frame_player()
            ...     for frame in frames:
            ...         go(frame)
        """
        import logging

        import bpy

        scene = scene if scene is not None else bpy.context.scene
        frame, subframe = scene.frame_current, scene.frame_subframe
        try:
            yield frame
        finally:
            with ptk.CoreUtils.teardown_guard(logging.getLogger(__name__), "frame"):
                if (scene.frame_current, scene.frame_subframe) != (frame, subframe):
                    CoreUtils.frame_player(scene)(frame, subframe)

    @staticmethod
    def reorder_objects(objects=None, method="name", reverse=False):
        """Reorder a set of objects by a sorting method — mirror of ``mtk.reorder_objects``
        (``name`` / ``hierarchy`` / ``x``/``y``/``z`` / ``distance`` / ``volume`` /
        ``vertex_count`` / ``random`` / ``creation_time``).

        ``creation_time`` sorts by ``Object.session_uid`` — Blender keeps no creation
        timestamp, but the session uid increases monotonically per created datablock, so
        within a session it IS creation order (documented divergence: it resets across
        sessions, where Maya reads persistent node order). Returns the sorted list; feed it
        to ``SelectionOrder.set_order`` to make the new order selection-visible.
        """
        import random as _random

        from mathutils import Vector

        objs = [
            o
            for o in (
                ptk.make_iterable(objects)
                if objects is not None
                else CoreUtils.selected_objects()
            )
            if o is not None
        ]
        if not objs:
            return []

        def _depth(o):
            d, cur = 0, o.parent
            while cur is not None:
                d, cur = d + 1, cur.parent
            return d

        def _bb_volume(o):
            if getattr(o, "bound_box", None) is None:
                return 0.0
            cs = [o.matrix_world @ Vector(c) for c in o.bound_box]
            return (
                (max(c.x for c in cs) - min(c.x for c in cs))
                * (max(c.y for c in cs) - min(c.y for c in cs))
                * (max(c.z for c in cs) - min(c.z for c in cs))
            )

        def _vertex_count(o):
            data = getattr(o, "data", None)
            if data is None:
                return 0
            if hasattr(data, "vertices"):
                return len(data.vertices)
            if hasattr(data, "splines"):  # curves: control-point count
                return sum(
                    len(sp.points) or len(sp.bezier_points) for sp in data.splines
                )
            return 0

        keys = {
            "name": lambda o: o.name,
            "hierarchy": _depth,
            "x": lambda o: o.matrix_world.translation.x,
            "y": lambda o: o.matrix_world.translation.y,
            "z": lambda o: o.matrix_world.translation.z,
            "distance": lambda o: o.matrix_world.translation.length,
            "volume": _bb_volume,
            "vertex_count": _vertex_count,
            "creation_time": lambda o: o.session_uid,
        }
        if method == "random":
            objs = list(objs)
            _random.shuffle(objs)
            result = objs
        else:
            result = sorted(objs, key=keys.get(method, keys["name"]))
        return list(reversed(result)) if reverse else result

    @staticmethod
    def get_areas(area_type=None):
        """All areas of ``area_type`` (``"VIEW_3D"``, ``"IMAGE_EDITOR"``, …) across every open
        window, resolved through the window manager — NOT ``bpy.context.screen``, which is a
        screen-context member and ``None`` whenever ``bpy.context.window`` is ``None`` (the Qt
        event-pump timer state the tentacle slots run in; same family as :func:`selected_objects`).
        A ``context.screen.areas`` loop there crashes with ``AttributeError``; this reads every
        window's screen instead (a superset — multi-window setups stay in lockstep, matching the
        all-viewports convention the display toggles already document). Even ``--background`` keeps
        one window with the default screen, so the result is normally non-empty headless too.

        ``area_type=None`` returns every area regardless of type — what an editor-agnostic sweep
        (a theme restyle, a blanket repaint) needs.
        """
        import bpy

        return [
            area
            for win in bpy.context.window_manager.windows
            for area in win.screen.areas
            if area_type is None or area.type == area_type
        ]

    @classmethod
    def tag_redraw(cls, area_type=None) -> int:
        """Queue a redraw of every area of ``area_type`` (all areas when None); returns how many.

        A raw ``bpy.data`` write (``obj.color``, a space's shading knobs, a theme change …) made
        from the Qt event-pump timer the tentacle slots run in does not repaint on its own —
        Blender only redraws on its own event loop, so the change sits invisible until the user
        nudges the editor. Companion to :func:`get_areas` (same window-manager walk, so it is safe
        where ``bpy.context.screen`` is ``None``).

        Note this is the *panel* redraw path. Inside a **modal operator** the running
        ``context.area`` is the area being drawn into, and `context.area.tag_redraw()` is both
        correct and cheaper — don't broaden those to every window.
        """
        areas = cls.get_areas(area_type)
        for area in areas:
            area.tag_redraw()
        return len(areas)

    @staticmethod
    def shown_in_view():
        """A test of an object: whether the 3D view shows it, so in Local View
        only what is in it. Mirror of mayatk's ``DisplayUtils.shown_in_view``.

        For what a person means by "visible". One test serves one search: it
        keeps the view layer and the view it began with.
        """
        layer = CoreUtils.active_view_layer()
        view = CoreUtils.get_view3d_context()
        seen_in = {"viewport": view["area"].spaces.active} if view else {}
        held = set(layer.objects) if layer else set()
        return lambda o: o in held and o.visible_get(view_layer=layer, **seen_in)

    @staticmethod
    def get_view3d_context():
        """Context-override dict targeting the 3D viewport in use, or ``None`` if there is none: the
        one the caller is in (``context.area``, like Maya's focused panel), else the first.

        Region-centric viewport work — ``view3d.*`` ops, popping a native menu over the viewport with
        ``wm.call_menu`` — needs an explicit override when invoked from the Qt marking menu, because the
        active area isn't the 3D view. Shared home for the pattern that was duplicated across slots
        (``cameras``) and the ``call_native_menu`` helper. The dict carries window/screen/area/region/
        scene so it serves every such caller; ``region`` may be ``None`` (no WINDOW region) — callers
        guard on it.
        """
        import bpy

        context = bpy.context
        views = [
            (win, area)
            for win in getattr(context.window_manager, "windows", None) or []
            for area in win.screen.areas
            if area.type == "VIEW_3D"
        ]
        if not views:
            return None
        here = getattr(context, "area", None)
        win, area = next((view for view in views if view[1] == here), views[0])
        return {
            "window": win,
            "screen": win.screen,
            "area": area,
            "region": next((r for r in area.regions if r.type == "WINDOW"), None),
            "scene": context.scene,
        }

    @staticmethod
    @contextmanager
    def window_context_override():
        """Yield with a valid ``window`` in context when ``bpy.context.window`` is ``None``.

        The window-only companion to :func:`get_view3d_context` (which targets a VIEW_3D *region*).
        Some ``bpy.ops`` don't need a viewport but still read *screen-context* members: e.g. Blender's
        ``io_scene_fbx`` exporter accesses ``context.selected_objects`` (raises ``AttributeError`` when
        ``context.window`` is ``None``). tentacle drives the slots from the Qt event-pump timer where
        ``context.window`` is ``None`` (see :func:`selected_objects`), so those ops fault. Wrapping them
        in ``with window_context_override():`` supplies the first open window so the operator's
        screen-context reads resolve.

        A no-op (plain ``yield``) when a window is already active — so it's harmless to wrap
        unconditionally — or when no window exists at all (leaves the caller to fail as it would have).

        It also switches the VIEW LAYER: windowless, ``context.view_layer`` is the scene's default
        layer; inside, it is the one the window shows. ``_active_view_layer`` (behind
        :func:`selected_objects` / :func:`active_object`) resolves through this override, so the
        readers and the operators agree on one layer. Raw ``context.view_layer`` access and
        ``select_set`` / ``select_get`` / ``hide_set`` (which default to the context's layer) belong
        inside it. Like any ``@contextmanager``, a call doubles as a decorator:
        ``@CoreUtils.window_context_override()`` runs a whole function under it.
        """
        import bpy

        if getattr(bpy.context, "window", None) is not None:
            yield
            return
        wm = getattr(bpy.context, "window_manager", None)
        windows = getattr(wm, "windows", None) or []
        if not windows:
            yield
            return
        with bpy.context.temp_override(window=windows[0]):
            yield

    @staticmethod
    @contextmanager
    def scene_apart(objects, written: bool = False):
        """Yield a scene that holds *objects* alone, at the context's scene's frame and rate, gone after. One
        that is hidden is shown while the block runs, or Blender would work nothing of it out.

        What is worked out in it (a frame gone to by :meth:`frame_player`, an Edit Mode) costs what they
        and what they stand by do, whatever else the scene they are in holds. What plays there, and where
        they stand, is not written to the objects: read ``evaluated_get(scene.view_layers[0].depsgraph)``.
        It is where *written*, as the scene a window shows writes them.

        A driver that reads a property of the scene it is worked out in (Blender's *Context Property*) has no
        other: in one without that property Blender takes it for broken, till the file is opened again; one that
        reads a scene by its name has it at the frame that scene is at. Where one of *objects* has such a driver,
        or hangs on what has one, the scene is the context's own, all of it.

        Example:
            >>> with CoreUtils.scene_apart([obj]) as scene, CoreUtils.preserved_frame(scene):
            ...     CoreUtils.frame_player(scene)(10)
            ...     point = obj.evaluated_get(scene.view_layers[0].depsgraph).matrix_world.translation
        """
        import bpy

        now, objects = bpy.context.scene, list(dict.fromkeys(objects))
        if CoreUtils._by_their_scene(objects):
            with CoreUtils.evaluable_override(objects), CoreUtils.preserved_frame(now):
                yield now
            return
        scene, silenced, hidden = bpy.data.scenes.new("Apart"), [], [obj for obj in objects if obj.hide_viewport]
        try:
            silenced += [CoreUtils._silence(obj, ("hide_viewport",)) for obj in objects]
            for obj in hidden:
                CoreUtils.reveal(obj)
            for name in ("fps", "fps_base", "frame_map_old", "frame_map_new"):
                setattr(scene.render, name, getattr(now.render, name))
            scene.frame_set(now.frame_current, subframe=now.frame_subframe)
            for obj in objects:
                scene.collection.objects.link(obj)
            if written:
                scene.view_layers[0].update()  # which has Blender write what it works out here to them from now on
            else:
                scene.frame_set(now.frame_current, subframe=now.frame_subframe)  # so what they stand by is known
            yield scene
        finally:
            bpy.data.scenes.remove(scene)
            for obj in hidden:
                with suppress(ReferenceError):  # removed since
                    obj.hide_viewport = True
            for speak in silenced:
                speak()

    #: The data-blocks :meth:`_reading_their_scene` found, while :meth:`drivers_kept` holds.
    _drivers_kept: Optional[Set[Any]] = None

    @staticmethod
    @contextmanager
    def drivers_kept():
        """While the block runs nobody gives a data-block a driver that reads the scene it is worked out in, so who
        has one is asked once (:meth:`scene_apart`, of which a landing makes hundreds): of 16,298 drivers that took
        87 milliseconds."""
        was, CoreUtils._drivers_kept = CoreUtils._drivers_kept, CoreUtils._reading_their_scene()
        try:
            yield
        finally:
            CoreUtils._drivers_kept = was

    @staticmethod
    def _reading_their_scene() -> Set[Any]:
        """The data-blocks with a driver that reads the scene, or the view layer, it is worked out in, or a scene by name."""
        import bpy

        if CoreUtils._drivers_kept is not None:
            return CoreUtils._drivers_kept

        def reads(var) -> bool:
            return var.type == "CONTEXT_PROP" or any(isinstance(end.id, bpy.types.Scene) for end in var.targets)

        owners = ((held, getattr(owner, "animation_data", None)) for held in CoreUtils.all_ids() for owner in (held, getattr(held, "node_tree", None)))
        return {held for held, ad in owners if ad is not None and any(reads(var) for fc in ad.drivers for var in fc.driver.variables)}

    @staticmethod
    def _by_their_scene(objects) -> Set[Any]:
        """Those of *objects* that have such a driver (:meth:`_reading_their_scene`), or hang on what has one."""
        import bpy

        found = set(CoreUtils._reading_their_scene())
        users, left = bpy.data.user_map() if found else {}, list(found)
        while left:
            more = {user for user in users.get(left.pop(), ()) if not isinstance(user, bpy.types.Scene)} - found  # a scene holds each, and hangs on none
            found |= more
            left += more
        return found.intersection(objects)

    @staticmethod
    def evaluate(objects) -> None:
        """Have Blender work out where *objects* are now, with what they stand by, as ``ViewLayer.update``
        does, hidden or not, and nothing else of the scene (:meth:`scene_apart`)."""
        with CoreUtils.scene_apart(objects, written=True):
            pass

    @staticmethod
    @contextmanager
    def edit_mode(objects):
        """Yield with *objects* -- and only them -- in Edit Mode; restore on exit.

        The bracket a component-level operator needs where Maya's command acts on
        the object directly (``bpy.ops.uv.*``, ``bpy.ops.curve.*`` only poll inside
        Edit Mode). Since 2.8x ``mode_set(mode="EDIT")`` enters *every selected*
        object of the active one's type, so the scope is selected alone first and
        the (multi-object aware) operator runs ONCE across all of them -- a
        per-object loop would apply it N times to each (Reverse on two curves =
        double-reverse). On exit, Object Mode is restored first, then the prior
        selection, the prior active object and ITS prior mode (when it still
        exists: the body may have removed it), and each object that was edited, no
        other, is in Edit Mode again. A restore failure never masks the
        body's own result.

        What is hidden, or in an excluded collection, is shown while the block runs
        (:meth:`_operating_on`); what a library holds, or cannot be selected even then,
        is left out, and said.

        The whole block runs under :func:`window_context_override`: ``mode_set``
        and the operators a caller runs inside poll screen context, which is dead
        in the Qt event-pump state tentacle drives slots from.

        Parameters:
            objects (list): The objects to edit, all of one editable type; the
                first becomes the active object. ``None`` entries are dropped.

        Yields:
            (list): The objects in Edit Mode.

        Raises:
            RuntimeError: None of *objects* can be edited; the prior state is
                restored before it propagates.
        """
        import bpy

        objects = [o for o in objects if o is not None]
        with CoreUtils.window_context_override(), _CoreUtilsInternal._edits_left():
            # Captured INSIDE the override, as ``_object_mode`` does: without a
            # window the context's view layer is the scene's default, not the
            # window's the operators below act on -- so a multi-layer scene
            # edited the wrong objects and left one in Edit Mode.
            view_layer = bpy.context.view_layer
            prior_active = view_layer.objects.active
            prior_mode = getattr(prior_active, "mode", "OBJECT")
            prior_selection = [
                o for o in _CoreUtilsInternal._layer_objects(view_layer) if o.select_get()
            ]
            try:
                if prior_mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
                with _CoreUtilsInternal._operating_on(objects, "edit_mode") as taken:
                    if taken:
                        bpy.ops.object.mode_set(mode="EDIT")
                    elif objects:
                        raise RuntimeError(f"None of these can be edited: {', '.join(o.name for o in objects)}.")
                    try:
                        yield taken
                    finally:  # before what was hidden is hidden again
                        if getattr(view_layer.objects.active, "mode", "OBJECT") != "OBJECT":
                            bpy.ops.object.mode_set(mode="OBJECT")
            finally:
                try:
                    alive = set(_CoreUtilsInternal._layer_objects(view_layer))
                    CoreUtils.select(o for o in prior_selection if o in alive)
                    if prior_active is not None and prior_active in alive:
                        view_layer.objects.active = prior_active
                        if prior_mode != "OBJECT":
                            bpy.ops.object.mode_set(mode=prior_mode)
                except (RuntimeError, ReferenceError):
                    pass  # e.g. the body removed the prior active object
