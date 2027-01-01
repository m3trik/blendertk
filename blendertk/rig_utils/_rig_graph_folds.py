# !/usr/bin/python
# coding=utf-8
"""An IK chain that bends as Maya's does, whatever Blender's own solver would make of it (schema 15.45).

Maya folds a chain from the angles its joints prefer, by nothing but how far its goal stands
(``ptk.MaIk``): each joint past the first turns by that distance alone, and the first aims the
fold at the goal, its bend toward the pole. Blender's solver starts from where a chain's bones
stand by all else that holds them, turns the whole of it to the goal and the pole, then bends
it only as far as the goal is still off: three joints or more, limits, or axes that stand off the
bend, come out another way. And any chain, two plain bones too, it leaves 0.002 radians short of
straight, for each step goes half of what is left and one of a thousandth is its last: the elbow of
a limb of 50 cm stood 0.7 mm off the line while it was pulled straight, and one that stretches after
its goal is pulled straight as it plays. So the chain keeps Blender's own IK, and each bone
past the first is stood at the fold before it solves: the goal is met, the bend is Maya's, and
the goal and the pole are what a person moves. (It is cheaper too: the solver then has nothing to
bend, a third of the time a frame.) A chain of plain bones that was made in Blender is left to its solver
(:meth:`IkFold.plain`): what bent it before bends it again.

- Each bone past the first holds one Transformation, which turns it as far as a hidden empty
  stands from the middle of the world, which hangs in nothing (:attr:`IkFold.KIND`): that one's place is driven, an angle
  an axis, through a curve each. No driver is on the bone, or on what holds it: one there that reads
  how long the bone is would wait on itself, a loop to Blender.
- The curves read one number, a property (:attr:`IkFold.REACH`) of an empty of the chain's own: how far
  the goal is, of how long the chain is. How long each of its bones is, by the size and the place
  each has of its own, is a property beside that, whether a thing plays those or none: a person
  sizes and moves any bone by hand.
- What the chain takes for its pole is a helper that looks down the line to the goal, its side at the
  pole, a twist turning it about that line. The pole angle is one number, of the side the chain bends
  *about* (:meth:`IkFold.beside`): Blender has one of the first bone's own sides look at the pole, and that
  which bends toward it turns over as the bone leans back from a goal nearer than the next bone is long.

A chain of one bone whose plane its goal's own turn holds (Maya's single chain handle: a foot's
ball, its toe) has no bend to solve: it takes that turn, then goes the shortest way from there to
the goal. A Copy Rotation of a helper on the goal and a Damped Track say just that, exact and
with no solver (:meth:`IkFold.lone`). Blender's IK after that copy was up to 2 degrees off near the
bone. Of a longer chain the last bone takes the turn, bent as far as its goal's distance says: a
helper where the chain starts goes that way, and the chain's pole is at its side (:meth:`IkFold.rolled`).

The other way, a chain Blender's own solver bends says that bend with it (``IkReach``, schema
15.64): it too goes by the goal's distance alone.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import itertools
import math
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_graph_laid import _RigGraphLaidInternal
from blendertk.rig_utils._rig_utils import RigUtils


class FoldKey(NamedTuple):
    """A key of one of a fold's curves: how far its handle on either side stands from it (along,
    up), and whether it holds its value to the next."""

    place: float
    value: float
    before: Tuple[float, float] = (0.0, 0.0)
    after: Tuple[float, float] = (0.0, 0.0)
    holds: bool = False


class ChainLengths(NamedTuple):
    """How long the bones of a chain are: each as it plays, a text and the variables that reads,
    ``{name: (object, path)}``; and each as it stands now, of its rest."""

    told: Sequence[Tuple[str, Mapping[str, Tuple[Any, str]]]]
    now: Sequence[float]


class IkFold:
    """How the bones of a chain turn as its goal comes nearer, worked out as Maya's solver
    folds it."""

    #: How far (radians) a curve may leave the fold between two of its keys, and the least of
    #: the whole it is told by, where a joint meets its limit.
    NEAR, TIGHT = 1e-4, 1e-4
    #: How far (radians) a curve may go and be one number: what a file rounds its angles by.
    STILL = 1e-5
    #: How near two keys may stand, of the whole; a curve that jumps is held for two of those.
    APART = 1e-5
    #: What its curves read from one end to the other. Blender makes one of two keys that stand within a
    #: hundredth, and keeps a handle a thousandth off its key (measured in 5.1): next to nothing of this.
    SPAN = 2.0**16
    #: What its keys and their handles stand on along that, the finest on which single precision
    #: holds twice the whole, the most Blender adds up of them: keys at every third step leave none
    #: of a cube in how far along a curve goes from one to the next, a square at most
    #: (:meth:`write`), as Blender works it out too. Of the least trace of one, or a square that
    #: ends a step short, it reads 0 right beside a key (measured in Blender 5.1).
    STEP = SPAN / 2.0**23
    #: The least share of its length a chain is folded to.
    LEAST = 1e-3
    #: How near its whole length its goal stands and the chain runs straight, of the two squared: what
    #: single precision leaves of how far that is. A chain that stretches after its goal is as long as
    #: that, and by the last digit of it a limb of half a meter would bend 0.2 mm.
    STRAIGHT = 1e-6
    #: What a bone's rest holds of a file's own numbers, a share of the greatest: two joints that
    #: stand so near as far off the line of a chain at rest do, and what is less of an axis is none.
    HELD = 1e-5
    #: The longest text Blender keeps of a driver's.
    TEXT = 255
    #: The settings of a Transformation that turns its owner by its least angles alone, over a range of nothing.
    TURN = {"map_to": "ROTATION", "to_euler_order": "XYZ", "use_motion_extrapolate": False}
    #: The tag (``obj["rig_graph"]``) of the empty that stands as far along each axis as a fold turns a
    #: bone about it, a radian a unit, the property of it that links the goal the fold is for, and the
    #: settings of the Transformation that turns the bone so.
    KIND, GOAL = _RigGraphLaidInternal.FOLD, "goal"
    STANDS = {
        **{"map_from": "LOCATION", "map_to": "ROTATION", "to_euler_order": "XYZ", "mix_mode_rot": "REPLACE", "use_motion_extrapolate": True},
        **{"owner_space": "LOCAL", "target_space": "LOCAL"},
        **{f"{end}_max_{axis}{rot}": 1.0 for end, rot in (("from", ""), ("to", "_rot")) for axis in "xyz"},
    }
    #: The property that the curves of a chain read, and with the place of a bone after it, how long that one
    #: is. They are on an empty that nothing moves or measures from: Blender has a driver wait for the
    #: place of no object it is on, and one that moves an object by a driven property of that same object
    #: played the frame before now and then (measured in 5.1: one time in 150, of many threads).
    REACH = "fold"
    #: The constraints that stand a bone in a place, whatever else they give it: what holds
    #: the first bone of a chain, and with it all that is measured from where the chain starts.
    PLACING = ("COPY_LOCATION", "CHILD_OF", "COPY_TRANSFORMS")

    def __init__(
        self,
        rests: Sequence[Any],
        runs: Sequence[Sequence[float]],
        turns: Sequence[Callable[[Sequence[float]], Any]],
        prefers: Sequence[Sequence[float]],
        limits: Sequence[Optional[Sequence[Optional[Sequence[Optional[float]]]]]],
        scale: float = 1.0,
    ) -> None:
        """
        Parameters:
            rests: Each bone's axes at rest, in its armature's space (3x3, a column an axis).
            runs: Where the next bone starts, or the chain ends, from each, in its own axes.
            turns: ``turns[i](angles)``: how joint *i* at *angles* (radians) turns its bone off
                its rest, in the bone's own axes (3x3).
            prefers: The angles each joint starts from.
            limits: The least and most of each angle, None where there is none.
            scale: How many times its longest bone its solver tells how far by (``MaIk.scale``).
        """
        self._between = [self.exactly(np.asarray(a).T @ np.asarray(b)) for a, b in zip([np.eye(3), *rests], rests)]
        self._runs, self._turns = [self.exactly(np.asarray(run, "f8")) for run in runs], turns
        self._limits = [sides for limit in limits for sides in (limit or (None, None, None))]
        angles = [float(angle) for prefer in prefers for angle in prefer]
        self._rest = [ptk.MaEval.between(angle, sides) for angle, sides in zip(angles, self._limits)]
        self.limited = any(sides is not None for sides in self._limits[3:])
        self.lengths = [float(np.linalg.norm(run)) for run in self._runs]
        self.length = sum(self.lengths)
        self._folded: Dict[float, List[float]] = {}  # the angles of those at each place told
        self._first, self._ways = self._stands(self._rest)[0], self._bones(self._rest)
        self._bend = ptk.MaBend(self._bones, self._rest, self._limits, scale)
        self._hinge = ptk.MaIk.hinge(self._ways, self.HELD)

    @staticmethod
    def exactly(numbers: Any) -> Any:
        """*numbers* less what a bone's rest leaves of none (:attr:`HELD`): a chain that lies in one
        plane folds within it, as it does in Maya, and not to whichever side that would lean it. Axes
        (3x3) are square again and as long as one: by the last digit of a rest a chain never came straight."""
        numbers = np.asarray(numbers, "f8")  # Blender's come in single precision, and so would what is squared of them
        size = float(np.abs(numbers).max()) or 1.0
        out = np.where(np.abs(numbers) < IkFold.HELD * size, 0.0, numbers)
        if out.shape != (3, 3):
            return out
        ways, _long, over = np.linalg.svd(out)
        out = ways @ over
        return np.where(np.abs(out) < IkFold.HELD, 0.0, out)

    def _stands(self, angles: Sequence[float]) -> List[Any]:
        """Each bone's axes with every joint at *angles*."""
        out = [np.eye(3)]
        for at, (between, turn) in enumerate(zip(self._between, self._turns)):
            out.append(out[-1] @ between @ turn(angles[3 * at : 3 * at + 3]))
        return out[1:]

    def _bones(self, angles: Sequence[float]) -> List[List[float]]:
        return [[float(v) for v in axes @ run] for axes, run in zip(self._stands(angles), self._runs)]

    @property
    def bends(self) -> bool:
        """Whether the chain has a bend to fold by: one that rests straight bends to
        whichever side its pole is on."""
        return self._hinge is not None and len(self._runs) > 1

    def plain(self, size: float) -> bool:
        """Whether Blender's own solver bends the chain so too: two bones about one hinge, held within
        nothing. But for the last of the way to straight, which it never comes to (:attr:`STRAIGHT`):
        it is left to it where that is what bent the chain before. *size*: how many centimeters a
        length of the chain's frame is."""
        if len(self._runs) != 2 or self.limited:
            return False
        own = self._stands(self._rest)[1].T @ np.array(self._hinge)
        return ptk.MaIk.off_hinge(self._bend, lambda angles: self._stands(angles)[1] @ own, size)[0] <= ptk.MaIk.HINGED

    def told(self, say: Optional[Callable[[Sequence[float], Any], Any]] = None) -> List[List[FoldKey]]:
        """The curves of the fold over what drives them (:meth:`driven`): three for each bone
        past the first, the angles (XYZ) it is turned off its own rest by; or what *say* tells of the angles of the joints
        (:meth:`rolls`)."""
        known: Dict[float, Any] = {}
        say = say or self._said

        def tell(place: float, near: Any = None) -> Any:
            if place not in known:
                if place not in self._folded:
                    far = self.length * max(math.sqrt(max(0.0, 1.0 - place * place)), self.LEAST)
                    self._folded[place] = self._bend.reached(far)
                known[place] = say(self._folded[place], near)
            return known[place]

        # It folds from rest one way and opens another, and goes smoothly from corner to corner.
        ends = [0.0]
        for far in (float(np.linalg.norm(np.sum(self._ways, axis=0))), *self._bend.corners()):
            place = math.sqrt(max(0.0, 1.0 - (far / self.length) ** 2))
            if ends[-1] + self.TIGHT < place < 1.0 - self.TIGHT:
                ends.append(place)
        ends.append(1.0)
        for low, high in zip(ends, ends[1:]):  # each turn told near the last, the way it goes
            for step in range(9):
                tell(self._spot(low, high, step / 8.0), known[max(known)] if known else None)
        return [self._keyed(lambda place, near: float(tell(place, tell(near))[at]), ends) for at in range(len(known[0.0]))]

    @staticmethod
    def _spot(low: float, high: float, share: float) -> float:
        """The place a *share* of the way from *low* to *high*, a corner of the fold, as it is
        smooth over: a line of the fold ends where the chain comes no nearer along it, so near
        there each angle goes by the root of how far that still is."""
        return high - (high - low) * (1.0 - share) ** 2

    def reach(self, angles: Optional[Sequence[float]] = None) -> Any:
        """The way the chain reaches and the side it bends to, in the axes of its last bone, with
        the joints at *angles* (3x3: X, Y; at rest by default)."""
        angles = self._rest if angles is None else angles
        now = np.sum(self._bones(angles), axis=0)
        side = np.cross(now, self._hinge)
        x, y = now / np.linalg.norm(now), side / np.linalg.norm(side)
        return self._stands(angles)[-1].T @ np.column_stack([x, y, np.cross(x, y)])

    def rolls(self) -> List[List[FoldKey]]:
        """The curves (:meth:`told`) of how :meth:`reach` turns off where it is at rest as the
        chain folds: its angles (XYZ), about Z alone where that bends about one hinge."""
        rests = self.reach().T

        def say(angles: Sequence[float], near: Any) -> Any:
            matrix = np.eye(4)
            matrix[:3, :3] = (rests @ self.reach(angles)).T
            said = ptk.MaMatrix.euler(matrix.ravel().tolist(), 0)
            return np.array(said if near is None else ptk.MaMatrix.nearest(said, list(near), 0))

        return self.told(say)

    def _said(self, angles: Sequence[float], near: Any) -> Any:
        """What :meth:`told` tells with the joints at *angles*, each turn spelled
        as near as it can be to what *near* says."""
        out = []
        for at, turn in enumerate(self._turns[1:], 1):
            own = slice(3 * at, 3 * at + 3)
            matrix = np.eye(4)
            matrix[:3, :3] = turn(angles[own]).T
            said = ptk.MaMatrix.euler(matrix.ravel().tolist(), 0)
            out += said if near is None else ptk.MaMatrix.nearest(said, list(near[3 * at - 3 : 3 * at]), 0)
        return np.array(out)

    def _sides(self, angles: Sequence[float]) -> Any:
        """The two ways square to the line to the goal with the joints at *angles*, a row each: square to the
        side the chain bends to and to that line too, then away from that side."""
        now = np.sum(self._bones(angles), axis=0)
        side = np.asarray(self._hinge) - now * (now @ self._hinge) / (now @ now)
        along, side = now / np.linalg.norm(now), side / np.linalg.norm(side)
        return np.array([np.cross(along, side), -side])

    def _aside(self, angle: float, angles: Sequence[float]) -> Any:
        """Where the pole is to stand, along :meth:`_sides`, for the pole angle *angle* to hold the chain on
        its side with the joints at *angles*: Blender has the first bone's X, turned so far about the bone,
        look that way, seen along the line."""
        return self._sides(angles) @ (self._first[:, 0] * math.cos(angle) + self._first[:, 2] * math.sin(angle))

    def beside(self) -> Tuple[float, List[List[FoldKey]]]:
        """``(the pole angle, the curves of where the pole stands)`` that hold the side the chain bends to
        toward its pole by one pole angle, however it folds and however long its bones come to be: off the
        line to the goal, how far on the pole's side and how far square to both. The side of the first bone
        Blender is to hold there is the one the chain bends about: it never comes in line with the goal,
        where the side it bends to does as the bone leans past a right angle from that."""
        folded = [*self._folded.values(), self._rest]
        about = -self._sides(self._rest)[1]
        first = math.atan2(float(self._first[:, 2] @ about), float(self._first[:, 0] @ about))
        turns = np.radians([15.0 * step for step in range(24)]) + first
        seen = np.array([[self._aside(turn, angles) for turn in (0.0, math.pi / 2.0)] for angles in folded])
        # The one of which the most stays square to the line, however it folds.
        angle = max(turns, key=lambda turn: float(np.linalg.norm(seen[:, 0] * math.cos(turn) + seen[:, 1] * math.sin(turn), axis=1).min()))

        def say(angles: Sequence[float], _near: Any) -> Any:
            stands = self._aside(angle, angles)
            return stands / np.linalg.norm(stands)

        return math.remainder(angle, 2.0 * math.pi), self.told(say)

    def _keyed(self, tell: Callable[[float, float], float], ends: Sequence[float]) -> List[FoldKey]:
        """The fewest keys that keep the curve ``tell(place, near a place already told)`` within
        :attr:`NEAR` from one of *ends* to the next: a cubic between two over :meth:`_spot`, which
        a Bezier's handles say exactly, halved where it leaves the fold, broken where the curve
        jumps."""
        keys: List[FoldKey] = []

        def lay(low: float, high: float, one: float, two: float) -> None:
            """The keys from the share *one* to the share *two* of the way from *low* to *high*."""
            start, wide = self._spot(low, high, one), two - one

            def told(share: float) -> float:
                return tell(self._spot(low, high, one + wide * share), start)

            def slope(share: float, step: float) -> float:
                return (4.0 * told(share + step) - told(share + 2.0 * step) - 3.0 * told(share)) / (2.0 * step)

            count = 16 if wide == 1.0 else 4  # it may jump there and back
            shares = [at / count for at in range(count + 1)]
            over = next(((a, b) for a, b in zip(shares, shares[1:]) if abs(told(a) - told(b)) > math.pi / 2.0), None)
            if over is not None:
                for _ in range(40):
                    middle = sum(over) / 2.0
                    over = (middle, over[1]) if abs(told(middle) - told(over[0])) < math.pi / 2.0 else (over[0], middle)
                jump = one + wide * over[1]
                spot = self._spot(low, high, jump)
                before = max(spot - 2.0 * self.APART, start)
                until = 1.0 - math.sqrt((high - before) / (high - low))
                if before - start > self.APART:
                    lay(low, high, one, until)
                keys.append(FoldKey(before, tell(before, start), holds=True))
                if self._spot(low, high, two) - spot > self.APART:
                    lay(low, high, jump, two)
                else:
                    keys.append(FoldKey(spot, tell(spot, start)))
                return
            a, b = told(0.0), told(1.0)

            def leaves(out: float, back: float) -> float:
                """How far a cubic that starts and ends as steep as these leaves the fold."""

                def off(share: float) -> float:
                    rest = 1.0 - share
                    return abs(rest * rest * ((1.0 + 2.0 * share) * a + share * out) + share * share * ((3.0 - 2.0 * share) * b - rest * back) - told(share))

                return max(map(off, (0.25, 0.5, 0.75)))

            # Wide of how near straight a chain is told; a line where the fold turns on its heel at an end.
            by, out, back = min((leaves(*steep), *steep) for steep in ((slope(0.0, 1e-2), slope(1.0, -1e-2)), (b - a, b - a)))
            middle, end = one + wide / 2.0, self._spot(low, high, two)
            half = self._spot(low, high, middle)
            if min(half - start, end - half) > self.TIGHT and by > self.NEAR:
                lay(low, high, one, middle)
                lay(low, high, middle, two)
                return
            along = [2.0 * (high - low) * (1.0 - share) * wide / 3.0 for share in (one, two)]
            keys.extend((FoldKey(start, a, after=(along[0], out / 3.0)), FoldKey(end, b, before=(along[1], back / 3.0))))

        for low, high in zip(ends, ends[1:]):
            lay(low, high, 0.0, 1.0)
        out: List[FoldKey] = []
        for key in keys:  # two at one place are one: the last, where the curve goes on from
            if out and key.place - out[-1].place < 1.5 * self.APART:
                last = out.pop()
                if abs(key.value - last.value) < math.pi / 2.0:
                    key = key._replace(place=last.place, before=last.before)
                elif not out or last.place - out[-1].place > 3.5 * self.APART:  # it jumps there: held until just before
                    out.append(last._replace(place=last.place - 2.0 * self.APART, holds=True))
            out.append(key)
        return out

    @classmethod
    def driven(cls, lengths: Sequence[float], plays: Sequence[str]) -> str:
        """What a fold's curves read of ``d``, how far the goal of a chain of bones as long as *lengths* is,
        by ``s``, the size it hangs at: 0 where the chain runs straight (:attr:`STRAIGHT`), :attr:`SPAN`
        where its goal is at its start. A joint opens as this does, so a curve over it is near a line
        where one over the distance stands on end. At no size it divides by next to nothing: Blender
        plays no driver that once divided by none.

        Of two bones it is told by their bend alone, which a goal so far off gives two of any lengths; more
        bend as they do at *lengths*, each as much longer.

        Parameters:
            plays: The variable that holds how long each bone is."""
        less, now = f"{1.0 - cls.STRAIGHT!r}", "+".join(plays)
        if len(lengths) == 2:
            return f"{cls.SPAN * math.sqrt(lengths[0] * lengths[1]) / sum(lengths)!r}*sqrt(max(0,({less}*pow({now},2)-d*d/max(1e-12,s*s))/max(1e-12,{'*'.join(plays)})))"
        return f"{cls.SPAN!r}*sqrt(max(0,{less}-d*d/max(1e-12,pow(s*({now}),2))))"

    @classmethod
    def write(cls, curve: Any, keys: Sequence[FoldKey]) -> None:
        """Give the empty *curve* the *keys*, over what :meth:`driven` reads. A handle that stands on its
        key, where the fold ends straight up, goes a step (:attr:`STEP`) off it: Blender would push it
        there alone, and leave the trace of a cube."""
        curve.keyframe_points.add(len(keys))
        before = None
        for point, key in zip(list(curve.keyframe_points), keys):
            spot = round(key.place * cls.SPAN / (3.0 * cls.STEP)) * 3.0 * cls.STEP
            point.interpolation = "CONSTANT" if key.holds else "BEZIER"
            point.handle_left_type = point.handle_right_type = "FREE"
            point.co = point.handle_left = point.handle_right = spot, key.value
            if before is not None and not before[1].holds:
                last, had = before
                third = (spot - last.co[0]) / 3.0
                past = last.co[0] + min(max(round(had.after[0] * cls.SPAN / cls.STEP) * cls.STEP, cls.STEP), 2.0 * third - cls.STEP)
                last.handle_right = past, had.value + had.after[1]
                point.handle_left = past + third, key.value - key.before[1]
            before = point, key
        curve.update()

    # ------------------------------------------------------------- read back
    @staticmethod
    def solved(owner: Any, con: Any) -> List[Any]:
        """The pose bones the solve *con* (an IK, a spline's, a :meth:`lone` bone's) on *owner*
        turns, the first of its chain first."""
        chain, count = [owner] if getattr(con, "use_tail", True) else [owner.parent], getattr(con, "chain_count", 1)
        while chain[0] is not None and chain[0].parent is not None and (count < 1 or len(chain) < count):
            chain.insert(0, chain[0].parent)
        return [bone for bone in chain if bone is not None]

    @staticmethod
    def lone(owner: Any) -> Tuple[Any, ...]:
        """``(the turn it starts from, the aim at its goal)``: the two constraints that solve the
        one bone *owner* by its goal's place and turn (``_RigGraphFoldsInternal._point_lone``);
        empty for any other owner, one a person turned and aimed the same way among them."""
        held = [con for con in owner.constraints if not con.mute] if getattr(owner, "bone", None) is not None else []
        turn = next((con for con in held if con.type == "COPY_ROTATION" and con.target is not None and con.target.get("rig_graph") == "turn"), None)
        aim = next((con for con in held[held.index(turn) + 1 :] if con.type == "DAMPED_TRACK"), None) if turn is not None else None
        return () if aim is None else (turn, aim)

    @classmethod
    def _turns_so(cls, con: Any, ik: Any) -> bool:
        """Whether *con* stands its bone at a fold (:meth:`stands`) by the goal of the IK *ik*."""
        if not cls.stands(con):
            return False
        goal = ((NodeUtils.linked(con.target.get(cls.GOAL)) or (False, {}))[1] or {}).get("0")
        return goal is not None and goal == (ik.target.pose.bones.get(ik.subtarget) if ik.subtarget and ik.target.pose else ik.target)

    @classmethod
    def stands(cls, con: Any) -> bool:
        """Whether *con* stands its bone at a fold: a Transformation in place of the bone's
        own turn, by where a fold's empty stands (:attr:`KIND`)."""
        return con.type == "TRANSFORM" and not con.mute and con.target is not None and con.target.get("rig_graph") == cls.KIND

    @classmethod
    def parts(cls, owner: Any, con: Any) -> List[Tuple[Any, Any]]:
        """``[(pose bone, constraint), ...]`` of what stands each bone past the first of the chain
        the IK *con* on the pose bone *owner* solves at a fold (the module's text); empty for
        a chain Blender's own solver bends."""
        if con.type != "IK" or con.mute or con.target is None or getattr(owner, "bone", None) is None:
            return []
        after = [(bone, next((one for one in bone.constraints if cls._turns_so(one, con)), None)) for bone in cls.solved(owner, con)[1:]]
        return after if all(made is not None for _bone, made in after) else []

    @staticmethod
    def twisted(con: Any) -> Optional[Tuple[Any, Any, List[Any]]]:
        """``(its pole, the helper that one stands beside, the constraints that turn that)``
        where the pole of the IK *con* is the builder's way to twist the chain
        (``_RigGraphFoldsInternal._twist_pole``): what the chain bends toward is the second
        constraint's target, the twist the least X the third turns by. What holds the helper
        before them only places it, as the chain's first bone is. None for any other pole."""
        beside = getattr(con, "pole_target", None) if con.type == "IK" else None
        start = beside.parent if beside is not None else None
        if start is None or any(held.get("rig_graph") != "helper" for held in (beside, start)):
            return None
        held = [one for one in start.constraints if not one.mute][-3:]
        if [one.type for one in held] != ["DAMPED_TRACK", "LOCKED_TRACK", "TRANSFORM"] or (held[0].target, held[0].subtarget) != (con.target, con.subtarget):
            return None
        return beside, start, held

    @classmethod
    def rolled(cls, con: Any) -> Tuple[Any, ...]:
        """``(its pole, the helper that one stands beside, the helper that one stands on, ...)`` where
        the IK *con* bends its chain by its goal's own turn (``_RigGraphFoldsInternal._roll_pole``):
        the second starts from that turn, as :meth:`lone` bones do; the rest are what it measures
        how far to bend between (:meth:`ends`). Empty for any other."""
        beside = getattr(con, "pole_target", None) if con.type == "IK" else None
        stands = beside.parent if beside is not None else None
        held = [one for one in stands.constraints if not one.mute] if stands is not None and stands.get("rig_graph") == "helper" else []
        starts = held[0].target if [one.type for one in held] == ["COPY_ROTATION", "TRANSFORM", "DAMPED_TRACK"] else None
        if starts is None or starts.get("rig_graph") != "turn":
            return ()
        return (beside, stands, stands.parent, *cls.ends(stands))

    @staticmethod
    def ends(holder: Any) -> List[Any]:
        """The helpers a builder made for the curves of a fold on *holder* to read, and for how far its
        goal stands, which those hold, to be measured between."""
        def read(held: Any, kind: str) -> List[Any]:
            curves = held.animation_data.drivers if held.animation_data else ()
            ids = [end.id for fc in curves for var in fc.driver.variables if var.type == kind for end in var.targets]
            return [one for one in dict.fromkeys(ids) if one is not None and one.get("rig_graph")]

        numbers = read(holder, "SINGLE_PROP")
        return [*numbers, *(end for held in numbers for end in read(held, "LOC_DIFF"))]

    @classmethod
    def pole(cls, con: Any) -> Tuple[Any, str]:
        """``(object, bone)`` the chain of the IK *con* bends toward, less any twist."""
        twisted = cls.twisted(con)
        held = twisted[2][1] if twisted is not None else None
        return (con.pole_target, con.pole_subtarget) if held is None else (held.target, held.subtarget)


