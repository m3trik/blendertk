# !/usr/bin/python
# coding=utf-8
"""An action's fcurves, found, removed, and read and written whole: what every layer that keys, or
reads keys, stands on.

``import bpy`` is deferred into call bodies (no import side effects).
"""

import dataclasses
import math

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


class _FcurvesInternal(object):
    """Internal helpers for Fcurves."""

    #: KeyCurve infinity -> a Cycles modifier's mode (``CoreUtils.CURVE_CYCLES`` reversed).
    _CYCLES_OF_INFINITY = {mode: name for name, mode in CoreUtils.CURVE_CYCLES.items()}
    #: KeyCurve interpolation -> a keyframe's; ``stepnext`` only a last key's, which draws no
    #: span, and one's that holds (any other is a step and a key a hair after it).
    _INTERPOLATION_OF_KEY = {
        "bezier": "BEZIER",
        "linear": "LINEAR",
        "step": "CONSTANT",
        "stepnext": "CONSTANT",
    }

    #: How far the line between two samples of an eased span may be off, as a share of its height, and
    #: the closest that two of them stand, in frames.
    _EASED_WITHIN = (1e-3, 1 / 64)

    @classmethod
    def _eased_samples(cls, fc, key, start, end):
        """``[(time, value), ...]`` between *key* of *fc*, at *start*, and the next, at *end*: as many as
        the easing needs for a reader that draws a line between each two."""
        share, least = cls._EASED_WITHIN
        count = max(8, min(48, int((end - start) * 2)))
        if key.interpolation == "ELASTIC":  # what swings faster than this would be missed
            swings = (end - start) / (key.period or 0.3 * (end - start))
            count = max(count, int(8 * swings))
        count |= 1  # one in the middle, which an easing in and out turns about
        at = [start + (end - start) * j / (count + 1) for j in range(count + 2)]
        points = [(t, fc.evaluate(t)) for t in at]
        # The next key's own value: one that eases out of it may jump there.
        height = max(v for _t, v in points) - min(v for _t, v in points)
        out, todo = [], list(zip(points, points[1:]))[::-1]
        while todo:
            (t0, v0), (t1, v1) = todo.pop()
            middle = (t0 + t1) / 2
            value = fc.evaluate(middle)
            if abs(value - (v0 + v1) / 2) > share * height and t1 - t0 > least:
                todo += [((middle, value), (t1, v1)), ((t0, v0), (middle, value))]
            else:
                out.append((t1, v1))
        return out[:-1]

    @staticmethod
    def _holds_end(points, end):
        """Whether the first (*end* 0) or the last (-1) of *points* holds past it by an outer
        handle of no length (``Fcurves._hold_end``; Blender leaves it a thousandth of a frame)."""
        key = points[end]
        x, y = key.handle_right if end else key.handle_left
        at, value = key.co
        return key.interpolation != "LINEAR" and abs(x - at) <= 0.005 and abs(y - value) <= 1e-6 * max(1.0, abs(value))

    @staticmethod
    def _hold_end(points, end: int) -> None:
        """Have the first or the last of *points* (its index *end*) hold past it under a linear
        extrapolation: by an outer handle of no length. A line's span stays one by the handles
        Blender keeps on a line, since a ``LINEAR`` end key goes on along its span."""
        key = points[end]
        key.handle_left_type = key.handle_right_type = "FREE"
        if key.interpolation == "LINEAR":
            key.interpolation = "BEZIER"
            if not end and len(points) > 1:
                key.handle_right_type, near = "VECTOR", points[1]
                (x, y), (a, b), (u, v) = key.co, near.co, near.handle_right
                if abs((b - y) * (u - a) - (v - b) * (a - x)) > 1e-6 * max(1.0, abs((b - y) * (u - a))):
                    near.handle_right_type = "FREE"  # it left its key another way than the line comes
                near.handle_left_type = "VECTOR"
            elif end and points[end - 1].interpolation == "LINEAR":
                key.handle_left_type = "VECTOR"
        setattr(key, "handle_right" if end else "handle_left", tuple(key.co))

    @staticmethod
    def _release_emptied(objects, pairs):
        """Stop *objects* being animated through the ``(action, slot)`` *pairs* a pass
        left without a curve: an object whose every curve was static is no longer
        animated, as a node whose last static curve went is not in Maya. Its animation
        data goes whole when nothing else lives there (NLA tracks, drivers), else the
        action alone; an action left with no user goes too.
        """
        if not pairs:
            return
        import bpy

        for o in ptk.make_iterable(objects):
            ad = getattr(o, "animation_data", None)
            action, slot = CoreUtils._animating(ad)
            if action is None or all(
                not (action is a and slot == s) for a, s in pairs
            ):
                continue
            if len(ad.nla_tracks) or len(ad.drivers):
                ad.action = None
            else:
                o.animation_data_clear()
        for action in {id(a): a for a, _ in pairs}.values():
            if action.users == 0:
                bpy.data.actions.remove(action)

    @staticmethod
    def _owned_actions(objects):
        """``(object, action, slot)`` once per unique ``(action, slot)`` pair.

        The object is the first in *objects* animated through that pair --
        the one a per-curve write (a static curve's held value) lands on.
        Uniqueness is per (action, slot): one slotted action can drive several
        objects, through different slots or through ONE, and a slot two
        objects share is one set of curves, edited once. The action compares
        by identity (IDs are instance-cached), the slot with ``==`` -- slots
        are non-ID RNA structs Blender does not wrapper-cache, so ``is``
        spuriously fails for the same slot; ``bpy_struct.__eq__`` matches by
        data pointer. An object its action does not animate (see
        ``CoreUtils._animating``) is skipped.
        """
        seen, owned = [], []
        for o in ptk.make_iterable(objects):
            action, slot = CoreUtils._animating(
                getattr(o, "animation_data", None)
            )
            if action is None:
                continue
            if all(not (action is a and slot == s) for a, s in seen):
                seen.append((action, slot))
                owned.append((o, action, slot))
        return owned

    @staticmethod
    def _actions(objects):
        """Unique ``(action, slot)`` pairs animating the given objects."""
        return [
            (action, slot)
            for _o, action, slot in Fcurves._owned_actions(objects)
        ]

    @staticmethod
    def _is_fcurve(obj):
        """Whether *obj* is an fcurve rather than something that owns some."""
        return hasattr(obj, "keyframe_points") and hasattr(obj, "data_path")


