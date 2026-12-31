# !/usr/bin/python
# coding=utf-8
"""What was made of a scene file, stood and played as the file says.

:class:`_NodeLanding` takes the objects and bones made of a file's nodes and the nodes
themselves (a ``ptk.PlacedNodes``: ``ptk.MaNodes``, ``ptk.FbxNodes``), and gives each its
place, its rest and its keys, whichever format the file is of.

Each node is one product. ``left @ local @ right`` is what its object or bone
holds, *local* the file's own place of it over its parent, *right* what Blender
draws it turned by (a camera's axis, a bone's direction, the size it was bound
at) and *left* its parent's *right* undone. Where the product only scales a
curve, or moves it to another axis, the file's curve lands with its keys; where
it mixes several, the mix is fitted at their keys.
"""

import contextlib
import logging
import math
from typing import Any, Callable, Collection, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.units import Units
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.node_utils.properties import Properties
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._node_tail import NodeTail
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._own_limits import OwnLimits
from blendertk.rig_utils._rig_graph_settings import SettingPlugs
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shape_weights import ShapeWeights


class _Within(NamedTuple):
    """What holds one channel of a node's own within its limits: the channel of its target it lands on alone,
    their ends there, and what that holds of the node's number (``value * factor + shift``)."""

    channel: int
    ends: Tuple[Optional[float], Optional[float]]
    factor: float
    shift: float


class _Holding(NamedTuple):
    """How a node was last held within its limits (:meth:`_NodeLanding._settle_limits`): the names of its
    limits here, the channels whose curves hold themselves, those nothing holds that go past, the axes whose
    size is held below none, the properties that say the limits no limit here does, and the channels whose
    least is ever past their most."""

    limits: Sequence[str] = ()
    held: Collection[Tuple[str, int]] = ()
    past: Sequence[Tuple[str, int]] = ()
    below: Collection[int] = ()
    said: Collection[str] = ()
    crossed: Collection[Tuple[str, int]] = ()


class _Turns:
    """What the landing asks of a turn's 3 x 3 matrix."""

    #: How far, in degrees, a turn about each axis is probed by: no quarter or half turn,
    #: which would leave one axis where another was.
    PROBE = 37.0
    #: ``cos`` of a middle angle at or below which the other two turn about one axis: what
    #: single precision tells from none, as Blender reads a turn (``Matrix.to_euler``).
    LOCK = 16.0 * float(np.finfo("f4").eps)

    @staticmethod
    def near(a: Any, b: Any, within: float = 1e-6) -> bool:
        return bool(np.abs(np.asarray(a) - np.asarray(b)).max(initial=0.0) <= within)

    @classmethod
    def about(cls, steps: Any) -> List[Tuple[int, float]]:
        """``[(channel, sign)]`` per one of *steps*, each a turn by :attr:`PROBE` about one of
        the file's axes: the target's axis it turns about, and which way. ``[]`` where one
        turns about no axis of the target's, or two about one."""
        onto = []
        for step in steps:
            axis = np.array([step[2, 1] - step[1, 2], step[0, 2] - step[2, 0], step[1, 0] - step[0, 1]])
            axis /= 2.0 * np.sin(np.radians(cls.PROBE))
            channel = int(np.abs(axis).argmax())
            if not cls.near(np.abs(axis), np.eye(3)[channel], 1e-4):
                return []
            onto.append((channel, float(np.sign(axis[channel]))))
        return onto if sorted(channel for channel, _sign in onto) == [0, 1, 2] else []

    @staticmethod
    def mode(axes: Sequence[Tuple[int, float]], order: str) -> str:
        """The rotation mode that turns in *order* (the file's, ``"XYZ"`` style) about the
        target's axes *axes* (:meth:`about`, one per file axis)."""
        return "".join("XYZ"[axes["XYZ".index(a)][0]] for a in order.upper())

    @classmethod
    def read_back(cls, degrees: Any) -> bool:
        """Whether the XYZ angles *degrees* are those their turn is read back as, by Blender
        (``Matrix.to_euler``) and by a writer stating a quaternion's turn: of its two
        spellings within a half turn, ``(x, y, z)`` and ``(x + 180, 180 - y, z + 180)``, the
        one of the least sum (on a tie, the one whose ``y`` is within a quarter turn); at a
        lock (``y`` a quarter turn), the one with no ``z``. An angle past a half turn is never
        one, nor one at a negative half turn: a writer spells a half turn positive
        (:meth:`half_up`), so a node set to -180 keeps its angles."""
        a = np.asarray(degrees, dtype=float)
        within = 1e-6 * max(1.0, float(np.abs(a).max()))
        if (np.abs(a) > 180.0 + within).any() or (a < -180.0 + within).any():
            return False
        if abs(np.cos(np.radians(a[1]))) <= cls.LOCK:
            return abs(a[2]) <= within
        twin = (np.array((a[0] + 180.0, 180.0 - a[1], a[2] + 180.0)) + 180.0) % 360.0 - 180.0
        least, other = float(np.abs(a).sum()), float(np.abs(twin).sum())
        return least < other - within or (abs(least - other) <= within and abs(a[1]) <= 90.0)

    @staticmethod
    def half_up(degrees: Any) -> Any:
        """*degrees*, rows of XYZ-style angles a frame, each column whose first angle is a
        negative half turn (to what single precision leaves) a whole turn on, the play with it:
        how a turn with no angles of its own (a quaternion's) is spelled. Of a half turn's two
        spellings the positive one is then the one :meth:`read_back` reads back, and a node
        set to -180 is one that holds its angles."""
        held = np.array(degrees, dtype=float)
        if len(held):
            within = 1e-6 * max(1.0, float(np.abs(held[0]).max()))
            held[:, held[0] < -180.0 + within] += 360.0
        return held


class _Place:
    """How one node of the file lands on one object or pose bone."""

    def __init__(self, nodes: Any, path: List[int], left: Any, sizes: Any, right: Any, signs: Any = None):
        """*path* is the node and those between it and what its target hangs
        from, the nearest first; *left* takes the local place into the target's
        channels, *sizes* its turn and size alone (a bone that sets its parent's
        scale aside has the two apart); *right* turns what is drawn. *signs* are
        the node's own the target rests at (:attr:`_Bone.signs`), its size counted by them."""
        self.nodes, self.path = nodes, path
        self.left, self.sizes, self.right = left, sizes, right
        self.signs = np.ones(3) if signs is None else signs
        #: Where the target stands at the one point its node turns and sizes about
        #: (``PlacedNodes.origin``): how far that point is from the node's translate, in
        #: the target's channels, which its location then is (an object holds the rest in
        #: its delta location, a bone in where it rests). ``None`` where it does not.
        self.offset: Any = None
        #: The turn its target ends turned by past its own (``NodeTail``), as a 3 x 3: what its
        #: channels turn it by is the rest. ``None`` where it ends at its own.
        self.tail: Any = None
        #: ``(the point its target's origin is at, how far its parent's inverse holds that off, whether
        #: its target stands by the point it turns about)`` where that is another than the origin
        #: (``NodeTail.set_pivot``), so the target's location is the node's translate all the same;
        #: ``None`` where the origin is that point, or swings.
        self.hinge: Optional[Tuple[Any, Any, bool]] = None
        self._part = None

    def at(self, moves: Optional[Dict[int, Any]] = None) -> Any:
        """The target's matrix: ``(n, 4, 4)``, one at rest without *moves*
        (``{node: its sampled properties}``)."""
        place = np.eye(4)[None]
        for uid in self.path:
            held = (moves or {}).get(uid)
            here = self.nodes.local(uid, held)
            place = (here if held is not None else here[None]) @ place
            if uid != self.path[0]:  # that one's is what takes it into the target (:meth:`_NodeLanding._through`)
                place = self.nodes.within(uid, np.eye(4)) @ place
        place = place @ self.right
        out = np.broadcast_to(np.eye(4), place.shape).copy()
        out[:, :3, 3] = place[:, :3, 3] @ self.left[:3, :3].T + self.left[:3, 3]
        out[:, :3, :3] = self.sizes @ place[:, :3, :3]
        return out

    @property
    def part(self) -> Optional[Tuple[Any, Any, Any]]:
        """``(turn before, turn after, size per axis as (file axis, factor))``
        where the file's turn and size stay apart in the target, else ``None``."""
        if self._part is None:
            self._part = self._parted() or ()
        return self._part or None

    def _parted(self):
        if len(self.path) != 1:
            return None
        size = np.cbrt(abs(np.linalg.det(self.sizes)))
        if size < 1e-12:
            return None
        before = self.sizes / size
        if not _Turns.near(before @ before.T, np.eye(3), 1e-5):
            return None
        turn, tilt = self.right[:3, :3], None
        found = self._bare(turn)
        if found is None:
            # A bone at its joint's orient alone (``_NodeLanding._untilt``): what is drawn
            # undoes the fixed turn after the node's own, which an even size passes through.
            tilt, own = self.nodes.axes(self.path[0])[1], self.nodes.setting(self.path[0], self.nodes.MOVES[2])
            if tilt is None or not _Turns.near(own, own[0], 1e-6 * max(1.0, float(np.abs(own).max()))):
                return None
            found = self._bare(tilt[:3, :3] @ turn)
            if found is None:
                return None
        axes, factors, bare = found
        factors = np.abs(factors) * self.signs[axes]
        after = bare / factors
        flip = np.sign(np.linalg.det(before) * np.linalg.det(after))
        if tilt is not None:
            after = np.linalg.inv(tilt[:3, :3]) @ after
        return before, after * flip, [(int(a), float(size * f * flip)) for a, f in zip(axes, factors)]

    @classmethod
    def slides_off(cls, own: Any, over: Any) -> bool:
        """Whether a bone whose translate plays takes it in the axes of the bone it hangs from
        (its Local Location off), where each of the file's channels has one of its own: its
        joint's axes *own* stand turned from its parent joint's, *over*, by other than a trade
        of axes, so its own rest's would take each channel in two or three."""
        return cls._bare(np.linalg.inv(own[:3, :3]) @ over[:3, :3]) is None

    @staticmethod
    def climb(at: Any, above: Callable[[Any], Any], keeps: Callable[[Any], bool]) -> Iterable[Tuple[Any, bool]]:
        """``(each bone over *at*, whether all of its size reaches *at*'s own)``, the nearest first:
        by what a bone hangs from (*above*, None under none), and whether it sets the size of that
        one aside (*keeps*)."""
        over = above(at)
        while over is not None:
            yield over, not keeps(at)
            at, over = over, above(over)

    @staticmethod
    def _bare(turn: Any) -> Optional[Tuple[Any, Any, Any]]:
        """``(the file axis each of the target's is, its factor, the two as a matrix)`` where
        *turn* only trades and sizes axes, else ``None``."""
        axes = np.abs(turn).argmax(axis=0)
        factors = turn[axes, range(3)]
        bare = np.zeros((3, 3))
        bare[axes, range(3)] = factors
        if sorted(axes) != [0, 1, 2] or not _Turns.near(turn, bare, 1e-5 * np.abs(factors).max()):
            return None
        return axes, factors, bare

    def split(self, moves: Optional[Dict[int, Any]] = None) -> Tuple[Any, Any, Any]:
        """``(locations, turns, sizes)`` of :meth:`at`, the turns as matrices; the locations
        less what stands apart from them (:attr:`offset`)."""
        place = self.at(moves)
        where = place[:, :3, 3] if self.offset is None else place[:, :3, 3] - self.offset
        if self.hinge is not None:
            uid, move = self.path[0], self.nodes.MOVES[0]
            held = ((moves or {}).get(uid) or {}).get(move)
            held = np.repeat(self.nodes.setting(uid, move)[None], len(place), axis=0) if held is None else held
            where = (held + self.hinge[1]) @ self.left[:3, :3].T + self.left[:3, 3]
        if self.part is not None:
            before, after, sizes = self.part
            uid, scale = self.path[0], self.nodes.MOVES[2]
            held = dict((moves or {}).get(uid) or {})
            size = held.get(scale)
            if size is None:
                size = np.repeat(self.nodes.setting(uid, scale)[None], len(place), axis=0)
            held[scale] = np.ones((len(place), 3))
            turns = self._own(before @ self.nodes.local(uid, held)[:, :3, :3] @ after)
            return where, turns, np.stack([size[:, a] * f for a, f in sizes], axis=1)
        turns = place[:, :3, :3]
        sizes = np.linalg.norm(turns, axis=1) * np.where(np.linalg.det(turns) < 0, -1.0, 1.0)[:, None]
        safe = np.where(np.abs(sizes) < 1e-12, 1.0, sizes)
        return where, turns / safe[:, None, :], sizes

    def hinges(self, held: Optional[Mapping[str, Any]] = None) -> Tuple[Any, Any]:
        """``(its target's delta location, how far the point it turns about stands off its origin)``
        (:attr:`hinge`), a row each at rest or as its node's settings are *held*
        (``PlacedNodes.sampled``): the first along what its channels count from, the second
        along its own turned axes."""
        nodes, uid, (center, moved, stands) = self.nodes, self.path[0], self.hinge
        size = (held or {}).get(nodes.MOVES[2], nodes.setting(uid, nodes.MOVES[2]))
        pivots = [(held or {}).get(name, rest) for name, rest in zip(nodes.PIVOTS, nodes.pivots(uid))]
        about, off = (np.atleast_2d(row) for row in nodes.hinged(pivots, size, center))
        ways = self.left[:3, :3]
        size = np.atleast_2d(size)
        # along its axes as its size mirrors them, which is how Blender turns the point too
        signs = np.sign(np.stack([size[:, axis] * factor for axis, factor in self.part[2]], axis=1))
        off = np.cbrt(abs(np.linalg.det(ways))) * off @ self.part[1] * signs
        delta = (about - moved) @ ways.T
        return (delta if stands else delta - off), off

    def _own(self, turns: Any) -> Any:
        """*turns* less what the target ends turned by (:attr:`tail`)."""
        return turns if self.tail is None else turns @ self.tail.T

    def ends(self) -> Optional[Any]:
        """The turn past its own its target has to end turned by for each angle of its node to be
        one of its own (:attr:`tail`): where the node stands with no turn of its own. ``None``
        where it needs none, or none would do."""
        if self.part is None or self.axes():
            return None
        before, after, _sizes = self.part
        _move, rotate, scale = self.nodes.MOVES
        none = before @ self.nodes.local(self.path[0], {rotate: np.zeros((1, 3)), scale: np.ones((1, 3))})[0, :3, :3] @ after
        was, self.tail = self.tail, none
        axes, self.tail = self.axes(), was
        return none if axes else None

    def axes(self) -> List[Tuple[int, float]]:
        """``[(channel, sign)]`` per axis the file turns the node about, where the
        target is turned by the same amount about one of its own; ``[]`` where
        it rests turned from the file's zero, or an axis tilts on the way."""
        if self.part is None:
            return []
        before, after, _sizes = self.part
        degrees = np.vstack([np.zeros(3), np.eye(3) * _Turns.PROBE])
        _move, rotate, scale = self.nodes.MOVES
        turns = self._own(before @ self.nodes.local(self.path[0], {rotate: degrees, scale: np.ones((4, 3))})[:, :3, :3] @ after)
        if not _Turns.near(turns[0], np.eye(3), 1e-4):
            return []
        return _Turns.about(turns[1:])

    def ways(self) -> List[Tuple[int, float]]:
        """``[(channel, sign)]`` per axis of the file: which of the target's lies along it
        before the node turns, whatever turns it after (:meth:`axes` holds of that too); ``[]``
        where one lies along none, or where the turn is not the node's alone: a root of a file
        whose writer turned the scene (``PlacedNodes.own_axes``) states no order of its own."""
        nodes = self.nodes
        if self.part is None or not nodes.own_axes and nodes.nodes[self.path[-1]].parent not in nodes.nodes:
            return []
        onto = [(int(np.abs(axis).argmax()), axis) for axis in self.part[0].T]
        if any(not _Turns.near(np.abs(axis), np.eye(3)[channel], 1e-4) for channel, axis in onto):
            return []
        return [(channel, float(np.sign(axis[channel]))) for channel, axis in onto]


class _Bone:
    """One joint of the file as the bone an importer made of it."""

    def __init__(self, uid: int, name: str, above: Optional[int]):
        self.uid, self.name, self.above = uid, name, above
        self.children: List[int] = []
        self.leaves: List[int] = []  # joints under it the importer was told to leave out
        self.turn = np.eye(4)
        self.rest = np.eye(4)
        self.base = np.eye(4)  # where it rests, measured from its node's own point: what is under it counts from there
        self.ends: List[Any] = []  # where the joints under it stand, in the armature
        self.length = 1.0
        self.said: Optional[float] = None  # how long the file says it is (``PlacedNodes.length``), in the armature's frame
        self.radius: Optional[float] = None  # how wide its joint is drawn (``PlacedNodes.girth``), half of it, in the joint's own space
        self.tail_radius: Optional[float] = None  # and at its tail (``PlacedNodes.tail_radius``), half its head's unless the file says
        self.reaches = False  # something under it stands apart from its head
        self.size: Any = None  # the size its node was bound at, along the node's axes, where it had one
        self.signs = np.ones(3)  # below zero along each axis the node's own size was then (``PlacedNodes.mirrored``)
        self.leans = False  # it was bound with its axes askew to each other, turned in something of an uneven size
        self.apart = False  # sets its parent's scale aside
        self.sized_by: Optional[int] = None  # the bone whose size it takes in that one's stead (:meth:`_NodeLanding._sized_by`)
        self.passed: List[int] = []  # and those between whose size that lacks
        self.aside = np.ones(3)  # and what its own size is counted by for it (:meth:`_NodeLanding._aside`)
        self.counts: Any = None  # where its turn counts from, seen from its rest (:meth:`_NodeLanding._count_turn`)
        self.slides_own = True  # its location runs along its own rest, else its parent's (Local Location)
        self.right = np.eye(4)