class _RigGraphFoldsInternal(_RigGraphLaidInternal):
    """The builder's half: an ``ik`` record bent by its fold."""

    def _joint_turn(self, armature: Any, node_id: str, name: str) -> Callable[[Sequence[float]], Any]:
        """``turn(angles)``: how the joint *node_id* at its ``rotate`` *angles* (radians) turns
        its bone *name* off its rest, in the bone's own axes (3x3). Read off where the joint
        rests (:meth:`_joint_frame`) and how it is oriented there (``rest.joint_orient``; a
        joint that says none rests at no turn), turned beneath its own turn
        (``rest.rotate_axis``)."""

        rest = getattr(self._rig.node(node_id), "rest", None) or {}
        stands, oriented = self._oriented(armature, node_id, name)
        own = IkFold.exactly(np.array((self._joint_frame(armature, name).to_3x3().normalized().transposed() @ armature.data.bones[name].matrix_local.to_3x3()).normalized()))
        order = str(rest.get("rotate_order") or "xyz").lower()
        before = IkFold.exactly(own.T @ stands.T @ oriented)
        after = self._by_angles(np.radians(rest.get("rotate_axis") or (0.0, 0.0, 0.0))) @ own
        return lambda angles: before @ self._by_angles(angles, order) @ after

    @staticmethod
    def _by_angles(angles: Sequence[float], order: str = "xyz") -> Any:
        """The turn by *angles* (radians) in Maya's *order* (3x3)."""
        return np.array(ptk.MaMatrix.rotation(list(angles), ptk.MaMatrix.ORDERS.index(order))).reshape(4, 4)[:3, :3].T

    def _oriented(self, armature: Any, node_id: str, name: str) -> Tuple[Any, Any]:
        """``(how it rests, the axes it turns about)``: of the joint *node_id* of *armature*'s bone
        *name*, in the axes of the joint it hangs from, what mirrors either turned back
        (``NodeUtils.rest_signs``; 3x3 each): the axes are its own orient's, or as it rests if it
        says none."""
        def axes(of: str) -> Any:
            return np.array(self._joint_frame(armature, of).to_3x3().normalized())

        bone, orient = armature.data.bones[name], (getattr(self._rig.node(node_id), "rest", None) or {}).get("joint_orient")
        over, mirrored = (np.diag(signs) for signs in NodeUtils.rest_signs(bone))
        stands = axes(name) if bone.parent is None else over @ axes(bone.parent.name).T @ axes(name) @ mirrored
        return stands, self._by_angles(np.radians(orient)) if orient else stands

    def _fold_of(self, armature: Any, chain: Sequence[str], solved: Sequence[str], end: Any, now: Sequence[float], scale: float = 1.0) -> Optional[IkFold]:
        """The fold of the bones *solved* of *chain*, which ends at *end*, by *scale*, each as long as it
        stands *now*, of its rest; None where the source says no bend for it."""
        rests = [getattr(self._rig.node(node_id), "rest", None) or {} for node_id in chain[: len(solved)]]
        if any(not rest.get("preferred_angle") for rest in rests):
            return None
        bones = [armature.data.bones[name] for name in solved]
        ends = [*(bone.head_local for bone in bones[1:]), end]
        fold = IkFold(
            [np.array(bone.matrix_local.to_3x3().normalized()) for bone in bones],
            [bone.matrix_local.to_3x3().normalized().inverted() @ (stop - bone.head_local) * by for bone, stop, by in zip(bones, ends, now)],
            [self._joint_turn(armature, node_id, name) for node_id, name in zip(chain, solved)],
            [np.radians(rest["preferred_angle"]) for rest in rests],
            [
                [sides and [None if side is None else math.radians(side) for side in sides] for sides in rest.get("limits") or ()] or None
                for rest in rests
            ],
            scale,
        )
        return fold if fold.bends else None

    def _plays(self, node_id: str, armature: Any, name: str, channel: str) -> bool:
        """Whether a key, a driver or a record plays the *channel* (``translate``, ``scale``)
        of the joint *node_id* on its bone *name* of *armature*, or on a twin of that bone."""
        path = f'pose.bones["{name}"].{self._KEY_PATHS[channel][0]}'
        return self._driven_or_keyed(armature, path) or bool(self._driven_axes(node_id, channel))

    def _driven_axes(self, node_id: str, channel: str) -> Set[str]:
        """The axes (``x``) of the *channel* of the node *node_id* that records drive."""
        set_by = (self._split(record.target) for record in self._rig.records if record.shape == "channel")
        return {said[-1] for held, said in set_by if held == node_id and said.startswith(f"{channel}.")}

    @staticmethod
    def _driven_or_keyed(holder: Any, path: str) -> bool:
        """Whether a key or a driver plays the data *path* of the object *holder*."""
        anim = holder.animation_data
        return any(fc.data_path == path and not fc.mute for fc in (*CoreUtils.animating_fcurves(holder), *(anim.drivers if anim else ())))

    def _placed_as(self, stands: Any, bone: Any) -> None:
        """Hold *stands*, which hangs as the pose bone *bone* does, where the constraints of
        that bone place it: by a copy of each, as strong as it is."""
        for con in bone.constraints:
            if con.mute or con.type not in IkFold.PLACING:
                continue
            made = stands.constraints.copy(con)
            path = con.path_from_id("influence")
            if self._driven_or_keyed(bone.id_data, path):
                RigUtils.add_prop_var(self._as_told(made, "influence"), "u", bone.id_data, path)

    @staticmethod
    def _as_told(holder: Any, path: str, index: Optional[int] = None) -> Any:
        """A driver on the data *path* of *holder* worth what its one variable (``u``) reads."""
        fc = RigUtils._driver_add(holder, path, index)
        fc.driver.type, fc.driver.expression = "SCRIPTED", "u"
        return fc

    def _aims_off(self, armature: Any, chain: Sequence[str], names: Sequence[str], end: Optional[Any]) -> bool:
        """Whether the bones *names* of *chain*, pointed joint to joint (:meth:`_orient_chain`),
        would play the keys of their own place along other axes, or be held within limits about
        others. A location runs along a rest, its bone's own or that of the bone above: one that
        comes to point down another of its axes hands its keys to that, its limits too, and one
        that turns by any less has no axis for them. What a record drives is no key: its driver
        is made for the axes the bone has then."""
        from mathutils import Vector

        rest, tails = armature.data.bones, self._chain_tails(armature, names, False, end)
        off = set()
        for name, tail in tails.items():
            down = rest[name].matrix_local.to_3x3().normalized().transposed() @ (tail - rest[name].head_local).normalized()
            if all((down - Vector(axis)).length > self._STANDS for axis in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))):
                if self._turn_limited(armature.pose.bones[name]):
                    return True
                off.add(rest[name])
        curves = [fc for fc in CoreUtils.animating_fcurves(armature) if not fc.mute] if off else []
        for node_id, name in zip(chain, names):
            keyed = {"xyz"[fc.array_index] for fc in curves if fc.data_path == f'pose.bones["{name}"].location'}
            along = rest[name] if rest[name].use_local_location else rest[name].parent
            if along in off and keyed - self._driven_axes(node_id, "translate"):
                return True
        return False

    def _chain_start(self, node_id: str, what: str = "pole_start") -> Any:
        """A helper, named for *what* it is, where the chain that starts at the joint *node_id*
        does: it hangs as that joint's bone does, moved by the bone's own location (a person can
        move one nothing plays) or held by what places it (:meth:`_placed_as`), at no size that
        joint sets aside. One that read where the bone stands would wait on its solve."""
        from mathutils import Matrix

        armature, name = self._bone(node_id)
        first = armature.pose.bones[name]
        bone, above = first.bone, first.bone.parent
        start = self._helper(f"{self._rig.leaf(node_id)}.{what}", parent=armature)
        rests = Matrix.Translation(bone.head_local) @ RigUtils.location_axes(bone).to_4x4()
        if above is not None:  # a bone's child hangs at its tail
            start.parent_type, start.parent_bone = "BONE", above.name
            rests = Matrix.Translation((0.0, -above.length, 0.0)) @ above.matrix_local.inverted_safe() @ rests
        start.matrix_parent_inverse = rests
        if not bone.use_connect:  # one that is stands at its parent's tail
            start.location = first.location
            for axis in range(3) if self._plays(node_id, armature, name, "translate") or not self._held(node_id, "translate.x") else ():
                RigUtils.add_prop_var(self._as_told(start, "location", axis), "u", armature, f"{first.path_from_id('location')}[{axis}]")
        self._placed_as(start, first)
        if above is not None and not NodeUtils.takes_size(bone) and self._sized_or_may(armature.pose.bones[above.name]):
            sized = next((con.subtarget for con in first.constraints if RigUtils.takes_size_by(first, con)), "")
            for ctype, bone_named in (("COPY_ROTATION", ""), ("COPY_SCALE", sized)):  # a bone's child takes its size, and leans by it: framed as the armature, and sized as that bone is from above, it does neither
                self._track("part", start, RigUtils._constraint(start, ctype, armature, subtarget=bone_named))
        return start

    def _sized_or_may(self, node: Any) -> bool:
        """Whether *node*, a pose bone, holds a size of its own, or may come to."""
        return any(abs(size - 1.0) > 1e-6 for size in node.scale) or self._size_moves(node, shears=True)

    def _moved_or_may(self, node_id: str, armature: Any, name: str) -> bool:
        """Whether the joint *node_id* stands off the rest of its bone *name* of *armature*, or may come to."""
        bone = armature.pose.bones[name]
        return bone.location.length > IkFold.HELD * max(bone.bone.length, bone.parent.bone.length if bone.parent is not None else 0.0) or self._plays(node_id, armature, name, "translate")

    @staticmethod
    def _turns_within(bone: Any) -> str:
        """The bone in whose frame that *bone* (a ``Bone``) turns, by name, or "" for the armature's: the
        one above it, or, of one whose size it sets aside (``NodeUtils.takes_size``), what that turns
        within, for its frame is that one's but turned."""
        while bone.parent is not None and not NodeUtils.takes_size(bone):
            bone = bone.parent
        return bone.parent.name if bone.parent is not None else ""

    def _turned_by(self, armature: Any, solved: Sequence[str], goal: str, node_id: str, within: Any = None) -> Any:
        """A helper that turns as the last of the bones *solved* of *armature* would with its joint
        turned as the node *goal* is, less the size that has of its own: where Maya's single chain
        solver turns the last joint it bends from (measured in Maya 2025: ``ptk.MaIk``), *node_id*
        the first. It rides *goal*, but where that stands at another size or mirrored in what the
        chain hangs in: Maya then reads its numbers there (:meth:`_turned_by_numbers`). *within*: a
        turn of the bone's own axes it takes besides (3x3)."""
        from mathutils import Matrix

        rest, held = armature.data.bones[solved[-1]], self._own_object(goal)
        axes = self._joint_frame(armature, solved[-1]).to_3x3().normalized().transposed() @ rest.matrix_local.to_3x3().normalized()
        if within is not None:
            axes = axes @ Matrix(within.tolist())
        over = -1.0 if NodeUtils.mirrored_over(rest) else 1.0  # a rest holds no mirror: its axes turned over
        unit = self._carried(held, "scale.x")[1]  # which a node at the top holds in its size
        less = Matrix.Diagonal([unit / (size or unit) for size in (held.scale if held is not None else (1.0, 1.0, 1.0))] + [1.0])
        turned = self._helper(f"{solved[-1]}.turn", kind=self.TURN)
        if self._only_turned(armature, solved[0], goal, less):
            self._ride([(turned, goal, None)], less @ (axes * over).to_4x4())
        else:
            turned.scale = (over, over, over)
            self._turned_by_numbers(turned, armature, solved[0], goal, node_id, less, axes)
        return turned

    def _hung_within(self, armature: Any, name: str) -> Any:
        """What the joint of *armature*'s bone *name* hangs in, in the axes of the bone above it
        (4x4): that one's joint there, at the size it was bound at, which no rest holds."""
        from mathutils import Matrix

        bone = armature.data.bones[name]
        above = bone.parent
        if above is None:
            return Matrix.Identity(4)
        size = NodeUtils.bound_size(above) if NodeUtils.takes_size(bone) else NodeUtils.rest_signs(bone)[0]
        return above.matrix_local.inverted_safe() @ self._joint_frame(armature, above.name) @ Matrix.Diagonal((*size, 1.0))

    def _only_turned(self, armature: Any, name: str, goal: str, less: Any) -> bool:
        """Whether nothing but a turn stands between the node *goal*, *less* a size of its own, and
        what the bone *name* of *armature* turns in, and nothing ever will: no size of either
        plays, but of what both hang under."""
        from mathutils import Matrix

        above = armature.pose.bones[name].parent
        held = self._hold(armature, above.name if above is not None else None)
        aside = above is not None and not NodeUtils.takes_size(armature.data.bones[name])
        if aside:  # which no size of the bone above is part of
            held = held @ Matrix.Diagonal([1.0 / (abs(size) or 1.0) for size in above.scale] + [1.0])
        inward = (held @ self._hung_within(armature, name)).inverted_safe() @ self._world_matrix(goal) @ less
        if inward.determinant() < 0.0 or not ptk.MaMatrix.is_turn([v for row in inward.transposed() for v in row]):
            return False

        def over(node: Any) -> List[Any]:
            return [] if node is None else [node, *over(RigUtils.hung_from(node))]

        target, bone = self._anchor(goal)
        ways = [over(RigUtils.hung_from(target.pose.bones[bone] if bone else target)), over(armature if above is None else RigUtils.hung_from(above) if aside else above)]
        both = [node for node in ways[0] if node in ways[1]]
        return not any(way and self._size_moves(way[0], over=both) for way in ways)

    #: The quaternion Maya reads off the numbers of a matrix (``a`` to ``i``, row by row), each of
    #: W, X, Y, Z as it is told where those down its middle add up to more than none, and else where
    #: the first, the second or the last of them is the greatest: alike in length for a turn alone.
    NUMBERS = (("1+a+e+i", "h-f", "c-g", "d-b"), ("h-f", "1+a-e-i", "b+d", "c+g"), ("c-g", "b+d", "1-a+e-i", "f+h"), ("d-b", "c+g", "f+h", "1-a-e+i"))

    def _turned_by_numbers(self, turned: Any, armature: Any, name: str, goal: str, node_id: str, less: Any, axes: Any) -> None:
        """Turn *turned* as Maya's single chain solver reads the node *goal*, *less* a size of its
        own, where that stands sized, leaning or mirrored in the axes the first joint of its chain,
        *node_id*, turns about, its bone *name* of *armature*: by the quaternion of its numbers
        there as they are, then to *axes* of the joint's own. No constraint reads them so: a
        helper there copies *goal* whole, and a driver tells each of the four off that."""
        from mathutils import Matrix

        bone = armature.data.bones[name]
        held = self._hung_within(armature, name) @ Matrix(self._oriented(armature, node_id, name)[1].tolist()).to_4x4()
        if bone.parent is None or NodeUtils.takes_size(bone):
            stand = self._rider(armature, bone.parent and bone.parent.name, held)
        else:  # past the size its joint sets aside
            stand = self._helper(f"{turned.name}.in", parent=self._unsized(armature, bone.parent.name), kind=self.TURN)
            stand.matrix_basis = held
        read = self._helper(f"{turned.name}.read", parent=stand, kind=self.TURN)
        target, bone = self._anchor(goal)
        if less != Matrix.Identity(4):
            target, bone = self._helper(f"{turned.name}.goal"), None
            self._ride([(target, goal, None)], less)
        self._track("part", read, RigUtils._constraint(read, "COPY_TRANSFORMS", target, subtarget=bone or ""))
        turned.parent, turned.rotation_mode, turned.rotation_quaternion = stand, "QUATERNION", axes.to_quaternion()
        for at, ways in enumerate(self.NUMBERS):
            fc = RigUtils._driver_add(turned, "delta_rotation_quaternion", at)
            for letter, (row, column) in zip("abcdefghi", itertools.product(range(3), repeat=2)):
                RigUtils.add_prop_var(fc, letter, read, f"matrix_local[{column}][{row}]")  # a path counts them by column
            fc.driver.expression = "{} if a+e+i>0 else {} if a>=max(e,i) else {} if e>=i else {}".format(*ways)
            self._track("driver", turned, fc)
        self._drivers.append(turned)

    def _in_its_frame(self, cons: Sequence[Any], above: Any, bone: str) -> None:
        """Have each of *cons* work in what its owner hangs in (*above*, or its *bone*): in the world a turn
        is none in what a person mirrors, or sizes more one way than another."""
        for con in cons:
            self._work_in(con, above, bone)
            above = con.space_object  # the one empty that serves them all, of a root bone

    def _point_lone(self, armature: Any, name: str, goal: str, node_id: str) -> None:
        """Solve the one bone *name* of *armature*, the joint *node_id*'s, for the node *goal* as
        Maya's single chain solver does: turned as that is (:meth:`_turned_by`), then the
        shortest way to where it stands."""
        owner, turned = armature.pose.bones[name], self._turned_by(armature, [name], goal, node_id)
        turn = self._track("part", owner, RigUtils.add_bone_constraint(armature, name, "COPY_ROTATION", target=turned, name="Turn"))
        target, bone = self._anchor(goal, position=True)
        aim = self._track("bone_constraint", owner, RigUtils.add_bone_constraint(armature, name, "DAMPED_TRACK", target=target, subtarget=bone or "", track_axis="TRACK_Y"))
        self._in_its_frame((turn, aim), armature, self._turns_within(owner.bone))

    def _roll_pole(self, armature: Any, fold: IkFold, solved: Sequence[str], goal: str, node_id: str, long: ChainLengths) -> Any:
        """The pole of the chain *solved*, whose first joint is *node_id*, where the turn of the node
        *goal* holds its plane: its last bone stands as that turns, then the chain goes the shortest
        way from where it reaches so to the goal. A helper where it starts (:meth:`_chain_start`)
        does so, its X the way the chain reaches, told by how far the goal stands (``IkFold.rolls``),
        and the pole is at its side. *long*: how its bones are."""
        leaf, start = self._rig.leaf(node_id), self._chain_start(node_id)
        stands = self._helper(f"{leaf}.roll", parent=start)
        turned, to = self._turned_by(armature, solved, goal, node_id, fold.reach()), self._anchor(goal, position=True)

        def held(name: str, ctype: str, target: Any, subtarget: Optional[str], **props: Any) -> Any:
            return self._track("part", stands, RigUtils._constraint(stands, ctype, target, subtarget=subtarget or "", name=name, **props))

        held("Turn", "COPY_ROTATION", turned, "")
        bends = held("Bend", "TRANSFORM", *to, mix_mode_rot="AFTER", **IkFold.TURN)
        far = self._reach_told(start, to, fold, long)
        for axis, keys in zip("xyz", fold.rolls()):
            self._told_by_reach(far, bends, f"to_min_{axis}_rot", None, keys)
        held("Goal", "DAMPED_TRACK", *to, track_axis="TRACK_X")
        self._in_its_frame(stands.constraints, start, "")
        beside = self._helper(f"{leaf}.pole", parent=stands)
        beside.location = (0.0, 1.0, 0.0)
        return beside

    def _run_moves(self, armature: Any, name: str, end: str) -> Dict[int, float]:
        """``{an axis of the location of the bone *end*: how much longer a step along it makes the bone
        *name*}``, which that one hangs from."""
        rest = armature.data.bones
        run = (rest[end].head_local - rest[name].head_local).normalized()
        return {axis: by for axis, by in enumerate(run @ RigUtils.location_axes(rest[end])) if abs(by) > 1e-6}

    def _lengths_of(self, armature: Any, names: Sequence[str], solved: Sequence[str], end: Any) -> ChainLengths:
        """How long each of the bones *solved* of a chain that ends at *end* (in *armature*'s rest space) is:
        *names* are the bones of its joints, its end's too where it has one, whose own
        channels size and place those. Blender's solver has the last run as far as that one is long,
        wherever the end stands, but where a twin of the chain is solved, which is made as long (:meth:`_runs_on`)."""
        rest, pose, told, now, by, held = armature.data.bones, armature.pose.bones, [], [], {}, 1.0
        for at, name in enumerate(names[: len(solved)]):
            run = (rest[names[at + 1]].head_local if at + 1 < len(names) else end) - rest[name].head_local
            by, held = (by, held) if NodeUtils.takes_size(rest[name]) else ({}, 1.0)  # and by those of the bones above it that it takes
            way = rest[name].matrix_local.to_3x3().transposed() @ run
            axis = max(range(3), key=lambda axis: abs(way[axis]))  # the way it runs
            by, held = {**by, f"l{at}": (armature, f"{pose[name].path_from_id('scale')}[{axis}]")}, held * abs(pose[name].scale[axis])
            follows = at + 1 < (len(names) if solved[0] != names[0] else len(solved)) and not rest[names[at + 1]].use_connect
            moves = self._run_moves(armature, name, names[at + 1]) if follows else {}
            places = {"xyz"[axis]: (armature, f"{pose[names[at + 1]].path_from_id('location')}[{axis}]") for axis in moves}
            long = "+".join([f"{run.length:.9g}", *("xyz"[axis] if abs(step - 1.0) < 1e-6 else f"{step:.9g}*{'xyz'[axis]}" for axis, step in moves.items())])
            told.append(("*".join([f"({long})", *by]), {**by, **places}))
            now.append(held * max(0.0, 1.0 + sum(step * pose[names[at + 1]].location[axis] for axis, step in moves.items()) / run.length))
        return ChainLengths(told, now)

    def _reach_told(self, start: Any, goal: Tuple[Any, Optional[str]], fold: IkFold, long: ChainLengths) -> Any:
        """The empty that holds what the curves of a chain's *fold* read (``IkFold.REACH``): how far its *goal* stands
        from the helper *start*, by the size that stands at: a size written down would hold until a person sizes the
        rig, or what it hangs in; and how long each bone is, *long*. In what *start* hangs in, as Blender solves the chain
        there: a person may size that more one way than another. A driver reads a distance so between two that share it, so
        a helper beside *start* stands where the goal does."""
        made = self._alive(self._reaches.get(start.name))
        if made is not None:  # what stands its pole reads it already
            return made
        made = self._reaches[start.name] = self._helper(f"{start.name.partition('.')[0]}.reach", kind=self.MATH)
        twin = self._helper(f"{start.name}.goal", parent=start.parent)
        twin.parent_type, twin.parent_bone, twin.matrix_parent_inverse = start.parent_type, start.parent_bone, start.matrix_parent_inverse
        self._track("part", twin, RigUtils._constraint(twin, "COPY_LOCATION", goal[0], subtarget=goal[1] or ""))

        def told(prop: str, text: str, reads: Mapping[str, Tuple[Any, str]], ends: Sequence[Any] = ()) -> None:
            """Have *prop* hold what *text* tells of what it *reads*, and of how far apart the empties *ends* are, by the first one's size."""
            if len(text) > IkFold.TEXT:
                raise ptk.RigRefusal("a chain of more bones than one driver of Blender's adds up")
            made[prop] = 0.0
            fc = RigUtils._driver_add(made, f'["{prop}"]')
            for word, held in reads.items():
                RigUtils.add_prop_var(fc, word, *held)
            if ends:
                RigUtils.add_transform_var(fc, "s", ends[0], "SCALE_AVG", "LOCAL_SPACE")
                far = fc.driver.variables.new()
                far.name, far.type = "d", "LOC_DIFF"
                for end, held in zip(far.targets, ends):
                    end.id, end.transform_space = held, "LOCAL_SPACE"
            fc.driver.type, fc.driver.expression = "SCRIPTED", text
            self._track("driver", made, fc)

        names = {f"l{at}": f"{IkFold.REACH}.{at}" for at in range(len(long.told))}
        for prop, one in zip(names.values(), long.told):
            told(prop, *one)
        told(IkFold.REACH, IkFold.driven(fold.lengths, list(names)), {word: (made, f'["{prop}"]') for word, prop in names.items()}, (start, twin))
        self._drivers.append(made)
        return made

    def _twist_pole(self, con: Any, twist: Any, node_id: str) -> Any:
        """Stand the chain of the IK *con*, which starts at the joint *node_id*, *twist*
        (degrees: a number, keys or a plug) off the plane through its pole, as Maya's handle
        does: about the line to its goal. A helper where the chain starts (:meth:`_chain_start`)
        looks down that line, its side at the pole, turned by the twist, and the chain bends
        toward another at its side. Returns the first. The reader takes them back into the
        twist (``IkFold.twisted``)."""
        start, (armature, name) = self._chain_start(node_id, "twist"), self._bone(node_id)

        def held(name: str, ctype: str, target: Any, subtarget: str, **props: Any) -> Any:
            return self._track("part", start, RigUtils._constraint(start, ctype, target, subtarget=subtarget, name=name, **props))

        aims = [
            held("Goal", "DAMPED_TRACK", con.target, con.subtarget, track_axis="TRACK_X"),
            held("Pole", "LOCKED_TRACK", con.pole_target, con.pole_subtarget, lock_axis="LOCK_X", track_axis="TRACK_Y"),
        ]
        turned = held("Twist", "TRANSFORM", con.target, con.subtarget, mix_mode_rot="AFTER", **IkFold.TURN)  # over a range of nothing: its least alone counts
        self._in_its_frame((*aims, turned), armature, self._turns_within(armature.data.bones[name]))
        self._where_now(armature, name)
        self._where_now(turned.space_object, turned.space_subtarget)
        by = math.radians(self._hung_way(armature.pose.bones[name], con=turned))
        if not self._put_number(start, turned.path_from_id("to_min_x_rot"), twist, by):
            turned.to_min_x_rot = twist * by
        beside = self._helper(f"{self._rig.leaf(node_id)}.twist_pole", parent=start)
        beside.location = (0.0, 1.0, 0.0)
        self._track("attrs", con, {"pole_target": con.pole_target, "pole_subtarget": con.pole_subtarget})
        con.pole_target = beside
        return start

    def _fold_ik(self, con: Any, fold: IkFold, solved: Sequence[str], own: Sequence[str], start: Any, long: ChainLengths) -> None:
        """Have the solver of the IK *con* find each bone of the chain *solved* past the first at
        *fold* (the module's text), as its goal stands from the helper *start*, which looks down the line
        to it, the chain's pole at its side (:meth:`_twist_pole`). The fold keeps
        within their joints' limits, and so does the solver where the goal is out of reach. But
        it counts those of a bone that turns about two axes otherwise than by its angles: it is
        let go of them there, and that one of the chain's *own* bones, which *solved* may stand
        in for, is held within them. *long*: how its bones are."""
        armature, curves, goal = con.id_data, fold.told(), (con.target, con.subtarget)
        far = self._reach_told(start, goal, fold, long)
        for at, name in enumerate(solved[1:]):
            stood = self._helper(f"{name}.fold", kind=IkFold.KIND)
            stood[IkFold.GOAL] = NodeUtils.link_to(goal[0].pose.bones[goal[1]] if goal[1] else goal[0])
            for axis, keys in enumerate(curves[3 * at : 3 * at + 3]):
                self._told_by_reach(far, stood, "location", axis, keys)
            made = RigUtils.add_bone_constraint(armature, name, "TRANSFORM", target=stood, name="Fold", **IkFold.STANDS)
            self._track("part", armature.pose.bones[name], made)
        for at, (name, stood) in enumerate(zip(solved[1:], own[1:])):
            bone = armature.pose.bones[stood]
            if sum(max(abs(key.value) for key in keys) > IkFold.STILL for keys in curves[3 * at : 3 * at + 3]) > 1:
                held = self._free_of_limits(bone)
                if stood != name:
                    self._free_of_limits(armature.pose.bones[name])
                if held:
                    self._held_within(bone, held)
            if any(con.type == RigUtils.LIMITS["rotation_euler"] for con in bone.constraints):
                RigUtils.limits_last(bone)
        self._track("attrs", con, {"pole_angle": con.pole_angle})
        con.pole_angle, sides = fold.beside()
        beside, above = con.pole_target, armature.pose.bones[solved[0]].parent
        way = math.copysign(1.0, self._hold(armature, above and above.name).determinant() * self._world(beside.parent).determinant())
        for axis, keys, by in zip((1, 2), sides, (1.0, way)):  # it goes round the other way in what is mirrored
            self._told_by_reach(far, beside, "location", axis, [key._replace(value=key.value * by, before=(key.before[0], key.before[1] * by), after=(key.after[0], key.after[1] * by)) for key in keys])

    @staticmethod
    def _one_value(keys: Sequence[FoldKey]) -> Optional[float]:
        """The one value of a fold's curve *keys*, where it has one."""
        values = [key.value for key in keys]
        return values[0] if max(values) - min(values) < IkFold.STILL else None

    def _told_by_reach(self, far: Any, owner: Any, path: str, index: Optional[int], keys: Sequence[FoldKey]) -> None:
        """Set the number *path* (its *index*) of *owner* by the curve *keys* over what the empty *far* holds
        of how far a chain's goal is (:meth:`_reach_told`); by its one value where it has one."""
        still = self._one_value(keys)
        if still is not None:
            if index is None:
                setattr(owner, path, still)
            else:
                getattr(owner, path)[index] = still
            return
        fc = RigUtils._driver_add(owner, path, index)
        fc.driver.type = "SCRIPTED"
        RigUtils.add_prop_var(fc, "x", far, f'["{IkFold.REACH}"]')
        fc.driver.expression = "x"
        IkFold.write(fc, keys)
        self._drivers.append(owner.id_data)
        self._track("driver", owner.id_data, fc)