class Fcurves(_FcurvesInternal):
    """The fcurves that animate objects: found, removed, and each read and written as a host-free
    :class:`pythontk.KeyCurve`."""

    @staticmethod
    def get_fcurves(objects):
        """All fcurves across the given objects' actions (slot-aware; public for slot code/tests).

        Each object contributes the curves of the slot that animates it, once
        per slot however many objects share it; an object holding a slotted
        action with no slot assigned is not animated by it and contributes none.

        An FCURVE passed in comes straight back out, so a caller that already
        holds the channels it means -- a sub-row's ``curves_for_attr`` -- can
        hand them to any helper here and have the edit stop at those channels.
        The mirror of ``mtk.AnimUtils.objects_to_curves`` passing anim curves
        through, and the reason an attribute scope needs no name matching on
        this side: in Blender the fcurve IS the channel.
        """
        objs, curves = [], []
        for o in CoreUtils.get_objects(objects):  # a name is its object
            (curves if Fcurves._is_fcurve(o) else objs).append(o)
        for action, slot in Fcurves._actions(objs):
            curves.extend(CoreUtils._slot_fcurves(action, slot))
        # Not de-duplicated, as before: ``is`` is unreliable on non-ID RNA structs
        # (see ``_actions``) and an O(n^2) scan would cost every scene-wide caller
        # for a case only a mixed objects+fcurves argument can produce.
        return curves

    @staticmethod
    def remove_fcurve(action, slot, fc) -> bool:
        """Remove *fc* from *action*, out of *slot*'s channelbag (``None``
        searches every one).

        Returns:
            True when the curve was there and is gone, False when it was not.
        """
        return CoreUtils._remove_fcurve(action, slot, fc)

    @staticmethod
    def copy_fcurve(fcurve, bag):
        """Copy *fcurve* into the channelbag *bag*, its group with it: its keys, how it goes
        on past them, its modifiers and whether it plays.

        Returns:
            The copy.
        """
        copy = bag.fcurves.new_from_fcurve(fcurve)
        if fcurve.group is not None:
            name = fcurve.group.name
            copy.group = bag.groups.get(name) or bag.groups.new(name)
        return copy

    @staticmethod
    def _ahead_of_others(fc, kind: str):
        """A new modifier of *kind* on *fc*, first of its modifiers: a Cycles one goes nowhere
        else. Those *fc* has are made again after it, each as it is set."""
        held = []
        for mod in fc.modifiers:
            props = [prop for prop in mod.bl_rna.properties if not prop.is_readonly]
            # An array last: how long it is, another setting says.
            named = [prop.identifier for prop in sorted(props, key=lambda prop: getattr(prop, "is_array", False))]
            settings = [(name, getattr(mod, name)) for name in named]
            settings = [(name, value if isinstance(value, (bool, int, float, str)) else tuple(value)) for name, value in settings]
            held.append((mod.type, settings, [(point.frame, point.min, point.max) for point in getattr(mod, "control_points", ())]))
        for mod in list(fc.modifiers):
            fc.modifiers.remove(mod)
        first = fc.modifiers.new(kind)
        for its_kind, settings, points in held:
            mod = fc.modifiers.new(its_kind)
            for name, value in settings:
                setattr(mod, name, value)
            for frame, least, most in points:
                point = mod.control_points.add(frame)
                point.min, point.max = least, most
        return first

    @staticmethod
    def cycles_of(fcurve):
        """The *Cycles* modifier of *fcurve*, made where it has none: first of its modifiers, for
        Blender takes one nowhere else, and repeating neither side yet. The others are made again after
        it, so one read before is gone."""
        made = next((mod for mod in fcurve.modifiers if mod.type == "CYCLES"), None)
        if made is None:
            made = Fcurves._ahead_of_others(fcurve, "CYCLES")
            made.mode_before = made.mode_after = "NONE"
        return made

    @staticmethod
    def map_values(fcurve, factor, shift=0.0) -> None:
        """Take all *fcurve* plays through ``value * factor + shift``: its keys, their handles, and
        the ends its *Limits* modifiers hold it between (:meth:`hold_between`)."""
        points = fcurve.keyframe_points
        for part in ("co", "handle_left", "handle_right"):
            rows = [0.0] * (2 * len(points))
            points.foreach_get(part, rows)
            rows[1::2] = [value * factor + shift for value in rows[1::2]]
            points.foreach_set(part, rows)
        for mod in (mod for mod in fcurve.modifiers if mod.type == "LIMITS"):
            ends = [(mod.use_min_y, mod.min_y * factor + shift), (mod.use_max_y, mod.max_y * factor + shift)]
            (mod.use_min_y, mod.min_y), (mod.use_max_y, mod.max_y) = reversed(ends) if factor < 0.0 else ends
        fcurve.update()

    @staticmethod
    def hold_between(fcurve, least=None, most=None, name=""):
        """Hold what *fcurve* plays between *least* and *most* (``None``: no end that way), its keys
        as they are, by a *Limits* modifier after those it has (:meth:`held_between`), called *name*
        where given.

        Returns:
            The modifier.
        """
        held = fcurve.modifiers.new("LIMITS")
        held.name = name or held.name
        for end, value in (("min", least), ("max", most)):
            if value is not None:
                setattr(held, f"use_{end}_y", True)
                setattr(held, f"{end}_y", value)
        return held

    @staticmethod
    def held_between(fcurve):
        """``(modifier, least, most)`` of the *Limits* modifier that holds all *fcurve* plays, the
        last of those that work (:meth:`hold_between`); ``None`` where none does."""
        last = next((mod for mod in reversed(fcurve.modifiers) if not mod.mute), None)
        if last is None or last.type != "LIMITS" or last.use_restricted_range or last.use_influence or last.use_min_x or last.use_max_x:
            return None
        return last, last.min_y if last.use_min_y else None, last.max_y if last.use_max_y else None

    @staticmethod
    def get_key_curves(fcurves) -> list:
        """Read fcurves as host-free :class:`pythontk.KeyCurve` s (mirror of mayatk).

        A keyframe's ``handle_left`` / ``handle_right`` ARE its control points,
        so the handle vectors are those minus ``co`` (``weighted`` is always
        True).  ``CONSTANT`` spans hold, ``LINEAR`` ones are lines, ``BEZIER``
        ones cubics; an eased span (SINE, BACK, BOUNCE...) carries
        ``samples`` of ``fcurve.evaluate``.  Infinity is the fcurve's
        extrapolation (one end alone may hold, :meth:`_holds_end`), or an
        unmuted Cycles modifier's modes.

        A switch or a choice plays each key on to the next, whatever its
        interpolation: a slope there is one where the keys :meth:`set_key_curves`
        adds tell of it, which are left out, and a step where none do
        (``KeyCurve.without_switches``).

        Parameters:
            fcurves: FCurve objects. An empty or dead one is skipped.

        Returns:
            One ``KeyCurve`` per readable fcurve: ``curve_id`` is
            ``"<action>|<data_path>|<index>"``, ``label`` ``data_path[index]``.
        """
        out = []
        for fc in fcurves:
            try:
                kps = fc.keyframe_points
                n = len(kps)
            except ReferenceError:  # died with an undo / action swap
                continue
            if not n:
                continue
            co, hl, hr = ([0.0] * (2 * n) for _ in range(3))
            kps.foreach_get("co", co)
            kps.foreach_get("handle_left", hl)
            kps.foreach_get("handle_right", hr)
            keys = []
            for i, kp in enumerate(kps):
                t, v = co[2 * i], co[2 * i + 1]
                name = kp.interpolation
                interp = {"CONSTANT": "step", "LINEAR": "linear"}.get(name, "bezier")
                samples = None
                if name not in ("CONSTANT", "LINEAR", "BEZIER"):
                    # A last one draws no span, and extends along its handle as a Bezier does.
                    if i + 1 < n and co[2 * i + 2] > t:
                        interp = "linear"
                        samples = Fcurves._eased_samples(fc, kp, t, co[2 * i + 2])
                keys.append(
                    ptk.CurveKey(
                        time=t,
                        value=v,
                        in_handle=(hl[2 * i] - t, hl[2 * i + 1] - v),
                        out_handle=(hr[2 * i] - t, hr[2 * i + 1] - v),
                        interpolation=interp,
                        in_type=kp.handle_left_type,
                        out_type=kp.handle_right_type,
                        broken="FREE" in (kp.handle_left_type, kp.handle_right_type),
                        breakdown=kp.type == "BREAKDOWN",
                        generated=kp.type == "GENERATED",
                        samples=samples,
                    )
                )
            pre = post = (
                "linear" if getattr(fc, "extrapolation", "") == "LINEAR" else "constant"
            )
            held = [Fcurves._holds_end(kps, end) for end in (0, -1)]
            if pre == "linear" and held[0] != held[1]:
                end = 0 if held[0] else -1
                pre, post = ("constant", post) if held[0] else (pre, "constant")
                # The handle it has none of points along the other, and its span may be a line.
                key, inner = keys[end], "handle_left_type" if end else "handle_right_type"
                key.broken = False
                if end:
                    key.out_handle = (-key.in_handle[0], -key.in_handle[1])
                else:
                    key.in_handle = (-key.out_handle[0], -key.out_handle[1])
                if key.interpolation == "bezier" and getattr(kps[end], inner) == "VECTOR":
                    key.interpolation = "linear"
            for mod in getattr(fc, "modifiers", ()):
                if mod.type == "CYCLES" and not mod.mute:
                    cycles = CoreUtils.CURVE_CYCLES
                    pre = cycles.get(mod.mode_before, pre)
                    post = cycles.get(mod.mode_after, post)
            action = getattr(fc, "id_data", None)
            label = f"{fc.data_path}[{fc.array_index}]"
            curve = ptk.KeyCurve(
                keys,
                curve_id=f"{getattr(action, 'name', '')}|{fc.data_path}|"
                f"{fc.array_index}",
                label=label,
                weighted=True,
                pre_infinity=pre,
                post_infinity=post,
            )
            out.append(curve.without_switches(Fcurves._holds_keys(fc, keys)))
        return out

    @staticmethod
    def _holds_keys(fcurve, keys) -> bool:
        """Whether Blender plays each of *keys*, *fcurve*'s own, on to the next, whatever its
        interpolation: it does a switch's and a choice's, by a flag the curve keeps to itself, so
        it is asked for what it plays just before a key that is another. False where none is."""
        whole = lambda value: math.floor(value + 0.5)  # noqa: E731
        for key, after in zip(keys, keys[1:]):
            if key.interpolation in ("linear", "bezier") and not key.samples and whole(key.value) != whole(after.value) and after.time - key.time > 0.02:
                if any(mod.type != "CYCLES" and not mod.mute for mod in fcurve.modifiers):
                    return False
                return fcurve.evaluate(after.time - min(after.time - key.time, 1.0) / 64.0) == whole(key.value)
        return False

    @staticmethod
    def flag_key_curve(fcurve, data, plays=None) -> None:
        """Have *fcurve*, which code made and keyed, play the property of *data* it is on as one
        keyed by hand does (``update_autoflags``): a whole number rounds between its keys, and a
        switch or a choice, which Blender holds from key to key, comes to each as the slopes of
        its keys do, by keys of Blender's *Generated* kind (:meth:`set_key_curves`).

        Parameters:
            data: What *fcurve*'s data path starts at.
            plays: What gives the number the curve stands for at each of a list of frames, as
                the app it is of reckons it: a half goes to where that has it.
        """
        told = next(iter(Fcurves.get_key_curves([fcurve])), None)  # before it holds them
        fcurve.update_autoflags(data)
        if told is None or all(key.interpolation not in ("linear", "bezier") or key.samples for key in told.keys[:-1]):
            return
        Fcurves._add_switches(fcurve, {})  # those it was given by its keys alone
        if Fcurves._holds_keys(fcurve, told.keys):
            Fcurves._add_switches(fcurve, told.switches(plays))

    @staticmethod
    def _add_switches(fcurve, switches) -> None:
        """Key *fcurve* at each of *switches* (``KeyCurve.switches``) with a step of Blender's
        *Generated* kind, in place of those it has, its own keys left as they are."""
        added = [found for told in switches.values() for found in told]
        points = fcurve.keyframe_points
        for at in reversed(range(1, len(points))):
            before = next(key for key in reversed(points[:at]) if (key.type, key.interpolation) != ("GENERATED", "CONSTANT")) if points[at].type == "GENERATED" else None
            if before is not None and points[at].interpolation == "CONSTANT" != before.interpolation:
                points.remove(points[at], fast=True)
        if not added:
            return
        own = [(key.co[0], tuple(key.handle_left), tuple(key.handle_right), key.handle_left_type, key.handle_right_type) for key in points]
        for key in points:  # or Blender lines the handles of one up again, a digit off
            key.handle_left_type = key.handle_right_type = "FREE"
        points.add(len(added))
        for key, (when, value) in zip(points[len(own) :], added):
            key.co = when, value
            key.handle_left_type = key.handle_right_type = "FREE"
            key.handle_left, key.handle_right = (when - 0.005, value), (when + 0.005, value)
            key.interpolation, key.type = "CONSTANT", "GENERATED"
        fcurve.update()
        own = {when: held for when, *held in own}
        for key in fcurve.keyframe_points:  # an update moves them
            if key.co[0] in own:
                key.handle_left, key.handle_right, key.handle_left_type, key.handle_right_type = own[key.co[0]]

    @staticmethod
    def land_key_curve(fcurve, curve) -> None:
        """Make the host-free :class:`pythontk.KeyCurve` *curve* the whole of *fcurve*
        (:meth:`set_key_curves`), refit at its keys where Blender's cannot state it (a span
        drawn through samples), going on past its ends as it did.

        Parameters:
            fcurve: The fcurve.
            curve: The curve, in the fcurve's frames and units.
        """
        if not Fcurves.set_key_curves({fcurve: curve}):
            return
        times = curve.times()
        frames = sorted({*times, *map(float, range(math.ceil(times[0]), math.floor(times[-1]) + 1))}) if times else []

        def write(_index, fitted) -> bool:
            fitted = fitted.with_infinity(curve.pre_infinity, curve.post_infinity)
            return not Fcurves.set_key_curves({fcurve: fitted._with_ends_of(curve)})

        ptk.KeyCurve.land([(0, curve)], [(0, True, frames, curve.values_at(frames))], write)

    @staticmethod
    def set_key_curves(curves) -> list:
        """Make each host-free :class:`pythontk.KeyCurve` the whole of its fcurve
        (the writing half of :meth:`get_key_curves`).

        A key's handles become the control points ``KeyCurve.control_points``
        places -- a weighted curve's own, an unweighted one's a third of the
        span out along its slope -- so a ``bezier`` span plays the cubic the
        curve describes, whichever host keyed it; ``linear`` and ``step`` spans
        are ``LINEAR`` and ``CONSTANT``, as is a ``stepnext`` one that holds.
        A key whose two handles lie on one line is ``ALIGNED``, any other
        ``FREE``. Infinity is the fcurve's extrapolation, a repeat a Cycles
        modifier's mode.

        Blender carries both ends on one way. Where one goes on along a line and the
        other holds, both do, and the one that holds has an outer handle of no length:
        it has no slope, looks held, and stays so wherever its key is moved. (A Limits
        modifier holds one too, but at the frame it was given, not at its key; a Cycles
        modifier has no line.) A ``stepnext`` span that moves is a step and a key a hair
        after it (``KeyCurve._with_jumps``).

        On a switch or a choice, which Blender plays from key to key, a slope lands with a
        key of its *Generated* kind wherever it comes to another whole number
        (``KeyCurve.switches``): it plays as the slope does, and :meth:`get_key_curves` leaves
        them out again. A curve code made is known as such a one's once flagged
        (:meth:`flag_key_curve`).

        Parameters:
            curves: ``{fcurve: KeyCurve}``, the curve in the fcurve's frames
                and units.

        Returns:
            The fcurves left as they were: their curve has no key, or a shape
            Blender's keys cannot state (a span drawn through samples, a ``stepnext`` one
            too short to jump in).
        """
        cycles = Fcurves._CYCLES_OF_INFINITY
        left = []
        for fc, curve in curves.items():
            plain = {m for m in (curve.pre_infinity, curve.post_infinity) if m not in cycles}
            if curve.ends_by_tangent:  # Maya's rule: said as Blender's kinds of keys say it
                curve = dataclasses.replace(curve, ends_by_tangent=False)._with_ends_of(curve)
            told = curve._with_jumps()
            if told is None or not told.keys or any(k.samples for k in told.keys[:-1]):
                left.append(fc)
                continue
            curve, keys = told, told.keys
            n = len(keys)
            held = None if len(plain) < 2 else 0 if curve.pre_infinity == "constant" else n - 1
            # The control points of each span: the out handle of its first key,
            # the in handle of its last.
            outs, ins = [None] * n, [None] * n
            for i in range(n - 1):
                _p0, outs[i], ins[i + 1], _p3 = curve.control_points(i)

            def end_handle(k, vector, span, infinity):
                # An end's outer handle: its own vector (a weighted curve's) or
                # its slope a third of the neighboring span out (an unweighted one's).
                # One the curve goes on along plays nothing but its direction: long enough
                # for single precision to hold that at its key.
                dx, dy = vector
                if not curve.weighted or abs(dx) <= 1e-12:
                    third = (span or 3.0) / 3.0 * (1.0 if dx >= 0 else -1.0)
                    dy, dx = (dy / dx * third if abs(dx) > 1e-12 else 0.0), third
                least = max((span or 3.0) / 3.0, 0.01 * abs(k.time))
                if infinity == "linear" and abs(dx) < least:
                    dx, dy = math.copysign(least, dx), dy * least / abs(dx)
                return (k.time + dx, k.value + dy)

            first_span = keys[1].time - keys[0].time if n > 1 else 0.0
            last_span = keys[-1].time - keys[-2].time if n > 1 else 0.0
            ins[0] = end_handle(keys[0], keys[0].in_handle or (-1.0, 0.0), first_span, curve.pre_infinity)
            if ins[0][0] > keys[0].time:
                ins[0] = (2 * keys[0].time - ins[0][0], 2 * keys[0].value - ins[0][1])
            outs[-1] = end_handle(keys[-1], keys[-1].out_handle or (1.0, 0.0), last_span, curve.post_infinity)
            if outs[-1][0] < keys[-1].time:
                outs[-1] = (2 * keys[-1].time - outs[-1][0], 2 * keys[-1].value - outs[-1][1])
            pts = fc.keyframe_points
            pts.clear()
            pts.add(n)
            smooth = []
            for i, (kp, k, (lx, ly), (rx, ry)) in enumerate(zip(pts, keys, ins, outs)):
                kp.co = (k.time, k.value)
                kp.interpolation = Fcurves._INTERPOLATION_OF_KEY[k.interpolation]
                kp.type = "GENERATED" if k.generated else "BREAKDOWN" if k.breakdown else "KEYFRAME"
                ax, ay, bx, by = lx - k.time, ly - k.value, rx - k.time, ry - k.value
                aligned = not k.broken and abs(ax * by - ay * bx) <= 1e-6 * max(  # as fine as Blender holds them
                    1.0, abs(ax * by), abs(ay * bx)
                )
                kp.handle_left_type = kp.handle_right_type = "FREE"
                kp.handle_left = (lx, ly)
                kp.handle_right = (rx, ry)
                smooth += [i] if aligned else []
            if held is not None:
                Fcurves._hold_end(pts, held)
                smooth = [i for i in smooth if i != held and pts[i].handle_left_type == pts[i].handle_right_type == "FREE"]
            fc.extrapolation = "LINEAR" if "linear" in plain and n > 1 else "CONSTANT"  # one key alone holds
            for mod in [m for m in fc.modifiers if m.type == "CYCLES"]:
                fc.modifiers.remove(mod)
            if curve.pre_infinity in cycles or curve.post_infinity in cycles:
                mod = Fcurves.cycles_of(fc)
                mod.mode_before = cycles.get(curve.pre_infinity, "NONE")
                mod.mode_after = cycles.get(curve.post_infinity, "NONE")
            smooth = {pts[i].co[0] for i in smooth}
            fc.update()  # it moves the points, and makes one of two nearer than a hundredth of a frame
            for kp in fc.keyframe_points:  # last: Blender lines the handles of one up again, a digit off
                if kp.co[0] in smooth:
                    kp.handle_left_type = kp.handle_right_type = "ALIGNED"
            if Fcurves._holds_keys(fc, keys):
                Fcurves._add_switches(fc, curve.switches())
        return left
