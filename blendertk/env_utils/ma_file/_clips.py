# !/usr/bin/python
# coding=utf-8
"""The actions of a scene as the clips a ``.ma`` keeps by name: what of them there is
(:class:`Actions`), stated (:class:`Clips`), and landed (:class:`LandedClips`)."""

import json
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple, Union

import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.env_utils.ma_file._laid import Laid
from blendertk.env_utils.ma_file._parked import Parked
from blendertk.env_utils.ma_file._settings import Settings
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._own_limits import OwnLimits


class _Seat(NamedTuple):
    """One slot of an action, and what of a data-block it plays, or would."""

    data: Any
    slot: Any
    plays: bool = False
    layer: Optional[int] = None  #: Which of the data-block's layers, from the lowest up; under them all ``None``.


class _Row(NamedTuple):
    """One track of a data-block's NLA (``ptk.MaClips.TRACKS``), or, called by no name, the action
    that plays over them."""

    said: Dict[str, Any]
    seat: Optional[_Seat] = None  #: What plays there; ``None`` where its strips only wait.
    place: int = -1  #: Which of the tracks with strips it is, from the lowest up.


class _Named:
    """What an action is called where nothing says otherwise: as Blender names one it makes, by
    the object it is for, whose shapes' keys go in the same action. A clip is stated of what
    plays only where that would give another name, so a scene of plain names has none."""

    #: What a tool-made key's kind is, that only holds a number (``AnimLayers``).
    HOLDS = "GENERATED"
    #: What a keyed strip plays of itself: how much it counts, and where in its action it is.
    KEYED = {"influence": "use_animated_influence", "strip_time": "use_animated_time"}

    @staticmethod
    def plain(name: str) -> str:
        return f"{name}Action"

    @staticmethod
    def slots_of(action: Any) -> List[Any]:
        """The slots of *action* with keys."""
        return [slot for slot in action.slots if any(len(curve.keyframe_points) for curve in CoreUtils._slot_fcurves(action, slot))]

    @staticmethod
    def shaped(objects: Iterable[Any]) -> Dict[Any, Any]:
        """``{the shapes of a mesh: the first of *objects* that has them}``."""
        return {keys: obj for obj in reversed(list(objects)) for keys in (getattr(obj.data, "shape_keys", None),) if keys is not None}


