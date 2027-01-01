# !/usr/bin/python
# coding=utf-8
"""How objects move, read for ``pythontk.MotionCheck``: bodies of :meth:`blendertk.AnimUtils.get_motion_check`
and :meth:`~blendertk.AnimUtils.compare_motion` (mayatk's module of the same name). Reached through
:class:`blendertk.AnimUtils`; nothing here is called directly.

An object is read as the dependency graph evaluates it, a frame at a time. One hidden at any of them is
not worked out there and keeps an old place, so such are read once more with nothing hiding them. A step
of time drops what was posed by hand on a keyed channel and not keyed, as it does for whoever steps it.
Blender plays its animation in numbers of 32 bits, and a track says so.
"""

import math
import re

import numpy as np
import pythontk as ptk

from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.units import Units


class _MotionCheckInternal:
    """Private helpers and ``AnimUtils`` method bodies; see the module docstring."""

    #: What has a surface, and so a box.
    _DRAWN = {"MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES", "POINTCLOUD", "VOLUME", "GREASEPENCIL"}

    @classmethod
    def _get_motion_check(cls, objects, frames, attributes, readers, curves):
        """Body of :meth:`AnimUtils.get_motion_check`."""
        import bpy

        found = cls._motion_objects(objects)
        if not found:
            raise ptk.MotionCheck.NothingPlaced(f"None of these is an object: {objects}")
        if frames is None:
            scene = bpy.context.scene
            frames = range(scene.frame_start, scene.frame_end + 1)
        frames = list(frames)
        asked = dict(attributes=list(ptk.make_iterable(attributes)), readers=dict(readers or {}), curves=curves)
        check = ptk.MotionCheck(frames, cls._motion_tracks(found, frames, **asked), asked)
        read = {name for track in check.tracks for name in track.values}
        unread = [name for name in (*asked["attributes"], *asked["readers"]) if name not in read]
        if unread:
            raise ValueError(f"None of these has {', '.join(unread)}: {objects}")
        return check

    @classmethod
    def _compare_motion(cls, objects, original, limits, frames, from_first):
        """Body of :meth:`AnimUtils.compare_motion`."""
        import bpy

        if objects is None:
            uids = {track.id.partition("#")[0] for track in original.tracks}
            objects = [obj for obj in bpy.data.objects if str(obj.session_uid) in uids]
        frames = None if frames is None else list(frames)
        at = original.frames if frames is None else frames
        # A channel the original keyed holds a number once nothing keys it, wherever it is.
        curve = ptk.KeyCurve
        held = {name for t in original.tracks for name, own in (t.curves or {}).items() if isinstance(own, curve)}
        tracks = cls._motion_tracks(cls._motion_objects(objects), at, held=held, **original.asked)
        return original.compare(tracks, limits, from_first, frames)

    @staticmethod
    def _motion_objects(objects):
        """The objects given, and all of the scene beneath them."""
        import bpy

        under = {}
        for obj in bpy.context.scene.objects:
            under.setdefault(obj.parent, []).append(obj)
        found = {}

        def take(obj):
            if obj not in found:
                found[obj] = None
                for child in under.get(obj, ()):
                    take(child)

        for obj in CoreUtils.get_objects(objects):
            take(obj)
        return list(found)

    @classmethod
    def _motion_path(cls, obj, bone=None):
        """``|parent|child``, an armature's bones between it and what hangs on them."""
        parts = []
        while obj is not None:
            while bone is not None:
                parts.append(bone.name)
                bone = bone.parent
            parts.append(obj.name)
            held_by = obj.parent_bone if obj.parent is not None and obj.parent_type == "BONE" else ""
            obj = obj.parent
            bone = obj.pose.bones.get(held_by) if held_by and obj.pose else None
        return "".join(f"|{part}" for part in reversed(parts))

    @classmethod
    def _motion_tracks(cls, objects, frames, attributes, readers, curves, held=frozenset()):
        """A ``ptk.MotionTrack`` of each of *objects*, and of each bone of an armature, over *frames*, in
        centimeters and degrees."""
        cm = 100 * Units.metres_per()
        rows = [(obj, bone) for obj in objects for bone in (None, *(obj.pose.bones if obj.pose else ()))]
        asked = {row: cls._motion_asked(*row, attributes, cm) for row in rows}
        shown = {obj: {"visibility": [], "hide_render": []} for obj in objects}
        with CoreUtils.preserved_frame():
            played = cls._motion_played(rows, frames, asked, readers, shown)
        hidden = [obj for obj in objects if not all(shown[obj]["visibility"])]
        if hidden:
            again = [row for row in rows if row[0] in set(hidden)]
            # The time goes back while they are still worked out, or they keep the last frame's place.
            with CoreUtils.evaluable_override(hidden), CoreUtils.preserved_frame():
                played.update(cls._motion_played(again, frames, asked, readers))
        known, out = {}, []
        for row in rows:
            obj, bone = row
            matrices, values = played[row]
            matrices[:, :3, 3] *= cm
            out.append(
                ptk.MotionTrack(
                    cls._motion_path(*row),
                    matrices,
                    np.array(obj.bound_box, float) * cm if bone is None and obj.type in cls._DRAWN else None,
                    values if bone else {**values, **shown[obj]},
                    f"{obj.session_uid}#{bone.name}" if bone else str(obj.session_uid),
                    cls._motion_curves(obj, bone, held, known) if curves else None,
                    ptk.MotionCheck.SINGLE,
                )
            )
        return out

    @staticmethod
    def _motion_played(rows, frames, asked, readers, shown=None):
        """``{row: (its matrices, its values by name)}``, the scene played over *frames*; *shown* is given
        whether each object is, and whether it is hidden from renders, at each."""
        layer = CoreUtils.active_view_layer()
        matrices = {row: np.empty((len(frames), 4, 4)) for row in rows}
        values = {row: {name: [] for name in asked[row]} for row in rows}
        go = CoreUtils.frame_player()
        for i, frame in enumerate(frames):
            ptk.CancelScope.check()  # Esc on a panel's armed scope
            whole = math.floor(frame)
            go(whole, float(frame) - whole)
            depsgraph = CoreUtils._evaluated_depsgraph()
            for row in rows:
                obj, bone = row
                now = obj.evaluated_get(depsgraph)
                matrices[row][i] = now.matrix_world @ now.pose.bones[bone.name].matrix if bone else now.matrix_world
                for name, (owner, path, per) in asked[row].items():
                    value = owner.evaluated_get(depsgraph).path_resolve(path)
                    values[row][name].append(np.array(value, float) * per)
                if bone is None:
                    for name, read in readers.items():
                        values[row].setdefault(name, []).append(read(now))
                    if shown is not None:
                        shown[obj]["visibility"].append(obj.visible_get(view_layer=layer))
                        shown[obj]["hide_render"].append(now.hide_render)
        return {row: (matrices[row], values[row]) for row in rows}

    # --- channels ------------------------------------------------------------------------------------
    @staticmethod
    def _motion_owners(obj, bone):
        """Where what an object, or a bone, plays is held: ``[(what its channels' names begin with where
        another before it has one of the name, the data-block, where on it), ...]``."""
        from bpy.utils import escape_identifier

        if bone is not None:
            return [("", obj, f'pose.bones["{escape_identifier(bone.name)}"]')]
        found = [("", obj, ""), ("data.", obj.data, ""), ("shape_keys.", getattr(obj.data, "shape_keys", None), "")]
        return [row for row in found if row[1] is not None]

    @staticmethod
    def _motion_property(owner, path):
        """What a path on a data-block names, as ``(whether it is many numbers, degrees or 1, cm or not, the
        numbers of its words)``; None where there is no such property."""
        try:
            value = owner.path_resolve(path)
            holder, name = AnimLayers._owner(owner, path)
        except ValueError:
            return None
        rna = getattr(holder, "bl_rna", None)
        prop = rna.properties.get(name) if rna else None
        unit = getattr(prop, "unit", "NONE")
        words = {item.identifier: item.value for item in getattr(prop, "enum_items", ())}
        many = hasattr(value, "__len__") and not isinstance(value, str)
        return many, math.degrees(1) if unit == "ROTATION" else 1.0, unit == "LENGTH", words

    @classmethod
    def _motion_find(cls, owner, prefix, name):
        """``(path, *its property)`` of what goes by *name* there, a custom one first; None for nothing."""
        from bpy.utils import escape_identifier

        for path in (f'{prefix}["{escape_identifier(name)}"]', f"{prefix}.{name}" if prefix else name):
            said = cls._motion_property(owner, path)
            if said:
                return (path, *said)
        return None

    @classmethod
    def _motion_asked(cls, obj, bone, attributes, cm):
        """``{attribute: (data-block, path on it, what its number is multiplied by)}`` of those it has:
        properties of it, its data or its shape keys, custom ones by their plain name."""
        found = {}
        for name in attributes:
            for _begins, owner, prefix in cls._motion_owners(obj, bone) if name != "hide_render" else ():
                said = None if name in found else cls._motion_find(owner, prefix, name)
                if said:
                    path, _many, per, length, _words = said
                    found[name] = owner, path, cm if length else per
        return found

    @classmethod
    def _animatable(cls, holder, known):
        """``([(name, degrees or 1, whether it is many), ...] of the numbers of *holder* that can be keyed, the
        names of all its properties)``, those of its type from *known*."""
        kind = type(holder)
        if kind not in known:
            numbers = [
                (prop.identifier, math.degrees(1) if prop.unit == "ROTATION" else 1.0, prop.is_array)
                for prop in holder.bl_rna.properties
                if prop.type in ("BOOLEAN", "INT", "FLOAT") and prop.is_animatable and not prop.is_readonly
                if not (prop.is_array and prop.array_dimensions[1])  # no channel is of a matrix
            ]
            known[kind] = numbers, set(holder.bl_rna.properties.keys())
        return known[kind]

    @classmethod
    def _motion_numbers(cls, holder, known):
        """``{name: the number it holds, or the numbers}``, as the graph editor shows them, of what can be
        keyed on *holder*, custom ones by their plain name."""
        out = {}
        for name, per, many in cls._animatable(holder, known)[0]:
            value = getattr(holder, name)
            out[name] = [per * one for one in value] if many else per * value
        for name, value in holder.items():
            if hasattr(value, "typecode"):
                out[name] = list(map(float, value))
            elif isinstance(value, (int, float)):
                out[name] = float(value)
        return out

    @classmethod
    def _motion_curves(cls, obj, bone, held, known):
        """``{channel: its KeyCurve, or the number it holds}`` as the graph editor shows them (degrees, the
        scene's unit): every one that can be keyed on it, and those of *held*. One of an NLA strip is
        named with it."""
        out, before = {}, set()
        for begins, owner, prefix in cls._motion_owners(obj, bone):
            holder = owner.path_resolve(prefix) if prefix else owner

            def called(name, index=None):
                """What a channel of this owner is told by."""
                said = f"{begins}{name}" if name in before else name
                return said if index is None else f"{said}[{index}]"

            for name, value in cls._motion_numbers(holder, known).items():
                if isinstance(value, list):
                    out.update({called(name, index): one for index, one in enumerate(value)})
                else:
                    out[called(name)] = value
            for channel in held.difference(out):
                name, index = re.fullmatch(r"(.*?)(?:\[(\d+)\])?", channel).groups()
                name = name[len(begins) :] if name.startswith(begins) else name
                said = cls._motion_find(owner, prefix, name) if called(name, index) == channel else None
                if said:
                    path, _many, per, _length, words = said
                    value = owner.path_resolve(path)
                    out[channel] = float(value[int(index)] if index else words.get(value, value)) * per
            for name, index, curve, strip in cls._motion_fcurves(owner, prefix):
                name = called(name, index)
                out[name] = math.nan if curve is None or strip else curve
                if curve and strip:
                    out[f"{name} ({strip})"] = curve
            before.update(cls._animatable(holder, known)[1], holder.keys())
        return out

    @classmethod
    def _motion_fcurves(cls, owner, prefix):
        """``(name, index, its KeyCurve, the strip it is of)`` of each channel something plays there, in
        the order they win: an NLA strip's, those of the action over it, and what a driver plays, which is
        no curve."""
        from bpy.utils import unescape_identifier

        from blendertk.anim_utils._anim_utils import AnimUtils

        motion = owner.animation_data
        playing = [(fc, strip) for strip, fc in CoreUtils._nla_fcurves(owner)]
        playing += [(fc, None) for fc in CoreUtils.animating_fcurves(owner)]
        drivers = list(motion.drivers) if motion is not None else []
        for fc, strip in [*playing, *((fc, None) for fc in drivers)]:
            path = fc.data_path
            if fc.mute or not path.startswith(prefix) or not prefix and path.startswith("pose.bones["):
                continue
            said = cls._motion_property(owner, path)
            curve = None if fc.driver else next(iter(AnimUtils.get_key_curves([fc])), None)
            if not said or not curve and not fc.driver:
                continue
            many, per, _length, _words = said
            if curve and per != 1:
                curve = curve.with_values_mapped(per)
            if curve and strip:
                curve = curve.with_times_mapped(strip.scale, strip.frame_start - strip.scale * strip.action_frame_start)
            name = path[len(prefix) :].lstrip(".")
            custom = re.fullmatch(r'\["((?:[^"\\]|\\.)*)"\]', name)
            yield unescape_identifier(custom[1]) if custom else name, fc.array_index if many else None, curve, strip and strip.name
