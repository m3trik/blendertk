# !/usr/bin/python
# coding=utf-8
"""What of a scene's motion a ``.ma`` says by itself (:class:`ToldMotion`), for which no frame is played."""

from typing import Any, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.env_utils.ma_file._lattices import Bends
from blendertk.env_utils.ma_file._parked import Parked
from blendertk.env_utils.ma_file._places import Stated
from blendertk.env_utils.ma_file._replays import Replays
from blendertk.rig_utils._node_tail import NodeTail
from blendertk.rig_utils._own_limits import OwnLimits
from blendertk.rig_utils._rig_graph_folds import IkFold
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor
from blendertk.xform_utils._xform_utils import XformUtils


class Heard:
    """What a logger is to be told of a file, kept until that file is the one to stay."""

    def __init__(self) -> None:
        self._rows: List[Tuple[str, str]] = []

    def info(self, text: str) -> None:
        self._rows.append(("info", text))

    def warning(self, text: str) -> None:
        self._rows.append(("warning", text))

    def tell(self, logger: Any) -> None:
        """Tell *logger* (none: nobody) all of it."""
        for how, text in self._rows if logger is not None else ():
            getattr(logger, how)(text)


class ToldMotion:
    """What plays the nodes of a stating (``MaStating``) as its file says it: a record of the rig
    the file is planned to hold, under which a node stands as it is now with no key, and the keys
    set on a node's own channels, whose places are worked out of their curves. What anything else
    moves is played frame by frame.

    Parameters:
        stating: Whose nodes they are.
        rig: The section of the rig planned (``ptk.RigTransfer.planned``).
        missed: What did not come out as told when the scene was stated before: the ids of the
            records that were not built, and of the nodes that stood elsewhere. All of it is played.
    """

    #: What places a node: its channels, its deltas and the shear it carries.
    PLACED_BY = XformUtils.MOVING_CHANNELS | {f'["{name}"]' for name in ptk.MaNodes.CARRIED}
    #: The paths of an owner's own that make each channel of the file's.
    OWN = {"translate": ("location",), "rotate": ("rotation_euler", "rotation_quaternion", "rotation_axis_angle"), "scale": ("scale",)}

    def __init__(self, stating: Any, rig: Optional[Mapping[str, Any]] = None, missed: Collection[str] = ()):
        self.stating, self.missed, self._parked = stating, missed, Parked(stating)
        records = [record for record in ((rig or {}).get("graph") or {}).get("records") or () if record["id"] not in missed]
        self._graph = graph = ptk.RigGraph.from_dict({"records": records})
        self._plays = graph.plays()
        self._stood = {node_id: record.id for record in graph.records for node_id in record.stood_ids()}
        self._said: Dict[str, Dict[str, List[str]]] = {}  # {the word of a mover, or a node led: {the record that says it: whose place it says}}
        for record in graph.records:
            led = [*record.target_ids(), *record.stood_ids()] or record.named_ids()[:1]
            for word in (*record.provenance, *led) if record.op != "opaque" else ():
                self._said.setdefault(word, {})[record.id] = led
        self._spared: Set[str] = set()  # the records something was not played for
        self._told: Dict[Stated, bool] = {}
        self._solvers: Dict[Any, Dict[str, List[Any]]] = {}
        self._parts: Dict[Stated, Set[str]] = {}
        self._paths: Dict[Any, Tuple[Set[str], Set[str], bool]] = {}
        self._runs: Dict[Any, bool] = {}  # whether each object plays by the frame alone, asked by each bone of an armature

    def _says(self, word: str, node_id: str = "") -> bool:
        """Whether a record says what *word* names: of the node *node_id*, where given, for one may
        say of another than its owner what it does there."""
        found = {record for record, led in self._said.get(word, {}).items() if not node_id or node_id in led}
        self._spared |= found
        return bool(found)

    def _played_by(self, block: Any) -> Tuple[Set[str], Set[str], bool]:
        """``(the paths of *block* keys play, those a driver no record says does, whether strips or
        layers do, or a constraint no record says that is off now is switched on)``."""
        if block not in self._paths:
            anim = getattr(block, "animation_data", None)
            drivers = [curve for curve in (anim.drivers if anim is not None else ()) if not curve.mute]
            keyed = {curve.data_path for curve in AnimUtils.get_fcurves([block]) if not curve.mute} if anim is not None else set()
            driven = {curve.data_path for curve in drivers if not self._says(RigGraphExtractor.said_of(curve))}
            strips = block in self.stating.layers or AnimLayers.strips_play(block)
            self._paths[block] = keyed, driven, strips or any(self._switched_on(block, keyed | driven))
        return self._paths[block]

    def _switched_on(self, block: Any, played: Set[str]) -> Iterator[bool]:
        """Whether one of the *played* paths of *block* switches it, of each constraint there no record says that is off now."""
        for owner in (block, *getattr(getattr(block, "pose", None), "bones", ())) if played else ():
            for con in getattr(owner, "constraints", ()):
                if not con.enabled and not self._says(RigGraphExtractor.said_of(con)):
                    yield bool(played & {con.path_from_id(name) for name in ("mute", "enabled")})

    # ------------------------------------------------------------------ what is played
    def played(self, nodes: Iterable[Stated], reads: Iterable[Any]) -> Set[Any]:
        """The data-blocks to play for *nodes*, of which *reads* are read at each frame."""
        out = {held for node in nodes if not self.tells(node) for held in (node.obj, node.shown) if held}
        for what in reads:
            kind = what[0] if isinstance(what, tuple) else ""
            if kind in ("switch", "points", "hair"):
                out.add(what[1])
            elif kind in ("bend", "state"):
                keyed, driven, strips = self._played_by(what[1])
                if strips or any(map(Bends.placed, what[1].modifiers)) or any(path.startswith("modifiers") for path in keyed | driven):
                    out.add(what[1])
            elif hasattr(what, "key_blocks") and self.moves(what):
                out.add(what)
        return out

    def moves(self, data: Any) -> bool:
        """Whether something no record says plays a value of *data*, or of a tree it is worked out by: of
        a material, whether anything does, for how its maps move says which nodes it is written as."""
        import bpy

        if isinstance(data, bpy.types.Material):
            return Replays.plays(data)
        focused = getattr(getattr(data, "dof", None), "focus_object", None) is not None
        return focused or any(any(self._played_by(block)) for block in Replays._blocks(data))

    def tells(self, node: Stated) -> bool:
        """Whether the file says by itself all that moves *node* against what it hangs under."""
        if node not in self._told:
            self._told[node] = self._tells(node)
        return self._told[node]

    def _tells(self, node: Stated) -> bool:
        owner, obj, stating = node.owner, node.obj, self.stating
        if node.shown or owner is None or node.id in self.missed:
            return False
        if obj not in self._runs:
            self._runs[obj] = stating.runs(obj)
        if self._runs[obj]:
            return False
        if any(stating._unsized(over).any() for over in RigUtils.over(owner)):  # popped in at some frame but this: no place of its is read off it now
            return False
        for held in filter(None, (owner, stating.turners.get(owner))):
            if any(con.enabled and not self._says(RigGraphExtractor.said_of(con), node.id) and not self._stated(held, con) for con in RigUtils.rig_constraints(held)):
                return False
        keyed, driven, strips = self._played_by(obj)
        stem = f"{owner.path_from_id()}." if node.bone else ""
        told = {*Parked.PLACES, *(Parked.SHEARS if node.bone is None else ())}
        if strips or any(stem + name in driven or name not in told and stem + name in keyed for name in self.PLACED_BY):
            return False
        ends = tuple(con.path_from_id() for con in NodeTail.of(owner))
        if ends and any(path.startswith(ends) for path in keyed | driven):
            return False
        if node.bone and any(not self._says(RigGraphExtractor.said_of(con)) for con in self._solving(obj).get(node.name, ())):
            return False
        # What takes less of what it hangs under than Maya's node does is moved by that too.
        if node.bone and not node.bone.use_inherit_rotation:
            return not RigUtils.moved_above(owner)
        if (node.free or node.above is None) and not stating.by_channels(node):
            return not stating.is_moved(obj if node.bone else obj.parent)
        if node.bone is None and obj.parent is not None and obj.parent.type == "CURVE" and obj.parent.data.use_path:  # it runs along it
            return False
        return node.bone is not None or obj.parent is None or obj.parent_type in ("OBJECT", "BONE", "ARMATURE")

    def _stated(self, held: Any, con: Any) -> bool:
        """Whether the file says *con* of *held* on the node itself, by no record: a limit of its own
        channels, over the keys as they are set, where Maya's holds them so, or the turn those count from."""
        return RigUtils.counts(con) or RigUtils.is_own_limit(held, con) and self.stating.limits_alike(held)

    def unsaid(self, owner: Any, paths: Collection[str]) -> bool:
        """Whether a driver plays one of *paths* of *owner*, its own channels, that no record says or that
        said by one did not come out."""
        anim, whole = owner.id_data.animation_data, {owner.path_from_id(path) for path in paths}
        drivers = (curve for curve in (anim.drivers if anim is not None else ()) if curve.data_path in whole and not curve.mute)
        return any(not self._said.get(RigGraphExtractor.said_of(curve)) for curve in drivers)

    def _solving(self, arm: Any) -> Dict[str, List[Any]]:
        """``{a bone of *arm*: the IKs that turn it}``, a spline's too, from the far end of its chain."""
        if arm not in self._solvers:
            found = self._solvers[arm] = {}
            for bone in arm.pose.bones:
                for con in bone.constraints:
                    if con.type in ("IK", "SPLINE_IK") and con.enabled:
                        for turned in IkFold.solved(bone, con):
                            found.setdefault(turned.name, []).append(con)
        return self._solvers[arm]

    # ------------------------------------------------------------------ what is told
    def rows(self, node: Stated) -> Tuple[List[int], Any]:
        """``(frames, place)`` of *node*, which the file tells: the frames its own keys move it at, and
        its place (``Stated.place``) now and at each."""
        curves = {} if self.stating.by_channels(node) else self._parked.live(node)
        frames = self.stating.frames_of(curves.values()) if curves else []
        return frames, self._at(node, frames)

    def as_set(self, node: Stated, frames: List[int]) -> Any:
        """The place of *node* now, and at each of *frames*, by its own keys as they are set, whatever else plays it."""
        return self._parked.places(node, {}, [self.stating.scene.frame_current, *frames])

    def as_shown(self, node: Stated, frames: List[int], within: bool = True) -> Any:
        """The same as what holds its curves and, where *within* says so, its own limits as they stand now leave them."""
        return self._parked.places(node, {}, [self.stating.scene.frame_current, *frames], within)

    def keyed(self, node: Stated) -> Collection[Tuple[str, int]]:
        """The channels of *node* a curve of its own plays."""
        return self._parked.live(node).keys()

    def held(self, node: Stated) -> Dict[Tuple[str, int], Tuple[Optional[float], Optional[float]]]:
        """``{(path, index): (least, most)}`` of the channels of *node* whose curves hold themselves within limits
        that were theirs (``OwnLimits.held_by``): the file has their keys as they are set, whatever holds them now."""
        ends = {channel: OwnLimits.held_by(curve) for channel, curve in self._parked.live(node).items()}
        return {channel: held for channel, held in ends.items() if held is not None}

    def _at(self, node: Stated, frames: List[int], held: Optional[bool] = None) -> Any:
        """The place of *node* now, and at each of *frames* by its own curves, as the file states it, or as
        *held* says (``Parked.places``)."""
        if frames and not held and (RigUtils.limits_of(node.owner) or self.held(node)):  # as it stands now is within them
            return self._parked.places(node, {}, [self.stating.scene.frame_current, *frames], held)
        now = [rows[:1] for rows in node.place]
        return [np.concatenate(both) for both in zip(now, self._parked.places(node, {}, frames, held))] if frames else now

    def plays(self, node: Stated, channel: str, part: str) -> bool:
        """Whether the rig plays the *part* (``X``) of the *channel* of *node* in the file, which is not keyed then."""
        if node not in self._parts:
            self._parts[node] = set(self._played_parts(node)) if self.tells(node) else set()
        return channel + part in self._parts[node]

    def keeps(self, node: Stated) -> bool:
        """Whether what a person keyed of *node* is all that is keyed of it, beneath the solve that
        overrules it in the file too: a spline's handle (``ptk.RigRecord.stood_ids``)."""
        self._spared.update({self._stood[node.id]} if node.id in self._stood else ())
        return node.id in self._stood

    def _played_parts(self, node: Stated) -> Iterator[str]:
        """Each part of a channel of the file's (``translateX``) a record gives *node*: of one it gives an
        axis or two of, those the axes here are there (``MaStating.probed``), none where one is several.
        None of one with keys of the node's own beneath what it takes of a constraint: a person's, stated as they are."""
        beneath = node.id in self.stating.mixed and self.stating.mixes(node)  # one its limits alone hold has none
        keyed = self._played_by(node.obj)[0] if beneath else ()
        for channel, _short, _curve, parts, _rest in self.stating.CHANNELS:
            if keyed and any(node.owner.path_from_id(path) in keyed for path in self.OWN.get(channel, ())):
                continue
            axes = [axis for axis in "xyz" if f"{node.id}.{channel}.{axis}" in self._plays]
            if len(axes) == 3 or f"{node.id}.{channel}" in self._plays:
                yield from (channel + part for part in parts)
                continue
            for axis in axes:
                found = self.stating.probed(node, *self.stating.PATHS[f"{channel}.{axis}"])
                if found is not None:
                    yield channel + parts[found[0] % 3]

    def strays(self) -> Set[str]:
        """The ids of the nodes that stand elsewhere than told at a frame played: something moves
        them that nothing said."""
        out, frames, stating = set(), self.stating.frames, self.stating
        some = np.array([at for at, frame in enumerate(frames) if frame in stating.looked] or range(len(frames)), "i8")
        for node in stating.nodes.values() if frames else ():
            if node.world is None or not self.tells(node):
                continue
            if node.pivoted is not None and any(len(rows) > 1 for rows in node.pivoted):  # Maya's pivots play, which no record says
                out.add(node.id)
                continue
            keyed = not stating.by_channels(node) and bool(self._parked.live(node))
            if not keyed and all(len(rows) == 1 for rows in node.place):
                continue
            told = self._at(node, [frames[at] for at in some] if keyed else [], held=not stating.mixes(node))  # else stated as it is set
            for (channel, _short, _curve, parts, _rest), rows, said, held in zip(stating.CHANNELS, node.place, told, stating.nearness(node)):
                rows, said = rows[some + 1] if len(rows) > 1 else rows, said[1:] if keyed else said
                within = held * 10.0 if keyed else held  # its curves are worked out apart from what is read
                off = np.abs(rows - said).max(axis=0) > within + 1e-5 * np.abs(said).max(axis=0)
                if not any(off[at] and not self.plays(node, channel, part) for at, part in enumerate(parts)):
                    continue
                pairs = zip(*np.broadcast_arrays(rows, said)) if channel == "rotate" else ()  # one turn may be told by other angles
                if channel != "rotate" or any(ptk.Quaternion.turning_axes(node.order, pair, np.radians(within)) for pair in pairs):
                    out.add(node.id)
        return out

    def torn(self) -> Set[str]:
        """The ids of the records that give one or two of a node's three turns alone, where
        the node's limits hold its turn here otherwise than Maya's do (``MaStating.limits_alike``): the file says the
        others by where the node stands, and those are the angles of no turn but with the third of the same three."""
        out, turns = set(), tuple(f".rotate.{axis}" for axis in "xyz")
        nodes = {node.id: node for node in self.stating.nodes.values() if any(node.id + turn in self._plays for turn in turns)}
        limited = {node_id for node_id, node in nodes.items() if node.owner is not None and any(path == "rotation_euler" for path, _index in RigUtils.limits_of(node.owner)) and not self.stating.limits_alike(node.owner)}
        for record in self._graph.records if limited else ():
            plays = ptk.RigGraph(records=[record]).plays()
            out.update(record.id for node_id in limited if 0 < sum(node_id + turn in plays for turn in turns) < 3)
        return out

    def unplayed(self, built: Collection[str], asked: Optional[Collection[str]] = None) -> Set[str]:
        """What a rig of which the records *built* stayed leaves unplayed: the others that something
        was not played for, and the nodes that take another size or shear as the scene plays where nothing
        of the file gives them one (an IK that stretches its bones, which no solver of Maya's does):
        their places and turns the build is checked by, their sizes not. Of the records *asked* for
        alone, and what those set, where given: no other was built."""
        out = self._spared.difference(built)
        if asked is not None:
            out &= set(asked)
            set_by = {node_id for record in self._graph.records if record.id in asked for node_id in (*record.target_ids(), *record.stood_ids())}
        for node, made in self.stating.made.items():
            if node.world is None or asked is not None and node.id not in set_by or not self.tells(node):
                continue
            for (channel, _short, _curve, parts, _rest), rows, held in list(zip(self.stating.CHANNELS, node.place, self.stating.nearness(node)))[2:]:
                moving = np.ptp(rows, axis=0) > held
                if any(moving[at] and self.plays(node, channel, part) and not {channel, channel + part} & set(made.sources) for at, part in enumerate(parts)):
                    out.add(node.id)
        return out