class Actions(_Named):
    """The actions of the open scene that move *blocks* (``AnimLayers.blocks``), each by its
    :attr:`seats`: where it plays, and where it waits, kept by a fake user or on an NLA track that
    plays nothing or plays otherwise than a layer; and the :attr:`tracks` of each. Read before a
    write renames an object or plays layers together.

    A waiting action's slot says no object, only the name it was made for: it is for the one
    that played it last (Blender's own rule when an action is assigned), else the one of that
    name, else the only one that has all it keys, of *around*, the scene's. One that is for
    none is said only of a scene written *whole*."""

    def __init__(self, blocks: Sequence[Any], around: Sequence[Any] = (), whole: bool = True):
        import bpy

        self.seats: Dict[Any, List[_Seat]] = {}  #: ``{action: its seats}``.
        self.tracks: Dict[Any, List[_Row]] = {}  #: ``{data-block: its tracks, from the lowest up}``.
        self.left: Dict[str, str] = {}  #: What stays behind of what waits, and why.
        #: ``{action: whose it is}`` of those that play what no clip here is made of, called
        #: otherwise than Blender would.
        self.unnamed: Dict[str, str] = {}
        self.beside: Set[str] = set()  #: What all that play so are called, but for a number of Blender's.
        blocks = list(dict.fromkeys(blocks))
        self.unsaid = AnimLayers.unsaid(blocks)  #: The data-blocks whose tracks play otherwise than layers do.
        self.laid = Laid(self.unsaid)  #: Their clips, as Maya's Time Editor has them.
        for data in blocks:
            if data.animation_data is not None:
                self._seated(data)
        for holder, data in self._besides(blocks):
            ad = data.animation_data
            held = [(ad.action, False), *((strip.action, track.mute) for track in ad.nla_tracks for strip in track.strips)] if ad is not None else ()
            for action, mute in held:
                if action is None or action in self.seats:
                    continue
                self.beside.add(CoreUtils.strip_dup_suffix(action.name))
                if mute and action != ad.action:
                    self.left[action.name] = "on a muted track"
                elif CoreUtils.strip_dup_suffix(action.name) != self.plain(holder.name):
                    self.unnamed[action.name] = f"a {holder.bl_rna.name.lower()}'s"
        self._kept(blocks, list(dict.fromkeys((*blocks, *around))), whole)
        #: ``{object: its slot}`` of each whose first action, one that plays before one that waits,
        #: calls it otherwise than itself.
        self.slots: Dict[Any, str] = {}
        for seat in sorted((seat for seats in self.seats.values() for seat in seats), key=lambda seat: not seat.plays):
            self.slots.setdefault(seat.data, seat.slot.identifier)
        self.slots = {data: slot for data, slot in self.slots.items() if isinstance(data, bpy.types.Object) and slot[2:] != data.name}

    @staticmethod
    def _besides(blocks: Sequence[Any]) -> List[Tuple[Any, Any]]:
        """``(what an action of it is called by, what plays it)`` of each thing *blocks* are made of."""
        import bpy

        objects = [data for data in blocks if isinstance(data, bpy.types.Object)]
        looks = dict.fromkeys(slot.material for obj in objects for slot in obj.material_slots if slot.material is not None)
        trees = [(held, held.node_tree) for held in (*(obj.data for obj in objects), *looks) if getattr(held, "node_tree", None) is not None]
        return [*((obj.data, obj.data) for obj in objects if obj.data is not None), *((held, held) for held in looks), *trees]

    def _sit(self, action: Any, seat: _Seat) -> bool:
        """Seat *action*, once where it waits beside another seat on the same data-block; whether
        its clip holds what *seat* plays."""
        if seat.slot is None or seat.slot not in self.slots_of(action):
            if not seat.plays:
                self.left[action.name] = self._still(action)
            return False
        held = self.seats.setdefault(action, [])
        mine = [other for other in held if other.data == seat.data]
        if any(other.slot != seat.slot for other in mine):
            self.left[f"{action.name}, {seat.slot.name_display}"] = f"a second slot of it on {seat.data.name}"
            return False
        if seat.plays or not mine:
            held[:] = [other for other in held if other not in mine or other.plays]
            held.append(seat)
        return True

    @staticmethod
    def _still(action: Any) -> str:
        """Why *action*, which has no keys, is no clip."""
        return "moved by modifiers alone" if any(len(curve.modifiers) for curve in CoreUtils._slot_fcurves(action)) else "holds no keys"

    def _seated(self, data: Any) -> None:
        """Seat what *data* plays, and what waits on its tracks. Where they play otherwise than
        layers do, what plays is keys, and each clip of it is still one that waits."""
        ad, aside, read = data.animation_data, AnimLayers.aside(data), AnimLayers.read(data)
        tracks = [track for track in ad.nla_tracks if len(track.strips)]
        over = [track for track in tracks if track not in aside]
        layered = read is not None or not over
        plays = over if layered else []
        action, slot = CoreUtils._animating(ad)
        if slot is None:
            action = None
        under = int(read is not None and len(read[0]) < len(plays) + (action is not None))  # whether the lowest is under them all
        rows: Dict[int, _Row] = {}
        if action is not None:
            seat = _Seat(data, slot, layered, len(plays) - under if read is not None and len(plays) >= under else None)
            if self._sit(action, seat) and plays:
                rows[len(tracks)] = _Row({"clip": action.name}, seat)
        for place, track in sorted(enumerate(tracks), key=lambda held: held[1] not in plays):  # what waits has no seat from what plays
            at = plays.index(track) if track in plays else None
            seat = None if at is None else _Seat(data, track.strips[0].action_slot, True, at - under if at >= under else None)
            said = {"name": track.name, "strips": []}
            if track.lock:
                said["lock"] = True
            for strip in track.strips:
                if strip.action is None:
                    self.left[f"{data.name}, {strip.name}"] = "a strip of no action of its own"
                    continue
                if self._sit(strip.action, seat or _Seat(data, strip.action_slot)):
                    said["strips"].append(self._strip(strip))
            if said["strips"]:
                rows[place] = _Row(said, seat, place)
        if rows:
            self.tracks[data] = [rows[place] for place in sorted(rows)]

    def _strip(self, strip: Any) -> Dict[str, Any]:
        """All *strip* is set to (``ptk.MaClips.TRACKS``), by Blender's own words."""
        said = {"clip": strip.action.name, "start": strip.frame_start, "end": strip.frame_end, **dict(Settings.said(strip))}
        if strip.name != strip.action.name:
            said["name"] = strip.name
        if strip.action_slot is not None:
            said["slot"] = strip.action_slot.identifier
        for path, switch in self.KEYED.items():
            if getattr(strip, switch):
                curve = strip.fcurves.find(path)
                keyed = curve is not None and len(curve.keyframe_points)
                said[path] = AnimUtils.get_key_curves([curve])[0].to_dict() if keyed else getattr(strip, path)
        return said

    def _kept(self, blocks: Sequence[Any], around: Sequence[Any], whole: bool) -> None:
        """Seat what no data-block has of each action a scene keeps, but the Key Stash's, which
        cross as its own: one a fake user alone keeps, and a slot nothing plays of any other."""
        import bpy

        from blendertk.anim_utils.key_stash._key_stash import KeyStash

        for action in bpy.data.actions:
            alone = action.use_fake_user and action.users == 1
            if not (alone or action in self.seats) or action.name.startswith(KeyStash.STASH_ACTION_PREFIX):
                continue
            slots, taken = self.slots_of(action), [seat.data for seat in self.seats.get(action, ())]
            for slot in slots:
                if slot in [seat.slot for seat in self.seats.get(action, ())] or slot.users():
                    continue
                data = self._fits(action, slot, [data for data in around if data not in taken])
                if data in blocks:
                    self._sit(action, _Seat(data, slot))
                elif whole and data is None:
                    self.left[action.name if len(slots) == 1 else f"{action.name}, {slot.name_display}"] = "kept by a fake user" if alone else "of no object here"
            if whole and not slots:
                self.left[action.name] = self._still(action)

    @classmethod
    def _fits(cls, action: Any, slot: Any, blocks: Iterable[Any]) -> Optional[Any]:
        """The data-block of *blocks* the waiting *slot* of *action* is for."""
        paths = {curve.data_path for curve in CoreUtils._slot_fcurves(action, slot)}

        def has(data: Any) -> bool:
            for path in paths:
                try:
                    data.path_resolve(path)
                except ValueError:
                    return False
            return True

        like = [data for data in blocks if slot.target_id_type in (data.id_type, "UNSPECIFIED")]
        named = [data for data in like if data.name == slot.name_display]
        last = [data for data in like if data.animation_data is not None and data.animation_data.last_slot_identifier == slot.identifier]
        for held in (sorted(last, key=lambda data: data not in named), named):
            if held:
                return held[0]
        able = [data for data in like if has(data)]
        return able[0] if len(able) == 1 else None


