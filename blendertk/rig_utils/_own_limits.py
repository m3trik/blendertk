# !/usr/bin/python
# coding=utf-8
"""What limits of an owner's own channels make of them, here and in Maya (:class:`OwnLimits`)."""

import functools
import math
from typing import Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.rig_utils._rig_utils import RigUtils

Ends = Tuple[Optional[float], Optional[float]]
#: What one limit of a turn, or one of all else, is told to hold: ``{an axis: its ends}``.
Part = Mapping[int, Ends]


class _Take:
    """What one take plays of an owner: the frames it is looked at, its curves by their channels, a
    ``KeyCurve`` for each that several play together (*sums*), which no curve of its own can hold, and what
    holds its channels within limits there (*ends*)."""

    def __init__(self, frames: Iterable[float], curves: Iterable[Any], sums: Optional[Mapping[Tuple[str, int], Any]] = None, ends: Optional[Mapping[Tuple[str, int], Tuple[Any, Any]]] = None):
        self.frames, self.sums = list(frames), dict(sums or {})
        self.curves = {**{(curve.data_path, curve.array_index): curve for curve in curves if not curve.mute}, **self.sums}
        #: ``{the data path of a setting of the limits that plays: what it holds, a row a frame}``.
        self.settings: Dict[str, Any] = {}
        #: ``{(path, index): (least, most)}``, each an array, a row a frame, where a limit plays: past any
        #: number where it is out of force.
        self.ends: Dict[Tuple[str, int], Tuple[Any, Any]] = dict(ends or {})
        self._read: Dict[Any, Any] = {}

    def plays(self, channel: Tuple[str, int]) -> bool:
        return bool(self.frames) and channel in self.curves

    def rows(self, channel: Tuple[str, int], now: Any = 0.0) -> Any:
        """What *channel* holds at each frame, one where none is looked at: *now* where no curve plays it."""
        if not self.plays(channel):
            return np.full(len(self.frames) or 1, float(now), "f8")
        if channel not in self._read:
            self._read[channel] = np.array([self.curves[channel].evaluate(frame) for frame in self.frames], "f8")
        return self._read[channel]

    def reach(self, channel: Tuple[str, int]) -> Tuple[float, float]:
        """``(the least, the most)`` the curve of *channel* gives at any time, between two frames and past its
        keys too (``KeyCurve.reach``)."""
        if ("reach", channel) not in self._read:
            curve, seen = self.curves[channel], self.rows(channel).tolist()
            told = curve if channel in self.sums else next(iter(Fcurves.get_key_curves([curve])), None)
            seen += told.reach() if told is not None else ()
            self._read["reach", channel] = min(seen), max(seen)
        return self._read["reach", channel]