class _NodeLanding:
    """Stands and plays the objects made of a file's nodes.

    A format fills in what it states its own way: what an object's data takes of its node
    (:meth:`_stand_data`), and :attr:`WEIGHT`.
    """

    #: The setting a shape's curve keys, and what one of it is on a key's slider.
    WEIGHT: Tuple[str, float] = ("weight", 1.0)
    #: The note that says which axes a bone's location runs along (``Settings``: its Local
    #: Location), where a writer found it to be other than a landing makes it.
    SLIDES_OWN = "useLocalLocation"
    #: The attribute of a joint that says how its bone takes its parent's size (its Inherit
    #: Scale), where that is neither all of it nor, as Maya's joint says, none.
    TAKES_SIZE = "inheritScale"
    #: ``{how a key leaves: the word a channel record has for it}``.
    INTERPOLATIONS = {"step": "step", "stepnext": "step", "linear": "linear", "bezier": "smooth"}

    def __init__(
        self,
        nodes: Any,
        objects: Mapping[int, Any],
        bones: Mapping[int, Tuple[Any, str]],
        shapes: Optional[Mapping[int, List[Tuple[Any, Optional[Callable]]]]] = None,
        *,
        align_bones: bool = False,
        global_scale: float = 1.0,
        anim_offset: float = 0.0,
        logger: Any = None,
        held: Optional[Mapping[int, int]] = None,
        faults: Optional["ptk.Containment"] = None,
    ):
        """
        Parameters:
            nodes: The file's, a ``ptk.PlacedNodes``.
            objects: The object made of each node.
            bones: The ``(armature, bone name)`` made of each joint.
            shapes: The key blocks made of each blend shape target, each with its share of
                the target's weight (``share(weights) -> values``; ``None`` for all of it).
            align_bones: Point each bone at its children, as *automatic bone
                orientation* does, where the file's axes point another way.
            global_scale: The import's own scale.
            anim_offset: Frames added to every key.
            held: ``{an armature's place among *objects*: the node whose object it hangs
                under}``, of each that stands for no node, but in that one's own frame.
            faults: Holds a fault to the node it is met at, of a caller that lands them all
                again without it.
        """
        self.faults = faults or ptk.Containment(strict=True)
        self.nodes, self.log = nodes, logger or logging.getLogger(__name__)
        self.align, self.offset = align_bones, float(anim_offset)
        self._sizes_keyed: Optional[set] = None  # the nodes a take keys the size of, read once
        self.upright = nodes.upright.copy()
        self.upright[:3, :3] *= self._scale(global_scale)
        turn = self.upright[:3, :3] / self.unit
        #: The turn that stands the file up, where its up axis is not the scene's: a node at
        #: the scene's root holds it in its delta rotation (:meth:`_stand_up`), so its
        #: rotation is its node's own. ``None`` where the file stands as the scene does, or
        #: its writer turned the scene into the file's axes (``PlacedNodes.own_axes``): a
        #: root then holds that turn among its own, and lands as the two make it.
        stands = nodes.own_axes and np.linalg.det(turn) > 0.0 and _Turns.near(turn @ turn.T, np.eye(3), 1e-6)
        self._up = turn if stands and not _Turns.near(turn, np.eye(3)) else None
        #: The turn a root of a file that is up as the scene is may still stand up by: what
        #: stands a Y-up scene up, which such a file states as the root's rotate axis.
        self._raised = np.array(ptk.SceneCrossing().turn) if stands and self._up is None else None
        #: ``{node: the turn its object holds}`` of each that stands up in its delta rotation.
        self._stood_up: Dict[int, Any] = {}
        #: ``{node: its orient}`` of each node placed as a joint is whose object rests at
        #: that orient in its delta rotation (:meth:`_orient`).
        self._orients: Dict[int, Any] = {}
        #: ``{node: the turn its object ends turned by past its own}`` (:meth:`_end`).
        self._ends: Dict[int, Any] = {}
        #: What :meth:`play` keyed: ``{take: {object, mesh keys or camera: its action}}``.
        self.actions: Dict[str, Dict[Any, Any]] = {}
        #: ``{(an action, data path, index): what each animation layer gives it}``
        #: (``ptk.NodeChannel.layers``), of each curve that plays them together (:meth:`layers`).
        self._layers: Dict[Tuple[Any, str, int], List[Any]] = {}
        #: ``{(an action, the path of an object or a bone in it): the four curves}`` that turn it
        #: as the app the file came from keys it, in the place of the three angles landed
        #: (:meth:`turned`); ``None`` where no four do.
        self._fours: Dict[Tuple[Any, str], Optional[List[Any]]] = {}
        #: The nodes whose own switch something plays (:meth:`stand`).
        self.switched: Set[int] = set()
        self._showing: Dict[int, bool] = {}  # :meth:`_shows`, by node
        self.objects: Dict[int, Any] = dict(objects)
        self.bones: Dict[int, Tuple[Any, str]] = dict(bones)
        self._called: Dict[int, str] = {}  # each object by the name it landed with (:meth:`_meet`)
        self.shapes = dict(shapes or {})
        self.paced: Dict[str, str] = {}  # each object keyed in place, at as many frames as it takes, to go about its pivot, and why (:meth:`_pace`)
        #: Each bone whose node's size is keyed past none into a mirror over nodes that set it aside, and why that is said:
        #: a bone that takes no size of the one above it takes its mirror still.
        self.mirrors: Dict[str, str] = {}
        self.overshot: Dict[str, str] = {}  # each shape key a weight takes past what Blender holds (``ShapeWeights.overshot``)
        self._rights: Dict[int, Any] = {}
        #: Each node measured from the point it turns about (:meth:`_center`): how far what
        #: it draws and holds was moved to there, and, where that point is its own, how far
        #: the point stands from its translate.
        self._shifts: Dict[int, Any] = {}
        self._offsets: Dict[int, Any] = {}
        #: ``{node: (the point its object's origin is at, what of how far that is moved its parent's inverse
        #: holds, whether a constraint stands it)}`` of each that turns about another (:meth:`_hinge`).
        self._hinged: Dict[int, Tuple[Any, Any, bool]] = {}
        self._moved: Dict[int, Any] = {}
        self._skeletons: Dict[Any, Dict[int, _Bone]] = {}
        self._bound: Dict[Any, Any] = {}
        self._skins: Set[int] = set()  # the skinned meshes, stood where bound: their joints alone move them
        self._held = dict(held or {})
        self._key_of: Dict[Any, int] = {}
        #: The node whose frame each object is, or holds what hangs under it in.
        self._id_of: Dict[Any, int] = {}
        self._know(self.objects)
        #: Each lock of the file that no lock here holds (:meth:`_lock`): ``node.family``.
        self.unlocked: List[str] = []
        #: ``{(a node, whether its target is a bone): {a family: its axes}}`` whose limits no channel of the
        #: target's holds (:meth:`_limit`), or no limit of Blender's (:meth:`_settle_limits`).
        self._unlimited: Dict[Tuple[int, bool], Dict[str, List[int]]] = {}
        #: ``{(a node, whether its target is a bone): {a family: (the path it lands on, the order a turn is
        #: held in, {an axis: what holds it})}}`` to be held once what plays is keyed.
        self._limited: Dict[Tuple[int, bool], Dict[str, Tuple[str, str, Dict[int, _Within]]]] = {}
        #: ``{one of those: how it was last settled}``; and the axes each bone rested on at first.
        self._holding: Dict[Tuple[int, bool], _Holding] = {}
        self._rested: Dict[int, Any] = {}
        #: ``{a node whose limits are keyed: {a take: {an end of one, or its switch: what plays it}}}``, and
        #: those of them that are keyed here.
        self._limit_moves: Dict[int, Dict[str, Dict[str, Any]]] = {}
        self._limits_keyed: Set[Tuple[int, str, str]] = set()

    @staticmethod
    def _scale(global_scale: float) -> float:
        """What a meter of the file is in the scene's units."""
        return global_scale / Units.metres_per("internal")

    @staticmethod
    def keep_time(fps: float, own_fps: float, logger: Any = None) -> None:
        """Play the scene at *fps*, the rate a file is told in, and say so where its own,
        *own_fps*, is another: the scene keeps its rate then, and each key its second."""
        if abs(CoreUtils.frame_rate() - fps) > 1e-4:
            CoreUtils.set_frame_rate(fps)
        if logger is not None and abs(own_fps - fps) > 1e-4:
            logger.info(
                f"The scene keeps its {fps:g} frames a second: what came in at {own_fps:g} "
                "plays at the speed it had, its keys between whole frames where they fall there."
            )

    def _contain(self, what: str, uid: int, name: str, run: Callable[..., Any], *args: Any) -> Any:
        """Have *run* give node *uid*, *name* here, *what* it does of *args*, and return what that does: a
        fault in it costs that node alone (``ptk.Containment.step``)."""
        return self.faults.step((what, uid), f"{name}: {what} could not be given: it lands without", run, *args)

    # -------------------------------------------------------------- at rest
    def stand(self, takes: Iterable[str] = (), switched: Iterable[int] = ()) -> None:
        """Build every skeleton's rest, then stand each bone and object where the
        file does. A joint that slides in one of *takes* is held to its parent's
        end by nothing. *switched*: the nodes whose own switch something plays: one that
        is off at rest hides nothing for good (:meth:`show`)."""
        from mathutils import Matrix

        self.switched, self._showing = set(switched), {}
        moving = [self.nodes.curves(take) for take in takes]
        for uid, obj in self.objects.items():
            self._rights[uid] = np.eye(4) if obj.type == "ARMATURE" or uid not in self.nodes.nodes else self._untilt(uid) @ self.nodes.drawn(uid)
            cube = NodeUtils.lattice_cube(obj)  # what the file's unit cube is in it
            if cube is not None:
                self._rights[uid] = self._rights[uid] @ np.linalg.inv(cube)
        self._center(moving)
        for uid, obj in self.objects.items():
            if obj.parent is None or self._rides(uid):
                self._stand_up(uid, obj)
        for uid, obj in self.objects.items():
            self._orient(uid, obj)
        for obj in self.objects.values():
            if obj.type == "ARMATURE":
                self._skeletons[obj] = self._measured(obj)

        def stand_bone(uid: int, bone: _Bone, obj: Any, bones: Mapping[int, _Bone]) -> None:
            self._count_turn(uid, bone, obj)
            if bone.sized_by is not None:
                RigUtils.take_size(obj.pose.bones[bone.name], bones[bone.sized_by].name)
            place = self.place_of(uid, bone=True)
            self._set(obj.pose.bones[bone.name], place)
            self._lock(obj.pose.bones[bone.name], uid, place)
            self._limit(obj.pose.bones[bone.name], uid, place)

        for obj, bones in self._skeletons.items():
            self._build(obj, bones, moving)
            for uid, bone in bones.items():
                self._contain("the place", uid, bone.name, stand_bone, uid, bone, obj, bones)
        self._conceal()
        skinned = []

        def stand_object(uid: int, obj: Any) -> None:
            obj.hide_viewport = obj.hide_render = not self._shows(self._held.get(uid, uid))
            if uid in self._held:  # in its holder's own frame
                obj.matrix_parent_inverse = Matrix(self._under(obj)[1].tolist())
                return
            if uid not in self.nodes.nodes:  # the skeleton's own group: the file's axes
                self._set_matrix(obj, self.upright)
                return
            self._stand_data(uid, obj)
            if self._skinned(uid):
                self._stand_skin(uid, obj)
                self._lock(obj, uid, None)
                self._limit(obj, uid, None)
                skinned.append(uid)
                return
            self._hang(uid, obj)
            self._end(uid, moving)
            place = self.place_of(uid)
            self._set(obj, place)
            self._lock(obj, uid, place)
            self._limit(obj, uid, place)
            if place.tail is not None:
                NodeTail.set_turn(obj, place.tail.tolist())
            if place.hinge is not None:
                NodeTail.set_pivot(obj, place.hinges()[1][0].tolist(), stands=place.hinge[2])

        for uid, obj in self.objects.items():
            self._contain("the place", uid, obj.name, stand_object, uid, obj)
        if self.unlocked:
            self.log.info(f"{len(self.unlocked)} lock(s) left off, their axes landing on no one channel here: {', '.join(self.unlocked[:8])}{' ...' if len(self.unlocked) > 8 else ''}")
        self._ride()
        self._skins = set(skinned)
        self._hang_skins(skinned, moving)

    #: A target's own channels, as Blender names them (:meth:`rests`).
    OWN = ("location", "rotation_mode", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")

    def rests(self) -> List[Tuple[Tuple[str, str], Dict[str, Any]]]:
        """``[((an object's name, its bone or ""), {channel: values})]``: each object and bone,
        by name, as a later step may put another object in its place, whose node a constraint
        holds (``PlacedNodes.rest``), with its own channels at the node's own beneath it,
        landed as every node is (:meth:`_set`), its turn whole too (``turn``, a quaternion)
        for a mode the build sets since, and the axes a bone rests on, which its rig may turn
        (``axes``). It stands where the file shows it until its
        constraint is built; then those are its own (``ScenePlaces.hold_rests``). Its rests
        by Maya's names too (``said``) where they are not where it stands
        (``PlacedNodes.rests_apart``)."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        out = []
        for uid in self.nodes.nodes:
            rest = self.nodes.rest(uid)
            if not rest or (uid not in self.bones and (uid not in self.objects or uid in self._skins)):
                continue
            if uid in self.bones:
                obj, name = self.bones[uid]
                target, place = obj.pose.bones[name], self.place_of(uid, bone=True)
            else:
                target, place = self.objects[uid], self.place_of(uid)
            stood = self._own_of(target)
            self._set(target, place, {uid: {name: np.asarray(value, "f8")[None] for name, value in rest.items()}})
            own = dict(self._own_of(target), turn=tuple(target.matrix_basis.to_quaternion()), said=self.nodes.rests_apart(uid))
            if uid in self.bones:
                own["axes"] = RigGraphBuilder.rested(target)
            out.append(((target.id_data.name, target.name if uid in self.bones else ""), own))
            for name, values in stood.items():
                setattr(target, name, values)
        return out

    @classmethod
    def _own_of(cls, target: Any) -> Dict[str, Any]:
        """*target*'s own channels (:attr:`OWN`), as values that outlive it."""
        return {name: getattr(target, name) if name == "rotation_mode" else tuple(getattr(target, name)) for name in cls.OWN}

    #: Each family of a node's channels, as Blender names its locks.
    LOCKS = ("lock_location", "lock_rotation", "lock_scale")

    def _lock(self, target: Any, uid: int, place: Optional[_Place]) -> None:
        """Lock *target*'s channels as node *uid* locks its own (``PlacedNodes.locks``): each
        locked axis on the channel it lands on, a family locked whole locked whole. An axis
        that lands on no one channel (the target's channels mix the node's, or hold another
        node's too) is told in :attr:`unlocked`, never guessed."""
        for family, held in self.nodes.locks(uid).items():
            name = self.LOCKS[self.nodes.MOVES.index(family)]
            lands = None if place is None or len(place.path) != 1 else self._lands(place, family)
            if lands is None and not all(held):
                self.unlocked.append(f"{self.nodes.nodes[uid].path}.{family}")
                continue
            flags = list(getattr(target, name))
            for axis, on in enumerate(held):
                if on:
                    flags[axis if lands is None else lands[axis]] = True
            setattr(target, name, flags)

    #: The channels of a target each family of a node's lands on (``RigUtils.LIMITS``).
    PATHS = ("location", "rotation_euler", "scale")

    def _limit(self, target: Any, uid: int, place: Optional[_Place]) -> None:
        """Have *target*'s channels held within the limits of node *uid*'s own
        (``PlacedNodes.limits``), once what plays them is keyed (:meth:`_settle_limits`); those of
        a joint's turn an IK gives, by its bone's IK limits where they can. A family none of its channels hold is
        kept as the node's settings are, by name (:meth:`hold`)."""
        boned = target != self.objects.get(uid)
        for family, held in self.nodes.limits(uid).items():
            path = self.PATHS[self.nodes.MOVES.index(family)]
            ways = None if place is None or len(place.path) != 1 else self._ways(target, place, family)
            if ways is None:
                self._unlimited.setdefault((uid, boned), {})[family] = sorted(held)
                continue
            sides, order = {}, ""
            for axis, ends in held.items():
                channel, factor, shift = ways[axis]
                ends = tuple(None if end is None else end * factor + shift for end in ends)
                sides[axis] = _Within(channel, ends if factor > 0.0 else ends[::-1], factor, shift)
            if family == self.nodes.MOVES[1]:
                if self.nodes.chained(uid) and RigUtils.limit_ik(target, {side.channel: side.ends for side in sides.values()}):
                    continue
                order = _Turns.mode([way[:2] for way in ways], self.nodes.order(uid))
            self._limited.setdefault((uid, boned), {})[family] = path, order, sides

    def _limits_on(self, uid: int, target: Any, boned: bool) -> Tuple[Dict[str, Tuple[str, Dict[int, _Within]]], str]:
        """``({a family of node *uid*'s that limits still hold: (its path, {an axis: what holds it})},
        the order they hold a turn in)`` (:meth:`_limit`), on the axes *target* rests on by now."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        turned = RigGraphBuilder.turned_since(target, self._rested[uid]) if boned else None
        out, order, limits = {}, "", self.nodes.limits(uid)  # none of what a solve has stand past them
        for family, (path, mode, held) in self._limited.get((uid, boned), {}).items():
            if family not in limits:
                continue
            order = mode or order
            out[family] = path, {}
            for axis, side in held.items():
                channel, by = (side.channel, 1.0) if turned is None else RigGraphBuilder.channel_on(path, side.channel, turned)
                out[family][1][axis] = _Within(channel, RigUtils.signed_as(by, side.ends), side.factor * by, side.shift * by)
        if order and turned is not None:
            order = RigGraphBuilder.own_on({"rotation_mode": order}, turned)["rotation_mode"]
        return out, order

    def _limits_played(self, uid: int, boned: bool) -> Dict[str, Any]:
        """What keys or a rig set of the limits of node *uid* (``PlacedNodes.limits_play``), told on one target of
        its: where a rig finds it (:meth:`node_of`)."""
        node = self.node_of(uid)
        return self.nodes.limits_play(uid) if node is not None and bool(node[1]) == boned else {}

    def _settle_limits(self, uid: int, boned: bool, playing: Sequence[Tuple[List[Any], Mapping[Tuple[str, int], Any]]]) -> Tuple[Any, Dict[str, Tuple[str, Optional[int], float, float]]]:
        """Hold what node *uid* landed as, a bone where *boned*, within its limits (:meth:`_limit`), as what
        plays it in every take has them held (``OwnLimits.settle``): over its keys and the file's own range. What
        no limit of Blender's holds is said as the node's settings are, by name (``PlacedNodes.limit_notes``).
        In place of how it was held (:attr:`_holding`), once something keyed it anew: what plays its limits, and
        what reads them, goes on where they are by then. *playing*: the curves that play it in each take, and
        ``{a channel several layers play together: what they come to}`` (:meth:`_settle_each`). Returns what to
        key of it, by :meth:`_key_limits`."""
        arm, name = self.bones[uid] if boned else (self.objects[uid], "")
        target, key = arm.pose.bones[name] if boned else arm, (uid, boned)
        plays, (families, order) = self._limits_played(uid, boned), self._limits_on(uid, target, boned)
        takes, was = [self._take_of(uid, take, *own, families, plays) for take, own in zip(self.actions, playing)], self._holding.get(key)
        before = self._limit_places(uid, target, families, plays, was.below) if was is not None else {}
        lifted = SettingPlugs.lift(arm, (place[:2] for place in before.values()))
        if before:
            RigUtils.read_anew(arm)
        for limit in was.limits if was is not None else ():
            OwnLimits.free(target, limit)
        OwnLimits.free(target, curves=[curve for _frames, curves, *_ends in takes for curve in curves])
        sides = {(path, side.channel): side for path, held in families.values() for side in held.values()}
        turned = {at for at, side in sides.items() if side.factor < 0.0}
        limits = OwnLimits(target, takes, {at: side.ends for at, side in sides.items()}, "AUTO" if order in ("", target.rotation_mode if len(target.rotation_mode) == 3 else "XYZ") else order, lambda *channel: channel in turned)
        had, unlimited = {con.name for con in target.constraints}, self._unlimited.setdefault(key, {})
        for family, (path, held) in families.items():
            left = limits.settle(path, unlike=self._put_apart(family, plays))
            unlimited[family] = sorted(axis for axis, side in held.items() if side.channel in left)
        made = [con for con in target.constraints if con.name not in had]
        RigUtils.call_limits(target, self.nodes.limits_called(uid))
        after = self._limit_places(uid, target, families, plays, limits.below)
        for word in plays:  # one no limit here holds is a property's too
            family, _dot, axis = ptk.RigGraph.limit_of(word)[0].partition(".")
            if after[word][0].endswith("]"):
                unlimited[family] = sorted({*unlimited.get(family, ()), "xyz".index(axis)})
        said = {name: value for family, axes in unlimited.items() if axes for name, value in self.nodes.limit_notes(uid, family, axes).items()}
        for name in (name for name in said if was is None or name not in was.said):  # in the order they are told in
            Properties.give(target, name, said[name])
        if before:
            SettingPlugs.move(arm, [(at, after[word]) for word, at in before.items() if word in after], self._limit_curves(arm), lifted)
            RigUtils.read_anew(arm)
        for name in set(was.said if was is not None else ()) - said.keys():
            del target[name]
        self._holding[key] = _Holding([con.name for con in made], {(curve.data_path, curve.array_index) for curve in limits.held}, limits.past, limits.below, said.keys(), limits.crossed())
        return target, {word: after[word] for word in plays}

    def _limit_curves(self, obj: Any) -> List[Any]:
        """Each curve that plays *obj* in a take, by itself or on a strip, once."""
        found = [fc for _strip, fc in CoreUtils._nla_fcurves(obj)]
        for held in self.actions.values():
            with contextlib.suppress(ReferenceError):  # kept elsewhere by now
                found += AnimUtils._slot_fcurves(held[obj]) if obj in held else ()
        return list({curve.as_pointer(): curve for curve in found}.values())

    def _key_limits(self, uid: int, target: Any, places: Mapping[str, Tuple[str, Optional[int], float, float]]) -> None:
        """Key what plays each end of the limits of node *uid*, landed as *target*, at its one of *places*
        (:meth:`_limit_places`), in each take it is not yet: once where one switch of a turn's is both of the
        node's own."""
        obj, group = target.id_data, "Object" if target == target.id_data else target.name
        for take, moves in self._limit_moves.get(uid, {}).items():
            for word, (path, part, *unit) in places.items():
                if word not in moves or (uid, take, word) in self._limits_keyed:
                    continue
                self._limits_keyed.add((uid, take, word))
                bag = self._bag(obj, take)
                if bag.fcurves.find(path, index=part or 0) is None:
                    self._direct(bag, path, part or 0, group, moves[word], *unit, on=obj)

    def _playing(self, arm: Any, channels: Collection[Tuple[str, int]]) -> List[Dict[Tuple[str, int], Any]]:
        """What plays each of *channels* of *arm*, ``(path, index)``, in each take (:attr:`actions`): its curve, or
        where several of its layers do together what they come to, a ``KeyCurve``."""
        read, layered, out = AnimLayers.read(arm), {}, []
        if read is not None:
            layered = {at: curve for at, curve in AnimLayers.alone(arm).items() if at in channels}
            sums = AnimLayers.together({at: parts for at, parts in read[1].items() if at in channels and at not in layered})
            layered.update({at: held if isinstance(held, ptk.KeyCurve) else ptk.KeyCurve([ptk.CurveKey(0.0, held)]) for at, held in sums.items()})
        for action in [keyed.get(arm) for keyed in self.actions.values()]:
            out.append({})
            with contextlib.suppress(ReferenceError):  # kept elsewhere by now, held as it landed
                curves = AnimUtils._slot_fcurves(action) if action is not None else ()
                under = read is not None and any(track.strips[0].action == action for track in arm.animation_data.nla_tracks if len(track.strips))
                out[-1] = layered if under else {at: curve for curve in curves if (at := (curve.data_path, curve.array_index)) in channels}
        return out

    def _settle_each(self, limited: Iterable[Tuple[int, bool]], anew: bool = False) -> None:
        """Hold each of *limited* (a node, whether its target is a bone) within its limits (:meth:`_settle_limits`);
        with *anew*, those alone that something keyed anew since they last were (:meth:`_keyed_anew`). What
        plays an object is read once, for all the nodes it carries: a skeleton's layers are many curves. So what
        plays their limits is keyed once all are held."""
        carried: Dict[Any, Dict[Tuple[int, bool], List[Tuple[str, int]]]] = {}
        for uid, boned in limited:
            with contextlib.suppress(ReferenceError, KeyError):  # a step put something else in its place
                arm, name = self.bones[uid] if boned else (self.objects[uid], "")
                target = arm.pose.bones[name] if boned else arm
                paths = [target.path_from_id(path) for path in (*self.PATHS, *OwnLimits.TURNS)]
                carried.setdefault(arm, {})[uid, boned] = [(path, index) for path in paths for index in range(4)]
        for arm, nodes in carried.items():
            said = f"{arm.name}: what plays it could not be read: it lands without its limits"
            takes = self.faults.step(("its limits", arm.name), said, self._playing, arm, {at for channels in nodes.values() for at in channels})
            settled = []
            with RigUtils.read_once():
                for (uid, boned), channels in nodes.items() if takes is not None else ():
                    playing = []
                    for plays in takes:
                        own = {at: plays[at] for at in channels if at in plays}
                        sums = {at: curve for at, curve in own.items() if isinstance(curve, ptk.KeyCurve)}
                        playing.append(([curve for at, curve in own.items() if at not in sums], sums))
                    if not anew or self._keyed_anew(uid, boned, arm, channels, playing):
                        settled.append((uid, self._contain("its limits", uid, self.nodes.nodes[uid].name, self._settle_limits, uid, boned, playing)))
            for uid, due in settled:
                if due is not None:
                    self._contain("its limits", uid, self.nodes.nodes[uid].name, self._key_limits, uid, *due)

    def hold(self) -> None:
        """Have each node with limits held as it plays in the end, now that nothing keys any anew (its layers, its
        own numbers of a turn: :meth:`_settle_limits`), and tell what holds them."""
        self._meet()
        self._settle_each(self._limited, anew=True)
        found, lost, past, stilled, crossed = [], [], [], [], []
        for uid, boned in dict.fromkeys((*self._limited, *self._unlimited)):
            if uid not in (self.bones if boned else self.objects):
                continue
            try:
                if boned and self.bones[uid][1] not in self.bones[uid][0].pose.bones:
                    continue
            except ReferenceError:  # a step put something else in its place
                continue
            path, holding = self.nodes.nodes[uid].path, self._holding.get((uid, boned), _Holding())
            found += [f"{path}.{at.rpartition('.')[2]}[{index}]" for at, index in sorted(holding.held)]
            past += [f"{path}.{at}[{index}]" for at, index in holding.past]
            crossed += [f"{path}.{at}[{index}]" for at, index in holding.crossed]
            for family, axes in self._unlimited.get((uid, boned), {}).items():
                if axes:
                    lost.append(f"{path}.{family}{''.join('XYZ'[axis] for axis in axes)}")
            words = {ptk.RigGraph.limit_of(word)[0].partition(".")[0] for word in self._limits_played(uid, boned)}
            if self.nodes.MOVES[1] in words and self.nodes.chained(uid):
                stilled.append(f"{path}.{self.nodes.MOVES[1]}")
        if found:
            self.log.info(f"{len(found)} curve(s) hold themselves within their node's limits, which Blender's would hold to another side, by a modifier called {OwnLimits.HELD} (one that repeats a curve goes before it): {self._some(found)}")
        if lost:
            self.log.info(f"{len(lost)} limit(s) told as a property alone, which holds no hand here, for Blender's own would not hold as Maya's: {self._some(lost)}")
        if crossed:
            self.log.warning(f"{len(crossed)} channel(s) are held between limits whose least goes past their most: {self._some(crossed)}. Maya plays them two ways, by its parallel evaluation held to the most, and so they play here. Keep the least below the most")
        if stilled:
            self.log.warning(f"The limits of {len(stilled)} turn(s) an IK gives stay as they stand {ptk.MaUnread.HELD_AT}, for Blender's play by no keys and no driver: {self._some(stilled)}. What plays them is on properties of the node, and goes back with it")
        if past:
            self.log.warning(f"{len(past)} channel(s) go past their node's limits here, where Maya holds them, for no limit of Blender's nor one curve holds them alike: several animation layers play the channel together, or its limits play: {self._some(past)}. Those limits, and what plays them, are properties of the node, and go back with it")

    def _keyed_anew(self, uid: int, boned: bool, arm: Any, channels: Iterable[Tuple[str, int]], playing: Iterable[Tuple[List[Any], Any]]) -> bool:
        """Whether node *uid* is not held as it was last settled: a layer was laid over one of its *channels* since,
        which gives that the keys beneath too, or other curves than then hold themselves of those *playing* it."""
        held, landed = self._holding.get((uid, boned), _Holding()).held, [keyed.get(arm) for keyed in self.actions.values()]
        now = {(curve.data_path, curve.array_index) for curves, _sums in playing for curve in curves if OwnLimits.held_by(curve)}
        return now != set(held) or any((action, *at) in self._layers for action in landed for at in channels)

    def _take_of(self, uid: int, take: str, curves: List[Any], sums: Mapping[Tuple[str, int], Any], families: Mapping[str, Any], plays: Collection[str]) -> Tuple[List[float], List[Any], Mapping[Tuple[str, int], Any], Dict[Tuple[str, int], Any]]:
        """What *take* plays of node *uid*, by *curves* and *sums* (:meth:`_settle_limits`), and of its limits
        (*families*: :meth:`_limits_on`), of which *plays* are what something sets (``OwnLimits``): by their keys
        there, a rig's by what the file has it come to (``PlacedNodes.limits_led``); at each key, and each whole
        frame of those and of the file's own range."""
        told = {word: channel for word, channel in self._limit_moves.get(uid, {}).get(take, {}).items() if word in plays}
        led = {word: rows for word, rows in self.nodes.limits_led(uid, take).items() if word in plays and word not in told and rows[0]}
        keys = [float(at) + self.offset for times in (*(channel.times for channel in told.values()), *(rows[0] for rows in led.values())) for at in times]
        keys += [key.co[0] for curve in curves for key in curve.keyframe_points] + [time for curve in sums.values() for time in curve.times()]
        over = [*keys, *(end + self.offset for end in self.nodes.span or ())]
        frames = sorted({*keys, *range(math.floor(min(over)), math.ceil(max(over)) + 1)}) if keys else []
        at, ends = np.asarray(frames, "f8") - self.offset, {}
        rows = {**{word: channel.sample(at) for word, channel in told.items()}, **{word: np.interp(at, *held) for word, held in led.items()}}
        for family, (path, held) in families.items() if rows else ():
            for axis, side in held.items():
                own, played = f"{family}.{'xyz'[axis]}", []
                if not any(ptk.RigGraph.limit_of(word)[0] == own for word in rows):
                    continue
                for end, still in enumerate(self.nodes.limits(uid)[family][axis]):
                    bound, on = (rows.get(ptk.RigGraph.limit_on(own, end, switch)) for switch in (False, True))
                    if still is not None:
                        still = np.where(True if on is None else on > 0.5, (still if bound is None else bound) * side.factor + side.shift, math.copysign(math.inf, (end - 0.5) * side.factor))
                    played.append(still if still is None else np.broadcast_to(still, len(frames)))
                ends[path, side.channel] = tuple(played)[:: 1 if side.factor > 0.0 else -1]
        return frames, curves, sums, ends

    def _put_apart(self, family: str, plays: Mapping[str, Any]) -> bool:
        """Whether *plays*, what sets the limits of a node, puts two ends of an axis of its turn in force
        apart, both of which one switch of Blender's does."""
        switched = lambda axis: [plays.get(ptk.RigGraph.limit_on(f"{family}.{axis}", end, True)) for end in (0, 1)]  # noqa: E731
        return family == self.nodes.MOVES[1] and any(least != most for least, most in map(switched, "xyz"))

    def _limit_places(self, uid: int, target: Any, families: Mapping[str, Any], plays: Iterable[str], below: Collection[int]) -> Dict[str, Tuple[str, Optional[int], float, float]]:
        """``{word: (the data path, which part of it, a factor, a shift)}`` of the setting that is each end of what
        holds a channel of node *uid*'s, landed as *target*, and its switch (``ptk.RigGraph.limit_of``), and what
        it holds of its number: of a limit of Blender's (*families*: :meth:`_limits_on`; *below*: the axes its size
        is held below none along), or where none holds that end, the property that is the node's own setting."""
        out: Dict[str, Tuple[str, Optional[int], float, float]] = {}
        still = [ptk.RigGraph.limit_on(f"{family}.{'xyz'[axis]}", end, switch) for family, axes in self.nodes.limits(uid).items() for axis, ends in axes.items() for end in (0, 1) if ends[end] is not None for switch in (False, True)]
        for word in dict.fromkeys((*still, *plays)):
            own, end, switch = ptk.RigGraph.limit_of(word)
            family, _dot, axis = own.partition(".")
            path, held = families.get(family, ("", {}))
            side = held.get("xyz".index(axis))
            found = RigUtils.limit_setting(target, path, side.channel, end if side.factor > 0.0 else 1 - end, switch, below, due=True) if side is not None and side.factor else None
            if found is not None:
                con, setting, times, plus = found
                out[word] = SettingPlugs.path(con, setting), None, *((1.0, 0.0) if switch else (side.factor * times, side.shift * times + plus))
            else:
                name, part = SettingPlugs.alone(word)
                out[word] = f'{"" if target == target.id_data else target.path_from_id()}["{name}"]', part, 1.0, 0.0
        return out

    def _ways(self, target: Any, place: _Place, family: str) -> Optional[List[Tuple[int, float, float]]]:
        """``(channel, factor, shift)`` of each of *place*'s node's *family* axes: the one
        channel of *target* it lands on alone, which holds ``value * factor + shift``."""
        move, rotate, scale = self.nodes.MOVES
        if family == rotate:
            if len(target.rotation_mode) == 3 and getattr(target, "bone", None) is not None:
                axes, rests = self._turn_about(target, place, self.nodes.order(place.path[0]), {})
            else:
                axes, rests = place.axes(), np.zeros(3)
            return [(channel, float(np.radians(sign)), float(-np.radians(rests[axis]) * sign)) for axis, (channel, sign) in enumerate(axes)] or None
        lands = self._lands(place, family)
        if lands is None:
            return None
        if family == scale:
            factors = {int(axis): factor for axis, factor in place.part[2]}
            return [(lands[axis], factors[axis], 0.0) for axis in range(3)]
        if place.offset is None and (self.nodes.swings(place.path[0]) or not _Turns.near(place.right[:3, 3], 0.0)):
            return None  # its place swings as it turns
        none = np.vstack([np.zeros(3), np.eye(3) * _Turns.PROBE])
        at = place.split({place.path[0]: {move: none}})[0]
        return [(lands[axis], float((at[axis + 1] - at[0])[lands[axis]] / _Turns.PROBE), float(at[0][lands[axis]])) for axis in range(3)]

    def _lands(self, place: _Place, family: str) -> Optional[List[int]]:
        """The channel of its target each of *place*'s node's *family* axes moves alone,
        else ``None``: its translate probed through the place (a pivot's offset and the
        file's axes included), its turn and size as :meth:`_Place.axes` and
        :attr:`_Place.part` relate them."""
        move, rotate, scale = self.nodes.MOVES
        if family == rotate:
            axes = place.axes()
            return [channel for channel, _sign in axes] if axes else None
        if family == scale:
            part = place.part
            if part is None:
                return None
            channels = {int(axis): index for index, (axis, _factor) in enumerate(part[2])}
            return [channels[axis] for axis in range(3)] if len(channels) == 3 else None
        rest = self.nodes.setting(place.path[0], move)
        probes = np.vstack([rest, rest + np.eye(3) * _Turns.PROBE])
        at = place.split({place.path[0]: {move: probes}})[0]
        moved = np.abs(at[1:] - at[0])
        channels = [int(row.argmax()) for row in moved]
        alone = all(row[c] > 0.0 and np.delete(row, c).max() <= 1e-6 * row[c] for row, c in zip(moved, channels))
        return channels if alone and sorted(channels) == [0, 1, 2] else None

    def _center(self, moving: Sequence[Mapping[int, Any]] = ()) -> None:
        """Measure each node that turns and sizes about one point (``PlacedNodes.origin``)
        from there, as Blender has an object turn about its origin and a bone about its
        head: the points its object draws are moved, so the origin is that point; what
        hangs under it is held by its parent's inverse (:meth:`_hang`); a bone that stands
        for it rests there (:meth:`_measured`), its shape's points moved. The location is
        then the node's translate as it was set, and a turn about the point moves nothing.
        Points several objects draw are moved once, for the first: another of them turns
        about its own point only where that is the same one. How far the point stands
        from the translate is the object's delta location; under the node's own parent,
        what of that is past the point itself (a pivot moved on a turned node, which Maya
        holds in place by its rotate pivot translate) is its parent's inverse.

        A node with no such point, that turns about one and sizes about another, or draws what
        stands from its own frame, is drawn from the one it sizes about, or that frame, and
        where it plays in one of *moving* its object turns about the other (:meth:`_hinge`)."""
        moved: Dict[Any, Any] = {}

        def shift_of(data: Any, found: Optional[Tuple[Any, Any]]) -> Any:
            if data is None:
                return None if found is None else found[0]
            if data not in moved:
                moved[data] = np.zeros(3) if found is None else found[0]
                self._move_points(data, -moved[data])
            return moved[data]

        for uid, obj in self.objects.items():
            if uid not in self.nodes.nodes:
                continue
            # (what a light stands as till it is made one is an empty)
            centered = obj.type in NodeUtils.CENTERED_TYPES and _Turns.near(self._rights[uid], np.eye(4)) and not self.nodes.frames_own(uid)
            found, plays = self.nodes.origin(uid) if centered else None, self._hinges(uid, obj, moving)
            hinged = plays and found is None and (self.nodes.swings(uid) or not _Turns.near(self._rights[uid][:3, 3], 0.0) or self._plays_pivots(uid))
            shift = shift_of(obj.data, self.nodes.pivots(uid)[2:] if hinged else found) if centered else None
            own = found is not None and _Turns.near(found[0], shift)
            if hinged or plays and not own and (found is not None or shift is not None and np.abs(shift).any()):  # on points another node's was moved from
                if shift is not None and np.abs(shift).any():
                    self._shifts[uid] = shift
                    self._rights[uid] = self.nodes.moved(self.nodes.leaned(uid, shift))[0]
                self._hinge(uid, obj)
                continue
            if shift is None:
                continue
            if np.abs(shift).any():
                self._shifts[uid] = shift
                self._rights[uid] = self.nodes.moved(shift if own else self.nodes.leaned(uid, shift))[0]
            if own:
                slides = obj.parent is not None and self._hung_as_filed(uid, obj) and not _Turns.near(found[1], found[0])
                self._offsets[uid] = found[0] if slides else self._whole_turn(uid) @ found[1]
                if slides:
                    self._moved[uid] = found[1] - found[0]
        for uid, (arm, name) in self.bones.items():
            found = self.nodes.origin(uid)
            if found is None:
                continue
            shape = arm.pose.bones[name].custom_shape
            if _Turns.near(shift_of(shape.data if shape is not None else None, found), found[0]):
                self._shifts[uid] = found[0]

    def _hinges(self, uid: int, obj: Any, moving: Sequence[Mapping[int, Any]]) -> bool:
        """Whether the object of node *uid* is to turn about the point its node does, wherever its
        origin stands off that (:attr:`_Place.hinge`): where a take of *moving*, a rig or a limit
        moves more of it than its place. One that stands still is its object's place, as the file
        has it. So is one its size mirrors, or makes nothing of: Blender turns such a one about no
        point as it turns itself."""
        nodes = self.nodes
        if not nodes.ENDS or self._skinned(uid) or not _Turns.near(self._whole_turn(uid), np.eye(3)):
            return False
        if obj.parent is not None and not self._rides(uid) and not self._hung_as_filed(uid, obj):
            return False
        _move, rotate, scale = nodes.MOVES
        plays = {prop for curves in moving for prop, axes in curves.get(uid, {}).items() if axes}
        moved = plays & {rotate, scale, *nodes.PIVOTS}
        if not moved and not nodes.limits(uid) and not nodes.spells(uid) and not set(nodes.MOVES) & set(nodes.played_by_rig(uid)):
            return False
        signs = np.sign(nodes.setting(uid, scale))
        sized = [(axis, curve) for curves in moving for axis, curve in (curves.get(uid, {}).get(scale) or {}).items()]
        if signs.prod() <= 0.0 or any((np.sign(curve.values) != signs[axis]).any() for axis, curve in sized):
            return False
        return True

    def _hinge(self, uid: int, obj: Any) -> None:
        """Have the object of node *uid* turn about the point its node does (:meth:`_hinges`),
        from where its origin stands: under its node's own parent, how far that is past the
        origin, or past that point where a constraint is to stand it there, is its parent's inverse, as
        :meth:`_center` has it."""
        center, moved = self._rights[uid][:3, 3], np.zeros(3)
        stands = self.nodes.constrained(uid)
        if obj.parent is not None and self._hung_as_filed(uid, obj):
            pivots = self.nodes.pivots(uid)
            about, off = self.nodes.hinged(pivots, self.nodes.setting(uid, self.nodes.MOVES[2]), center)
            moved = about - pivots[0] if stands else about - off - center
            self._moved[uid] = moved
        self._hinged[uid] = center, moved, stands

    @staticmethod
    def _move_points(data: Any, by: Any) -> None:
        """Move every point *data* draws *by*: a mesh's or a curve's, each of its shape keys' with
        them. An armature's bones are measured from there as they are made
        (:meth:`_measured`)."""
        if not np.abs(by).any() or hasattr(data, "bones"):
            return

        def move(rows: Any, name: str, width: int = 3) -> None:
            held = np.empty(len(rows) * width, "f4")
            rows.foreach_get(name, held)
            held.reshape(-1, width)[:, :3] += by
            rows.foreach_set(name, held)

        if hasattr(data, "vertices"):
            move(data.vertices, "co")
            for block in data.shape_keys.key_blocks if data.shape_keys else ():
                move(block.data, "co")
            data.update()
            return
        if hasattr(data, "position_data"):  # a Hair Curves
            move(data.position_data, "vector")
            for name in ("handle_left", "handle_right"):
                if name in data.attributes:
                    move(data.attributes[name].data, "vector")
            return
        for line in data.splines:
            move(line.points, "co", 4)
            for name in ("co", "handle_left", "handle_right") if len(line.bezier_points) else ():
                move(line.bezier_points, name)
        for block in data.shape_keys.key_blocks if data.shape_keys else ():
            for point in block.data:  # one of each kind of spline it has
                for name in ("co", "handle_left", "handle_right") if hasattr(point, "handle_left") else ("co",):
                    setattr(point, name, np.add(getattr(point, name), by))

    def holds_pivot(self, uid: int) -> bool:
        """Whether how far the pivot of node *uid* was moved has a place here, once it stands: the
        inverse of the parent its own channels hang its object under (:meth:`_center`). A bone rests
        at the point alone, and so does an object at the top, one that rides and a skinned one."""
        return uid in self._moved or uid not in self._offsets and uid not in self.bones

    def loses_pivots(self, uid: int) -> bool:
        """Whether nothing of how the object of node *uid* stands and turns tells the pivots it has, or
        that it has none: one that lands where they stand it, drawn from another point; and of what
        turns about its own (:attr:`_hinged`), what no other node would say so (``PlacedNodes.unhinged``)."""
        if uid not in self.objects or uid in self.bones or uid in self._offsets:
            return False
        nodes, pivots = self.nodes, self.nodes.pivots(uid)
        if uid not in self._hinged:
            return any(np.any(value) for value in (*pivots, self._shifts.get(uid, 0.0)))
        center, _moved, _stands = self._hinged[uid]
        obj, size = self.objects[uid], nodes.setting(uid, nodes.MOVES[2])
        about, off = nodes.hinged(pivots, size, center)
        own = obj.type not in NodeUtils.CENTERED_TYPES
        told = nodes.unhinged(about, off, size, center if own else about - off, one=own)
        return self._plays_pivots(uid) or not all(_Turns.near(a, b) for a, b in zip(told, pivots))

    def drawn_from(self, uid: int) -> Optional[List[float]]:
        """Where the origin of the object of node *uid* stands in the points as the file has them,
        where its own pivots (:meth:`loses_pivots`) would have it elsewhere, or no other object
        would say it: points several nodes draw are moved for the first alone (:meth:`_center`)."""
        obj = self.objects.get(uid)
        if obj is None or obj.data is None or uid in self._hinged or obj.type not in NodeUtils.CENTERED_TYPES or not self.loses_pivots(uid):
            return None
        shift, found = self._shifts.get(uid, np.zeros(3)), self.nodes.origin(uid)
        return np.asarray(shift).tolist() if np.any(shift) or found is not None and _Turns.near(found[1], 0.0) else None

    def _plays_pivots(self, uid: int) -> bool:
        """Whether a take moves a point node *uid* turns or sizes about."""
        return any(axes for take in self.nodes.takes() for prop, axes in self.nodes.curves(take).get(uid, {}).items() if prop in self.nodes.PIVOTS)

    def _whole_turn(self, uid: int) -> Any:
        """How the still frame node *uid* counts its channels from (``PlacedNodes.frame``) turns
        and sizes what is told in it, where its place is told whole, that frame with it."""
        frame, told = self.nodes.frame(uid), getattr(self.nodes.nodes[uid], "within", None)
        return np.eye(3) if frame is None or told is not None else np.asarray(frame)[:3, :3]

    def _origin(self, uid: Optional[int]) -> Any:
        """From node *uid*'s own point to the one its object or bone stands at (:meth:`_center`)."""
        shift = self._shifts.get(uid)
        return np.eye(4) if shift is None else self.nodes.moved(shift)[0]

    def _hang(self, uid: int, obj: Any) -> None:
        """Hang *obj*, of node *uid*, on its parent as the file hangs its node: its
        parent's inverse holds what stands between the node over it and what it hangs
        under here (:meth:`_under`), then the still frame its node's channels count from there
        (``PlacedNodes.within``), then how far its own pivot was moved from where it turns
        (:meth:`_center`), so the channels of *obj* are its node's as they were set."""
        from mathutils import Matrix

        holder, held = self._under(obj)
        if self._framed(uid, holder):
            held = self.nodes.within(uid, held)
        if uid in self._moved:
            held = held @ self.nodes.moved(self._moved[uid])[0]
        obj.matrix_parent_inverse = Matrix(held.tolist())

    def _framed(self, uid: int, holder: Optional[int]) -> bool:
        """Whether the object of node *uid*, hung here on that of *holder*, is hung as its node is:
        its parent's inverse then holds the frame its node's channels count from."""
        return holder is not None and holder == self.nodes.nodes[uid].parent

    def _through(self, uid: int, left: Any, sizes: Any) -> Tuple[Any, Any]:
        """*left* and *sizes* of a :class:`_Place`, which take a place told in what node *uid*
        hangs under, for its own channels, through the frame they count from there
        (``PlacedNodes.within``)."""
        if self._rooted(uid):
            return left, sizes
        frame = self.nodes.within(uid, np.eye(4))
        return left @ frame, sizes @ frame[:3, :3]

    def _rooted(self, uid: int) -> bool:
        """Whether the object of node *uid*, at the file's top, counts its channels from a still
        frame there: its place has none until it hangs in the root (:meth:`hang_framed`)."""
        held = self.nodes.nodes[uid]
        return uid in self.objects and held.parent is None and getattr(held, "within", None) is not None

    def hang_framed(self) -> None:
        """Hang each object at the file's top whose node counts its channels from a still frame
        (:meth:`_rooted`) in what stands for the world (``RigRoot``): its parent's inverse is
        that frame, along the scene's axes, so its channels stay its node's as they were set."""
        from mathutils import Matrix

        framed = [uid for uid in self.objects if uid in self.nodes.nodes and self._rooted(uid)]
        root = RigRoot.make() if framed else None
        for uid in framed:
            frame = self.upright @ self.nodes.within(uid, np.eye(4)) @ np.linalg.inv(self.upright)
            RigRoot.take(self.objects[uid], root, Matrix(frame.tolist()))

    def _under(self, obj: Any) -> Tuple[Optional[int], Any]:
        """``(the node *obj* hangs under here, where that node's own frame stands in what
        Blender hangs *obj* on)``: an object's frame less how far its points were moved to
        its origin and what turns the thing it draws; a bone's end, less its length and
        the turn of its joint's axes, as Blender's own parenting to a bone holds them."""
        holder = self._id_of.get(obj.parent)
        left = np.eye(4) if holder is None else np.linalg.inv(self._rights[self._key_of[obj.parent]])
        if obj.parent_type == "BONE":
            found = next(((u, b) for u, b in self._skeletons[obj.parent].items() if b.name == obj.parent_bone), None)
            if found is None:  # a bone its armature no longer holds: it hangs on the armature
                self.log.warning(f"{obj.name}: its parent bone {obj.parent_bone!r} is not in {obj.parent.name}.")
            else:
                holder, this = found
                left = self.nodes.moved((0.0, -this.length, 0.0))[0] @ np.linalg.inv(this.right)
        return holder, left

    def _hung_as_filed(self, uid: int, obj: Any) -> bool:
        """Whether *obj* hangs here under the node its own node hangs under in the file,
        its own channels placing it there: no skin's, and nothing unlanded between."""
        if self._rides(uid) or self._skinned(uid):
            return False
        over = self._id_of.get(obj.parent)
        if obj.parent_type == "BONE":
            over = next((u for u, (arm, name) in self.bones.items() if arm is obj.parent and name == obj.parent_bone), None)
        return over is not None and self.nodes.nodes[uid].parent == over

    def _offset_in(self, uid: int, obj: Any, frame: Any) -> None:
        """Hold how far node *uid*'s point stands from its translate in the delta location
        of *obj*, whose channels are measured in *frame*: a place given as a matrix then
        leaves its location the translate (Blender takes the delta out)."""
        if uid in self._offsets:
            obj.delta_location = (np.asarray(frame)[:3, :3] @ self._offsets[uid]).tolist()

    def _ride(self) -> None:
        """Hang each node that rides (``PlacedNodes.rides``) keeping where its channels place
        it, as Blender parents an object that keeps its transform: in Maya it takes nothing
        of what it hangs under, here it moves with it from where it stood. A skinned mesh
        still on its armature is hung by ``_hang_skins``, which holds it where it was bound."""
        import bpy

        riding = [obj for uid, obj in self.objects.items() if obj.parent is not None and self._rides(uid) and not self._skinned(uid)]
        if not riding:
            return
        bpy.context.view_layer.update()
        frames = {obj: obj.matrix_world @ obj.matrix_basis.inverted_safe() for obj in riding}  # where its parent puts its channels
        for obj, frame in frames.items():
            obj.matrix_parent_inverse = frame.inverted_safe()

    def _stand_up(self, uid: int, obj: Any) -> None:
        """Hold the turn that stands the file up (:attr:`_up`) in the delta rotation of
        *obj*, which node *uid* made at the scene's root: Blender composes it before the
        rotation, so each rotation channel is the node's own, as it was set, and zero is its
        rest. In both of the delta's forms: a rotation mode changed to a quaternion keeps it.
        A node whose own turns undo the change (its rotate axis, as a root made in Blender is
        stated) has the scene's channels already, and holds none. One that stands up by its
        rotate axis in a file up as the scene is (:meth:`_raises`: a root of a Y-up scene,
        stated there) holds that, so it lands as it does from the file it came of."""
        from mathutils import Matrix

        if uid in self._stood_up:
            return
        if self._raises(uid):
            turn = self._raised
        elif self._up is None or self._scenes_own(uid):
            return
        else:
            turn = self._up
        self._hold_turn(obj, Matrix(turn.tolist()) @ Matrix(self._orients.get(uid, np.eye(3)).tolist()))
        self._stood_up[uid] = turn

    def tops(self) -> List[str]:
        """The names of the objects at the top of the file that hold its up axis and unit
        themselves: all but one that has the scene's channels (:meth:`_scenes_own`)."""
        return [obj.name for uid, obj in self.objects.items() if obj.parent is None and uid not in self._held and not self._scenes_own(uid)]

    def crossed(self, uid: int) -> Optional[Any]:
        """The up axis change the rotate axis of node *uid* holds (3 x 3), as a root made in a scene
        up the other way is stated: its object turns in the axes that one had. ``None`` where
        it holds none."""
        if self._raises(uid):
            return self._raised
        return self.upright[:3, :3].T / self.unit if self._scenes_own(uid) else None

    def _scenes_own(self, uid: int) -> bool:
        """Whether the own turns of node *uid* undo the turn that stands the file up (its rotate
        axis, as a root made in Blender is stated): its object has the scene's channels already."""
        if self._up is None or uid not in self.nodes.nodes or self._in_files_axes(uid):
            return False
        path = [uid] if self._rides(uid) else self._path(uid, None)
        return bool(_Place(self.nodes, path, self.upright, self.upright[:3, :3], self._rights[uid]).axes())

    def _raises(self, uid: int) -> bool:
        """Whether node *uid*, one of the scene's root, stands up by its rotate axis alone in a
        file that is up as the scene is (:attr:`_raised`)."""
        held = self.nodes.nodes.get(uid)
        if self._raised is None or held is None or held.is_joint or len(self._path(uid, None)) != 1 or self._orient_of(uid) is not None or self._in_files_axes(uid):
            return False
        tilt = self.nodes.axes(uid)[1]
        return tilt is not None and _Turns.near(np.asarray(tilt)[:3, :3], self._raised, 1e-6)

    def _orient(self, uid: int, obj: Any) -> None:
        """Rest *obj*, which node *uid* made, at the orient its node's type turns it by after
        its own turn (:meth:`_orient_of`), after what its delta rotation already holds: as a
        bone rests at its joint's orient, so each rotation channel is its node's own, keyed
        as set, and its rotate axis is undone in what it draws (:meth:`_untilt`)."""
        from mathutils import Matrix

        orient = self._orient_of(uid)
        if orient is None or obj.type == "ARMATURE" or len(self.place_of(uid).path) != 1:
            return  # one placed through nodes no object stands for folds it in its rotation
        self._hold_turn(obj, obj.delta_rotation_quaternion.to_matrix() @ Matrix(orient.tolist()))
        self._orients[uid] = orient

    def _orient_of(self, uid: int) -> Optional[Any]:
        """The orient node *uid*'s type turns it by after its own turn, as a joint's
        (``ptk.MaNodeTypes.oriented``: HumanIK's effector), as a 3 x 3; ``None`` for a joint,
        whose bone rests at its own, and a node of any other type."""
        held = self.nodes.nodes.get(uid)
        after = None if held is None or held.is_joint else self.nodes.axes(uid)[0]
        return None if after is None else np.asarray(after)[:3, :3]

    @staticmethod
    def _hold_turn(obj: Any, turn: Any) -> None:
        """Hold *turn* (a 3 x 3 ``Matrix``) in *obj*'s delta rotation, in both of its forms: a
        rotation mode changed to a quaternion keeps it."""
        obj.delta_rotation_euler = turn.to_euler(obj.rotation_mode if len(obj.rotation_mode) == 3 else "XYZ")
        obj.delta_rotation_quaternion = turn.to_quaternion()

    def _rides(self, uid: int) -> bool:
        """Whether node *uid* takes nothing of what it hangs under, a skin alone placing
        what it holds (``PlacedNodes.rides``): its channels place it in the world."""
        return uid in self.nodes.nodes and self.nodes.rides(uid)

    def _stand_data(self, uid: int, obj: Any) -> None:
        """Give what *obj* draws what only its node says of it."""

    @property
    def unit(self) -> float:
        """What one of the file's units is in the scene's."""
        return float(np.cbrt(abs(np.linalg.det(self.upright[:3, :3]))))

    def _conceal(self) -> None:
        """Hide each bone the file does not show: a joint switched off, or under a
        node that is (a node hides what hangs under it), and a group among joints,
        which is a bone here only to hold them: whether it is off is said by its own
        property (``NodeSwitches``). So is a joint of the *Draw Style* None
        (``PlacedNodes.bare``): Maya draws and picks nothing of it, and shows what it holds.
        A bone a shape draws, or a locator's, is no such group: the file draws its node."""
        nodes = self.nodes.nodes
        for uid, (armature, name) in self.bones.items():
            mark = armature.data.bones[name].get(NodeUtils.MAYA_NODE_TYPE_PROP)
            bare = self.nodes.bare(uid)
            seen = nodes[uid].is_joint and not bare or armature.pose.bones[name].custom_shape is not None or mark == "locator"
            if not (seen and self._shows(uid)):
                RigUtils.hide_bone(armature, name)
            unsaid = not seen and mark != "group" and not bare and self.switched  # its flag alone would say it is off
            if ptk.MaNodes.SHOWN in self.nodes.hides(uid)[0] or not seen and self._off(uid) or unsaid:  # by itself, whatever else hides it
                armature.pose.bones[name][ptk.MaNodes.SHOWN] = not self._off(uid)

    def _off(self, uid: int) -> bool:
        """Whether node *uid*'s own switch is off for good: nothing plays it."""
        return uid not in self.switched and not self.nodes.shown(uid)

    def _shows(self, uid: Optional[int]) -> bool:
        """Whether node *uid* and every node above it is switched on, or plays: Maya, and
        FBX, hide a node with all it holds."""
        nodes, waiting = self.nodes.nodes, []
        while uid in nodes and uid not in self._showing:
            waiting.append(uid)
            uid = self.nodes.hangs_under(uid)
        on = self._showing.get(uid, True)
        for at in reversed(waiting):  # from the top, each node read once
            on = self._showing[at] = on and not self._off(at)
        return on

    def _skinned(self, uid: int) -> bool:
        """Whether node *uid* is a skinned mesh hung on its armature, as an importer hangs one.
        One its own transforms move too, or its skin takes as it stands
        (``PlacedNodes.posed``), hangs where the file hangs it."""
        obj = self.objects[uid]
        return self.nodes.posed(uid) and obj.parent is not None and obj.parent.type == "ARMATURE" and obj.parent_type == "OBJECT"

    def _in_files_axes(self, uid: int) -> bool:
        """Whether node *uid* is a skinned mesh hung on an armature (:meth:`_skinned`) that stands in the file's
        up axis, which the top of all it hangs under holds, as an armature that is no node of the file does: it
        is in the file's own axes then, whatever its node turns by. Under one with the scene's channels
        (:meth:`_scenes_own`) it has those too."""
        obj = self.objects.get(uid)
        if obj is None or not self._skinned(uid):
            return False
        while obj.parent is not None:
            obj = obj.parent
        return not self._scenes_own(self._id_of.get(obj))

    def _hang_skins(self, uids: Sequence[int], moving: Sequence[Mapping[int, Any]] = ()) -> None:
        """Hang each skinned mesh of *uids* under what the file hangs its node under, where
        that is not the armature it stands in: standing where its armature stood it, its
        channels the file's own (its parent's inverse holds the difference), its Armature
        modifier deforming it there. The hierarchy is the file's, and comes back so.

        Blender's modifier takes the armature object's own motion out of a mesh not hung on
        it, where Maya's joints carry what moves them into the skin: the mesh must move with
        its armature. So one that a rig, or a key in any take of *moving*, moves against its
        armature (a node over either, below what hangs over both) stays on it; one under a
        moving node its armature hangs under too moves with it, as Maya's skinned mesh that
        takes nothing of that node (``inheritsTransform`` off). In the world it has no
        parent's inverse, so one goes there only where its node's own channels stand it where
        it stood. Any other (its joints hang under a node moved, turned or sized since it was
        bound, or it was bound under a skew) stays on its armature: its channels are the
        file's there too, and it follows what moves its joints."""
        import bpy
        from mathutils import Matrix

        def keyed(uid: int) -> bool:
            return any(prop in curves.get(uid, {}) for curves in (*moving, {uid: self.nodes.played_by_rig(uid)}) for prop in self.nodes.MOVES)

        def apart(arm: Optional[int], above: Optional[int]) -> bool:  # whether keys move one against the other
            over = set(self._path(above, None))
            shared = next((uid for uid in self._path(arm, None) if uid in over), None)
            return any(keyed(uid) for uid in (*self._path(arm, shared), *self._path(above, shared)))

        hung = []
        for uid in uids:
            obj, above = self.objects[uid], self.nodes.hangs_under(uid)
            arm = self._id_of.get(obj.parent)
            if above == arm or above not in self.nodes.nodes and arm not in self.nodes.nodes or apart(arm, above):
                continue  # its armature is what it hangs under (the file's world one too), or moves apart from it
            if above in self.bones:
                parent, bone = self.bones[above]
            elif above in self.objects:
                parent, bone = self.objects[above], ""
            elif above in self.nodes.nodes:
                continue  # under a node nothing was made of: its armature holds it
            else:
                parent, bone = None, ""
            hung.append((uid, obj, parent, bone))
        if not hung:
            return
        bpy.context.view_layer.update()
        stood = {uid: obj.matrix_world.copy() for uid, obj, _parent, _bone in hung}
        for at, (uid, obj, parent, bone) in reversed(list(enumerate(hung))):
            if parent is None:  # in the world it holds where it stands in its own channels
                del hung[at]
                place, turn, size = stood[uid].decompose()
                if max(abs(a - b) for one, two in zip(Matrix.LocRotScale(place, turn, size), stood[uid]) for a, b in zip(one, two)) > 1e-6:
                    continue  # which hold no skew: it stays on its armature
                own, was = self.upright @ self.nodes.world(uid) @ self._rights[uid], np.array(stood[uid])
                size = float(np.abs(was[:3, :3]).max())
                reach = max(size, float(np.abs(was[:3, 3]).max()))
                if not (_Turns.near(own[:3, :3], was[:3, :3], 1e-5 * size) and _Turns.near(own[:3, 3], was[:3, 3], 1e-5 * reach)):
                    continue  # its own stand it elsewhere: on its armature both hold
                obj.parent = None
                obj.matrix_parent_inverse.identity()
                self._stand_up(uid, obj)
                self._offset_in(uid, obj, self.upright)
                self._set(obj, self.place_of(uid))
        held = {}
        for uid, obj, parent, bone in hung:
            if bone:
                obj.parent, obj.parent_type, obj.parent_bone = parent, "BONE", bone
                obj.matrix_parent_inverse.identity()
            else:  # told from the nearest thing over both: what is above it may have no size where the scene stands
                was = obj.matrix_basis.copy()
                NodeUtils._hang_under(obj, parent)
                held[uid] = obj.matrix_parent_inverse @ was
            self._set(obj, self.place_of(uid))
        bpy.context.view_layer.update()
        for uid, obj, _parent, _bone in hung:
            basis = obj.matrix_basis.inverted_safe()
            if uid not in held:
                held[uid] = (obj.matrix_world @ basis).inverted_safe() @ stood[uid]  # over where its parent puts its channels
            obj.matrix_parent_inverse = held[uid] @ basis

    def _path(self, uid: int, above: Optional[int]) -> List[int]:
        """Node *uid* and those over it, up to and without *above*."""
        path, at = [], uid
        while at is not None and at != above and at in self.nodes.nodes:
            path.append(at)
            at = self.nodes.nodes[at].parent
        return path

    def place_of(self, uid: int, bone: bool = False) -> _Place:
        """How node *uid* lands on its bone, or on its object."""
        if bone:
            obj, _name = self.bones[uid]
            held = self._skeletons[obj]
            this = held[uid]
            above = held.get(this.above)
            over = np.eye(4) if above is None else above.rest
            rest = np.linalg.inv(np.linalg.inv(over) @ this.rest)
            # What it hangs under holds it from its own point: a bone's, or its armature's.
            held_by = above.right if above is not None else self._rights.get(self._key_of.get(obj), np.eye(4))
            under = np.linalg.inv(held_by)
            left = rest @ under
            sizes = left[:3, :3]
            if not this.slides_own:  # its place alone is told in what holds it
                left = under.copy()
                left[:3, 3] -= (np.linalg.inv(over) @ this.rest)[:3, 3]
            if this.apart:
                turn = np.eye(3) if above is None else above.right[:3, :3]
                sizes = rest[:3, :3] @ np.linalg.inv(turn / np.linalg.norm(turn, axis=0))
            sizes = sizes * this.aside
            if this.counts is not None:  # its turn from its node's zero
                sizes = this.counts.T @ sizes
            stop = this.above if above is not None else self._id_of.get(obj)
            place = _Place(self.nodes, self._path(uid, stop), *self._through(uid, left, sizes), this.right, this.signs)
            if uid in self._shifts:  # it rests at the point its node turns about
                place.offset = np.zeros(3)
            return place
        obj = self.objects[uid]
        right = self._rights[uid]
        if self._rides(uid) or RigRoot.above(obj) is None:
            path = [uid] if self._rides(uid) else self._path(uid, None)
            # One that stands up in its delta rotation turns by its node's own turn alone.
            sizes = self.upright[:3, :3]
            if uid in self._stood_up:
                sizes = self._stood_up[uid].T @ sizes
            left, sizes = self._through(uid, self.upright, sizes)
            return self._centered(uid, _Place(self.nodes, path, left, self._unoriented(uid, sizes), right))
        # What stands between its parent here and the node over it is its parent's inverse,
        # and so is how far its pivot was moved (:meth:`_hang`): its channels are its node's.
        holder = self._under(obj)[0]
        left = np.linalg.inv(self.nodes.moved(self._moved[uid])[0]) if uid in self._moved else np.eye(4)
        left, sizes = (left, np.eye(3)) if self._framed(uid, holder) else self._through(uid, left, np.eye(3))
        return self._centered(uid, _Place(self.nodes, self._path(uid, holder), left, self._unoriented(uid, sizes), right))

    def _unoriented(self, uid: int, sizes: Any) -> Any:
        """*sizes*, which take node *uid*'s turn into its object's channels, less the orient
        its object rests at in its delta rotation (:meth:`_orient`), which Blender composes
        after its rotation."""
        orient = self._orients.get(uid)
        return sizes if orient is None else orient.T @ sizes

    def _end(self, uid: int, moving: Sequence[Mapping[int, Any]]) -> None:
        """Have the object of node *uid* end turned by its rotate axis (``NodeTail``), where its
        own turn plays in one of *moving*, is a rig's to set or read an angle at a time
        (``PlacedNodes.spells``), or is held within limits: each of those is told of one of the
        node's own angles, which none of the object's is while that axis is among them. A turn
        that stands, one keyed as no angles, and one a rig gives whole are the object's
        with it, as the file has them: nothing holds them but its channels. So is one whose
        size goes from one side of nothing to the other: what that mirrors, no fixed turn follows."""
        nodes, (_move, rotate, scale) = self.nodes, self.nodes.MOVES
        if not nodes.ENDS or nodes.axes(uid)[1] is None or nodes.turn_mode(uid) in NodeUtils.TURNED_BY:
            return
        if not (nodes.spells(uid) or rotate in nodes.limits(uid) or any(curves.get(uid, {}).get(rotate) for curves in moving)):
            return
        for curves in moving:
            for axis, curve in (curves.get(uid, {}).get(scale) or {}).items():
                if float(np.min(curve.values)) * float(np.max(curve.values)) <= 0.0:
                    return
        turn = self.place_of(uid).ends()
        if turn is not None:
            self._ends[uid] = turn

    def _centered(self, uid: int, place: _Place) -> _Place:
        """*place*, of node *uid*'s object, with what its delta location holds (:meth:`_center`)
        and what it ends turned by (:meth:`_end`)."""
        if uid in self._ends:
            place.tail = self._ends[uid]
        if uid in self._offsets and len(place.path) == 1:
            place.offset = place.left[:3, :3] @ self._offsets[uid]
        if uid in self._hinged and len(place.path) == 1 and place.part is not None:
            place.hinge = self._hinged[uid]
            place.offset = place.hinges()[0][0]
        return place

    @staticmethod
    def _set_matrix(target: Any, place: Any) -> None:
        from mathutils import Matrix

        target.matrix_basis = Matrix(place.tolist())

    def _set(self, target: Any, place: _Place, moves: Optional[Dict[int, Any]] = None) -> None:
        """Give *target* its channels at rest, or at *moves* (``{node: {setting: (1, 3)}}``,
        :meth:`_Place.at`). An object turns in its node's order, and so
        does a transform's bone, whose channels are the node's; a joint's bone where that
        order is not Maya's own, or where its angles are not those a quaternion's turn is
        read back as (:meth:`_Turns.read_back`: a turn past a half one, or the other spelling
        of its turn), or where a rig is to play it, which is built on its angles as keys are laid on
        them (:meth:`_play_node`): a bone's quaternion stands for any other. Where each of its axes is
        one of its node's, its angles are the node's as they were set: a turn past a whole
        one too, which no matrix holds."""
        from mathutils import Matrix

        order = self.nodes.order(place.path[0]) if place.path else "XYZ"
        rotate = self.nodes.MOVES[1]
        given = ((moves or {}).get(place.path[0]) or {}).get(rotate) if place.path else None
        angles = given[0] if given is not None else self.nodes.setting(place.path[0], rotate) if place.path else None
        bone = getattr(target, "bone", None)
        own = bone is None or NodeUtils.is_transform_bone(bone) or order.upper() != "XYZ" or RigUtils.counted_from(target) is not None
        if not own and place.path:
            own = not _Turns.read_back(angles) or len(self.nodes.turn_mode(place.path[0]) or "") == 3 or self._rigged(place)
        axes, rests = self._turn_about(target, place, order, {}) if own else ([], None)
        at, turns, sizes = place.split(moves)
        turn = Matrix(turns[0].tolist())
        target.location = at[0]
        if place.offset is not None and bone is None:
            target.delta_location = place.offset
        if axes:
            rest = np.radians(angles - rests)
            for axis, (channel, sign) in enumerate(axes):
                target.rotation_euler[channel] = rest[axis] * sign
        elif target.rotation_mode == "QUATERNION":
            target.rotation_quaternion = turn.to_quaternion()
        else:
            target.rotation_euler = turn.to_euler(target.rotation_mode)
        target.scale = sizes[0]

    def _rigged(self, place: _Place) -> bool:
        """Whether a rig is to place, turn or size the node of *place* over nothing of its own;
        but one whose size takes its turn with it."""
        played = self.nodes.played_by_rig(place.path[0])
        return any(prop in played for prop in self.nodes.MOVES) and not (place.part is None and self.nodes.MOVES[2] in played)

    @staticmethod
    def _turn_in(target: Any, place: _Place, order: str) -> List[Tuple[int, float]]:
        """Turn *target* in *order* (the file's, ``"XYZ"`` style) about the axes its node's
        lie along; ``place.axes()``, ``[]`` where no axis of the target is one of its node's:
        a bone then keeps its mode, and an object, whose mode is its node's order at home, is
        given it as its node stands (:meth:`_Place.ways`). An object's delta rotation is spelled
        in its rotation mode, so it is spelled again in the new one: the same turn."""
        from mathutils import Euler

        axes = place.axes()
        onto = axes or ([] if hasattr(target, "bone") else place.ways())
        if onto:
            mode = _Turns.mode(onto, order)
            delta = getattr(target, "delta_rotation_euler", None)
            if delta is not None and target.rotation_mode != mode and len(target.rotation_mode) == 3:
                held = Euler(tuple(delta), target.rotation_mode).to_matrix()
                target.rotation_mode = mode
                target.delta_rotation_euler = held.to_euler(mode)
            target.rotation_mode = mode
        return axes

    def _turn_about(self, target: Any, place: _Place, order: str, keyed: Mapping[int, Any]) -> Tuple[List[Tuple[int, float]], Any]:
        """``([(channel, sign)] per axis of the file, the angles its node stands at where the
        target rests)``: how *target* turns by its node's own angles in *order*, each less
        the one it rests at. :meth:`_turn_in`'s, at no angles, where it rests on its
        node's zero; a transform's bone that rests turned (one between the joints of a
        skin, bound so) where the angles *keyed* (``{axis: its curve}``) and the rest as
        they stand turn it the same from there: the first its order applies does, the
        others where it rests. ``([], None)`` where neither is so: its turn is fitted."""
        from mathutils import Euler, Matrix

        axes = self._turn_in(target, place, order)
        if axes:
            return axes, np.zeros(3)
        bone = getattr(target, "bone", None)
        if bone is None or not NodeUtils.is_transform_bone(bone) or place.part is None or len(place.path) != 1:
            return [], None
        nodes, uid = self.nodes, place.path[0]
        _move, rotate, scale = nodes.MOVES
        before, after, _sizes = place.part
        ones = np.ones((4, 3))

        def turned(degrees: Any) -> Any:
            return nodes.local(uid, {rotate: degrees, scale: ones[: len(degrees)]})[:, :3, :3]

        # which of its channels each of the file's axes turns: what stands after the node's own turn says
        bare = np.linalg.inv(after)
        axes = _Turns.about(bare @ np.linalg.inv(turned(np.zeros((1, 3)))[0]) @ turned(np.eye(3) * _Turns.PROBE) @ after)
        if not axes:
            return [], None
        mode = _Turns.mode(axes, order)
        # the angles it rests at: its node's, where what stands around them leaves no turn
        stands = nodes.setting(uid, rotate)
        still = np.linalg.inv(before) @ np.linalg.inv(after)
        rests = np.degrees(Matrix(still.tolist()).to_euler(order.upper(), Euler(np.radians(stands).tolist(), order.upper())))
        if not _Turns.near(turned(rests[None])[0], still, 1e-5):
            return [], None
        at = nodes.frames(list(keyed.values()), nodes.fps) if keyed else np.zeros(1)
        sampled = nodes.sampled(uid, {rotate: keyed}, at)
        turns = place.split({uid: sampled})[1]
        for angles, turn in zip(sampled[rotate], turns):
            own = np.zeros(3)
            for axis, (channel, sign) in enumerate(axes):
                own[channel] = np.radians(angles[axis] - rests[axis]) * sign
            if not _Turns.near(np.array(Euler(own.tolist(), mode).to_matrix()), turn, 1e-5):
                return [], None
        target.rotation_mode = mode
        return axes, rests

    def _stand_skin(self, uid: int, obj: Any) -> None:
        """Stand a skinned mesh in its armature as it was bound, its own channels its node's
        in what that hangs under, which its armature may move apart from."""
        from mathutils import Matrix

        arm = self._id_of.get(obj.parent)
        drawn = self._rights[uid]
        bound = self.bound_in(uid, obj.parent)
        if self._rides(uid):
            self._set(obj, self.place_of(uid))
        else:
            above = self.nodes.nodes[uid].parent
            frame = np.eye(4) if above in self.nodes.nodes or arm not in self.nodes.nodes else self.upright
            self._offset_in(uid, obj, frame)
            frame = frame if above not in self.nodes.nodes else np.linalg.inv(self.nodes.world(above))
            self._set_matrix(obj, frame @ self.nodes.world(uid) @ drawn)
        obj.matrix_parent_inverse = Matrix(bound.tolist()) @ obj.matrix_basis.inverted_safe()

    def right_of(self, uid: int, armature: Optional[Any] = None) -> Any:
        """What stands between node *uid*'s own frame and its object's, or that of its bone in
        *armature*: where the point it turns about is in the one."""
        return self._rights[uid] if armature is None else self._skeletons[armature][uid].right

    def bound_in(self, uid: int, arm: Any) -> Any:
        """Where the points of skinned mesh *uid* stood when it was bound, in the space of
        its armature *arm*."""
        return np.linalg.inv(self._bound[arm]) @ self.nodes.skins[uid] @ self._rights[uid]

    def joint_in(self, uid: int, arm: Any) -> Any:
        """Where the bone of joint *uid* stood when it was bound, in the space of armature *arm*, another's."""
        return np.linalg.inv(self._bound[arm]) @ self.nodes.bound(uid) @ self.right_of(uid, self.bones[uid][0])

    def counted_in(self, uid: int) -> Tuple[Optional[Any], Any]:
        """What the skin of mesh *uid*, one its own transforms move too, counts from
        (``PlacedNodes.twice``): the object that place is in here (``None``: the world), and
        where the mesh's points stand there."""
        space, place = self.nodes.twice[uid]
        obj = self.objects.get(space)
        if obj is None:  # no object stands for it: where it stands now
            place = self.upright @ (place if space is None else self.nodes.world(space))
            if space is not None:
                self.log.warning(f"{self.objects[uid].name}: its skin counts from {self.nodes.nodes[space].name}, a bone here, which is held where it stands now.")
        else:
            place = np.linalg.inv(self._rights[space]) @ place
        return obj, place @ self._rights[uid]

    # ------------------------------------------------------------ skeletons
    def _measured(self, obj: Any) -> Dict[int, _Bone]:
        """The bones of armature *obj*, each with its rest, its length and what
        its pose is turned and sized by."""
        ids = {name: uid for uid, (arm, name) in self.bones.items() if arm == obj}
        bones: Dict[int, _Bone] = {}
        for bone in obj.data.bones:  # parents first
            uid = ids.get(bone.name)
            if uid is None:
                continue
            above = ids.get(bone.parent.name) if bone.parent else None
            bones[uid] = _Bone(uid, bone.name, above)
            if above is not None:
                bones[above].children.append(uid)
        # Where the object stood then: at the point its node turns about (:meth:`_center`).
        own = self._id_of.get(obj)
        self._bound[obj] = frame = self._bind_of(own, bones) @ self._origin(self._key_of.get(obj))
        inward = np.linalg.inv(frame)
        # A transform rests where its own channels count from, so they are the node's.
        # One a joint hangs under was turned and sized when the skin was bound: it rests
        # so, where its translate counts from, and each joint under it where it was bound
        # (what the group had moved by then is the joint's own location, held back).
        zeroed = {uid for uid in bones if self._zeroed(uid)}
        for uid, bone in bones.items():
            above = bones.get(bone.above)
            bone.leaves = [
                child
                for child in self.nodes.nodes[uid].children
                if self.nodes.nodes[child].is_joint and child not in self.bones
            ]
            jointed = self.nodes.nodes[uid].is_joint
            if uid in zeroed:  # a transform's rests where its channels count from
                stood = above.base @ self._zero(uid) if bone.above in zeroed else inward @ self.nodes.zeroed(uid)
            else:
                stood = inward @ (self._oriented(uid) if jointed else self.nodes.unmoved(uid))
                bone.signs = self.nodes.mirrored(uid)
            if not jointed and above is not None and above.uid not in zeroed and not self.nodes.nodes[above.uid].is_joint:
                # Its translate counts from what it hangs in, whose bone rests less its own move too.
                stood[:3, 3] += above.base[:3, 3] - (inward @ self.nodes.bound(above.uid))[:3, 3]
            # No rest is mirrored: a node's that is rests with the axes its own size mirrors turned
            # back, and all three where what is over it is mirrored, so its angles stay its own
            # (``NodeUtils.bound_size`` reads the two back).
            whole = self.nodes.spans(stood)
            over = np.diag([*bone.signs * np.prod(bone.signs) * (np.sign(np.linalg.det(stood[:3, :3])) if whole else 1.0), 1.0])
            if self.align and jointed:  # a joint's bone is pointed; a transform's keeps the transform's own frame
                bone.turn = self._pointed(bone, bones, above, over)
            bound = stood @ over @ bone.turn
            # At the point its node turns about (:meth:`_center`), which what is under it
            # is not measured from: that counts from the node's own point, its base.
            bone.base, bone.rest = stood.copy(), bound.copy()
            bone.rest[:3, 3] = (stood @ self._origin(uid))[:3, 3]
            if whole:
                bone.rest[:3, :3] = NodeUtils.squared(bound[:3, :3])
                bone.base[:3, :3] = bone.rest[:3, :3] @ np.linalg.inv(bone.turn[:3, :3]) @ over[:3, :3]
            stood = (inward @ self.nodes.bound(uid) if jointed else stood)[:3, :3]
            size = np.linalg.norm(stood, axis=0)
            askew = np.abs((stood / size).T @ (stood / size) - np.eye(3)).max() if size.all() else 1.0
            bone.leans = jointed and size.all() and askew > self.SHEARED
            if askew > 1e-5:
                size = np.ones(3)  # which lie along none of its axes
            if not _Turns.near(size * bone.signs, np.ones(3), 1e-5):
                bone.size = size * bone.signs
            bone.right = self._untilt(uid) @ over @ bone.turn @ self._unsized(bound, bone.rest)
            if _Turns.near(bone.right, bone.turn, 1e-5):
                bone.right = bone.turn
            bone.apart = self._apart(bone, bones)
            bone.sized_by = self._sized_by(bone, bones)
            bone.aside = self._aside(bone, bones, own)
            bone.ends = [(inward @ self.nodes.bound(uid))[:3, 3] for uid in bone.children + bone.leaves]
        for bone in bones.values():  # a group among joints draws from where its bone rests, as the writer reads it
            bone.ends = [
                bones[uid].rest[:3, 3] if uid in bones and not self.nodes.nodes[uid].is_joint else end
                for uid, end in zip(bone.children + bone.leaves, bone.ends)
            ]
        for uid, bone in bones.items():
            said, girth = self.nodes.length(uid), self.nodes.girth(uid)
            if said is not None:  # along its bone, in the joint's own space: where the bone ends, as a child stands
                bone.said = said * float(np.linalg.norm((inward @ self.nodes.bound(uid))[:3, :3] @ bone.turn[:3, 1]))
            if self.nodes.nodes[uid].is_joint and girth is not None:
                bone.radius = girth / 2.0
                tail = self.nodes.tail_radius(uid)
                bone.tail_radius = bone.radius / 2.0 if tail is None else tail
        for uid, bone in bones.items():
            if bone.above is None:
                self._lengthen(bone, bones, 1.0)
                self._follow(bone, bones)
        return bones

    @staticmethod
    def _unsized(bound: Any, rest: Any) -> Any:
        """What stands between *bound* and *rest* (4 x 4s): the size along each axis of the first undone, then how
        far the second is turned from those axes, less what singles leave of none, which one of next to
        no size would take 1e12 times over."""
        long = np.linalg.norm(bound[:3, :3], axis=0)
        long[long == 0.0] = 1.0
        turn = np.linalg.inv(bound / [*long, 1.0]) @ rest
        turn[:3, :3] = np.where(np.abs(turn[:3, :3] - np.eye(3)) < 1e-5, np.eye(3), turn[:3, :3])
        return np.diag([*1.0 / long, 1.0]) @ turn

    def _untilt(self, uid: int) -> Any:
        """Joint *uid*'s rotate axis undone, or that of a node placed as a joint is (its object
        rests at its orient: :meth:`_orient`): the fixed turn after its own, which what hangs
        under it and its skin are measured through. A bone has one rest, and it rests at
        its joint's orient alone (:meth:`_oriented`), so its channels are the joint's rotate
        in the joint's order and the turn is undone in what is drawn. The identity where
        the joint has none, or its own size is uneven or keyed: the turn would tilt that
        size across the bone's axes, so the bone rests tilted with it and its turn is fitted.
        So does one a rig turns (``ptk.MaNodes.led``): no key is about the joint's own axes,
        and what the rig reads of it, and turns it by, is where the joint stands."""
        joint = self.nodes.nodes[uid].is_joint
        placed = joint or self._orient_of(uid) is not None  # as a joint is
        tilt = self.nodes.axes(uid)[1] if placed else None
        if tilt is None or uid in self._keyed_sizes or joint and self.nodes.led(uid):
            return np.eye(4)
        size = self.nodes.setting(uid, self.nodes.MOVES[2])
        if not _Turns.near(size, size[0], 1e-6 * max(1.0, float(np.abs(size).max()))):
            return np.eye(4)
        return np.linalg.inv(tilt)

    def keep_axes(self) -> None:
        """Give each object and bone the rotate axis of its node, by Maya's name for it
        (``ptk.MaNodes.AXIS``), which no slot here holds, for a statement to turn the node by
        it again: a bone that rests turned by it (:meth:`_untilt`) holds it in its rest, so
        its rest is given it (the armature's bone), and any other its pose bone. None where the
        scene says it already: a root's that undoes the file's up axis (stated of every root
        made here, and of a node that takes nothing of what it hangs under) or that its object stands up by (:meth:`_stand_up`), and one HumanIK's
        type says."""
        for uid, held in self.nodes.nodes.items():
            axis = self.nodes.values.three(held.node, ptk.MaNodes.AXIS)
            if uid in self._ends and np.abs(np.degrees(axis)).max() < 180.0 and abs(math.degrees(axis[1])) < 90.0:
                continue  # its object ends turned by it, in those very angles
            if not any(axis) or held.node.type in ptk.MaHumanIk.ALIGNED or self.nodes.values.whole(held.node) is not None:
                continue
            rests = held.is_joint and _Turns.near(self._untilt(uid), np.eye(4), 1e-9)
            if (held.parent is None or self._rides(uid)) and not held.is_joint and self._orient_of(uid) is None and not self._in_files_axes(uid):
                turn = np.reshape(ptk.MaMatrix.rotation(axis), (4, 4))[:3, :3].T
                if _Turns.near(turn @ self.upright[:3, :3] / self.unit, self._raised if self._raises(uid) else np.eye(3), 1e-6):
                    continue
            armature, name = self.bones.get(uid, (None, ""))
            here = (armature.data.bones if rests else armature.pose.bones)[name] if armature else self.objects.get(uid)
            if here is not None:
                here[ptk.MaNodes.AXIS] = [float(v) for v in np.degrees(axis)]

    def keep_orders(self) -> None:
        """Give each object and bone that holds its turn by no angles the order its node turns in,
        by Maya's name for it (``ptk.MaNodes.ORDER``), where that is not Maya's own: no slot here
        says it (``RigUtils.limit_order``), and a statement spells its angles in it again."""
        for uid in self.nodes.nodes:
            order, (armature, name) = self.nodes.order(uid), self.bones.get(uid, (None, ""))
            here = armature.pose.bones[name] if armature else self.objects.get(uid)
            if here is not None and order != "XYZ" and len(self.nodes.turn_mode(uid) or here.rotation_mode) != 3 and not RigUtils.limit_order(here):
                here[ptk.MaNodes.ORDER] = order.lower()

    def keep_orients(self) -> None:
        """Give each bone whose rest does not say its joint's orient that orient, by Maya's name
        for it (``ptk.MaNodes.ORIENT``), in degrees: one bound turned from it, whose rest holds
        the two as one, so a statement parts them by it again; and one with an angle no rest
        can tell from none (``NodeUtils.rest_within``)."""
        nodes = self.nodes
        for uid, (armature, name) in self.bones.items():
            held = nodes.nodes[uid]
            if not held.is_joint or nodes.values.whole(held.node) is not None:
                continue
            angles, bone = nodes.values.three(held.node, ptk.MaNodes.ORIENT), armature.data.bones[name]
            within = NodeUtils.rest_within(bone, *((bone.parent,) if bone.parent is not None else ()))
            if any(0.0 < abs(v) <= within for v in angles):
                bone[ptk.MaNodes.ORIENT] = [float(v) for v in np.degrees(angles)]
                continue
            if held.node.type in ptk.MaHumanIk.ALIGNED:
                continue
            over = self._squarely(nodes.frame_then(uid))
            if held.keeps_size and held.parent is not None:
                over = over * nodes.mirrored(held.parent)
            stands = over.T @ self._squarely(nodes.bound(uid)) * nodes.mirrored(uid)
            orient, axis = nodes.axes(uid)
            alone = (np.eye(3) if orient is None else orient[:3, :3]) @ (np.eye(3) if axis is None else axis[:3, :3])
            if not _Turns.near(stands, alone, 1e-5):
                bone[ptk.MaNodes.ORIENT] = [float(v) for v in np.degrees(angles)]

    @staticmethod
    def _squarely(place: Any) -> Any:
        """The axes of *place* (4 x 4) as a bone's are squared, a mirrored one's mirrored."""
        flip = np.sign(np.linalg.det(place[:3, :3])) or 1.0
        return NodeUtils.squared(place[:3, :3] * flip) * flip

    def keep_bound_sizes(self) -> None:
        """Give each bone the size its node had when its skin was bound, where it had one or was
        mirrored by it (``NodeUtils.BOUND_SIZE_PROP``): its rest holds none, and a statement
        counts from it."""
        for armature, bones in self._skeletons.items():
            for bone in bones.values():
                if bone.size is not None:
                    armature.data.bones[bone.name][NodeUtils.BOUND_SIZE_PROP] = [float(v) for v in bone.size]

    def keep_asides(self) -> None:
        """Give a joint's bone Maya's switch by its name (``ptk.MaNodes.ASIDE``) where *Inherit
        Scale* does not say it: off, under no joint; on, where the bone takes all of its parent's
        size, that one having none of its own (:meth:`_apart`)."""
        nodes, name_of = self.nodes.nodes, ptk.MaNodes.ASIDE
        for uid, (armature, name) in self.bones.items():
            held, values, bone = nodes[uid], self.nodes.values, armature.data.bones[name]
            if not held.is_joint:
                continue
            if held.parent in nodes and nodes[held.parent].is_joint:
                if held.keeps_size and bone.inherit_scale == "FULL":
                    bone[name_of] = True
            elif not values.get(held.node, name_of) and values.source(held.node, name_of) is None:
                bone[name_of] = False

    def _oriented(self, uid: int) -> Any:
        """Where joint *uid* was bound, at its orient alone (:meth:`_untilt`)."""
        return self.nodes.bound(uid) @ self._untilt(uid)

    def _bind_of(self, uid: Optional[int], bones: Dict[int, _Bone]) -> Any:
        """Where an armature stood when its bones were bound: where the file says
        it did (``PlacedNodes.bound``: at least where it rests over what it hangs from, whatever has
        moved since) where a bone bound under it stands square and its own size there (none,
        or the one it has now), however it is turned, else there at the size they were
        bound at (a writer states a group as it stands at the export, scaled since or
        not)."""
        if uid not in self.nodes.nodes:
            return np.eye(4)  # the file's own space, which has no size
        stated = self.nodes.bound(uid)
        first = next((b for b in bones if b in self.nodes.linked), None)
        if first is None:
            return self.nodes.bound(uid)
        if self.nodes.spans(stated):
            between = np.linalg.norm((np.linalg.pinv(self.nodes.world(uid)) @ self.nodes.world(first))[:3, :3], axis=0)
            own = (np.linalg.inv(stated) @ self.nodes.binds[first])[:3, :3]
            for held in (own, own / np.where(between == 0, 1.0, between)):
                if _Turns.near(held.T @ held, np.eye(3), 1e-4):
                    return stated
        scale = np.linalg.norm(stated[:3, :3], axis=0)
        frame = stated.copy()
        frame[:3, :3] = stated[:3, :3] / scale
        square = [_Turns.near(turn.T @ turn, np.eye(3), 1e-4) for turn in (
            (held[:3, :3] / np.linalg.norm(held[:3, :3], axis=0))
            for held in (self.nodes.binds[first], np.linalg.inv(frame) @ self.nodes.binds[first])
        )]
        if square == [True, False]:  # it came to lean since: no bone was bound leaning
            frame[:3, :3] = NodeUtils.squared(frame[:3, :3])
        size = np.linalg.norm((np.linalg.inv(frame) @ self.nodes.binds[first])[:3, :3], axis=0)
        if (np.abs(scale - size) <= 1e-4 * np.maximum(1.0, size)).all():
            return stated
        return frame @ self.nodes.sized(size)[0]

    def _apart(self, bone: _Bone, bones: Dict[int, _Bone]) -> bool:
        """Whether *bone* takes none of its parent's size. A joint that sets its parent
        joint's own size aside still takes what that parent has from above (the control over
        the chain), and Blender's bone takes all of its parent's size or none. So one takes none
        where nothing over that parent can bring it a size, as in Maya; else all where the parent
        has no size of its own, and none where it has, or something sets it: what reaches that
        parent is then its own to take (:meth:`_sized_by`). Under no bone there is none to set
        aside, though Maya wires a joint under a group to the joint above that."""
        above = bones.get(bone.above)
        if above is None or not self.nodes.nodes[bone.uid].keeps_size:
            return False
        return self._takes_none(bone) or self._sized(above) or not self._reached(above, bones)

    def _takes_none(self, bone: _Bone) -> bool:
        """Whether *bone* sets aside all that its parent stands at, by its wire
        (``PlacedNodes.keeps_whole``) or by its word (:attr:`TAKES_SIZE`)."""
        return self.nodes.keeps_whole(bone.uid) or self.nodes.notes(bone.uid).get(self.TAKES_SIZE) == "NONE"

    def _over(self, bone: _Bone, bones: Dict[int, _Bone]) -> Iterable[Tuple[_Bone, bool]]:
        """:meth:`_Place.climb` of *bone*."""
        return _Place.climb(bone, lambda one: bones.get(one.above), lambda one: self.nodes.nodes[one.uid].keeps_size)

    def _stacked(self, bone: _Bone) -> bool:
        """Whether a matrix sizes *bone*'s node beside its own scale: one that plays, or a still one."""
        own, told = self.nodes.own_size(bone.uid), self.nodes.setting(bone.uid, self.nodes.MOVES[2])
        return bool(getattr(self.nodes.nodes[bone.uid], "stacked", False)) or not _Turns.near(np.abs(own), np.abs(told), 1e-4)

    def _reached(self, bone: _Bone, bones: Dict[int, _Bone]) -> bool:
        """Whether a size other than its own can reach *bone*."""
        return self._stacked(bone) or any(whole or self._stacked(over) for over, whole in self._over(bone, bones))

    def _sized_by(self, bone: _Bone, bones: Dict[int, _Bone]) -> Optional[int]:
        """The bone all of whose size is what reaches the parent of *bone*, one that takes none of
        that parent's (:meth:`_apart`), from above: it takes that by a constraint
        (``RigUtils.take_size``). One that waits for the same solve is passed over, and its own
        size counted in (``passed``). ``None`` where nothing is over that parent, or a matrix
        sizes it with its own."""
        above = bones.get(bone.above)
        if not bone.apart or self._takes_none(bone) or self._stacked(above):
            return None
        waits = self.nodes.chained(bone.uid) and self.nodes.chained(above.uid)
        for over, whole in self._over(above, bones):
            waits = waits and self.nodes.chained(over.uid)
            if whole and not waits:
                return over.uid
            if whole:
                bone.passed.append(over.uid)
            if self._stacked(over):
                break
        return None

    def _own_size(self, bone: _Bone) -> Any:
        """The size of *bone*'s node's own as it stands, less the signs the bone rests at."""
        return self.nodes.own_size(bone.uid) * bone.signs

    def _aside(self, bone: _Bone, bones: Dict[int, _Bone], stands: Optional[int]) -> Any:
        """What the size of *bone* is counted by, along the axes of its parent joint, for one
        that sets that joint's own size aside: where it takes what reaches that joint of another
        bone (:meth:`_sized_by`), the size that one was bound at, as its pose is less that; and
        where no one bone has it, all of that as it rests. *stands* is the node the armature
        stands for."""
        above, nodes = bones.get(bone.above), self.nodes
        if above is None or not nodes.nodes[bone.uid].keeps_size:
            return np.ones(3)
        own = self._own_size(above)
        if not bone.apart or not own.all() or nodes.keeps_whole(bone.uid) or not self._reached(above, bones):
            return above.signs
        if bone.sized_by is not None:
            size = bones[bone.sized_by].size
            sizes = [1.0 if size is None else size, *(self._own_size(bones[uid]) for uid in bone.passed)]
            return above.signs * np.abs(np.prod([np.ones(3) * one for one in sizes], axis=0))
        now = np.eye(4) if stands not in nodes.nodes else nodes.world(stands)
        return above.signs * np.linalg.norm((np.linalg.pinv(now) @ nodes.world(above.uid))[:3, :3], axis=0) / np.abs(own)

    def _sized(self, bone: _Bone) -> bool:
        """Whether *bone*'s node has a size of its own, or something sets one."""
        return not _Turns.near(self._own_size(bone), np.ones(3), 1e-4) or bone.uid in self._keyed_sizes or self.nodes.sizes(bone.uid)

    @property
    def _keyed_sizes(self) -> set:
        found = self._sizes_keyed
        if found is None:
            size, nodes = self.nodes.MOVES[2], self.nodes.nodes
            found = self._sizes_keyed = {
                uid
                for take in self.nodes.takes()
                for uid, moves in self.nodes.curves(take).items()
                if not getattr(nodes.get(uid), "composed", False) and not all(c.holds() for c in (moves.get(size) or {}).values())
            } | {uid for uid in self.nodes.nodes if size in self.nodes.played_by_rig(uid)}
        return found

    def _pointed(self, bone: _Bone, bones: Dict[int, _Bone], above: Optional[_Bone], over: Any) -> Any:
        """The turn that takes Blender's bone direction, Y, to the way the file says its bone
        runs (``PlacedNodes.bone_axes``); else to the axis of the joint nearest to pointing
        at its children (``NodeUtils.turn_toward``), its parent's where it has none, and a
        lone joint's the one every joint crosses by (``NodeUtils.JOINT_TURN``). *over* turns
        back the axes of a mirrored one, which its bone runs along."""
        said = self.nodes.bone_axes(bone.uid)
        if said is not None:
            return np.array(said, dtype=float)
        under = bone.children + bone.leaves
        if not under:  # under a transform's bone, which never turns, it is a lone joint too
            return above.turn if above is not None and self.nodes.nodes[above.uid].is_joint else np.array(NodeUtils.JOINT_TURN, dtype=float)
        here = over @ np.linalg.inv(self._oriented(bone.uid))
        return np.array(NodeUtils.turn_toward([(here @ self.nodes.bound(child))[:3, 3] for child in under]), dtype=float)

    def _lengthen(self, bone: _Bone, bones: Dict[int, _Bone], above: float) -> None:
        """Draw *bone* and what hangs from it: as long as its children stand from
        it; one that ends its chain as long as its parent, or, with no joint
        over it, as wide as the file draws it; a group among joints, which
        draws nothing, as long as the shortest under it. What stands at its head draws no
        length: a bone is kept by its head and tail in single precision, so a short one far
        from the origin loses its turn (a hundredth, at 65 units out, by 0.02 degrees)."""
        node = self.nodes.nodes[bone.uid]
        parent = bones.get(bone.above)
        size = above
        head = bone.rest[:3, 3]
        near = 1e-9 * max(1.0, float(np.abs(head).max()))
        apart = [d for d in (float(np.linalg.norm(end - head)) for end in bone.ends) if d > near]
        bone.reaches = bool(apart)
        if bone.said is not None:  # what the app that wrote it held, where no child tells it
            size, bone.reaches = bone.said, True
        elif apart:
            size = float(np.mean(apart))
        elif node.is_joint and (parent is None or not self.nodes.nodes[parent.uid].is_joint):
            size = 2.0 * bone.radius if bone.radius else above
        # One the file knows is as short as it says, down to what keeps its turn to a
        # thousandth in single precision; one guessed is drawn where a person can see it.
        least = 1000.0 * float(np.finfo(np.float32).eps) * float(np.abs(head).max())
        bone.length = max(min(0.01, max(1e-5, least)) if bone.reaches else 0.01, size)
        for child in bone.children:
            self._lengthen(bones[child], bones, size)
        if bone.children and not node.is_joint:
            bone.length = min(bone.length, *(bones[c].length for c in bone.children))

    def _zeroed(self, uid: int) -> bool:
        """Whether a bone of node *uid* rests where the node's own channels count from: a
        transform no joint hangs under (one a joint hangs under rests turned and sized as
        it was bound, ``PlacedNodes.unmoved``)."""
        return not self.nodes.nodes[uid].is_joint and not self._over_joint(uid)

    def _over_joint(self, uid: int) -> bool:
        """Whether a joint hangs anywhere under node *uid*."""
        return any(self.nodes.nodes[c].is_joint or self._over_joint(c) for c in self.nodes.nodes[uid].children)

    def _zero(self, uid: int) -> Any:
        """Node *uid* over its parent with no move, turn or size of its own."""
        zero = {name: np.full((1, 3), float(name == self.nodes.MOVES[2])) for name in self.nodes.MOVES}
        return self.nodes.within(uid, np.eye(4)) @ self.nodes.local(uid, zero)[0]

    def _follow(self, bone: _Bone, bones: Dict[int, _Bone]) -> None:
        """Draw each bone under *bone* that reaches nothing of its own no longer than
        *bone* ends up: a group among groups takes the shortest under it, after its
        children took its spread."""
        for child in bone.children:
            under = bones[child]
            if not under.reaches:
                under.length = min(under.length, bone.length)
            self._follow(under, bones)

    #: How far, of how far out it stands, a bone's head is from its parent's tail where
    #: Blender's single precision holds the two as one point: some of its steps, for each
    #: matrix the two are worked out through leaves one, those of the file a scene came
    #: through before among them (21 the most seen, over bones of 4 m).
    JOINED = 64.0 * float(np.finfo(np.float32).eps)

    def _build(self, obj: Any, bones: Dict[int, _Bone], moving: List[Any]) -> None:
        """Rebuild armature *obj*'s rest as measured."""
        from mathutils import Matrix

        if not bones:
            return
        ends = {
            uid: bone.rest[:3, 3] + bone.rest[:3, 1] * bone.length for uid, bone in bones.items()
        }
        for uid, bone in bones.items():
            said = self.nodes.notes(uid).get(self.SLIDES_OWN)
            if said is not None:
                bone.slides_own = bool(said)
            elif self.nodes.slides(uid):
                above = bones.get(bone.above)
                over = np.eye(4) if above is None else above.rest @ np.linalg.inv(above.turn)
                bone.slides_own = not _Place.slides_off(bone.rest @ np.linalg.inv(bone.turn), self.nodes.within(uid, over))
        # A bone joined to its parent stands at that one's tail and takes no move of its own,
        # so one is joined only where that loses nothing: its head is the tail to single
        # precision, and nothing moves it off there further, nor does the file say it may be.
        held = set()
        for uid, bone in bones.items():
            above = bones.get(bone.above)
            if above is not None and self.nodes.joins(uid) and _Turns.near(ends[above.uid], bone.rest[:3, 3], self._reach(bone.rest[:3, 3])) and self._stays(uid, bone.rest[:3, 3], moving):
                held.add(uid)
        with RigUtils._active_mode(obj, "EDIT"):
            edit = obj.data.edit_bones
            for bone in bones.values():
                edit[bone.name].use_connect = False
            for uid, bone in bones.items():
                made = edit[bone.name]
                made.head, made.tail, made.roll = (0.0, 0.0, 0.0), (0.0, bone.length, 0.0), 0.0
                made.matrix = Matrix(bone.rest.tolist())
                said = self.nodes.notes(uid).get(self.TAKES_SIZE)
                made.inherit_scale = "NONE_LEGACY" if said == "NONE_LEGACY" else "NONE" if bone.apart else "FULL"
                told = said != "NONE" or self._stacked(bone)  # alone it is the switch's word, which a hand may have turned off
                if not bone.apart and told and said in made.bl_rna.properties["inherit_scale"].enum_items.keys():
                    made.inherit_scale = said
                made.use_local_location = bone.slides_own
                if bone.radius is not None:  # drawn as wide as its joint
                    made.head_radius, made.tail_radius = bone.radius, bone.tail_radius
            for uid in held:
                edit[bones[uid].name].use_connect = True
        for uid, bone in bones.items():  # which of its joint's axes each bone runs along
            if self.nodes.nodes[uid].is_joint:
                NodeUtils.say_joint_turn(obj.data.bones[bone.name], bone.turn)

    def _count_turn(self, uid: int, bone: _Bone, obj: Any) -> None:
        """Have joint *uid*'s *bone* of armature *obj* turn from where its node's own turn is
        none, where a rig sets or reads one of its angles by itself (``PlacedNodes.spells``)
        and the skin was bound with it turned: a bone rests where it was bound and counts from
        there, which mixes the three. A constraint of its own turns it back first
        (``RigUtils.set_counted_from``), so its channels are the node's angles."""
        if not self.nodes.nodes[uid].is_joint or not self.nodes.spells(uid):
            return
        place = self.place_of(uid, bone=True)
        if place.part is None or len(place.path) != 1:
            return
        before, after, _sizes = place.part
        _move, rotate, scale = self.nodes.MOVES
        none = before @ self.nodes.local(uid, {rotate: np.zeros((1, 3)), scale: np.ones((1, 3))})[0, :3, :3] @ after
        if _Turns.near(none, np.eye(3), 1e-5):
            return
        bone.counts = NodeUtils.squared(none)
        RigUtils.set_counted_from(obj.pose.bones[bone.name], bone.counts.tolist())

    @classmethod
    def _reach(cls, head: Any) -> float:
        """How far from *head* a point is that single precision holds as it (:attr:`JOINED`)."""
        return cls.JOINED * max(1.0, float(np.abs(head).max()))

    def _stays(self, uid: int, head: Any, moving: List[Any]) -> bool:
        """Whether bone *uid* stays where its rest has its *head*, all through *moving*."""
        return self._slides(uid, moving) <= self._reach(head)

    def _slides(self, uid: int, moving: List[Any]) -> float:
        """How far bone *uid* leaves its rest, posed or keyed in one of *moving*."""
        place = self.place_of(uid, bone=True)
        far = float(np.abs(place.at()[:, :3, 3]).max())
        for curves in moving:
            moves = {u: curves[u] for u in place.path if u in curves and any(p in curves[u] for p in self.nodes.MOVES)}
            if not moves:
                continue
            times = [c.times for m in moves.values() for prop in m.values() for c in prop.values()]
            at = np.unique(np.concatenate(times))
            far = max(far, float(np.abs(place.at({u: self.nodes.sampled(u, m, at) for u, m in moves.items()})[:, :3, 3]).max()))
        return far

    # ---------------------------------------------------------------- moving
    def play(self, takes: Iterable[str]) -> None:
        """Key what each of *takes* moves, shows and hides (:attr:`actions`), an action per
        object and take named ``<object>|<take>``; the first of *takes* plays, and the scene
        shows what it holds still."""
        for index, take in enumerate(takes):
            curves = self.nodes.curves(take)
            made = self.actions.setdefault(take, {})
            bags: Dict[Any, Any] = {}

            def bag(held: Any) -> Any:
                if held not in bags:
                    made[held], bags[held] = CoreUtils.new_action(held, take, plays=not index)
                return bags[held]

            def play_one(uid: int, moves: Any) -> None:
                self._play_given(bag, uid, moves)
                self._play_switch(bag, uid, moves, not index)
                self._note_limits(uid, take, moves)
                if any(prop in moves for prop in (*self.nodes.MOVES, *self.nodes.PIVOTS)):
                    if uid in self.bones:
                        obj, name = self.bones[uid]
                        self._play_node(bag, obj, obj.pose.bones[name], self.place_of(uid, bone=True), moves, not index)
                    if uid in self.objects and uid not in self._skins:
                        self._play_node(bag, self.objects[uid], self.objects[uid], self.place_of(uid), moves, not index)

            for uid, moves in curves.items():
                self._contain("the motion", uid, getattr(self.nodes.nodes.get(uid), "name", str(uid)), play_one, uid, moves)
            self._play_shapes(bag, curves)
            self._play_lenses(bag, curves)
        uids = [uid for uid in self.nodes.nodes if self.nodes.limits_play(uid) and self.node_of(uid) is not None]
        limited = dict.fromkeys((*self._limited, *self._unlimited, *((uid, bool(self.node_of(uid)[1])) for uid in uids)))
        if any(boned for _uid, boned in limited):
            from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

            self._rested = {uid: RigGraphBuilder.rested(self.bones[uid][0].pose.bones[self.bones[uid][1]]) for uid, boned in limited if boned}
        self._settle_each(limited)

    def _note_limits(self, uid: int, take: str, moves: Mapping[str, Any]) -> bool:
        """Note what *moves*, what *take* plays of node *uid*, plays of its limits (:meth:`_key_limits`), and
        whether it does."""
        words = {word: parts[0] for word, parts in moves.items() if ptk.RigGraph.limit_of(word)}
        if words:
            self._limit_moves.setdefault(uid, {}).setdefault(take, {}).update(words)
        return bool(words)

    @staticmethod
    def _some(names: Iterable[str]) -> str:
        """The first few of *names*, for a line of the log."""
        names = list(dict.fromkeys(names))
        return f"{', '.join(names[:8])}{' ...' if len(names) > 8 else ''}"

    def solves(self) -> Callable[..., None]:
        """What keys nodes as their rig plays them, once that is found not to stay: called with
        the paths of the nodes, and with the parts of the rig that are numbers (``ptk.RigGraph``'s
        names). A node a rig plays lands standing (``ptk.MaNodes.standing``), or with the keys of
        its own beneath (``ptk.MaNodes.solved``), and where the rig is not built over it takes
        what they and the rig play, on the axes its bone rests on by then. Called with None, all
        that a rig was to play. Each frame is gone to once for all of one call."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        self._called = {uid: obj.name for uid, obj in self.objects.items()}
        rested = {uid: RigGraphBuilder.rested(obj.pose.bones[name]) for uid, (obj, name) in self.bones.items()}
        landed = {self.nodes.nodes[uid].path: uid for uid in (*self.objects, *self.bones) if uid in self.nodes.nodes}

        def key(paths: Optional[Iterable[str]], numbers: Iterable[str] = ()) -> None:
            self._meet()
            played = self.nodes.play_solves(paths if paths is None else [landed[path] for path in paths if path in landed], numbers)
            for uid, told in played.items():
                self._contain("the motion of its rig", uid, getattr(self.nodes.nodes.get(uid), "name", str(uid)), play_one, uid, told)
            self._settle_each([held for held in self._limited if not played.get(held[0], set()).isdisjoint(self.nodes.MOVES) and held[0] not in self._skins])

        def play_one(uid: int, told: Set[str]) -> None:
            if not told.isdisjoint(self.nodes.MOVES) and (uid in self.bones or uid in self.objects) and uid not in self._skins:
                self._play_solved(uid)
                if uid in self.bones:
                    RigGraphBuilder.turn_own(self.bones[uid][0].pose.bones[self.bones[uid][1]], rested[uid])
            self._play_numbers(uid, told.difference(self.nodes.MOVES))

        return key

    def _meet(self) -> None:
        """Take what stands in the place of each object that is no more (the light built on its
        empty, by its name: :attr:`_called`) for the object of its node."""
        import bpy

        built = {}
        for uid, name in self._called.items():
            was = self.objects.get(uid)
            try:
                if was is None or was.name:
                    continue
            except ReferenceError:
                pass
            now = bpy.data.objects.get(name)
            if now is None:
                del self.objects[uid]
                continue
            built[uid] = now
        if built:
            self.take_places(built)

    def take_places(self, built: Mapping[int, Any]) -> None:
        """Take each of *built* for the object of its node, by that, what plays the one it was with it: which
        is told by being that one, for an object that is no more equals any other."""
        now = {id(self.objects.get(uid)): obj for uid, obj in built.items()}
        for held in self.actions.values():
            played = {now.get(id(data), data): action for data, action in held.items()}
            held.clear()
            held.update(played)
        self.objects.update(built)
        self._know(built)

    def _know(self, objects: Mapping[int, Any]) -> None:
        """Tell each of *objects*, by its node, as that node's (:attr:`_key_of`, :attr:`_id_of`)."""
        self._key_of.update((obj, uid) for uid, obj in objects.items())
        self._id_of.update((obj, self._held.get(uid, uid)) for uid, obj in objects.items())

    def _bag(self, held: Any, take: Optional[str] = None) -> Any:
        """The curves of the action that plays the data-block *held*, what this landing's own *take*
        (:attr:`actions`; None: the one the scene plays) plays of it from here on."""
        first = next(iter(self.nodes.takes()), "")
        made = self.actions.setdefault(first if take is None else take, {})
        if take in (None, first):
            bag = CoreUtils.bag_of(held)
            made[held] = bag.id_data
        elif held in made:
            bag = next(iter(CoreUtils._channelbags(made[held])))
        else:
            made[held], bag = CoreUtils.new_action(held, take, plays=False)
        return bag

    def _play_numbers(self, uid: int, names: Collection[str]) -> None:
        """Key each of *names*, numbers of *uid*, as :meth:`play` and :meth:`play_channels` do."""
        take = next(iter(self.nodes.takes()), "")
        moves = {name: held for name, held in self.nodes.curves(take).get(uid, {}).items() if name in names}
        if not moves:
            return
        self._play_shapes(self._bag, {uid: moves})
        if uid in self.bones or uid in self.objects:
            self._play_given(self._bag, uid, moves)
            self._play_switch(self._bag, uid, moves)
            if self._note_limits(uid, take, moves):
                self._settle_each([(uid, uid in self.bones)])
        records = self._records_of(uid, moves)
        if records:
            self._bag(self.objects[uid])
            self.play_channels({take: {self.objects[uid]: records}}, play=take)

    def _play_solved(self, uid: int) -> None:
        obj, name = self.bones.get(uid) or (self.objects[uid], "")
        held, bag = obj.pose.bones[name] if name else obj, self._bag(obj)
        root = held.path_from_id("location").rpartition("location")[0]
        for curve in [curve for curve in bag.fcurves if curve.data_path.startswith(root) and curve.data_path[len(root) :] in self.OWN]:
            self._layers.pop((bag.id_data, curve.data_path, curve.array_index), None)
            bag.fcurves.remove(curve)
        self._set(held, self.place_of(uid, bone=bool(name)))
        moves = self.nodes.solved_curves(uid)
        if name and held.bone.use_connect and not self._stays(uid, held.bone.head_local, [{uid: moves}]):  # a joined one takes no move
            with RigUtils._active_mode(obj, "EDIT"):
                obj.data.edit_bones[name].use_connect = False
            held = obj.pose.bones[name]
        self._play_node(lambda _held: bag, obj, held, self.place_of(uid, bone=bool(name)), moves)

    def _frames(self, ticks: Any) -> Any:
        return np.asarray(ticks, dtype=np.float64) * (self.nodes.fps / self.nodes.ticks) + self.offset

    @staticmethod
    def _key(curve: Any, frames: Any, values: Any) -> None:
        """Key *curve* with straight lines between *values*."""
        import bpy

        points = curve.keyframe_points
        points.add(len(frames))
        both = np.empty(2 * len(frames), dtype=np.float32)
        both[0::2], both[1::2] = frames, values
        points.foreach_set("co", both)
        line = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
        points.foreach_set("interpolation", np.full(len(frames), line, dtype=np.int32))
        curve.update()

    def _direct(self, bag: Any, path: str, index: int, group: str, channel: Any, scale: float, shift: float = 0.0, on: Any = None) -> Any:
        """Land one curve of the file on one channel, scaled and shifted; one of a number that may be whole, a
        switch or a choice on the data-block *on*, whose it is (``AnimUtils.flag_key_curve``)."""
        curve = bag.fcurves.new(path, index=index, group_name=group)
        self._layer(bag.id_data, path, index, channel, scale, shift)
        if channel.baked(self.nodes.fps):
            self._key(curve, self._frames(channel.times), channel.values * scale + shift)
        else:
            AnimUtils.land_key_curve(curve, channel.key_curve(self.nodes.fps, self.offset).with_values_mapped(scale, shift))
        if on is not None:
            AnimUtils.flag_key_curve(curve, on, self._plays(channel, scale, shift))
        return curve

    def _plays(self, channel: Any, scale: float = 1.0, shift: float = 0.0) -> Optional[Callable[[Sequence[float]], Any]]:
        """What *channel*, scaled and shifted, comes to at each of a list of the scene's frames, where its file tells
        that apart from its keys (``ptk.NodeChannel.plays``)."""
        plays = getattr(channel, "plays", None)
        return plays and (lambda frames: np.asarray(plays(np.asarray(frames, "f8") - self.offset)) * scale + shift)

    def _layer(self, action: Any, path: str, index: int, channel: Any, scale: float = 1.0, shift: float = 0.0) -> None:
        """Keep what each animation layer gives *channel*, which landed on a curve of *action*
        scaled and shifted: only what takes the place of what is below it is shifted, and what
        multiplies it is no length."""
        parts = []
        for layer, given in channel.layers:
            over = layer is not None and layer.how != layer.REPLACE
            by = 1.0 if over and layer.how == layer.COMBINE and AnimLayers.multiplies(path) else scale
            plus = 0.0 if over else shift
            if isinstance(given, ptk.KeyCurve):
                parts.append((layer, given.with_keys_moved(range(len(given.keys)), self.offset).with_values_mapped(by, plus)))
            else:
                parts.append((layer, given * by + plus))
        if parts:
            self._layers[action, path, index] = parts

    def layers(self) -> Callable[[], Dict[Any, Dict[Tuple[str, int], List[Any]]]]:
        """What tells, once the rig is built, what the file's animation layers give each channel
        of what plays, by the data-block that plays it, as ``AnimLayers.stack`` takes it, on the
        axes each bone rests on by then: the curves landed play them together until it does."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        poses = [obj.pose.bones[name] for obj, name in (self.bones.values() if self._layers else ())]
        axes = {(pose.id_data, pose.path_from_id()): (pose.name, RigGraphBuilder.rested(pose)) for pose in poses}

        def told() -> Dict[Any, Dict[Tuple[str, int], List[Any]]]:
            held, out = {action: data for keyed in self.actions.values() for data, action in keyed.items()}, {}
            for (action, path, index), parts in self._layers.items():
                if action not in held:  # a muted one, which plays nothing
                    continue
                stem, _, channel = path.rpartition(".")
                name, rested = axes.get((held[action], stem)) or ("", None)
                turned = None if rested is None else RigGraphBuilder.turned_since(held[action].pose.bones[name], rested)
                if turned is not None:
                    index, by = RigGraphBuilder.channel_on(channel, index, turned)
                    parts = [(layer, given.with_values_mapped(by) if isinstance(given, ptk.KeyCurve) else given * by) for layer, given in parts]
                out.setdefault(held[action], {})[path, index] = parts
            return out

        return told

    def turned(self) -> List[Tuple[Any, str, str, Dict[Any, Optional[List[Any]]]]]:
        """``[(an object, its bone or "", its rotation mode, {an action: the four curves that
        turn it so there})]`` of each node another app keys by no angles, or by angles of an
        order the node does not say (``PlacedNodes.turn_mode``), and that did not land so: a
        rig is built on its angles first, and what it leaves is keyed by them too (:meth:`solves`),
        so ask once it is built."""
        self._meet()
        out = []
        for uid in self.nodes.nodes:
            mode = self.nodes.turn_mode(uid)
            if mode is None or uid not in self.bones and (uid not in self.objects or uid in self._skins):
                continue
            obj, name = self.bones.get(uid) or (self.objects[uid], "")
            try:
                target = obj.pose.bones[name] if name else obj
                root = target.path_from_id("location").rpartition("location")[0]
            except (ReferenceError, KeyError):  # the rig put something else in its place
                continue
            fours = {action: four for (action, at), four in self._fours.items() if at == root and action in {held.get(obj) for held in self.actions.values()}}
            if target.rotation_mode != mode or fours:
                out.append((obj, name, mode, fours))
        return out

    def _four(self, place: _Place, keyed: Mapping[int, Any], mode: str) -> Optional[List[Any]]:
        """The four curves, W or the angle first, that turn a target as *mode* keys it, where
        *keyed* (``{axis: its curve}``) turn its node: at the keys a person set there, and at as
        few more as that takes, each marked as such (``ptk.TurnFit``). ``None`` where animation
        layers play one, or they go on past their keys as no such four do."""
        uid, rotate, fps = place.path[0], self.nodes.MOVES[1], self.nodes.fps
        curves = [channel.key_curve(fps, self.offset) for channel in keyed.values()]
        ends = {(curve.pre_infinity, curve.post_infinity) for curve in curves}
        pre, post = next(iter(ends))
        if len(ends) > 1 or not {pre, post} <= {"constant", "cycle", "oscillate"} or any(channel.layers for channel in keyed.values()):
            return None

        def turns(frames: Any) -> Any:
            at = (np.asarray(frames, "f8") - self.offset) * (self.nodes.ticks / fps)
            return ptk.TurnFit.of_matrices(place.split({uid: self.nodes.sampled(uid, {rotate: keyed}, at)})[1])

        fit = ptk.TurnFit(turns, ptk.TurnFit.keys_of(curves), 2.0 * ptk.TurnFit.NEAR)  # the angles may be off by one themselves
        return [curve.with_infinity(pre, post) for curve in (fit.axis_angle() if mode == "AXIS_ANGLE" else fit.quaternion())]

    def sheared(self) -> Dict[str, str]:
        """Each bone whose joint has a shear of its own, which no bone holds, and why that is said."""
        nodes = self.nodes
        return {name: "shear" for uid, (_arm, name) in self.bones.items() if uid in nodes.nodes and np.abs(nodes.values.three(nodes.nodes[uid].node, "shear")).max() > self.SHEARED}

    def leaning(self) -> Dict[str, str]:
        """Each joint that leaned as its skin was bound, turned in one of an uneven size whose size it takes, as no
        bone rests, and the bone it leans in: the first of those of a chain. One of a shear of its own
        is told by that (:meth:`sheared`)."""
        told = self.sheared()
        return {bone.name: bones[bone.above].name for bones in self._skeletons.values() for bone in bones.values() if bone.leans and bone.above in bones and not bones[bone.above].leans and bone.name not in told}

    #: A shear below this is none: what a place taken apart leaves of a square one.
    SHEARED = 1e-4

    def _play_node(self, bag: Any, held: Any, target: Any, place: _Place, moves: Any, plays: bool = True) -> None:
        """Key *target*, an object or a pose bone of *held*, as *moves* move its node, in a
        take that *plays* or is parked (:meth:`_fit`)."""
        uid = place.path[0] if place.path else None
        if uid is None or not any(moves.get(prop) for prop in (*self.nodes.MOVES, *self.nodes.PIVOTS)):
            return
        if place.hinge is not None:
            self._play_hinge(bag, held, place, moves)
        group, nodes = target.name, self.nodes
        keyed = {prop: dict(moves.get(prop) or {}) for prop in nodes.MOVES}
        move, rotate, scale = nodes.MOVES
        turns = bool(keyed[rotate])
        if held is not target and any(float(np.min(c.values)) < 0.0 < float(np.max(c.values)) for c in keyed[scale].values()):
            if any(nodes.nodes[under].keeps_size for under in nodes.nodes[uid].children if under in nodes.nodes):
                self.mirrors[target.name] = "a size keyed past 0"
        root = target.path_from_id("location").rpartition("location")[0]
        mixed: List[str] = []  # the families a curve of the file does not land on alone

        # ---- turns: the file's own angles, where the target turns about its axes
        blended = bool(keyed[scale]) and place.part is None
        axes, rests = ([], None) if blended else self._turn_about(target, place, nodes.order(uid), keyed[rotate])
        if axes:
            rest = np.radians(nodes.setting(uid, rotate) - rests)
            for axis, (channel, sign) in enumerate(axes):
                target.rotation_euler[channel] = rest[axis] * sign
            for axis, curve in keyed[rotate].items():
                channel, sign = axes[axis]
                by = np.radians(1.0) * sign
                self._direct(bag(held), root + "rotation_euler", channel, group, curve, by, float(-rests[axis] * by))
        elif keyed[rotate] or blended:
            mixed.append(rotate)
        mode = nodes.turn_mode(uid) if keyed[rotate] and not blended else None
        if mode in NodeUtils.TURNED_BY and (axes or target.rotation_mode != mode):
            self._fours[bag(held).id_data, root] = self._four(place, keyed[rotate], mode)

        # ---- sizes
        if keyed[scale] or (turns and place.part is None):
            if place.part is None:
                mixed.append(scale)
            else:
                for index, (axis, factor) in enumerate(place.part[2]):
                    if axis in keyed[scale]:
                        self._direct(bag(held), root + "scale", index, group, keyed[scale][axis], factor)

        # ---- places: a pivot off the node's own point swings it as it turns
        swings = place.offset is None and (nodes.swings(uid) or not _Turns.near(place.right[:3, 3], 0.0))
        slides = {prop: dict(moves[prop]) for prop in nodes.PIVOTS if moves.get(prop) and place.hinge is None}
        still = len(place.path) == 1 and not slides and not (swings and (keyed[rotate] or keyed[scale]))
        if not still:
            mixed.append(move)
            keyed.update(slides)
            if len(place.path) == 1 and held is target:
                self._pace(held, "a mirrored size" if np.prod(nodes.setting(uid, scale)) < 0.0 else "a pivot")
        elif keyed[move]:
            ways = place.left[:3, :3]
            rest, here = nodes.setting(uid, move), place.split()[0][0]
            reach = np.abs(ways).max()
            drives = [[a for a in keyed[move] if abs(ways[i, a]) > 1e-6 * reach] for i in range(3)]
            if max(map(len, drives)) > 1:
                mixed.append(move)
            else:
                for index, axes in enumerate(drives):
                    for axis in axes:
                        factor = float(ways[index, axis])
                        shift = float(here[index] - factor * rest[axis])
                        if abs(shift) < 1e-6 * max(1.0, abs(factor) * reach):
                            shift = 0.0
                        self._direct(bag(held), root + "location", index, group, keyed[move][axis], factor, shift)
        if mixed:
            self._fit(bag, held, target, place, keyed, mixed, root, group, plays)

    def _play_hinge(self, bag: Any, held: Any, place: _Place, moves: Any) -> None:
        """Key how far the point *held* turns about stands off its origin, and off its location
        (:meth:`_Place.hinges`), where *moves* move that point or size its node about another: by the
        curves of the file, as each of the two is one of them, or some, by a factor an axis."""
        nodes, scale = self.nodes, self.nodes.MOVES[2]
        keyed = {prop: dict(moves[prop]) for prop in (scale, *nodes.PIVOTS) if moves.get(prop)}
        if not keyed:
            return
        if any(curve.baked(nodes.fps) for prop in nodes.PIVOTS for curve in keyed.get(prop, {}).values()):
            self._pace(held, "a driven pivot")
        at = nodes.frames([curve for family in keyed.values() for curve in family.values()], nodes.fps)
        delta, off = place.hinges(nodes.sampled(place.path[0], keyed, at))
        frames, made = self._frames(at), {}
        onto = [np.abs(ways).argmax(axis=axis) for ways, axis in ((place.left[:3, :3], 0), (place.part[1], 1))]
        for values, lands, ways in ((delta, onto[0], [("delta_location", index, index, 1.0) for index in range(3)]), (off, onto[1], NodeTail.pivot_channels(held))):
            sources = [(int(lands[axis]), curve.key_curve(nodes.fps, self.offset)) for family in keyed.values() for axis, curve in sorted(family.items())]
            played = [axis for axis in range(3) if np.ptp(values[:, axis]) > 1e-6 * max(1.0, float(np.abs(values[:, axis]).max()))]
            fitted: Dict[int, Any] = {}
            ptk.KeyCurve.land(sources, [(axis, True, frames, values[:, axis]) for axis in played], lambda at, curve: fitted.setdefault(played[at], curve) is not None)
            for path, index, axis, factor in ways:
                if axis in fitted:
                    made[bag(held).fcurves.new(path, index=index, group_name=held.name)] = fitted[axis].with_values_mapped(factor)
        AnimUtils.set_key_curves(made)

    def _pace(self, held: Any, why: str) -> None:
        """Note that *held* is keyed so, for *why* (:attr:`paced`)."""
        self.paced.setdefault(held.name, why)

    def _fit(self, bag, held, target, place, keyed, mixed, root, group, plays: bool = True) -> None:
        """Key the families *mixed* by what the file's curves make of them
        together: at their keys, or as baked where they are. A channel that holds
        still is the node's own where the take *plays*; a parked take keys it once,
        so it holds its own value and the scene shows the playing take's."""
        from mathutils import Matrix

        uid = place.path[0]
        move, rotate, scale = self.nodes.MOVES
        every = [c for family in keyed.values() for c in family.values()]
        at = self.nodes.frames(every, self.nodes.fps)
        baked = all(c.baked(self.nodes.fps) for c in every) and len(at) == max(len(c.times) for c in every)
        where, turns, sizes = place.split({uid: self.nodes.sampled(uid, keyed, at)})
        frames = self._frames(at)
        rows = {}
        if move in mixed:
            rows["location"] = (move, where)
        if scale in mixed:
            rows["scale"] = (scale, sizes)
        four = None
        if rotate in mixed and target.rotation_mode == "QUATERNION" and keyed[rotate] and not baked and (place.part is not None or not keyed[scale]):
            four = self._four(place, keyed[rotate], "QUATERNION")
        if four is not None:
            curves = {bag(held).fcurves.new(root + "rotation_quaternion", index=index, group_name=group): curve for index, curve in enumerate(four)}
            AnimUtils.set_key_curves(curves)
        elif rotate in mixed:
            mode, said = target.rotation_mode, []
            for turn in turns:
                turn = Matrix(turn.tolist())
                if mode == "QUATERNION":
                    now = turn.to_quaternion()
                    if said and now.dot(said[-1]) < 0:
                        now.negate()
                else:
                    now = turn.to_euler(mode, said[-1]) if said else turn.to_euler(mode)
                said.append(now)
            rows["rotation_quaternion" if mode == "QUATERNION" else "rotation_euler"] = (rotate, np.array(said))
        for tail, (family, values) in rows.items():
            made: Dict[int, Any] = {}

            def curve(index: int) -> Any:
                if index not in made:
                    made[index] = bag(held).fcurves.new(root + tail, index=index, group_name=group)
                return made[index]

            def moves(index: int) -> bool:
                line = values[:, index]
                return float(np.ptp(line)) > 1e-5 * max(1.0, float(np.abs(line).max()))

            whole = tail == "rotation_quaternion"
            if baked or not keyed[family]:
                for index in range(values.shape[1]):
                    if moves(index) or (whole and keyed[family]):
                        self._key(curve(index), frames, values[:, index])
            else:
                factor = np.radians(1.0) if family == rotate else 1.0
                # A curve that holds is told from no other by its values: each is given the
                # channel its axis lands on, which a place has (a turn or a size that is
                # mixed has none of its own).
                onto = np.abs(place.left[:3, :3]).argmax(axis=0) if family == move else range(3)
                sources = [
                    (int(onto[axis]), c.key_curve(self.nodes.fps, self.offset).with_values_mapped(factor))
                    for axis, c in sorted(keyed[family].items())
                ]
                ptk.KeyCurve.land(
                    sources,
                    [(i, not whole, frames, values[:, i]) for i in range(values.shape[1])],
                    lambda index, fitted: not AnimUtils.set_key_curves({curve(index): fitted}),
                )
            for index in range(values.shape[1]):
                if index in made and len(made[index].keyframe_points):
                    continue
                if not plays:
                    self._key(curve(index), frames[:1], values[:1, index])
                    continue
                if index in made:
                    bag(held).fcurves.remove(made[index])
                getattr(target, tail)[index] = values[0, index]

    # ------------------------------------------------------- shapes and lenses
    def _play_shapes(self, bag: Any, curves: Dict[int, Any]) -> None:
        """Key each shape's value, its slider opened to what the file plays."""
        prop, factor = self.WEIGHT
        for uid, moves in curves.items():
            channel = (moves.get(prop) or {}).get(0)
            for block, share in self.shapes.get(uid, ()) if channel is not None else ():
                if isinstance(block, tuple):  # a modifier's setting, or a point's place along an axis, by its path
                    held, path, *axis = block
                    self._direct(bag(held), path, *(axis or (0,)), "Points" if axis else "Modifiers", channel, *(share or (1.0,)), on=held)
                    continue
                path = block.path_from_id("value")
                if share is None:
                    values = channel.values * factor
                    self._direct(bag(block.id_data), path, 0, "Key", channel, factor)
                else:  # a step on the way to the target: its part of the weight at each frame
                    at = self.nodes.frames([channel], self.nodes.fps)
                    values = share(channel.sample(at) * factor)
                    self._key(bag(block.id_data).fcurves.new(path, index=0, group_name="Key"), self._frames(at), values)
                block.slider_min = max(-10.0, min(block.slider_min, float(values.min())))
                block.slider_max = min(10.0, max(block.slider_max, float(values.max())))
                self.overshot.update(ShapeWeights.overshot(block, float(values.min()), float(values.max())))

    def _play_given(self, bag: Any, uid: int, moves: Any) -> None:
        """Key what a person gave a bone, and each part of a vector they gave an object: an
        object's numbers are :meth:`play_channels`'s, which knows those Blender draws by."""
        from bpy.utils import escape_identifier

        obj, bone = self.bones.get(uid) or (self.objects.get(uid), "")
        held = obj.pose.bones[bone] if bone else obj
        for attr, parts in moves.items() if held is not None else ():
            name = Properties.named(held, attr) if attr not in (*self.nodes.MOVES, *self.nodes.PIVOTS, self.nodes.SHOWN) else None
            for part, channel in parts.items() if bone and name is None else ():  # how it bends: its own settings
                path, at = RigUtils.bends().get(attr) or RigUtils.bends().get(f"{attr}{'XYZ'[part % 3]}") or ("", None)
                if path:
                    self._direct(bag(obj), f"{held.path_from_id()}.{path}", at or 0, bone, channel, 1.0)
            if name is None or isinstance(held[name], str):
                continue
            whole = not hasattr(held[name], "__len__")
            if whole and not bone:
                continue
            path = held.path_from_id() if bone else ""
            for part, channel in parts.items():
                if whole or part < len(held[name]):
                    self._direct(bag(obj), f'{path}["{escape_identifier(name)}"]', part, bone or "Object", channel, 1.0, on=obj)

    def _play_switch(self, bag: Any, uid: int, moves: Any, plays: bool = True) -> None:
        """Key what shows and hides node *uid*, where something plays that (:attr:`switched`):
        its hide flags, held between its own keys (``NodeSwitches.key``). :meth:`show` then has
        it hide with whatever else hides it. A take that is not what *plays* keys any node's,
        which hides nothing until it is played."""
        node, channel = self.node_of(uid), moves.get(self.nodes.SHOWN, {}).get(0)
        if plays and uid not in self.switched or node is None or channel is None:
            return
        steps = [(frame, abs(value) >= 0.5) for frame, value in zip(self._frames(channel.times), channel.values)]
        curves = bag(NodeSwitches.flags(*node)[0])
        NodeSwitches.key(node, self.visibility_steps(steps) if self.nodes.BAKES else steps, curves)
        self._leave_still(uid, node, [curves])

    def _leave_still(self, uid: int, node: Tuple[Any, str], bags: Iterable[Any]) -> None:
        """Have each hide flag of the object *node* that the visibility of node *uid* does not play
        (``ptk.MaNodes.still``) stand as it is told, keyed in none of *bags* and driven by nothing."""
        for flag, hidden in zip(NodeSwitches.FLAGS, self.nodes.still(uid)):
            if hidden is None or node[1]:
                continue
            for curves in [bag.fcurves for bag in bags] + ([node[0].animation_data.drivers] if node[0].animation_data else []):
                gone = curves.find(flag)
                if gone is not None:
                    curves.remove(gone)
            setattr(node[0], flag, hidden)

    def still(self) -> None:
        """:meth:`_leave_still` of each node, once what plays its visibility is built, a rig's driver too:
        but of one that hides with more than its own switch, which hides it in both, as in Maya."""
        for uid in self.nodes.nodes:
            node = self.node_of(uid)
            if node is None or self.nodes.still(uid) == (None, None):
                continue
            with contextlib.suppress(ReferenceError):  # a step put something else in its place
                if NodeSwitches.reads(*node) is None:
                    self._leave_still(uid, node, self._bags(node[0]))

    def _bags(self, block: Any) -> List[Any]:
        """The curves of every take *block* is keyed in; of none, those of the action it plays."""
        from bpy_extras import anim_utils

        actions = [keyed[block] for keyed in self.actions.values() if block in keyed]
        found = [anim_utils.action_get_channelbag_for_slot(action, action.slots[0]) for action in actions] or [NodeSwitches.playing(block)]
        return [bag for bag in found if bag is not None]

    def _play_lenses(self, bag: Any, curves: Dict[int, Any]) -> None:
        """Key each camera's focal length and the distance it is focused at."""
        for uid, obj in self.objects.items():
            if uid not in self.nodes.nodes or obj.type != "CAMERA":
                continue
            for name, (channel, factor) in self.nodes.lens(uid, curves).items():
                path, by = ("lens", factor) if name == "focal" else ("dof.focus_distance", factor * self.unit)
                self._direct(bag(obj.data), path, 0, "Camera", channel, by)

    # ---------------------------------------------- what shows, and what is noted
    def channels(self, take: str, properties: bool = True) -> Dict[Any, Dict[str, Dict[str, list]]]:
        """What *take* keys of each object besides where it stands and whether it shows, as
        the channel records :meth:`play_channels` takes; none without *properties*."""
        found = {self.objects[uid]: self._records_of(uid, moves) for uid, moves in self.nodes.curves(take).items() if uid in self.objects} if properties else {}
        return {obj: records for obj, records in found.items() if records}

    def _records_of(self, uid: int, moves: Mapping[str, Any]) -> Dict[str, Dict[str, list]]:
        """The channel record of each number of *moves* that the object of node *uid* holds."""
        obj, records = self.objects.get(uid), {}
        for prop, channel in moves.items() if obj is not None else ():
            if prop in (*self.nodes.MOVES, *self.nodes.PIVOTS, self.nodes.SHOWN) or 0 not in channel:
                continue
            prop = Properties.named(obj, prop) or prop
            if isinstance(obj.get(prop), (int, float)):  # a vector's: :meth:`_play_given`
                frames, values = self._frames(channel[0].times), channel[0].values
                modes = [self.INTERPOLATIONS.get(key.interpolation, "smooth") for key in channel[0].curve.keys]
                keys = [[float(f), float(v), m] for f, v, m in zip(frames, values, modes)]
                records[prop] = {"keys": keys, "curve": channel[0].key_curve(self.nodes.fps, self.offset), "channel": channel[0]}
        return records

    def node_of(self, uid: int) -> Optional[Tuple[Any, str]]:
        """``(object, bone name)`` of what stands for node *uid* here."""
        obj = self.objects.get(uid)
        return self.bones.get(uid) or (None if obj is None else (obj, ""))

    def show(self, drawn: Iterable[int] = (), off: Iterable[int] = (), styled: Iterable[int] = ()) -> Set[Tuple[Any, str]]:
        """Have each node hide with whatever else hides it (``NodeSwitches.compose``): *drawn*,
        the nodes of which a switch of what they draw plays; *off*, those hidden for a reason
        no switch of a node's tells; *styled*, the joints whose *Draw Style* plays. Returns the
        nodes that now read what hides them."""
        own, drawn, off, styled = ([node for node in map(self.node_of, uids) if node is not None] for uids in (self.switched, drawn, off, styled))
        return NodeSwitches.compose(own, drawn, off, self._bags, [node for node in styled if node[1]])

    def play_channels(self, takes: Mapping[str, Mapping[Any, Any]], *, play: Optional[str] = None) -> int:
        """Key what is noted on each object, each take in its own action, so a take keying
        none of it gains none: a property a person gave, as its fcurve, through
        ``RenderEffects.apply_channel_records``: the landing the bridge gives the same
        channels from its shot section.

        Static values stay as made: keying writes each property it keys, and a value only a
        take that plays nothing keys must not change the scene.

        Parameters:
            takes: ``{take: {object: channel records}}`` (:meth:`channels`).
            play: The take that plays; the others keep their keys to their actions.

        Returns:
            How many curves landed.
        """
        from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

        curves = 0
        static: Dict[Any, Dict[str, Any]] = {}
        try:
            for take, records in takes.items():
                for obj, said in records.items():
                    if obj not in static:
                        noted = {name: obj[name] for name in obj.keys() if not isinstance(obj[name], str)}
                        static[obj] = {k: v.to_list() if hasattr(v, "to_list") else v for k, v in noted.items() if not hasattr(v, "to_dict")}
                        static[obj].update({path: getattr(obj, path) for path in NodeSwitches.FLAGS})
                    keyed = self.actions.setdefault(take, {})
                    if obj not in keyed:
                        keyed[obj] = CoreUtils.new_action(obj, take, plays=take == play)[0]
                    action = keyed[obj]
                    ad = obj.animation_data or obj.animation_data_create()
                    held = (ad.action, ad.action_slot)
                    ad.action, ad.action_slot = action, action.slots[0]
                    try:
                        curves += RenderEffects.apply_channel_records(obj, said)
                        # As it was set there: a record tells a key's kind, not its slopes.
                        made = {f'["{prop}"]': record["curve"] for prop, record in said.items() if record.get("curve")}
                        plays = {f'["{prop}"]': self._plays(record["channel"]) for prop, record in said.items() if record.get("channel")}
                        for curve in [c for c in AnimUtils.get_fcurves(obj) if c.data_path in made]:
                            AnimUtils.set_key_curves({curve: made[curve.data_path]})
                            AnimUtils.flag_key_curve(curve, obj, plays.get(curve.data_path))
                        for prop, record in said.items():
                            if record.get("channel"):
                                self._layer(action, f'["{prop}"]', 0, record["channel"])
                    finally:
                        if take != play:  # it plays nothing
                            ad.action = held[0]
                            if held[0] is not None and held[1] is not None:
                                ad.action_slot = held[1]
        finally:
            for obj, values in static.items():
                for name, value in values.items():
                    if name in NodeSwitches.FLAGS:
                        setattr(obj, name, value)
                    else:
                        obj[name] = value
        return curves

    @staticmethod
    def visibility_steps(keys) -> List[Tuple[float, bool]]:
        """``[(frame, visible)]`` reduced to what plays stepped: the first key,
        each change and the last key (the curve's extent) -- a baked curve
        keys every frame. A frame keyed twice holds the later value (a seam
        between two takes, kept once as the merged file keeps it)."""
        by_frame: Dict[float, bool] = {}
        for frame, visible in keys:
            by_frame[float(frame)] = bool(visible)
        frames = sorted(by_frame)
        steps: List[Tuple[float, bool]] = []
        for frame in frames:
            if not steps or steps[-1][1] != by_frame[frame]:
                steps.append((frame, by_frame[frame]))
        if frames and steps[-1][0] != frames[-1]:
            steps.append((frames[-1], by_frame[frames[-1]]))
        return steps

    @staticmethod
    def hide_below(created) -> int:
        """Hide what hangs under each hidden node of *created*, and keep all of it
        out of a render; return how many objects that changed.

        A node switched off hides its whole subtree in Maya and in an FBX; Blender
        switches off the one object, in the viewport alone. For what Blender's importer
        alone read: what lands from the nodes of its file is hidden so by :meth:`stand`.
        """
        arrived = set(created)
        changed = 0
        for obj in created:
            if not obj.hide_viewport:
                continue
            for part in (obj, *obj.children_recursive):
                if part in arrived and not (part.hide_viewport and part.hide_render):
                    part.hide_viewport = part.hide_render = True
                    changed += 1
        return changed