class Clips(_Named, Parked):
    """The clips of :class:`Actions`, stated of the nodes a file was made with, for
    ``ptk.MaClips``: one for an action, of the curves that play it where it plays, and of its own
    keys where it waits. The tracks they lie on are told of what they move, not of the clip.

    Example:
        >>> actions = Actions(AnimLayers.blocks(objects))
        >>> Clips(stating).write(actions, layers)
    """

    TOGETHER = True  # a clip's curves turn its node as those of the scene do

    def write(self, actions: Actions, layers: Mapping[Any, Sequence[Any]]) -> List[str]:
        """Keep *actions* in the file; *layers* is the node of each layer of a data-block
        (``Layers.nodes``). Returns what of them stays behind, a sentence for each kind."""
        import bpy

        ma, stating = self.stating.ma, self.stating
        self._layers, self._values = layers, stating.kept
        self._sent = {*stating.targets, *(node.obj for node in stating.made)}
        self._shaped = self.shaped(stating.sent)
        self._ends: Dict[Any, List[Tuple[Any, str]]] = {data: [(blend, plug) for blend, plugs in held for plug in plugs.values()] for data, held in stating.targets.items()}
        self._first: Dict[Any, Any] = {data: held[0][0] for data, held in stating.targets.items() if held}
        for node, made in stating.made.items():  # an armature with no node of its own is its first joint
            self._first.setdefault(node.obj, made)
            self._ends.setdefault(node.obj, []).extend((made, plug) for plug in list(made.sources))
        self._first.update((node.obj, made) for node, made in stating.made.items() if node is stating.nodes.get(node.obj))
        self._playing_of: Dict[Any, List[Tuple[Any, str, Any, Optional[int]]]] = {}

        for obj, slot in actions.slots.items():
            if obj in self._first:
                ma.give(self._first[obj], ptk.MaClips.SLOT, slot)
        self._homes = self._named_home(actions)
        rests = {data for data, rows in actions.tracks.items() if self._is_one(data, rows)}
        left, applied, unnamed, moved = dict(actions.left), {}, dict(actions.unnamed), {}
        clips: List[Tuple[Any, List[_Seat], List[_Seat], Set[str]]] = []  # [(an action that takes one, where it plays, where it waits, its properties a layer has)]
        plain: List[Tuple[Any, List[_Seat], List[_Seat], Set[str]]] = []  # those that need none: each lands called after what plays it
        for action, seats in sorted(actions.seats.items(), key=lambda held: not any(seat.plays for seat in held[1])):
            for seat in seats:
                if seat.data not in self._sent and (not seat.plays or isinstance(seat.data, bpy.types.Key)):  # else a rig's, which says it
                    applied[f"{action.name}, {seat.slot.name_display}" if len(seats) > 1 else action.name] = self._shaped.get(seat.data, seat.data).name
            seats = [seat for seat in seats if seat.data in self._sent]
            plays = [seat for seat in seats if seat.plays and not (seat.data in rests or seat.layer is not None and self._layer(seat) is None)]
            waits = list({seat.data: seat for seat in seats if seat not in plays}.values())
            nodes = [node for node in map(self._layer, plays) if node is not None]
            of_layer = {name for name, value in action.items() if any(ptk.MaLayers.says(self._values, node, name, value) for node in nodes)}  # which it has
            told = action.use_frame_range or any(True for _said in Settings.said(action)) or any(name not in of_layer for name, _value in stating.own(action))
            named = any(self._homes[action.name] != self._plain_name(seat) for seat in plays)
            (clips if waits or told or named else plain).append((action, plays, waits, of_layer))
        called = {self._homes[action.name] for action, *_seats in clips}
        clips += [row for row in plain if row[1] and self._homes[row[0].name] in called]  # else it lands by a clip's name
        self._tell_apart([action for action, *_seats in clips], actions)
        lies: Dict[str, Tuple[float, float]] = {}
        tracks: Dict[Any, List[Tuple[int, Dict[str, Any]]]] = {}
        for data, rows in actions.tracks.items():
            if data in self._first:
                named = stating.called(data) if isinstance(data, bpy.types.Object) else data.name
                tracks[data] = self._track(data, rows, data in rests, actions.slots.get(data, f"OB{named}"), lies)
        sources: Dict[str, Any] = {}  # {action: its clip's node}
        keyed: Dict[Tuple[Any, str], List[int]] = {}  # {(data-block, action): the nodes its keys that wait are of}
        for action, plays, waits, of_layer in clips:
            rows = [row for seat in plays for row in self._playing(seat)]
            for seat in waits:
                own = self._waiting(action, seat, moved)
                keyed[seat.data, action.name] = [row["node"].id for row in own]
                rows += own
            name = self._homes[action.name]
            source = sources[action.name] = ptk.MaClips.write(ma, self._values, ptk.MaClip(name, rows, self._span(action), lies.get(name)))
            if source is not None:
                stating._own(source, action, but=of_layer)
            elif waits:
                left[action.name] = "keys Maya has no channel for"
            elif plays:
                unnamed[action.name] = "action"
        turned = actions.laid.write(stating, sources, keyed, self._homes)
        for data, name in actions.laid.over.items():  # keys of what they played, which a landing made
            source = sources.get(name)
            if source is not None and data in turned and name == self.plain(stating.called(self._shaped.get(data, data))) and [of for of, held in keyed if held == name] == [data]:
                ma.drop(source.id, *(curve.id for _node, _plug, curve in ptk.MaClips.rows(self._values, source) if not isinstance(curve, float)))
        for data, held in tracks.items():
            said = [row for place, row in held if data not in turned or place not in actions.laid.places[data]]
            if any(len(row) > 1 or "clip" in row or len(row["strips"][0]) > 1 for row in said):
                ma.give(self._first[data], ptk.MaClips.TRACKS, json.dumps(said, separators=(",", ":")))
        out = []
        unlaid = [data.name for data in actions.unsaid if data not in turned] if stating.span else ()
        if unlaid:
            out.append(f"NLA tracks that play as neither Maya's layers nor the clips of its Time Editor do play as keys: {', '.join(unlaid)}.")
        if any(far > LandedClips.BENT for far in turned.values()):
            out.append(ptk.MaUnread.told({data.name: f"{far:.2g}" for data, far in turned.items() if far > LandedClips.BENT}, "object turns", "objects turn", "between two clips of the Time Editor otherwise than here, by up to so many degrees"))
        if left:
            out.append(ptk.MaUnread.told(left, "action stays", "actions stay", "behind, which nothing plays"))
        if applied:
            out.append(ptk.MaUnread.told(applied, "action stays", "actions stay", "behind: what is moved so is not in the file"))
        if unnamed:
            out.append(ptk.MaUnread.told(unnamed, "action lands", "actions land", "without its name"))
        if moved:
            out.append(f"Clips that wait: what the modifiers of a curve give stays behind: {', '.join(moved)}.")
        if self.left:
            out.append(f"Clips that wait: keys of what Maya has no channel of stay behind: {', '.join(self.left)}.")
        return out

    def _named_home(self, actions: Actions) -> Dict[str, str]:
        """``{an action: the name the file has it by}``: a plain one's follows what it is of, which
        may have carried the name it returns under, and any other carries its own
        (``NodeUtils.names_home``). One Blender numbered, as the keys of its object's own data (a
        lamp's strength) are called so already, is plain too: the number is nobody's name for it."""
        def is_plain(action: Any, data: Any) -> bool:
            name = self.plain(self.stating.called(self._shaped.get(data, data)))
            return action.name == name or name in actions.beside and CoreUtils.strip_dup_suffix(action.name) == name

        homes = {action.name: name for action, name in NodeUtils.names_home(actions.seats).items()}
        for action, seats in actions.seats.items():
            of = next((seat.data for seat in seats if seat.layer is None and is_plain(action, seat.data)), None)
            if of is not None:
                homes[action.name] = self._plain_of(of)
        return homes

    def _tell_apart(self, clips: Iterable[Any], actions: Actions) -> None:
        """Have each of the actions *clips*, which the file calls by name, go by its own where another
        returns under the same: two of one name under two parents, say."""
        taken, own = Counter(self._homes.values()), NodeUtils.names_home(actions.seats)
        self._homes.update({action.name: own[action] for action in clips if taken[self._homes[action.name]] > 1})

    def _homed(self, said: Mapping[str, Any]) -> Dict[str, Any]:
        """What is *said* of a strip, its clip by the name the file has that by."""
        clip = self._homes.get(said["clip"], said["clip"])
        return {name: value for name, value in {**said, "clip": clip}.items() if name != "name" or value != clip}

    def _is_one(self, data: Any, rows: Sequence[_Row]) -> bool:
        """Whether the file plays as one what the tracks *rows* of *data* play as layers."""
        return any(row.seat is not None and row.seat.layer is not None for row in rows) and not any(self._layers.get(data) or ())

    def _layer(self, seat: _Seat) -> Optional[Any]:
        """The file's node of the layer *seat* plays through; ``None`` under them all, or where it has none."""
        nodes = self._layers.get(seat.data) or ()
        return nodes[seat.layer] if seat.layer is not None and seat.layer < len(nodes) else None

    def _track(self, data: Any, rows: Sequence[_Row], rests: bool, slot: str, lies: Dict[str, Tuple[float, float]]) -> List[Tuple[int, Dict[str, Any]]]:
        """The tracks *rows* of *data* as its node is to keep them (``ptk.MaClips.TRACKS``), each
        by its place. All of them wait where it *rests*. *lies* takes where each clip that waits
        is first laid."""
        out, alone = [], sum(row.seat is not None for row in rows) == 1
        for row in rows:
            if "clip" in row.said:
                out += [] if rests else [(row.place, self._homed(row.said))]
                continue
            strips = [{name: value for name, value in self._homed(strip).items() if name != "slot" or value != slot} for strip in row.said["strips"]]
            if row.seat is None or rests or row.seat.layer is not None and self._layer(row.seat) is None:
                for strip in strips:
                    lies.setdefault(strip["clip"], (strip["start"], strip["end"] - strip["start"]))
                out += [(row.place, {**row.said, "mute": True, "strips": strips})] if strips else []
                continue
            said = {"strips": [{name: strip[name] for name in ("clip", "name", "slot") if name in strip} for strip in strips]}
            if row.seat.layer is None and (alone or row.said["name"] != ptk.MaLayers.BASE):  # a layer's name is the file's
                said = {"name": row.said["name"], **said}
            out.append((row.place, said))
        return out

    @staticmethod
    def _span(action: Any) -> Tuple[float, float]:
        first, last = (action.frame_start, action.frame_end) if action.use_frame_range else action.curve_frame_range
        return float(first), float(last)

    def _plain_name(self, seat: _Seat) -> str:
        """What the action of *seat* would be called at home, nothing said of it."""
        if seat.layer is not None:
            return ptk.MaText.given(self._layer(seat))
        return self._plain_of(seat.data)

    def _plain_of(self, data: Any) -> str:
        """What an action of *data* is called at home."""
        obj = self._shaped.get(data, data)
        node = self.stating.nodes.get(obj)
        return self.plain(self.stating.called(obj) if node is None else self.stating.lands_as(node))

    def _playing(self, seat: _Seat) -> List[Dict[str, Any]]:
        """The curves of the file that play what *seat* does."""
        if seat.data not in self._playing_of:
            self._playing_of[seat.data] = [
                (made, plug, self.stating.ma.nodes[curve], through)
                for made, plug in self._ends.get(seat.data, ())
                for curve, through in ptk.MaClips.playing(self._values, made, plug).items()
            ]
        layer = self._layer(seat)
        return [{"node": made, "plug": plug, "curve": curve} for made, plug, curve, through in self._playing_of[seat.data] if through == (layer and layer.id)]

    def _waiting(self, action: Any, seat: _Seat, moved: Dict[str, None]) -> List[Dict[str, Any]]:
        """The rows of the keys *seat* would play. A key that only holds a number is one. *moved*
        takes each curve a modifier plays otherwise than its keys, but one its channel's limits
        have hold itself (``OwnLimits.held_by``): those hold it in the file."""
        held = CoreUtils._slot_fcurves(action, seat.slot)
        plays = lambda curve: [mod for mod in curve.modifiers if mod.type != "CYCLES" and not mod.mute]  # noqa: E731
        moved.update((f"{action.name}: {curve.data_path}", None) for curve in held if len(plays(curve)) > (OwnLimits.held_by(curve) is not None))
        curves = [curve for curve in held if len(curve.keyframe_points)]
        keys = list(zip(curves, AnimUtils.get_key_curves(curves)))
        targets = self.stating.targets.get(seat.data)
        if targets is not None:
            rows = [{"node": blend, "plug": plugs[curve.data_path], "curve": given} for curve, given in keys for blend, plugs in targets if curve.data_path in plugs]
        else:
            rows = self.rows([(seat.data, curve.data_path, curve.array_index, given) for curve, given in keys])
        posed = any(len(curve.keyframe_points) == 1 and curve.keyframe_points[0].type != self.HOLDS for curve in curves)
        for row in rows if not posed else ():
            if len(row["curve"].keys) == 1:
                row["curve"] = row["curve"].keys[0].value
        return rows