class OwnLimits:
    """How an object's or a pose bone's own limits hold its channels as they play, and what holds them here
    as Maya does.

    Maya holds each channel as it is set. Blender's limit reads what it holds off a matrix (measured in
    5.1): a turn by the angles nearest none that make it, each folded about the middle of its limits, then
    held to the nearer end (and one of an owner with a size below none by other angles still: it stands
    turned, and mirrored no more); a size without its sign, which it keeps. So **a curve holds what plays,
    and the limit a hand** (:meth:`settle`): where the limit alone would hold what plays to another side,
    its curves hold themselves within the same ends, their keys as they are, and the limit reads what it
    leaves alone. All of it is told by numbers, the same at every frame the scene stands at. Of a limit
    that plays no curve tells more than the widest it ever is (:meth:`widest`): where that and no limit of
    Blender's holds a channel as Maya does, nothing here does (:attr:`past`), and its keys play as they are.

    Parameters:
        owner: The object, or the pose bone.
        takes: ``(the frames to look at, the curves that play)`` of each take; where several play a channel
            together, ``{(its data path, index): what they come to}`` (a ``KeyCurve``); and of those to be
            held by no limit yet the ends that play in it (``{(path, index): (least, most)}``, a row a frame,
            past any number where one is out of force). None: it is looked at as it stands.
        sides: ``{(path, index): (least, most)}`` its channels are to be held within, by no limit yet, one
            that plays as it stands; None: what holds them now (``RigUtils.limits_of``).
        order: The order such a limit reads a turn in, as Blender spells it.
        turned: Whether a channel, by its path and index, runs the other way than the file's: its most is
            Maya's least, which holds it first. None: as those that hold it now have it (``RigUtils.most_first``).
    """

    #: How near, in radians or a share of a size, two holds are one: Blender's are single precision.
    NEAR = 1e-4
    #: The channels that turn an owner by other numbers than its angles.
    TURNS = ("rotation_quaternion", "rotation_axis_angle")
    #: What the modifier by which a curve holds itself within its channel's limits is called: by it a save
    #: knows it from a person's own, says the keys as they are set, and the limits by the owner's.
    HELD = "Channel Limits"

    def __init__(self, owner: Any, takes: Iterable[Tuple[Any, ...]] = (), sides: Optional[Mapping[Tuple[str, int], Ends]] = None, order: str = "AUTO", turned: Optional[Callable[[str, int], bool]] = None):
        self.owner, self._planned, self._told_order, self._turned = owner, sides is not None, order, functools.lru_cache(None)(turned or functools.partial(RigUtils.most_first, owner))
        self._takes = [_Take(*take) for take in takes] or [_Take((), ())]
        self._limits = [] if self._planned else [con for con in owner.constraints if RigUtils.is_own_limit(owner, con)]
        self._sides = dict(RigUtils.limits_of(owner, among=self._limits) if sides is None else sides)
        self._plays: Dict[str, Tuple[Any, str]] = {}
        self.led: List[str] = []
        #: The channels planned for an end of which plays.
        self._moving = {channel for take in self._takes for channel in take.ends}
        for take in self._takes if self._planned else ():
            take.ends = {**self._sides, **take.ends}
        #: The axes whose size is held below none (``RigUtils.size_side``).
        self.below: Set[int] = set(self._below())
        #: The channels planned for no limit here holds anything of (:meth:`_holds`); one that plays may yet.
        self._idle = {channel for channel in self._sides if self._planned and channel not in self._moving and not self._holds(*channel)}
        #: The curves :meth:`settle` had hold themselves, and the channels it left past their limits, for
        #: neither a limit here nor a curve of their own holds them.
        self.held: List[Any] = []
        self.past: List[Tuple[str, int]] = []
        anim = getattr(owner.id_data, "animation_data", None)
        self._driven = {(curve.data_path, curve.array_index) for curve in (anim.drivers if anim is not None and (self._sides or self._limits) else ()) if not curve.mute}
        #: ``{the data path of a setting of the limits that plays: (its limit, its name)}``, and those of them a
        #: driver plays that :meth:`read_driven` did not read yet.
        bounds = {f"{con.path_from_id()}.{name}": (con, name) for con in self._limits for name in sorted(RigUtils.BOUNDS) if hasattr(con, name)}
        self._plays = {path: held for path, held in bounds.items() if (path, 0) in self._driven or any(take.plays((path, 0)) for take in self._takes)}
        self.led = [path for path in self._plays if (path, 0) in self._driven]
        for take in self._takes if not self._planned else ():
            take.settings = {path: take.rows((path, 0), getattr(*held)) for path, held in self._plays.items()}
            self._tell_ends(take)

    def _below(self) -> Iterator[int]:
        """The axes the owner's size is held below none along, as what plays it has them."""
        sized = {index: self.widest(path, index) if (path, index) in self._moving else ends for (path, index), ends in self._sides.items() if path == "scale"}
        if sized or any(con.type == RigUtils.LIMITS["scale"] for con in self._limits):
            whole = self.owner.path_from_id("scale")
            for index in range(3):
                played = [size for take in self._takes if take.plays((whole, index)) for size in take.rows((whole, index)).tolist()]
                if RigUtils.size_side(self.owner, index, sized.get(index, (None, None)), played if self._planned else None) < 0.0:
                    yield index

    def _tell_ends(self, take: _Take) -> None:
        """What holds the owner's channels within limits in *take* (``_Take.ends``), as its settings play there."""
        take.ends = self._ends_of(take, self._limits) if self._plays else self._sides

    def _ends_of(self, take: _Take, limits: Sequence[Any]) -> Dict[Tuple[str, int], Tuple[Any, Any]]:
        """``{(path, index): (least, most)}`` that *limits*, some of the owner's, hold its channels within, a row a frame of *take*."""
        paths = {con.name: con.path_from_id() for con in limits}

        def read(row: int, con: Any, name: str) -> Any:
            rows = take.settings.get(f"{paths[con.name]}.{name}")
            return getattr(con, name) if rows is None else rows[row] > 0.5 if name.startswith("use_") else rows[row]

        said = [RigUtils.limits_of(self.owner, functools.partial(read, row), limits, self.below) for row in range(len(take.frames) or 1)]
        whole = [[-math.inf, math.inf]]
        ends = {at: np.array([whole[0] if at not in held else [end if side is None else side for side, end in zip(held[at], whole[0])] for held in said], "f8") for at in dict.fromkeys(at for held in said for at in held)}
        return {at: (rows[:, 0], rows[:, 1]) for at, rows in ends.items()}

    @classmethod
    def read_driven(cls, limits: Iterable["OwnLimits"]) -> None:
        """Read off the scene what drivers set of each of *limits*, but of a place's that cannot cross, which is
        held alike whatever it is: no curve says it. Each frame is gone to once for them all, by what drives
        them alone (``CoreUtils.scene_apart``)."""
        unread = [(held, take) for held in limits if held._kinds(held.led) - (set() if held._two_ended("location") else {"location"}) for take in held._takes]
        frames = sorted({frame for _held, take in unread for frame in take.frames})
        rows: Dict[float, Dict[Tuple[int, str], float]] = {}
        if frames:
            with CoreUtils.scene_apart([held.owner.id_data for held, _take in unread]) as scene, CoreUtils.preserved_frame(scene):
                play = CoreUtils.frame_player(scene)
                for frame in frames:
                    play(math.floor(frame), subframe=frame - math.floor(frame))
                    shown = {held: held.owner.id_data.evaluated_get(scene.view_layers[0].depsgraph) for held, _take in unread}
                    rows[frame] = {(id(held), path): float(shown[held].path_resolve(path)) for held, _take in unread for path in held.led}
        for held, take in unread:
            take.settings.update((path, [rows[frame][id(held), path] for frame in take.frames]) for path in held.led if take.frames)
            held._tell_ends(take)
        for held, _take in unread:
            held.led = []

    def _kinds(self, settings: Collection[str]) -> Set[str]:
        """The paths of the owner's channels that the limits of *settings*, some of those that play, hold, now or not."""
        kinds = {self._plays[path][0].type for path in settings if path in self._plays}
        return {path for path, kind in RigUtils.LIMITS.items() if kind in kinds}

    @classmethod
    def held_by(cls, curve: Any) -> Optional[Ends]:
        """``(least, most)`` *curve* holds itself within for its channel's limits (:meth:`settle`), ``None``
        where it does not: a hold of a person's is none."""
        held = Fcurves.held_between(curve)
        return held[1:] if held is not None and held[0].name.startswith(cls.HELD) else None

    def alike(self) -> bool:
        """Whether both apps' limits leave the owner as it is in the other, at every frame looked at. False too
        where strips play what a limit holds: no curve says what they come to."""
        paths = {*self._kinds(self._plays), *(path for path, _index in self._sides)}
        anim = getattr(self.owner.id_data, "animation_data", None)
        if paths - {"location"} and anim is not None and anim.use_nla:  # a place is the one its channels hold
            whole = {self.owner.path_from_id(name) for path in paths - {"location"} for name in (path, *(self.TURNS if path == "rotation_euler" else ()))}
            if any(curve.data_path in whole for _strip, curve in CoreUtils._nla_fcurves(self.owner.id_data) if not curve.mute):
                return False
        self.read_driven([self])
        return all(self._alike(path, take) for path in sorted(paths) for take in self._takes)

    @classmethod
    def free(cls, owner: Any, limit: str = "", curves: Iterable[Any] = ()) -> None:
        """Take back what :meth:`settle` held *owner* with: the constraint called *limit*, and the hold of
        each of *curves*, before something else plays it."""
        con = owner.constraints.get(limit) if limit else None
        if con is not None:
            RigUtils.unlimit(owner, con)
        for curve in curves:
            while cls.held_by(curve) is not None:
                curve.modifiers.remove(Fcurves.held_between(curve)[0])

    def settle(self, path: str, unlike: bool = False) -> Set[int]:
        """Have what plays the owner's *path* channels, and a hand, held within the limits these were made
        for, as Maya holds them (what an earlier one did is taken back first: :meth:`free`). All is decided by
        numbers first, and what holds it is the first of these that does as Maya's:

        1. The limit (``RigUtils.limit``), or the two (:meth:`_ways`), of each channel it can hold: a hand can
           move it, and see it.
        2. That limit, over the curves that go past it, in a take it holds otherwise by itself: each holds
           itself within the widest the limits are (:attr:`HELD`), its keys as they are.
        3. Those curves by themselves.
        4. Nothing (:attr:`past`): what several curves play together no one of them can hold, nor any a limit
           that is wider at another time.

        Parameters:
            unlike: Whether two ends of a turn are put in force apart.

        Returns:
            The channels no limit is made for: all of them where it would move what plays, else those it holds
            nothing of (:meth:`_holds`).
        """
        sides = {index: ends for (held, index), ends in self._sides.items() if held == path}
        idle = {index for index in sides if (path, index) in self._idle}
        kept = {index: ends for index, ends in sides.items() if index not in idle}

        def made(way: Sequence[Part], held: bool) -> Optional[List[_Take]]:
            """The takes *way* does not hold alone; None where it does not hold them, or, *held*, those so."""
            apart = [take for take in self._takes if not self._alike(path, take, way)]
            return apart if not apart or held and all(self._alike(path, take, way, held=True) for take in apart) else None

        ways = self._ways(path, kept, unlike) if kept else []
        found = next(((way, apart) for held in (False, True) for way in ways for apart in (made(way, held),) if apart is not None), None)
        left, past = set(sides) if found is None else idle, set()
        for take in self._takes:
            unheld = left.intersection(self._unheld(path, take)) if left else ()
            past.update(unheld)
            for index, channel, ends in self._sided(path, take):
                told = take in found[1] if index not in left else index not in unheld
                if told and channel not in take.sums and self._leaves(take.reach(channel), ends):
                    Fcurves.hold_between(take.curves[channel], *ends, name=self.HELD)
                    self.held.append(take.curves[channel])
        self.past += [(path, index) for index in sorted(past)]
        for part in found[0] if found is not None else ():
            RigUtils.limit(self.owner, path, part, self._told_order, self.below)
        return left

    def _ways(self, path: str, sides: Part, unlike: bool) -> List[List[Part]]:
        """Each way Blender's limits can hold the owner's *path* channels within *sides*, the first that does
        to be taken: one; or one for Maya's least and one for its most after it, as Maya takes them. Those
        alone hold ends of a turn that are put in force *unlike*, and (plain ones) ends that
        play a turn within a half one either way, however far past them; and ends that cross of an axis one
        limit would hold the other way round: one of a turn holds them to its least, one of all else to its most."""
        parts: Tuple[Dict[int, Ends], Dict[int, Ends]] = {}, {}
        for index, (low, high) in sides.items():
            low, high = ({index: (low, None)} if low is not None else {}), ({index: (None, high)} if high is not None else {})
            for part, held in zip(parts, (high, low) if self._crosses(path, index) and self._turned(path, index) else (low, high)):
                part.update(held)
        two, crossed = [part for part in parts if part], [index for index in sides if self._crosses(path, index)]
        if path != "rotation_euler":  # one holds what it is told is the least first
            return [two if any(self._turned(path, index) != (path == "scale" and index in self.below) for index in crossed) else [sides]]
        if unlike and any(None not in ends for ends in sides.values()):
            return [two]
        if crossed:
            return [[sides], two] if all(self._turned(path, index) for index in crossed) else [two]
        return [[sides], two] if len(two) > 1 and any((path, index) in self._moving for index in sides) else [[sides]]

    def crossed(self) -> Dict[Tuple[str, int], bool]:
        """``{(path, index): whether it is held to its most first}`` of each channel whose ends cross as they play."""
        return {channel: self._turned(*channel) for channel in dict.fromkeys(at for take in self._takes for at in take.ends) if self._crosses(*channel)}

    def ends_at(self, path: str, index: int, times: Sequence[float]) -> Tuple[Any, Any]:
        """``(least, most)`` that hold the owner's *path* channel *index* at each of *times* in its first take, a row
        each where they play: past any number where one is out of force."""
        take = self._takes[0]
        return tuple(np.interp(times, take.frames, side) if isinstance(side, np.ndarray) and len(take.frames) else side for side in take.ends.get((path, index), (None, None)))

    def _two_ended(self, path: str) -> bool:
        """Whether one of the owner's *path* channels is held at both its ends, now or as they play."""
        return any(None not in [RigUtils.limit_setting(self.owner, path, index, end) for end in (0, 1)] for index in range(3))

    def _crosses(self, path: str, index: int) -> bool:
        """Whether the least the owner's *path* channel *index* may be is ever more than its most."""
        held = [take.ends[path, index] for take in self._takes if (path, index) in take.ends]
        return any(least is not None and most is not None and bool(np.any(np.subtract(least, most) > self.NEAR)) for least, most in held)

    def _unheld(self, path: str, take: _Take) -> List[int]:
        """The *path* channels of the owner that what plays them in *take* leaves otherwise than Maya's limits do,
        each curve that can within the widest of those by itself, and no limit of Blender's over it."""
        rows, held = (self._turns(self._order(), take, flag)[0] if path == "rotation_euler" else self._rows(path, take, flag) for flag in (False, True))
        with np.errstate(invalid="ignore"):  # one that goes on without end, both ways alike
            return np.flatnonzero((np.abs(held - self._held(path, rows, take)) > self.NEAR).any(axis=0)).tolist()

    def widest(self, path: str, index: int) -> Ends:
        """``(least, most)`` the limits ever let the owner's *path* channel *index* be, ``None`` an end that
        is out of force at some time, or that no curve tells, a driver's; no end where they always cross."""
        told = [take.ends[path, index] for take in self._takes if (path, index) in take.ends]
        rigs = {at for at in self.led if at in self._plays}
        led = {at[:3] for con, name in map(self._plays.get, rigs) for at in RigUtils.limit_ends(self.owner, con, name)}
        out = []
        for end, pick in enumerate((np.min, np.max)):
            sides = [ends[end] for ends in told]
            most = None if not sides or any(side is None for side in sides) or (path, index, end) in led else float(pick([pick(side) for side in sides]))
            out.append(most if most is not None and math.isfinite(most) else None)
        return tuple(out) if None in out or out[0] <= out[1] else (None, None)

    # ------------------------------------------------------------------ what is held
    def _holds(self, path: str, index: int) -> bool:
        """Whether a limit of Blender's holds the *path* channel *index* within its limits at all: no turn
        within ends a whole turn apart (``RigUtils.turn_held``), and no size but on its side of none."""
        least, most = ends = self._sides[path, index]
        if path == "rotation_euler":
            return RigUtils.turn_held(*RigUtils.turn_ends({index: ends})[0][index], None in ends)
        if path == "scale":
            least, most = RigUtils.signed_as(-1.0 if index in self.below else 1.0, ends)
            return most >= 0.0 if most is not None else least > 0.0
        return True

    def _sided(self, path: str, take: _Take) -> Iterator[Tuple[int, Tuple[str, int], Ends]]:
        """``(its index, its channel of *take*'s, the widest its limits are)`` of each *path* channel that a curve plays there."""
        whole = self.owner.path_from_id(path)
        for held, index in take.ends:
            if held == path and take.plays((whole, index)):
                yield index, (whole, index), self.widest(path, index) if self._plays or (path, index) in self._moving else take.ends[path, index]

    @classmethod
    def _leaves(cls, reach: Tuple[float, float], ends: Ends) -> bool:
        """Whether what goes as far as *reach* goes past *ends*."""
        return ends[0] is not None and reach[0] < ends[0] - cls.NEAR or ends[1] is not None and reach[1] > ends[1] + cls.NEAR

    def _unseen(self, path: str, take: _Take) -> Iterator[Tuple[int, float]]:
        """``(index, value)`` of each end past its limits to which a curve of the owner's *path* channels goes at
        no frame looked at: between two of them, or some time past its keys, however far off."""
        for index, channel, ends in self._sided(path, take):
            seen, reach = take.rows(channel), take.reach(channel)
            for value, last in ((reach[0], seen.min()), (reach[1], seen.max())):
                if abs(value - last) > self.NEAR and self._leaves((value, value), ends):
                    yield index, value

    @staticmethod
    def clipped(rows: Any, least: Any, most: Any, turned: bool = False) -> Any:
        """*rows* held to *least*, then to *most*, ``None`` where that way has no end; *turned*: to that first."""
        least, most = -math.inf if least is None else least, math.inf if most is None else most
        return np.maximum(np.minimum(rows, most), least) if turned else np.minimum(np.maximum(rows, least), most)

    def _turned_round(self, path: str, index: int) -> bool:
        """Whether Maya holds the owner's *path* channel *index* to its most first, and that is another place."""
        return self._crosses(path, index) and self._turned(path, index)

    def _within(self, take: _Take, path: str, index: int, count: int) -> Tuple[Any, Any]:
        """``(least, most)`` that hold the *path* channel *index* in *take*, of *count* rows (:meth:`_rows`): of those
        past its frames, the widest they are."""
        ends = take.ends[path, index]
        more = count - (len(take.frames) or 1)
        if not more or not any(isinstance(end, np.ndarray) for end in ends):
            return ends
        wide = [(-math.inf, math.inf)[end] if side is None else side for end, side in enumerate(self.widest(path, index))]
        return tuple(end if end is None else np.concatenate((np.broadcast_to(end, count - more), np.full(more, wide[at]))) for at, end in enumerate(ends))

    def _held(self, path: str, rows: Any, take: _Take) -> Any:
        """*rows* of the owner's *path* channels in *take* as Maya holds them: each within its limits."""
        out = rows.copy()
        for held, index in take.ends:
            if held == path:
                out[:, index] = self.clipped(out[:, index], *self._within(take, path, index, len(out)), self._turned_round(path, index))
        return out

    def _rows(self, path: str, take: _Take, held: bool = False) -> Any:
        """What the owner's *path* channels hold, a row a frame, and one more where they are planned for each
        end none shows (:meth:`_unseen`), the others as at the first; with *held*, each curve that can
        within its limits by itself. One a driver plays is read as none (a size: whole), for no curve says how far
        it goes."""
        whole, out, more = self.owner.path_from_id(path), [], list(self._unseen(path, take)) if self._planned else []
        ends = {index: ends for index, channel, ends in self._sided(path, take) if channel not in take.sums} if held else {}
        for index, now in enumerate(getattr(self.owner, path)):
            rows = take.rows((whole, index), float(path == "scale") if (whole, index) in self._driven else now)
            rows = np.concatenate((rows, [value if at == index else rows[0] for at, value in more]))
            out.append(self.clipped(rows, *ends.get(index, (None, None))))
        return np.array(out).T

    # ------------------------------------------------------------------ what Blender's makes of it
    def _alike(self, path: str, take: _Take, way: Optional[Sequence[Part]] = None, held: bool = False) -> bool:
        """Whether Blender's limits of the owner's *path* channels, those it has or that *way* of them, leave them
        as Maya holds them, at every frame of *take*; with *held*, were its curves held within the limits by themselves."""
        if path == "rotation_euler":
            return self._turns_alike(take, way, held)
        rows = self._rows(path, take, held)
        return bool(np.abs(self._plain(path, rows, take, way) - self._held(path, rows, take)).max() <= self.NEAR)

    def _plain(self, path: str, rows: Any, take: _Take, way: Optional[Sequence[Part]]) -> Any:
        """What Blender's limits, those it has or that *way* of them, make of *rows* of the owner's places or
        sizes, one after the other: each its least first, then its most; of a size how far off none it is, on
        the side its limits (``RigUtils.limits_of``) are told for: with the sign it has by then, and one of
        none left there."""
        sized, out = path == "scale", rows.copy()
        told = [{(path, index): [side if side is None else played for side, played in zip(ends, self._within(take, path, index, len(rows)))] for index, ends in part.items()} for part in way or ()]
        for part in told if way is not None else [self._ends_of(take, [con]) for con in self._limits if con.type == RigUtils.LIMITS[path]]:
            for (_path, index), ends in part.items():
                side = RigUtils.signed_as(-1.0 if sized and index in self.below else 1.0, ends)
                out[:, index] = np.sign(out[:, index]) * self.clipped(np.abs(out[:, index]), *side) if sized else self.clipped(out[:, index], *side)
        return out

    def _turns_alike(self, take: _Take, way: Optional[Sequence[Part]], held: bool) -> bool:
        """Whether no turn is held to another side, and none is of an owner with a size below none."""
        from mathutils import Euler

        delta = np.ones(3) if getattr(self.owner, "bone", None) is not None else np.array(self.owner.delta_scale)
        if (self._held("scale", self._rows("scale", take), take) * delta < 0.0).any():
            return False
        order = self._order()
        told, ours = self._turns(order, take, held)
        if not np.isfinite(told).all():  # one that turns on without end is past half a turn some time
            return False
        theirs = self._held("rotation_euler", told, take)
        for folds, plain in self._folds(take, way, len(ours)):
            ours = self._nearest(ours, order)
            for index, least, most, on in folds:
                ours[:, index] = np.where(on, self._folded(ours[:, index], least, most, plain), ours[:, index])
        apart = np.abs((ours - theirs + math.pi) % (2.0 * math.pi) - math.pi).max(axis=1) > self.NEAR
        # Other angles may be the same turn.
        return all(np.abs(np.subtract(*(Euler(rows[at], order).to_matrix() for rows in (ours, theirs)))).max() <= self.NEAR for at in np.flatnonzero(apart))

    @staticmethod
    def _nearest(rows: Any, order: str) -> Any:
        """The angles *rows* in *order* as a limit reads them off the turn they make: those nearest none."""
        from mathutils import Euler

        out = rows.copy()
        for at in np.flatnonzero((np.abs(rows) > math.pi / 2.0).any(axis=1) & np.isfinite(rows).all(axis=1)):  # any less are the nearest there are
            out[at] = Euler(rows[at], order).to_matrix().to_euler(order)
        return out

    def _order(self) -> str:
        """The order the limit of the owner's turn reads it in."""
        own = self.owner.rotation_mode if len(self.owner.rotation_mode) == 3 else "XYZ"
        return RigUtils.limit_order(self.owner) if not self._planned else own if self._told_order == "AUTO" else self._told_order

    def _folds(self, take: _Take, way: Optional[Sequence[Part]], count: int) -> Iterator[Tuple[List[Tuple[int, Any, Any, Any]], bool]]:
        """``([(axis, least, most, whether in force)], whether plainly)`` of each hold of the owner's turn in *take*,
        one after the other (``RigUtils.turn_ends``), a row for each of *count* where it plays: *way*, or those it has."""
        for part in way or ():
            ends, plain = RigUtils.turn_ends(part)
            folds = []
            for index, held in ends.items():
                played, on = (self._within(take, "rotation_euler", index, count) if ("rotation_euler", index) in self._moving else held), True
                if played is not held:  # of one that is out of force, its other end is too (:meth:`_ways`)
                    played = [side if part[index][end] is not None and side is not None else held[end] for end, side in enumerate(played)]
                    on = np.isfinite(played[0]) & np.isfinite(played[1])
                    played = [np.where(on, side, still) for side, still in zip(played, held)]
                folds.append((index, *played, on))
            yield folds, plain
        for con in self._limits:
            folds = []
            for index, axis in enumerate("xyz") if con.type == RigUtils.LIMITS["rotation_euler"] else ():
                on, least, most = (np.array(take.settings.get(f"{con.path_from_id()}.{name}", float(getattr(con, name)))) for name in (f"use_limit_{axis}", f"min_{axis}", f"max_{axis}"))
                if (on > 0.5).any():
                    folds.append((index, least, most, on > 0.5))
            if folds:
                yield folds, con.use_legacy_behavior

    def _turns(self, order: str, take: _Take, held: bool) -> Tuple[Any, Any]:
        """``(the angles of the owner's turns as a file of Maya's tells them, those Blender's limit
        reads)``, a row a frame, in *order*: a quaternion's, there, go on from one to the next."""
        from mathutils import Quaternion

        mode = self.owner.rotation_mode
        if len(mode) == 3:
            told = self._rows("rotation_euler", take, held)
            return told, self._nearest(told, order)
        turns = [Quaternion(row) if mode == "QUATERNION" else Quaternion(row[1:], row[0]) for row in self._rows("rotation_quaternion" if mode == "QUATERNION" else "rotation_axis_angle", take)]
        turns = [turn.normalized().to_matrix() for turn in turns]
        told = [turns[0].to_euler(order)]
        for turn in turns[1:]:
            told.append(turn.to_euler(order, told[-1]))
        return np.array(told, "f8"), np.array([turn.to_euler(order) for turn in turns], "f8")

    @staticmethod
    def _folded(angles: Any, least: Any, most: Any, plain: bool) -> Any:
        """*angles* as a Limit Rotation holds them within *least* and *most*, a number each or a row a frame;
        *plain*: by its *Legacy Behavior*, which folds none."""
        half = (np.asarray(most) - least) / 2.0
        if plain:
            return np.where(half <= 0.0, least, np.clip(angles, least, np.maximum(least, most)))
        off = (angles - least - half + math.pi) % (2.0 * math.pi) - math.pi
        held = np.where(np.abs(off) <= half, angles, least + half + np.copysign(half, off))
        return np.where(half <= 0.0, least, np.where(half >= math.pi, angles, held))


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
