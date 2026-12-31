# !/usr/bin/python
# coding=utf-8
"""Animation layers in Blender: NLA tracks, a strip in each (:class:`AnimLayers`)."""

import contextlib
import math
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._own_limits import OwnLimits

#: One channel of a data-block: its data path and index.
Channel = Tuple[str, int]
#: What a layer, or what is under them all, gives a channel: keys on the scene's frames, or a number.
Given = Union[ptk.KeyCurve, float]


class _AnimLayersInternal:
    """How a strip plays a channel, measured in Blender 5.1."""

    #: How each layer is stated (``ptk.AnimationLayer``), as a strip's own word.
    BLENDS = {ptk.AnimationLayer.COMBINE: "COMBINE", ptk.AnimationLayer.ADD: "ADD", ptk.AnimationLayer.REPLACE: "REPLACE"}

    @staticmethod
    def _owner(data: Any, path: str) -> Tuple[Any, str]:
        """What holds the property at *path* of the data-block *data*, and its name there: a
        custom one's in its brackets."""
        if path.endswith('"]') and '["' in path:
            head, _open, name = path.rpartition('["')
            return (data.path_resolve(head) if head else data), f'["{name}'
        head, _dot, name = path.rpartition(".")
        return (data.path_resolve(head) if head else data), name

    @classmethod
    def _held(cls, data: Any, path: str, index: int) -> float:
        """What the property at *path* is set to: what a channel no strip plays stands at."""
        from bpy.utils import unescape_identifier

        owner, name = cls._owner(data, path)
        held = owner[unescape_identifier(name[2:-2])] if name.startswith('["') else getattr(owner, name)
        if isinstance(held, str):  # an enum plays its item's number
            held = owner.bl_rna.properties[name].enum_items[held].value
        return float(held[index] if hasattr(held, "__len__") else held)

    @classmethod
    def _default(cls, data: Any, path: str, index: int) -> float:
        """What the property at *path* is made with: what a strip that combines measures
        from, and what a channel no strip under it has starts at. An axis and its angle count
        from nothing."""
        from bpy.utils import unescape_identifier

        owner, name = cls._owner(data, path)
        if name.startswith('["'):
            made = owner.id_properties_ui(unescape_identifier(name[2:-2])).as_dict().get("default", 0.0)
            return float(made[index] if hasattr(made, "__len__") else made)
        prop = owner.bl_rna.properties[name]
        if name == "rotation_axis_angle":
            return 0.0
        if prop.type == "ENUM":
            return float(prop.enum_items[prop.default].value)
        return float(prop.default_array[index] if getattr(prop, "is_array", False) else prop.default)

    @staticmethod
    def _land(fcurve: Any, given: Given, at: float) -> None:
        """Make *given* the whole of *fcurve*. A number is one key *at* that frame, of the kind
        Blender gives a key a tool had to make (``GENERATED``)."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        if not isinstance(given, ptk.KeyCurve):
            fcurve.keyframe_points.clear()
            key = fcurve.keyframe_points.insert(at, given)
            key.type, key.interpolation = "GENERATED", "CONSTANT"
        else:
            AnimUtils.land_key_curve(fcurve, given)

    @classmethod
    def _given(cls, fcurve: Any, alone: bool = False) -> Given:
        """The keys of *fcurve*, or the number a tool's one key holds (:meth:`_land`): what it plays, where a
        *Limits* modifier holds it, but one its node's limits do as it plays *alone* (``OwnLimits.held_by``):
        its own then, and those hold them."""
        points = fcurve.keyframe_points
        if len(points) == 1 and points[0].type == "GENERATED" and not fcurve.modifiers:
            return float(points[0].co.y)
        curve = Fcurves.get_key_curves([fcurve])[0]
        held = None if alone and OwnLimits.held_by(fcurve) else Fcurves.held_between(fcurve)
        if held is not None:
            with contextlib.suppress(ValueError):  # one that climbs with each repeat is held in no range
                return curve.within(-math.inf if held[1] is None else held[1], math.inf if held[2] is None else held[2])
        return curve


class AnimLayers(_AnimLayersInternal):
    """A data-block's animation layers, as :class:`pythontk.AnimationLayer` states them.

    A layer is a track with one strip, whose action holds what the layer gives; the lowest
    holds the keys under them all. One layer over many objects is one action, a slot for each,
    which also holds what another app says of the layer, by name.

    Example:
        >>> add = ptk.AnimationLayer("Sway", weight=0.5)
        >>> AnimLayers.stack({cube: {("location", 0): [(None, walk), (add, sway)]}}, [add])
        >>> for layer, channels in AnimLayers.read(cube) or ():
        ...     print(layer.name if layer else "base", sorted(channels))
    """

    #: What the track under them all is called.
    BASE = "Base"
    #: What Blender calls the track it stashes an action on, which it knows one by.
    STASH = "[Action Stash]"

    @staticmethod
    def multiplies(path: str) -> bool:
        """Whether a strip that combines multiplies the property at *path*: an object's size,
        or a bone's."""
        return path in ("scale", "delta_scale") or path.startswith("pose.bones[") and path.endswith('"].scale')

    @classmethod
    def stack(cls, rows: Mapping[Any, Mapping[Channel, Sequence[Tuple[Optional[ptk.AnimationLayer], Given]]]], layers: Iterable[ptk.AnimationLayer], base: str = "") -> Dict[Any, Any]:
        """Play each data-block of *rows* through *layers*. The action it plays now, with all
        its other keys, goes under them.

        Parameters:
            rows: ``{data-block: {(data path, index): [(None, what is under the layers), (a
                layer, what it gives), ...]}}``, from the lowest up, keys on the scene's frames.
            layers: The layers from the lowest up.
            base: What the lowest track is called (:attr:`BASE`).

        Returns:
            ``{layer: its action}``."""
        import bpy

        scene, made = bpy.context.scene, {}
        for data, channels in rows.items():
            bag, ad = CoreUtils.bag_of(data), data.animation_data
            for (path, index), parts in channels.items():
                cls._land(bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index), parts[0][1], scene.frame_start)
            action, slot = ad.action, ad.action_slot
            # one with rows of its own is played through its layers in its turn
            alike = [obj for obj in bpy.data.objects if (held := obj.animation_data) is not None and obj not in rows and held.action == action and held.action_slot == slot]
            under = list(ad.nla_tracks)
            ad.action = None
            cls._track(data, base or cls.BASE, action, slot, bag)
            for layer in layers:
                own = {at: given for at, parts in channels.items() for one, given in parts if one is layer}
                if own:
                    cls._lay(data, layer, own, made)
            for obj in alike:  # what plays the same keys plays them through the same layers
                obj.animation_data.action = None
                for track in ad.nla_tracks:
                    if track not in under:
                        cls._follow(obj, track)
        for layer, action in made.items():
            for name, value in layer.own.items():
                action[name] = value
        return made

    @classmethod
    def _follow(cls, obj: Any, track: Any) -> Any:
        """Have *obj* play, on a new track over its own, what the layer *track* of a data-block
        does: the same action."""
        from bpy_extras import anim_utils

        strip, layer = track.strips[0], cls._told(track)
        weighed = layer.weight.times() if isinstance(layer.weight, ptk.KeyCurve) else ()
        made, own = cls._track(obj, track.name, strip.action, strip.action_slot, anim_utils.action_ensure_channelbag_for_slot(strip.action, strip.action_slot), weighed)
        cls._weigh(made, own, layer)
        return made

    @classmethod
    def lifted(cls, data: Any, track: Any) -> Any:
        """The layer *track* of *data*, over all its others: Blender moves none by its own API."""
        made = cls._follow(data, track)
        data.animation_data.nla_tracks.remove(track)
        return made

    @classmethod
    def _lay(cls, data: Any, layer: ptk.AnimationLayer, own: Mapping[Channel, Given], made: Dict[Any, Any]) -> None:
        """Put *layer* on top of what *data* plays, *own* what it gives each channel."""
        import bpy
        from bpy_extras import anim_utils

        action = made.get(layer)
        if action is None:
            action = made[layer] = bpy.data.actions.new(layer.name)
            action.use_fake_user = True
        slot = action.slots.new(data.id_type, data.name)
        bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
        for (path, index), given in own.items():
            if layer.how == layer.COMBINE and not cls.multiplies(path):
                rest = cls._default(data, path, index)
                given = given.with_values_mapped(1.0, rest) if isinstance(given, ptk.KeyCurve) else given + rest
            curve = bag.fcurves.new(path, index=index)
            curve.update_autoflags(data)
            cls._land(curve, given, bpy.context.scene.frame_start)
        weighed = layer.weight.times() if isinstance(layer.weight, ptk.KeyCurve) else ()
        track, strip = cls._track(data, layer.name, action, slot, bag, weighed)
        cls._weigh(track, strip, layer)

    @classmethod
    def _weigh(cls, track: Any, strip: Any, layer: ptk.AnimationLayer) -> None:
        """Have *track*, and its *strip*, count as *layer* does."""
        import bpy

        strip.blend_type = cls.BLENDS[layer.how]
        if layer.weight != 1.0:
            strip.use_animated_influence = True  # which keys it by itself
            curve = strip.fcurves.find("influence")
            if isinstance(layer.weight, ptk.KeyCurve):
                cls._land(curve, layer.weight, bpy.context.scene.frame_start)
            else:
                curve.keyframe_points.clear()
                strip.influence = layer.weight
        track.mute, track.lock = layer.mute, layer.lock

    @classmethod
    def read(cls, data: Any) -> Optional[Tuple[List[ptk.AnimationLayer], Dict[Channel, List[Tuple[Optional[ptk.AnimationLayer], Given]]]]]:
        """The layers of *data* from the lowest up, and what plays each of its channels, as
        :meth:`stack` takes them. ``None`` where nothing is layered, or a track plays otherwise
        than a layer: more than one strip, a strip moved, stretched, repeated or faded, one
        that plays within its ends alone, a track played alone, one of clips (``NodeUtils.COMPOSITION_PROP``)."""
        laid = cls._laid(data)
        if laid is None:
            return None
        rows, alone = [(layer, cls._curves(data, action, slot)) for layer, action, slot in laid], cls.alone(data)
        first = rows[0][0]
        rested = cls._rests(first)
        out: Dict[Channel, List[Tuple[Optional[ptk.AnimationLayer], Given]]] = {}
        for layer, curves in rows:
            turns = {(path, index): None for path, _index in curves if cls.turns(path) for index in range(4)}  # a strip plays one whole
            for (path, index), curve in {**turns, **curves}.items():
                rest = cls._default(data, path, index)
                given = rest if curve is None else cls._given(curve, alone.get((path, index)) == curve)
                if layer is first and rested:
                    out[path, index] = [(None, given)]
                    continue
                if layer.how == layer.COMBINE and not cls.multiplies(path):
                    given = given.with_values_mapped(1.0, -rest) if isinstance(given, ptk.KeyCurve) else given - rest
                out.setdefault((path, index), [(None, rest)]).append((layer, given))
        for (path, index), parts in out.items():
            if not isinstance(parts[0][1], ptk.KeyCurve) and all(layer.mute for layer, _given in parts[1:]):
                parts[0] = (None, cls._held(data, path, index))
        return [layer for layer, _curves in rows if not (layer is first and rested)], out

    @staticmethod
    def _rests(layer: ptk.AnimationLayer) -> bool:
        """Whether *layer* takes the place of all beneath it."""
        return layer.how == layer.REPLACE and layer.weight == 1.0 and not layer.mute

    @classmethod
    def muted(cls, data: Any) -> Tuple[Dict[Channel, Any], List[Any]]:
        """The muted curves of the layers of *data*, which :meth:`read` leaves out: ``{channel: its curve}``
        of each on a channel nothing plays, in a layer that takes the place of all beneath it, which one
        action of all the layers holds as it is; and every other."""
        kept, others, laid = {}, [], cls._laid(data) or ()
        plays = {at for _layer, action, slot in laid for at in cls._curves(data, action, slot)}
        plays |= {(path, index) for path, _index in plays if cls.turns(path) for index in range(4)}
        for layer, action, slot in laid:
            for at, curve in cls._curves(data, action, slot, mute=True).items():
                if at in plays or at in kept or not cls._rests(layer):
                    others.append(curve)
                else:
                    kept[at] = curve
        return kept, others

    @classmethod
    def _laid(cls, data: Any) -> Optional[List[Tuple[ptk.AnimationLayer, Any, Any]]]:
        """``[(a layer of *data*, its action, the slot of that)]`` from the lowest up; ``None`` as :meth:`read`."""
        ad = getattr(data, "animation_data", None)
        aside = cls.aside(data)
        tracks = [track for track in ad.nla_tracks if len(track.strips) and track not in aside] if ad is not None and ad.use_nla else []
        if not tracks or ad.use_tweak_mode or cls._composed(data) or not all(map(cls._is_layer, tracks)):
            return None
        laid = [(cls._told(track), track.strips[0].action, track.strips[0].action_slot) for track in tracks]
        action, slot = CoreUtils._animating(ad)
        if action is not None:  # what plays over them all
            blend, how = ad.action_blend_type, {said: how for how, said in cls.BLENDS.items()}
            if blend not in how or ad.action_extrapolation != "HOLD":
                return None
            laid.append((ptk.AnimationLayer(NodeUtils.maya_name(action, action.name) or action.name, how[blend], ad.action_influence, own=dict(action.items())), action, slot))
        return laid

    @classmethod
    def alone(cls, data: Any) -> Dict[Channel, Any]:
        """``{channel: its curve}`` of each that one curve plays by itself through the layers of *data*: its
        layer takes the place of all beneath, and none that plays is over it. None where a track plays solo."""
        ad, found = data.animation_data, {}
        if any(track.is_solo for track in ad.nla_tracks):
            return {}
        for track, strip in ((track, strip) for track in ad.nla_tracks if not track.mute for strip in track.strips if not strip.mute and strip.action is not None):
            whole = cls._is_layer(track) and strip.blend_type == cls.BLENDS[ptk.AnimationLayer.REPLACE] and cls._told(track).weight == 1.0
            found.update({at: curve if whole else None for at, curve in cls._curves(data, strip.action, strip.action_slot).items()})
        action, slot = CoreUtils._animating(ad)
        if action is not None:
            whole = ad.action_blend_type == cls.BLENDS[ptk.AnimationLayer.REPLACE] and ad.action_influence == 1.0
            found.update({at: curve if whole else None for at, curve in cls._curves(data, action, slot).items()})
        return {at: curve for at, curve in found.items() if curve is not None and not cls.turns(at[0])}

    @classmethod
    def aside(cls, data: Any) -> List[Any]:
        """The tracks of *data* that play nothing and are no layer, clips that only wait: a
        stash, a muted one that would play otherwise than a layer, and each where none plays."""
        ad = getattr(data, "animation_data", None)
        tracks = [track for track in ad.nla_tracks if len(track.strips)] if ad is not None else []
        silent = [track for track in tracks if track.mute or not ad.use_nla]
        return silent if len(silent) == len(tracks) else [track for track in silent if cls.STASH in track.name or not cls._is_layer(track)]

    @classmethod
    def strips_play(cls, data: Any) -> bool:
        """Whether more plays *data* than the curves of its action as they are: a strip of a track that is
        not :meth:`aside`, or, as beside any track Blender plays the action as a strip too, how much of it plays."""
        ad = getattr(data, "animation_data", None)
        if ad is None or not ad.use_nla or not len(ad.nla_tracks):
            return False
        weighed = ad.action is not None and (ad.action_influence, ad.action_blend_type, ad.action_extrapolation) != (1.0, "REPLACE", "HOLD")
        return weighed or ad.use_tweak_mode or sum(len(track.strips) > 0 for track in ad.nla_tracks) > len(cls.aside(data))

    @staticmethod
    def turns(path: str) -> bool:
        """Whether the property at *path* is a turn as four numbers, which a strip plays whole,
        one it does not key as it is made with, and combines as a turn."""
        return path.rpartition(".")[2] == "rotation_quaternion"

    @classmethod
    def together(cls, rows: Mapping[Channel, Sequence[Tuple[Optional[ptk.AnimationLayer], Given]]]) -> Dict[Channel, Given]:
        """What each channel of *rows* (:meth:`read`'s) plays: its own keys where no layer plays
        over them, else a key a frame."""
        out: Dict[Channel, Given] = {}
        for (path, index), parts in rows.items():
            if not cls.turns(path):
                out[path, index] = cls._together([parts], lambda frames, parts=parts, path=path: [ptk.AnimationLayer.together(parts, frames, cls.multiplies(path))])[0]
            elif not index:
                four = [rows[path, i] for i in range(4)]
                out.update(zip(((path, i) for i in range(4)), cls._together(four, lambda frames, four=four: ptk.AnimationLayer.turned(four, frames))))
        return out

    @staticmethod
    def _together(rows: Sequence[Sequence[Tuple[Optional[ptk.AnimationLayer], Given]]], played: Callable[[List[float]], Any]) -> List[Given]:
        """What the channels *rows* play as one, *played* giving the values of each at some frames."""
        import bpy

        below, over = [parts[0][1] for parts in rows], [part for parts in rows for part in parts[1:] if not part[0].mute]
        curves = [held for held in (*below, *(held for layer, given in over for held in (layer.weight, given))) if isinstance(held, ptk.KeyCurve)]
        if not over or not curves and not any(layer.weight for layer, _given in over):
            return below
        scene = bpy.context.scene
        ends = [end for curve in curves for end in (curve.times()[0], curve.times()[-1])]
        if not ends or any((curve.pre_infinity, curve.post_infinity) != ("constant", "constant") for curve in curves):
            ends += [scene.frame_start, scene.frame_end]
        frames = np.arange(math.floor(min(ends)), math.ceil(max(ends)) + 1.0)
        return [ptk.KeyCurve([ptk.CurveKey(float(frame), float(v), interpolation="linear") for frame, v in zip(frames, values)]) for values in played(frames.tolist())]

    @staticmethod
    def blocks(objects: Iterable[Any]) -> List[Any]:
        """The data-blocks that play *objects*: each of them, and the shapes of its mesh."""
        return [held for obj in objects for held in (obj, getattr(obj.data, "shape_keys", None)) if held is not None]

    @classmethod
    def unsaid(cls, blocks: Iterable[Any]) -> List[Any]:
        """Those of the data-blocks *blocks* whose tracks play otherwise than layers do
        (:meth:`read`): clips in a row, a strip that fades or repeats, a track played alone."""
        playing = [(data, data.animation_data) for data in dict.fromkeys(blocks) if data.animation_data is not None]
        held = [(data, sum(len(track.strips) > 0 for track in ad.nla_tracks)) for data, ad in playing if ad.use_nla]
        return [data for data, many in held if many and (cls._composed(data) or many > len(cls.aside(data)) and cls.read(data) is None)]

    @staticmethod
    def _composed(data: Any) -> bool:
        """Whether its tracks are clips by its own word, however like a layer each is: until one is
        laid over them that adds, or an action."""
        ad = data.animation_data
        return NodeUtils.COMPOSITION_PROP in data and ad.action is None and all(strip.blend_type == "REPLACE" for track in ad.nla_tracks for strip in track.strips)

    @staticmethod
    @contextlib.contextmanager
    def untweaked() -> Iterator[None]:
        """While the block runs, no strip of the file stands open to be edited (*tweak mode*), where
        Blender locks what its data-block plays and plays that strip in place of it: each plays as
        its tracks lie, and is open again after. Decorates a function too."""
        owners = (owner for held in CoreUtils.all_ids() for owner in (held, getattr(held, "node_tree", None)))
        opened = [ad for owner in owners if (ad := getattr(owner, "animation_data", None)) is not None and ad.use_tweak_mode]
        for ad in opened:
            ad.use_tweak_mode = False
        try:
            yield
        finally:
            for ad in opened:
                ad.use_tweak_mode = True

    @staticmethod
    def _plays_again(ad: Any, action: Any, slot: Any, last: str) -> None:
        """Have *ad* play *action* by *slot* as it did, *last* the slot it knows an action that waits by."""
        ad.action = action
        if action is not None and slot is not None:
            ad.action_slot = slot
        ad.last_slot_identifier = last

    @classmethod
    @contextlib.contextmanager
    def together_now(cls, blocks: Iterable[Any], every: bool = False) -> Iterator[Dict[Any, Any]]:
        """While the block runs, each of the data-blocks *blocks* that layers play is played by
        one action of its own: what is under them, and on each channel they play, what they
        play together, a curve that plays one alone (:meth:`alone`) as it is, and a muted one of a
        channel nothing plays (:meth:`muted`). What reads a scene's keys then reads them all, and what writes a clip
        for each strip that plays writes that one. Gives what each played (:meth:`read`);
        the tracks are as they were after. With *every*, one whose tracks play otherwise
        (:meth:`unsaid`) is played so too, by a key a frame over the scene's range, but each property
        whose curves each play alone."""
        import bpy
        from bpy_extras import anim_utils

        blocks = list(dict.fromkeys(blocks))
        with cls.untweaked(), contextlib.ExitStack() as back:  # the last put back first, each whatever another raised
            held = {data: read for data, read in ((data, cls.read(data)) for data in blocks) if read is not None}
            otherwise = cls.unsaid(blocks) if every else ()
            alone, sampled = {data: cls.alone(data) for data in (*held, *otherwise)}, cls._sampled(otherwise)
            for data, channels in sampled.items():  # a property is sampled whole, or not
                mixed = {path for path, index in channels if (path, index) not in alone[data]}
                alone[data] = {at: curve for at, curve in alone[data].items() if at[0] not in mixed}
            plays = {data: {**cls.together({at: parts for at, parts in rows.items() if at not in alone[data]}), **alone[data]} for data, (_layers, rows) in held.items()}
            plays.update({data: {**channels, **alone[data]} for data, channels in sampled.items()})
            muted = {data: cls.muted(data)[0] for data in held}  # read before any is played otherwise
            for data, channels in plays.items():
                ad, action = data.animation_data, bpy.data.actions.new(data.name)
                back.callback(bpy.data.actions.remove, action)
                back.callback(setattr, ad, "use_nla", True)
                back.callback(cls._plays_again, ad, ad.action, ad.action_slot, ad.last_slot_identifier)
                strips = [strip for track in ad.nla_tracks for strip in track.strips if not strip.mute]
                slot = action.slots.new(data.id_type, "Slot")
                bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
                for (path, index), given in channels.items():
                    if alone.get(data, {}).get((path, index)) is given:
                        Fcurves.copy_fcurve(given, bag)
                    else:
                        cls._land(bag.fcurves.new(path, index=index), given, bpy.context.scene.frame_start)
                for curve in muted.get(data, {}).values():
                    Fcurves.copy_fcurve(curve, bag)
                ad.use_nla = False
                for strip in strips:
                    back.callback(setattr, strip, "mute", False)
                    strip.mute = True
                ad.action, ad.action_slot = action, slot
            yield held

    @classmethod
    def _sampled(cls, blocks: Sequence[Any]) -> Dict[Any, Dict[Channel, Given]]:
        """What each channel of *blocks* plays over all the scene does (``CoreUtils.played_range``),
        whatever plays it: a key a frame, or a number where that is one."""
        import bpy

        found: Dict[Any, Dict[Channel, List[float]]] = {}
        for data in blocks:
            ad = data.animation_data
            strips = [(strip.action, strip.action_slot) for track in ad.nla_tracks if not track.mute for strip in track.strips if strip.action is not None]
            keyed = [channel for action, slot in (*strips, CoreUtils._animating(ad)) if action is not None for channel in cls._curves(data, action, slot)]
            for path, index in keyed:
                for at in range(4) if cls.turns(path) else (index,):
                    found.setdefault(data, {})[path, at] = []
        if not found:
            return {}
        scene, go = bpy.context.scene, CoreUtils.frame_player()
        first, last = CoreUtils.played_range(scene)
        frames = range(first, last + 1)
        with CoreUtils.preserved_frame(scene):
            for frame in frames:
                go(frame)
                for data, channels in found.items():
                    for (path, index), values in channels.items():
                        values.append(cls._held(data, path, index))
        keys = lambda values: ptk.KeyCurve([ptk.CurveKey(float(frame), value, interpolation="linear") for frame, value in zip(frames, values)])  # noqa: E731
        return {data: {channel: keys(values) if max(values) - min(values) > 1e-9 else values[0] for channel, values in channels.items()} for data, channels in found.items()}

    @classmethod
    def _curves(cls, data: Any, action: Any, slot: Any, mute: bool = False) -> Dict[Channel, Any]:
        """The curves *action* plays *data* by, or those it has *mute*: one of a property that has not, as where
        two share an action, plays nothing."""
        held = (curve for curve in CoreUtils._slot_fcurves(action, slot) if curve.mute == mute and len(curve.keyframe_points))
        return {(curve.data_path, curve.array_index): curve for curve in held if CoreUtils._get_path_value(data, curve.data_path, curve.array_index) is not None}

    @classmethod
    def _told(cls, track: Any) -> ptk.AnimationLayer:
        """The layer *track* is."""
        strip, how = track.strips[0], {said: how for how, said in cls.BLENDS.items()}
        curve = strip.fcurves.find("influence") if strip.use_animated_influence else None
        weight = strip.influence if strip.use_animated_influence else 1.0
        if curve is not None and len(curve.keyframe_points):
            weight = cls._given(curve)
        return ptk.AnimationLayer(track.name, how[strip.blend_type], weight, track.mute or strip.mute, track.lock, dict(strip.action.items()))

    @classmethod
    def _is_layer(cls, track: Any) -> bool:
        """Whether *track* plays one action, each frame of it at that frame of the scene."""
        if len(track.strips) != 1 or track.is_solo:
            return False
        strip = track.strips[0]
        return (
            strip.type == "CLIP" and strip.action is not None and strip.action_slot is not None and strip.blend_type in cls.BLENDS.values()
            and strip.extrapolation == "HOLD" and not (strip.use_animated_time or strip.use_reverse or strip.blend_in or strip.blend_out)
            and strip.repeat == 1.0 and abs(strip.scale - 1.0) < 1e-6 and abs(strip.frame_start - strip.action_frame_start) < 1e-4
            and cls._whole(strip)
        )  # fmt: skip

    @classmethod
    def _whole(cls, strip: Any) -> bool:
        """Whether *strip* plays each key of its action, and as long as one that goes on past
        its keys is seen."""
        ends = cls._ends(cls._curves(strip.id_data, strip.action, strip.action_slot).values())
        return not ends or strip.frame_start <= min(ends) + 1e-3 and strip.frame_end >= max(ends) - 1e-3

    @staticmethod
    def _ends(curves: Iterable[Any]) -> List[float]:
        """The frames a strip of *curves* reaches between: their keys, and the scene's own ends
        where one goes on past its keys, as a strip plays nothing past its own."""
        import bpy

        scene, curves = bpy.context.scene, [curve for curve in curves if len(curve.keyframe_points)]
        ends = [float(end) for curve in curves for end in curve.range()]
        if any(curve.modifiers or curve.extrapolation != "CONSTANT" for curve in curves):
            ends += [scene.frame_start, scene.frame_end]
        return ends

    @classmethod
    def _track(cls, data: Any, name: str, action: Any, slot: Any, bag: Any, weighed: Iterable[float] = ()) -> Tuple[Any, Any]:
        """A new track on top of *data*'s that plays *slot* of *action*, whose curves *bag*
        holds, each frame of it at that frame of the scene, and reaches each frame its own
        influence is keyed at (*weighed*): a strip plays that nowhere past its ends."""
        import bpy

        ends = [*cls._ends(bag.fcurves), *weighed] or [bpy.context.scene.frame_start]
        first, last = min(ends), max(max(ends), min(ends) + 1.0)
        track = data.animation_data.nla_tracks.new()
        track.name = name
        strip = track.strips.new(name, int(first), action)
        strip.action_slot = slot
        strip.use_sync_length = False
        strip.action_frame_start, strip.action_frame_end = first, last
        strip.frame_start, strip.frame_end = first, last
        strip.extrapolation, strip.blend_type = "HOLD", "REPLACE"
        return track, strip