class LandedClips(_Named):
    """The actions a ``.ma`` landed as, each made what the file calls it: those of one clip
    joined in one action, a slot for each data-block, one that waits where it waited; any other
    named as Blender names its own. An action the landing made for itself, which plays nothing
    since, is no one's, and goes.

    Example:
        >>> clips = LandedClips()  # before the scene lands
        >>> clips.land(reading, landed, objects, reading.clips(), waiting, layers)
    """

    def __init__(self) -> None:
        import bpy

        self._before = {action.session_uid for action in bpy.data.actions}
        self.slots: Dict[Any, str] = {}  #: ``{object: the slot it plays, where called otherwise}``.
        self._slots: Dict[Tuple[Any, str], str] = {}  # {(data-block, clip): the slot of it one of its strips plays, where called otherwise}
        self._seats: Dict[Tuple[Any, str], Tuple[Any, Any]] = {}  # {(data-block, what the file calls its action): (that, its slot)}
        self._named: List[Any] = []  # the actions named here, each a clip's or one that plays
        self._unlaid: List[str] = []  # what :meth:`_played` says

    def land(self, reading: Any, landed: Any, objects: Iterable[Any], clips: Mapping[str, Tuple[Any, Mapping[Any, int]]], waiting: Mapping[str, Mapping[Any, Any]], layers: Mapping[Any, Any]) -> List[str]:
        """Make the actions of what *reading* (``ptk.MaReading``) landed what its file calls them.
        Returns what of what its Time Editor plays no tracks do, a sentence for each kind.

        Parameters:
            landed: The name of the object a node of the file landed as, by the node's
                (``MaReading.name_of``).
            objects: What landed.
            clips: Those of the file (``MaReading.clips``).
            waiting: ``{take: {data-block: the action of its keys}}`` of what waits.
            layers: The action of each layer (``AnimLayers.stack``).
        """
        import bpy

        def found(name: str, shapes: bool = False) -> Any:
            obj = bpy.data.objects.get(landed(name))
            return getattr(obj.data, "shape_keys", None) if obj is not None and shapes else obj

        self.slots.update((found(name), slot) for name, slot in reading.slots().items() if found(name) is not None)
        tracks = {found(*of): rows for of, rows in reading.tracks().items() if found(*of) is not None}
        self._slots.update(((data, strip.get("clip")), strip["slot"]) for data, rows in tracks.items() for row in rows for strip in row["strips"] if "slot" in strip)
        claims = []
        for take, (clip, plays) in clips.items():
            held: Dict[Tuple[Any, Any], int] = {}
            for (name, shapes, layer), count in plays.items():
                data = found(name, shapes)
                if data is not None:
                    held[data, layer] = held.get((data, layer), 0) + count
            waits = waiting.get(take) or {}
            if waits and ptk.MaClips.holds(reading.values, reading.nodes.clips[take]):
                for curve in [curve for action in waits.values() for curve in CoreUtils._slot_fcurves(action)]:
                    if len(curve.keyframe_points) == 1:
                        curve.keyframe_points[0].type = self.HOLDS
            claims.append((clip, held, waits))
        editor, moved = reading.values.editor, {}
        for of, played in reading.played().items():
            if found(*of) is not None:
                moved.setdefault(found(*of), []).append(played)
        laid = self._played(moved, editor.clips, claims)
        actions = self.name(objects, claims, layers)
        for (clip, _held, _waits), action in zip(claims, actions):
            if action is not None:
                self._say(action, clip, *reading.nodes.clip_notes(clip))
        for data in dict.fromkeys((*tracks, *laid)):
            self._lay(data, tracks.get(data, ()), laid.get(data, ()))
            called = laid.get(data) and ptk.MaText.given(editor.tracks)
            if called and (called != Laid.COMPOSITION or not AnimLayers.unsaid([data])):
                data[NodeUtils.COMPOSITION_PROP] = called
        self._keep(claims, actions)
        return self._unlaid

    # ------------------------------------------------------------------ names
    def name(self, objects: Iterable[Any], claims: Sequence[Tuple[Any, Mapping[Tuple[Any, Any], int], Mapping[Any, Any]]], layers: Mapping[Any, Any]) -> List[Optional[Any]]:
        """Name each action the import made. Returns the action each of *claims* is.

        Parameters:
            objects: What landed.
            claims: ``[(clip, {(data-block, layer): how many of its curves the clip holds},
                {data-block: the action of its keys that wait}), ...]``.
            layers: ``{layer: the action that is it}`` (``AnimLayers.stack``).
        """
        import bpy

        best: Dict[Tuple[Any, Any], Tuple[int, int]] = {}
        for at, (_clip, held, _waits) in enumerate(claims):
            for channel, count in held.items():
                best[channel] = max(best.get(channel, (0, 0)), (count, -at))
        objects = list(objects)
        waiting, of = {action for _clip, _held, waits in claims for action in waits.values()}, {action: layer for layer, action in layers.items()}
        shaped = self.shaped(objects)
        trees = {held.node_tree: held for held in (*bpy.data.materials, *bpy.data.worlds) if held.node_tree is not None}
        groups: Dict[Any, List[Tuple[Any, Any, Any]]] = {}
        order = {data: at for at, data in enumerate(AnimLayers.blocks(objects))}
        for action in [action for action in self._made() if action not in waiting]:
            users = sorted(((data, slot) for slot in action.slots for data in slot.users()), key=lambda user: order.get(user[0], len(order)))
            for data, slot in users:
                layer = of.get(action)
                _count, at = best.get((data, layer), (0, 1))
                first = users[0][0]  # of one that several play, a part a rig is made with too
                key = ("clip", -at) if _count else ("layer", action) if layer is not None else ("plain", shaped.get(first) or trees.get(first) or first)
                groups.setdefault(key, []).append((data, action, slot))
        for at, (_clip, _held, waits) in enumerate(claims):
            plays = {data for data, _action, _slot in groups.get(("clip", at), ())}
            for data, action in waits.items():
                if data in plays and all(len(curve.keyframe_points) < 2 for curve in CoreUtils._slot_fcurves(action)):
                    bpy.data.actions.remove(action)  # a number of what plays is what stands there
                else:
                    groups.setdefault(("beside" if data in plays else "clip", at), []).append((data, action, action.slots[0]))
        out: List[Optional[Any]] = [None] * len(claims)
        for (kind, held), seats in sorted(groups.items(), key=lambda group: group[0][0] == "beside"):
            seats.sort(key=lambda seat: order.get(seat[0], len(order)))
            if kind == "plain":  # after its object, whatever that is called here
                called, name = self.plain(NodeUtils.maya_name(held, held.name) or held.name), self.plain(held.name)
            else:
                called = of[held].name if kind == "layer" else claims[held][0].name
                name = held.name if kind == "layer" else called
            action = self._joined(name, seats, called)
            if kind != "plain":
                NodeUtils.keep_name(action, called)
            self._named.append(action)
            if kind == "clip":
                out[held] = action
            for data in dict.fromkeys(data for data, _was, _slot in seats):
                for track in data.animation_data.nla_tracks if data.animation_data is not None else ():
                    for strip in track.strips:
                        if strip.action == action:
                            strip.name = action.name
        return out

    def _made(self) -> List[Any]:
        """The actions the import made, but the Key Stash's."""
        import bpy

        from blendertk.anim_utils.key_stash._key_stash import KeyStash

        return [action for action in bpy.data.actions if action.session_uid not in self._before and not action.name.startswith(KeyStash.STASH_ACTION_PREFIX)]

    # ------------------------------------------------------------------ what the Time Editor plays
    #: How far a turn may be from Maya's between two clips, in degrees, before it is told.
    BENT = 0.01

    def _played(self, moved: Mapping[Any, Sequence[Tuple[Union[float, str], Mapping[int, bool]]]], clips: Sequence[Any], claims: Sequence[Tuple[Any, Any, Mapping[Any, Any]]]) -> Dict[Any, List[Dict[str, Any]]]:
        """The tracks that play each data-block of *moved* (``ptk.MaReading.played``) as Maya's Time
        Editor plays it by *clips* (``ptk.ClipTracks``), the lowest first. The keys that played it
        until now go, but those of a channel no tracks play so."""
        import bpy
        from bpy_extras import anim_utils

        laid, keyed, bent, stacked = {}, {}, {}, {}
        for data, played in moved.items():
            bends, given = [bend for bend, _gives in played], {held for _bend, gives in played for held in gives.items()}
            ad = data.animation_data
            action, slot = CoreUtils._animating(ad) if ad is not None else (None, None)
            why = [said for said in bends if isinstance(said, str)] + ["a clip leaves some of it out" for at, gives in given if not gives and (at, True) in given][:1]
            if action is None or why:
                keyed.update({data.name: said for said in why if said})
                continue
            waits = {clip.name: actions[data] for clip, _held, actions in claims if data in actions}
            held = [clip for at, clip in enumerate(clips) if (at, True) in given and clip.laid.clip in waits]
            plays = [clip.laid for clip in held if not clip.mute]
            has = [{(curve.data_path, curve.array_index) for curve in CoreUtils._slot_fcurves(waits[clip.clip])} for clip in plays]
            kinds = {channel: frozenset(at for at, own in enumerate(has) if channel in own) for channel in set().union(*has)}
            same = (*map(id, plays), *sorted(tuple(sorted(kind)) for kind in kinds.values()))  # many are moved by the same clips
            if same not in stacked:
                stacked[same] = ptk.ClipTracks.stack(plays, kinds.values())
            strips, alike = stacked[same]
            bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
            for (path, index), kind in kinds.items():
                curve = bag.fcurves.find(path, index=index)
                if curve is not None and kind in alike:
                    bag.fcurves.remove(curve)
            if len(alike) < len(set(kinds.values())):
                keyed[data.name] = "its clips give way to each other as no tracks do" if not alike else "its clips move other channels each"
            if alike and max(bends) > self.BENT:
                bent[data.name] = f"{max(bends):.2g}"
            if not len(bag.fcurves):
                ad.action = None
                action.slots.remove(slot)
                if not action.users - action.use_fake_user:
                    bpy.data.actions.remove(action)
            rows: Dict[Any, Dict[str, Any]] = {}
            for strip in strips if alike else ():
                rows.setdefault(strip.lane, {"name": self._track_name(strip), "strips": []})["strips"].append(self._told(strip))
            for clip in (clip.laid for clip in held if clip.mute):
                rows.setdefault(clip.track, {"name": self._track_name(clip), "mute": True, "strips": []})["strips"].append(self._told(clip))
            laid[data] = list(rows.values())
        if keyed:
            self._unlaid.append(ptk.MaUnread.told(keyed, "object plays", "objects play", "what the Time Editor does as keys, a key a frame"))
        if bent:
            self._unlaid.append(ptk.MaUnread.told(bent, "object turns", "objects turn", "between two clips of the Time Editor otherwise than in Maya, by up to so many degrees"))
        return laid

    @staticmethod
    def _track_name(clip: "ptk.LaidClip") -> str:
        return clip.track.partition(ptk.ClipTracks.OWN)[0]

    @staticmethod
    def _told(clip: "ptk.LaidClip") -> Dict[str, Any]:
        """All a strip that is *clip* is set to, as :meth:`_strip` takes it."""
        said = {"clip": clip.clip, "name": clip.name, "start": clip.start, "end": clip.stop, "actionFrameStart": clip.first, "actionFrameEnd": clip.last}
        said.update(scale=clip.scale, repeat=clip.repeat, extrapolation=clip.holds, blendIn=clip.blend_in, blendOut=clip.blend_out)
        if clip.influence is not None:
            said.update(useAnimatedInfluence=True, influence=clip.influence.to_dict() if isinstance(clip.influence, ptk.KeyCurve) else clip.influence)
        return said

    # ------------------------------------------------------------------ where they lie
    def _lay(self, data: Any, rows: Sequence[Mapping[str, Any]], laid: Sequence[Mapping[str, Any]] = ()) -> None:
        """Have the tracks of *data* be *rows* (``ptk.MaClips.TRACKS``): those its layers landed
        as called so, each that waits made again, all in their order, over those *laid* here."""
        ad = data.animation_data or data.animation_data_create()
        done, waits = [], []
        for row in (*laid, *rows):
            if "clip" in row:
                self._over(ad, self._seat(data, row)[0], waits)
                continue
            strips = [(strip, *self._seat(data, strip)) for strip in row["strips"]]
            strips = [held for held in strips if held[1] is not None]
            if not strips:
                continue
            if row.get("mute") or row in laid:
                track = ad.nla_tracks.new()
                track.name = str(row.get("name") or track.name)
                for said, action, slot in strips:
                    self._strip(track, said, action, slot)
                track.mute, track.lock = bool(row.get("mute")), bool(row.get("lock"))
                waits.append(track)
                continue
            said, action, _slot = strips[0]
            if ad.action == action and row.get("name") and all(track in waits for track in ad.nla_tracks):  # it plays from a track alone
                AnimLayers.stack({data: {}}, (), row["name"])
            track = next((track for track in ad.nla_tracks if track not in (*done, *waits) and any(strip.action == action for strip in track.strips)), None)
            if track is None:
                continue
            if waits:  # which lie under it
                track = AnimLayers.lifted(data, track)
            track.name, track.strips[0].name = row.get("name") or track.name, str(said.get("name") or action.name)
            done.append(track)

    def _seat(self, data: Any, strip: Mapping[str, Any]) -> Tuple[Any, Any]:
        """The action, and the slot of it, that the clip of *strip* is of *data*; ``(None, None)``
        where the file has it no more."""
        return self._seats.get((data, strip.get("clip")), (None, None))

    @staticmethod
    def _over(ad: Any, action: Any, waits: Sequence[Any]) -> None:
        """Have *action*, which the highest layer of *ad* plays, play over the tracks from none."""
        plays = [track for track in ad.nla_tracks if track not in waits]
        if len(plays) < 2 or plays[-1].mute or plays[-1].strips[0].action != action:
            return
        strip = plays[-1].strips[0]
        weight = strip.fcurves.find("influence")
        if weight is not None and len(weight.keyframe_points):
            return
        slot, blend, much = strip.action_slot, strip.blend_type, strip.influence if strip.use_animated_influence else 1.0
        ad.nla_tracks.remove(plays[-1])
        ad.action, ad.action_slot = action, slot
        ad.action_blend_type, ad.action_influence, ad.action_extrapolation = blend, much, "HOLD"

    @classmethod
    def _strip(cls, track: Any, said: Mapping[str, Any], action: Any, slot: Any) -> None:
        """A new strip of *track*, after what it has, set to all that is *said* of it."""
        ends = [strip.frame_end for strip in track.strips]
        strip = track.strips.new(str(said.get("name") or action.name), int(max(ends)) + 1 if ends else 0, action)
        strip.action_slot, strip.use_sync_length = slot, False
        named = Settings.names("NlaStrip")
        for _pass in range(2):  # one end of its frames lets the other by
            for name, (path, made) in named.items():
                if path != "use_sync_length":
                    Settings.land(strip, name, said.get(name, made))
        for path in cls.KEYED:
            curve, value = strip.fcurves.find(path), said.get(path)
            if value is None or curve is None:
                continue
            if isinstance(value, dict):
                AnimUtils.land_key_curve(curve, ptk.KeyCurve.from_dict(value))
            else:
                curve.keyframe_points.clear()
                setattr(strip, path, value)
        strip.frame_start_raw, strip.frame_end_raw = said.get("start", strip.frame_start), said.get("end", strip.frame_end)
        if not strip.use_auto_blend:  # which moving an end cuts short, or turns off
            strip.blend_in, strip.blend_out = said.get("blendIn", 0.0), said.get("blendOut", 0.0)
        strip.use_sync_length = bool(said.get("useSyncLength"))

    def _keep(self, claims: Sequence[Tuple[Any, Any, Mapping[Any, Any]]], actions: Sequence[Optional[Any]]) -> None:
        """Keep each clip nothing uses by a fake user, one of a slot called otherwise than its
        object found by that again; and take out what the landing made for itself."""
        import bpy

        for (clip, _held, waits), action in zip(claims, actions):
            if action is None or not waits:
                continue
            action.use_fake_user = action.users - action.use_fake_user < 1
            for data in waits:
                ad = data.animation_data or (data.animation_data_create() if action.use_fake_user else None)
                if ad is not None and data in self.slots and ad.action is None:
                    ad.last_slot_identifier = self.slots[data]
        for action in self._made():
            if action.users - action.use_fake_user < 1 and action not in self._named:
                bpy.data.actions.remove(action)

    # ------------------------------------------------------------------ one action
    @staticmethod
    def _say(action: Any, clip: Any, notes: Mapping[str, Any], abouts: Mapping[str, Mapping[str, Any]]) -> None:
        """Give *action* what the clip says of it beside its keys, as an object is given its own."""
        from blendertk.env_utils.ma_file.ma_making import MaMaking

        MaMaking._give(action, notes, abouts)
        if clip.span[1] > clip.span[0] and any(abs(a - b) > 1e-3 for a, b in zip(clip.span, action.curve_frame_range)):
            action.use_frame_range = True
            action.frame_start, action.frame_end = clip.span

    def _called(self, data: Any, clip: str) -> str:
        """What the slot *data* plays of *clip* is called."""
        return (self._slots.get((data, clip)) or self.slots.get(data) or f"OB{data.name}")[2:]

    def _joined(self, name: str, seats: Sequence[Tuple[Any, Any, Any]], told: str) -> Any:
        """One action called *name*, the file's *told*, of *seats*, each ``(data-block, the action
        it has, its slot there)``: a slot for each, and one for those that share it and play the
        same."""
        import bpy
        from bpy_extras import anim_utils

        first, ours, named = seats[0][1], [slot for _data, _action, slot in seats], set()
        action = first if all(slot in ours for slot in first.slots) else bpy.data.actions.new(name)
        action.use_fake_user = first.use_fake_user
        for data, was, slot in seats:
            called = self._called(data, told)
            if was == action:
                if slot.handle not in named and slot.name_display != called:
                    slot.name_display = called
                named.add(slot.handle)
                self._seats.setdefault((data, told), (action, slot))
                continue
            old = anim_utils.action_ensure_channelbag_for_slot(was, slot)
            new = next((held for held in action.slots if self._same(held, called, data, action, old)), None)
            if new is None:
                new = action.slots.new(data.id_type, called)
                bag = anim_utils.action_ensure_channelbag_for_slot(action, new)
                for curve in old.fcurves:
                    Fcurves.copy_fcurve(curve, bag)
            ad = data.animation_data
            if ad is not None:
                for held in (ad, *(strip for track in ad.nla_tracks for strip in track.strips)):
                    if held.action == was and held.action_slot == slot:
                        held.action, held.action_slot = action, new
            self._seats.setdefault((data, told), (action, new))
            was.slots.remove(slot)
            if not len(was.slots):
                bpy.data.actions.remove(was)
        if action.name != name:
            action.name = name
        return action

    @staticmethod
    def _same(slot: Any, called: str, data: Any, action: Any, bag: Any) -> bool:
        """Whether *slot* of *action* is the one *data* shares with what plays it: called so,
        and with the keys of *bag*."""
        if slot.name_display != called or slot.target_id_type != data.id_type:
            return False
        theirs, mine = ({(curve.data_path, curve.array_index): [tuple(key.co) for key in curve.keyframe_points] for curve in curves} for curves in (CoreUtils._slot_fcurves(action, slot), bag.fcurves))
        return theirs == mine


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
