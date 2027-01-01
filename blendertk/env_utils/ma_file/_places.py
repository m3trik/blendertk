# !/usr/bin/python
# coding=utf-8
"""What a ``.ma`` states of the open scene: where each object and each bone stands at
every frame, the mesh each draws, its weights and its own properties.

Every place is read at once at each frame, where Blender's exporters ask node by node in
Python, and only the frames that move what is stated are played.
"""

import contextlib
import copy
import math
import re
from functools import cached_property
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.units import Units
from blendertk.env_utils._node_landing import _Turns
from blendertk.rig_utils._carried import Carried
from blendertk.env_utils.ma_file._curves import Curves
from blendertk.env_utils.ma_file._hooks import HookStating
from blendertk.env_utils.ma_file._instances import Instances
from blendertk.env_utils.ma_file._lattices import Bends
from blendertk.env_utils.ma_file._meshes import Meshes
from blendertk.env_utils.ma_file._modifier_states import ModifierStates
from blendertk.env_utils.ma_file._nurbs_surfaces import SurfaceStating
from blendertk.env_utils.ma_file._own_moves import OwnMove, OwnMoves
from blendertk.env_utils.ma_file._point_keys import PointKeys
from blendertk.env_utils.ma_file._replays import Replays
from blendertk.env_utils.ma_file._smooths import Smooth, Smooths
from blendertk.node_utils._node_groups import NodeGroup
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._node_tail import NodeTail
from blendertk.rig_utils._own_limits import OwnLimits
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._stand_ins import StandIns
from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor


class Stated:
    """One node to state: an object, or a bone of one."""

    def __init__(self, name: str, obj: Any, bone: Any = None):
        self.name, self.obj, self.bone = name, obj, bone
        self.leaf = name  # what the file names it, under what it hangs under
        self.shown: Any = None  # the object that only shows this one: a placed collection
        self.above: Optional["Stated"] = None
        self.world: Any = None  # where it stands, as the file draws it, at each frame; one row where it never moves
        self.place: Any = None  # (translations, rotations in degrees, scales, shears), a row a frame
        self.point: Any = np.eye(4)  # what :attr:`world` was turned, sized and moved by on its way to what the file states
        #: Where its owner's own channels stand it (*matrix_basis*, what an object ends past them and
        #: the shear it carries with it), a row a frame as :attr:`world`, till it is stated.
        self.channels: Any = None
        self.right: Any = np.eye(4)  # what stands beneath them in the file and not here: its joint's turn, a lattice's cube
        self.skew: Any = None  # the shear it carries beneath its scale, a row a frame or one
        #: What it is moved by in what it hangs under, a row a frame, where that one's shear plays (:meth:`ScenePlaces._by_shear`).
        self.slid: Any = None
        #: ``(before, after)``: what its own channels stand between in its place over what
        #: it hangs under, where they alone say that (:meth:`ScenePlaces._local`); else ``None``.
        self.sides: Optional[Tuple[Any, Any]] = None
        #: A joint's rest over what it hangs under, or the orient one placed as a joint is
        #: rests at (:meth:`ScenePlaces._orient_turn`), in degrees: it turns from there.
        self.orient: Any = None
        self.order = "xyz"  # the order it turns in, Maya's spelling
        self.angles: Any = None  # what its owner's turn channels hold, a row a frame as :attr:`world`
        self.scales: Any = None  # and what its scale channels do
        self.none: Any = None  # the axes it has no size at all along here, which no bone sets aside, a row a frame or one
        #: :attr:`world` with nothing of each axis the file has it, or what it hangs under, sized 0 along, which stands here at the
        #: least there is (``ptk.MaMatrix.LEAST``, ``LANDED``); ``None`` where that has none.
        self.real: Any = None
        #: How large the numbers are that :attr:`world` is the sum of, where :attr:`real` is not ``None``: those of a frame turned under
        #: a flat one all but cancel, and single precision leaves as much of them as of any.
        self.summed: Any = None
        self.larger: Any = None  # how many times larger what it holds stands here than there, for it lands ``LANDED`` where Maya has ``LEAST``: a row a frame
        self.stands = (False, False)  # whether its own channels stand its turn and size, and its place (:meth:`ScenePlaces._own_place`)
        self.axis: Any = None  # its rotate axis, in degrees: what :attr:`crossed` and :attr:`tilt` turn it by
        #: The up axis change (a ``ptk.SceneCrossing``) that stands in the place of a root, as
        #: its rotate axis (:meth:`ScenePlaces._crossed`); ``None`` where none does.
        self.crossed: Any = None
        #: It carries points by a share (``ClusterStating.handles``), of which Maya takes that share of a
        #: rotate axis too (``ptk.MaCluster``). So it is given none: it draws nothing, and has the
        #: file's own axes, which :attr:`tilt` turns it to.
        self.carries = False
        #: The rotate axis its type gives it where nothing here holds one (``ptk.MaHumanIk.ALIGNED``:
        #: HumanIK's controls and effectors), or the one it landed with
        #: (:meth:`ScenePlaces._given_axis`), as a 3 x 3: :attr:`world` turns by it, and what
        #: hangs under it is measured from there, as Maya places it.
        self.tilt: Any = None
        self.tilted = False  # its bone rests turned by it already, so :attr:`world` holds it
        #: ``(center, offset)`` where it turns about a point apart from its translate
        #: (:meth:`ScenePlaces._pivot_of`): what it holds is measured back by the first, and
        #: the point stands the second from its translate.
        self.pivot: Any = None
        self.pivots: Any = None  # Maya's own four of it (``ptk.MaNodes.PIVOTS``), where it was given them and stands by them
        #: What its object turns about where that is not its origin (``NodeTail.pivot``), a row a frame or
        #: one: ``(how far that point stands from its location, how far from its origin)``; then
        #: Maya's four of it at each (:meth:`ScenePlaces._hinge_of`).
        self.hinge: Any = None
        self.pivoted: Any = None
        #: The still frame its channels count from in what it hangs under, Maya's offset parent
        #: matrix (:meth:`ScenePlaces._frame_within`): its columns the axes.
        self.within: Any = None
        self.apart = False
        self.free = False  # it takes nothing of what it hangs under: inheritsTransform off
        self.still: Optional["Stated"] = None  # the node it stands still with: one that is free, or itself
        #: What moves it, now, with what it hangs under, where the file states that by its own
        #: channels and not where it plays (:meth:`ScenePlaces._by_own`); ``None``: nothing does.
        self.moved: Any = None
        #: The same with what its own constraints or drivers move it by: what takes it from where
        #: it plays to where its own channels stand it.
        self.led: Any = None
        self.base: Any = None  # in a free node's group: what lies between where its channels place it and where it stands
        self._id: Optional[str] = None

    @property
    def id(self) -> str:
        """What a record of the rig calls it (``RigGraphExtractor.node_id``); ``""`` where it
        stands only through what shows it (:attr:`shown`), which no record reaches."""
        if self._id is None:
            self._id = "" if self.shown else RigGraphExtractor.node_id(self.obj, self.bone.name if self.bone else "")
        return self._id

    @property
    def joint(self) -> bool:
        """Whether it is stated as a joint: a bone that stands for no other node. A rig's
        part that a Maya transform landed as is marked as that (``MaMaking._drawn_by``):
        its bone rests in the transform's own frame, and it returns as one."""
        return self.bone is not None and not NodeUtils.is_transform_bone(self.bone)

    @property
    def sized(self) -> Any:
        """:attr:`world` with nothing of an axis of no size (:attr:`real`)."""
        return self.world if self.real is None else self.real

    @property
    def owner(self) -> Any:
        """What holds its channels: its pose bone, else its object; nothing where it stands
        only through what shows it (:attr:`shown`)."""
        if self.bone:
            return self.obj.pose.bones[self.name]
        return None if self.shown else self.obj


class _SetAs:
    """Each bone posed from the rest it is set to (``NodeUtils.bone_rest``), its motion over
    that rest Blender's: Blender rebuilds a rest through each parent's axis, and loses the
    tilt of one within 0.014 degrees of its armature's -Y, so what it evaluates under such a
    bone stands off by that bone's length times the tilt. A bone's place over its parent is
    Blender's, measured from Blender's two rests, and stated from the two as set; what hangs
    under a bone by its object moves with it. Nothing changes where the rests agree."""

    #: A rest Blender rebuilt this far, of how far out it stands, from the one set is another.
    APART = 1e-6

    def __init__(self, matrices: Callable[[Any, int], Any], world: Callable[[Any], Any], own: Optional[Mapping[Tuple[Any, str], Any]] = None):
        """*own*: ``{(armature, bone name): its poses}`` of each bone stated by its own
        channels (``RigUtils.own_poses``), in place of where it plays."""
        self._matrices, self._world, self._posed, self._rests = matrices, world, {}, {}
        self._own = dict(own or {})

    def _played(self, arm: Any, bone: Any) -> Any:
        """*bone*'s pose in *arm*'s space at each frame, as Blender built its rest."""
        own = self._own.get((arm, bone.name))
        return own if own is not None else self._matrices(arm, arm.pose.bones.find(bone.name))

    def _rest(self, bone: Any) -> Tuple[Any, Any, bool]:
        """``(the rest set, the rest Blender built, whether they differ)`` of *bone*."""
        if bone not in self._rests:
            built = np.array(bone.matrix_local, "f8")
            rest = NodeUtils.bone_rest(bone)
            reach = self.APART * max(1.0, float(np.abs(built[:3, 3]).max()))
            apart = bool(np.abs(rest[:3, :3] - built[:3, :3]).max() > self.APART or np.abs(rest[:3, 3] - built[:3, 3]).max() > reach)
            self._rests[bone] = rest, built, apart or (bone.parent is not None and self._rest(bone.parent)[2])
        return self._rests[bone]

    def pose(self, arm: Any, bone: Any) -> Any:
        """*bone*'s pose in *arm*'s space at each frame, from its rest as set."""
        posed = self._played(arm, bone)
        rest, built, apart = self._rest(bone)
        if not apart:
            return posed
        key = (arm, bone.name)
        if key not in self._posed:
            if bone.parent is None:
                self._posed[key] = rest @ np.linalg.inv(built) @ posed
            else:
                over_rest, over_built, _ = self._rest(bone.parent)
                over = self._played(arm, bone.parent)
                moved = np.linalg.inv(built) @ over_built @ np.linalg.inv(over) @ posed  # Blender's motion over its rest
                self._posed[key] = self.pose(arm, bone.parent) @ np.linalg.inv(over_rest) @ rest @ moved
        return self._posed[key]

    def under(self, obj: Any) -> Any:
        """What moves *obj* with the bone it hangs under, by its object or its parent's: the
        identity where none of its bones' rests differ."""
        held = obj
        while held is not None and not (held.parent_type == "BONE" and held.parent is not None and held.parent.type == "ARMATURE"):
            held = held.parent
        bone = held.parent.data.bones.get(held.parent_bone) if held is not None else None
        if bone is None or not self._rest(bone)[2]:
            return np.eye(4)
        arm = held.parent
        world = self._world(arm)
        return world @ self.pose(arm, bone) @ np.linalg.inv(self._matrices(arm, arm.pose.bones.find(bone.name))) @ np.linalg.inv(world)


class Seen:
    """What a scene was seen to hold as it plays: true for as long as nothing of it changes. A stating reads all of it
    once; one that is made again of the same scene (``MaStating.state``) takes it over, and reads what else it asks."""

    def __init__(self) -> None:
        self.frames: Tuple[int, ...] = ()  # the frames the rows are of
        #: ``{(what was read, of what else than that says): what it was now and at each of the frames}``.
        self.rows: Dict[Any, Any] = {}
        #: ``{which meshes: (all their shapes were sampled by, what was made of those)}`` (``MaStating._sampled``).
        self.shapes: Dict[Any, Tuple[Any, Any]] = {}
        self.measured: Optional[int] = None  # the frame it is measured at (``MaStating._standing``)


class ScenePlaces:
    """*objects* as the open scene holds them, in the target's axes and centimeters."""

    #: The types with a mesh of their own.
    MESHED = frozenset(("MESH", "CURVE", "SURFACE", "FONT", "META"))
    #: How far a place may wander over the whole play and still stand, of its reach:
    #: what single precision leaves in one that never moves.
    STILL = 1e-6
    #: How many of the runs between keys are measured to stand still, the longest first.
    PROBED = 8

    def __init__(self, objects: Iterable[Any], span: Optional[Tuple[int, int]] = None, units: bool = True, up: str = "y"):
        """
        Parameters:
            objects: The objects to write, each armature with all its bones.
            span: The frames to play; ``None`` states one pose.
            units: One Blender unit is the length the scene says it is; off, a meter.
            up: Which of the target's axes is up, ``"y"`` or ``"z"``.
        """
        import bpy

        self.scene = bpy.context.scene
        #: ``{object: the empty that turns for it}``: no node of a file, but where that one stands.
        self.turners = NodeUtils.turners()
        self.sent, self.span = [obj for obj in objects if NodeUtils.turned_for(obj) == obj], span
        self._sent = set(self.sent)
        #: What takes the scene's world to the target's, its up axis and centimeters, as a
        #: matrix and as its turn alone. Under a parent the axes are each other's.
        self.crossing = ptk.SceneCrossing("z", Units.metres_per("internal") if units else "m", up, "cm")
        self.up, self.scale = up, self.crossing.scale
        self.upright, self.standing = np.array(self.crossing.matrix), np.array(self.crossing.turn)
        #: What stands a root of a Y-up scene up here, in its delta rotation (``_NodeLanding._stand_up``).
        self.raised = ptk.SceneCrossing("y", "cm", "z", "cm")
        #: By object, by (armature, bone name), and by (what shows it, object, which).
        self.nodes: Dict[Any, Stated] = {}
        #: The ids (``Stated.id``) of the nodes a solve is stated over: a switch's bone is
        #: stated by its own channels where it is one, else as it plays. ``None``: every one.
        self.led: Optional[Set[str]] = None
        self.lifted: List[Stated] = []  # each node that takes nothing of what it hangs under, for a constraint stands it off that (:meth:`_off_plane`)
        self.held_off: Set[str] = set()  # the ids of those a record stands off it: such a one if that is not built
        #: The ids of the nodes that take a constraint in part (``ptk.RigTransfer.mixed``):
        #: each is stated by its own channels, which the file mixes the constraint with.
        self.mixed: Set[str] = set()
        #: Those of them a program places (``ptk.RigTransfer.stacked``).
        self.stacked: Set[str] = set()
        self._within: Optional[Set[str]] = None
        self._alike: Dict[Any, bool] = {}  # by owner (:meth:`limits_alike`)
        self._own_limits: Dict[Any, OwnLimits] = {}  # what each was told by (:meth:`own_limits`)
        #: ``(an armature, the frame), its bones' own poses`` as they were read last (:meth:`_own_now`).
        self._own_read: Tuple[Any, Dict[str, Any]] = (None, {})
        #: How far back the points of each data are measured: by its first node's offset.
        self._centers: Dict[Any, Any] = {}
        self.frames: List[int] = []  # the frames played
        self.looked: List[int] = []  # those of them that are played to look at what is not played frame by frame
        self.replays = Replays()  # what is stated anew at each
        #: The row of its places (:attr:`Stated.world`) at which what hangs on each object begins (:meth:`_mark_beginnings`), and
        #: where each that has no size now stands then.
        self.begins: Dict[Any, int] = {}
        self.sizeless: Dict[Any, Any] = {}
        self.seen = Seen()
        #: Each mesh hung on its armature here that names where it hangs in the file (:meth:`find`).
        self._hung: Dict[Stated, Optional[Stated]] = {}
        #: What each mesh's object moves of it beside its skin (:meth:`own_move`).
        self._own_moves: Dict[Any, Optional[OwnMove]] = {}
        self._astray: Dict[Any, bool] = {}  # whether each may move against its armature (:meth:`strays`)
        #: What shows each mesh's cage smooth (:meth:`smooth`), and the modifiers only a render shows.
        self._smooths: Dict[Any, Optional[Smooth]] = {}
        self._rendered: List[Any] = []
        self._stood_on: Optional[Set[Any]] = None  # the objects whose surface something stands on
        #: The lattices, and what they bend.
        self.bends, self.hooks = Bends(self), HookStating(self)
        self._handles: Optional[Set[Any]] = None
        self.states = ModifierStates(self)  # what shows each modifier that is a deformer
        self.surfaces = SurfaceStating(self)  # what of it is a NURBS surface
        self.meshes = Meshes(self.stated)

    @property
    def handles(self) -> Set[Any]:
        """The Empties that carry points of what is sent by a share."""
        if self._handles is None:
            self._handles = {*self.bends.clusters.handles(self.sent), *self.hooks.handles(self.sent)}
        return self._handles

    # ------------------------------------------------------------------ the whole
    def find(self, placed: bool = True) -> None:
        """Find every node, and what each hangs under; with *placed* off, the ones sent
        alone: what one of them only shows takes the scene worked out."""
        drawn_by = self.drawn_by(self.sent)
        for obj in self.sent:
            if obj in drawn_by:  # its curves are its bone's node's (:meth:`drawn_by`)
                continue
            if not self.is_world(obj):
                self.nodes[obj] = Stated(NodeUtils.sole_name(obj), obj)
            for bone in obj.data.bones if obj.type == "ARMATURE" else ():
                self.nodes[obj, bone.name] = Stated(bone.name, obj, bone)
        for key, _place in self._placed() if placed else ():
            node = self.nodes[key] = Stated(f"{key[0].name}_{key[1].name.replace(':', '_')}", key[1])
            node.shown = key[0]
        hung = self._hung
        for node in self.nodes.values():
            named = self._named_parent(node)
            if named is None and self._hung_apart(node):
                named = hung[node] = self._maya_place(node)
                node.above = named
            else:
                node.above = named or self._above(node)
                node.free = named is not None  # it takes nothing of what it hangs under there
            bone = node.bone and node.above and node.above.bone  # the size of a bone's parent alone is ever set aside
            node.apart = bool(bone) and self._sets_aside(node)
        below: Dict[Optional[Stated], List[Stated]] = {}
        for node in self.nodes.values():
            below.setdefault(node.above, []).append(node)
        riding: Dict[Any, Dict[Stated, bool]] = {}
        for node in list(self.nodes.values()):
            self._seat(node, below, riding)
        for node in self.nodes.values():
            # What stands by more than its object takes nothing of what that hangs under:
            # its node is stated where it stands, as a root is.
            node.free = node.free or (node.above is not None and self._alone(node))

    def _sets_aside(self, node: Stated) -> bool:
        """Whether the bone of *node* takes no size of the one above it."""
        return node.bone.inherit_scale in ("NONE", "NONE_LEGACY") and not self._told_whole(node)

    def _seat(self, node: Stated, below: Mapping[Optional[Stated], List[Stated]], riding: Dict[Any, Dict[Stated, bool]]) -> None:
        """Settle how *node* stands in the file, where it is a mesh its joints alone move.

        What it hangs under that its armature hangs under too, or is, carries its joints, and
        Maya's skin would move it by that twice: now, or once a hand moves it there. So it takes
        nothing of what it hangs under, or the group it lies in does, as a rig's geometry group
        (:meth:`_top`). Where more than its skin counts on where it stands (something hangs
        under it, or bends it before its joints do), it stands with what it hangs under, and
        its skin counts from it (:meth:`strays`). One a Maya scene made says what it took there
        (``NodeUtils.MAYA_INHERITS_PROP``): nothing, by itself, or, while nothing moves what it
        hangs under, all of it."""
        arms = self._skins_of(node)
        if not arms or node.still is not None:  # placed with the group it lies in
            return
        over = list(self._over_it(node))
        carried = {held for arm in arms for seat in (self.nodes.get(arm) or self._over(arm),) if seat is not None for held in (seat, *self._over_it(seat))}
        moves = any(self.placing(held.owner) for held in over if held.owner is not None)
        said = node.obj.get(NodeUtils.MAYA_INHERITS_PROP)
        said = None if moves and said else said
        # What moves it where it hangs in Maya and not here moves it there by itself.
        apart = not carried.isdisjoint(over) or moves and node in self._hung if said is None else not said
        if over and apart:
            top = self._top(node, below, riding)
            if top is None:
                self._astray[node.obj] = True
                return
            top = top if said is None else node
            top.free = True
            for held in self._all(top, below):
                held.still = top
        elif self._on_arm(node):
            if self._counted_on(node):
                self._astray[node.obj] = True
            else:
                node.still = node  # its joints alone move it

    @staticmethod
    def _over_it(node: Stated) -> Iterator[Stated]:
        """What *node* takes its place from in the file: each node over it, up to one that takes
        nothing of its own."""
        while node.above is not None and not node.free:
            node = node.above
            yield node

    def _alone(self, node: Stated) -> bool:
        """Whether what *node* draws is placed by more than its object, whatever that hangs
        under (a curve its hooks hold whole): a writer that states one says so."""
        return False

    @staticmethod
    def drawn_by(objects: Iterable[Any]) -> Dict[Any, Any]:
        """``{object: the bone it draws}`` of each object that is the shape of a bone of one
        of *objects* and no node of its own: of a bone standing for a transform
        (:attr:`Stated.joint`), or one a landing made of a node's curves (marked as the
        shape they are, ``MaMaking._drawn_by``)."""
        found = {}
        for arm in objects:
            for pose in arm.pose.bones if arm.type == "ARMATURE" else ():
                shape = pose.custom_shape
                if shape is not None and (NodeUtils.is_transform_bone(arm.data.bones[pose.name]) or shape.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "nurbsCurve"):
                    found[shape] = pose
        return found

    def play(self, nodes: Iterable[Stated]) -> Tuple[List[int], Dict[Any, Any]]:
        """Read where each of *nodes* stands: ``(the frames that move them, {what else of
        theirs plays: its values now and at each of those})``."""
        nodes = list(nodes)
        if nodes and self.span:  # what a script just keyed or drove stands at this frame only once it is played
            CoreUtils.frame_player(self.scene)(self.scene.frame_current, self.scene.frame_subframe)
        reads = self._reads(nodes)
        restated = [row for row in self._restated(nodes) if self._unsaid(row[1])] if self.span else []
        self.replays.watch(restated)
        with self.states.live():
            frames = self._moving(nodes, reads, restated) if nodes and self.span else []
            return frames, self._read(nodes, reads, frames)

    def _unsaid(self, data: Any) -> bool:
        """Whether *data* is to be played, where something plays it: a hook of a writer whose file
        says some of that by itself."""
        return True

    def _played_for(self, nodes: Iterable[Stated], reads: Mapping[Any, Any]) -> Set[Any]:
        """The data-blocks *nodes* are played for, of which *reads* are read: a hook, as :meth:`_unsaid`."""
        return self._made_of(nodes)

    @staticmethod
    def _made_of(nodes: Iterable[Stated]) -> Set[Any]:
        """The objects of *nodes*, and what shows each."""
        return {held for node in nodes for held in (node.obj, node.shown) if held}

    def _restated(self, nodes: Iterable[Stated]) -> Iterator[Tuple[Any, Any, Callable[[], Any]]]:
        """What of *nodes* is worked out of the values of what they draw, as
        :meth:`Replays.watch` takes it: nothing here, whose reader wants places."""
        return iter(())

    def _placed(self) -> Iterator[Tuple[Any, Any]]:
        """``((what shows it, object, which), place)`` of each object that stands in the
        scene only through one sent: a collection an empty places, a mesh on points."""
        import bpy

        if any(obj.is_instancer for obj in self.sent):
            with CoreUtils.window_context_override():
                graph = bpy.context.evaluated_depsgraph_get()
            for held in graph.object_instances:
                over = held.parent.original if held.is_instance and held.parent else None
                if over in self._sent and held.instance_object.type != "ARMATURE":
                    yield (over, held.instance_object.original, tuple(held.persistent_id)), np.array(held.matrix_world)

    def _above(self, node: Stated) -> Optional[Stated]:
        """What *node* hangs under in the file."""
        if node.shown:
            return self.nodes[node.shown]
        if node.bone and node.bone.parent:
            return self.nodes[node.obj, node.bone.parent.name]
        if node.bone:
            return self.nodes.get(node.obj) or self._over(node.obj)
        return self._over(node.obj)  # a skinned mesh too: where it hangs is the scene's

    def _named_parent(self, node: Stated) -> Optional[Stated]:
        """What *node*, an object at the root or a bone at the top of an armature there that
        stands for no node, names as what it hangs under where it takes nothing of it
        (``NodeUtils.MAYA_PARENT_PROP``, its bone ``NodeUtils.MAYA_PARENT_BONE_PROP``), where
        that is sent and does not hang under it."""
        obj = node.obj
        if node.shown or RigRoot.above(obj) is not None or node.bone and (node.bone.parent or not NodeUtils.is_world(obj)):
            return None
        at, seen = self._maya_place(node), set()
        while at is not None and at not in seen:  # never under what it holds
            if at is node:
                return None
            seen.add(at)
            at = self._above(at) or (None if at.shown else self._maya_place(at))
        return self._maya_place(node)

    def _hung_apart(self, node: Stated) -> bool:
        """Whether the object of *node* hangs on an armature it is skinned to, as Blender's
        modifier needs, and names where it hangs in the file (``NodeUtils.MAYA_PARENT_PROP``)."""
        return not (node.bone or node.shown) and NodeUtils.MAYA_PARENT_PROP in node.obj and self._on_arm(node)

    def _maya_place(self, node: Stated) -> Optional[Stated]:
        """What the object of *node*, or its bone, names as where it hangs in the file: ``None``, its root."""
        named, bone = NodeUtils.maya_parent(node.owner)
        if not isinstance(named, type(node.obj)):
            return None
        return self.nodes.get((named, bone) if bone else named)

    @staticmethod
    def _all(top: Stated, below: Mapping[Optional[Stated], List[Stated]]) -> Iterator[Stated]:
        """*top* and every node under it."""
        going = [top]
        while going:
            node = going.pop()
            yield node
            going += below.get(node, ())

    def _top(self, node: Stated, below: Mapping[Optional[Stated], List[Stated]], riding: Optional[Dict[Any, Dict[Stated, bool]]] = None) -> Optional[Stated]:
        """The node that takes nothing of what it hangs under for the skinned mesh *node*:
        the highest group over it that holds nothing but such meshes, sets no place of its
        own and is no part of what moves its armature, as Maya lays out a rig's geometry
        group; the mesh itself where no group is one; none where it holds what follows it, or
        is bent where it stands. *riding* keeps, for each set of armatures, whether each node
        and all under it is such: each is measured once."""
        kept = set()  # each armature it is bound to, and what that hangs under
        for arm in self._arms(node):
            while arm is not None and arm not in kept:
                kept.add(arm)
                arm = arm.parent
        whole = {} if riding is None else riding.setdefault(frozenset(kept), {})

        def rides(held: Stated) -> bool:  # a group that draws nothing, or a mesh its skin alone places
            if held.bone or held.shown or self.placing(held.obj):
                return False
            if held.obj.type == "EMPTY":  # one that holds nothing is a place, which goes with what it hangs under
                return held.obj.instance_type == "NONE" and held.obj not in kept and held in below
            return held.obj.type == "MESH" and bool(self._skins_of(held)) and not self._counted_on(held)

        def all_ride(held: Stated) -> bool:  # it and every node under it
            if held not in whole:
                whole[held] = rides(held) and all(all_ride(under) for under in below.get(held, ()))
            return whole[held]

        top = node if all_ride(node) else None
        while top is not None and top.above is not None and all_ride(top.above):
            top = top.above
        return top

    def _counted_on(self, node: Stated) -> bool:
        """Whether more than its skins count on where the mesh of *node* stands: something that
        stands in the scene by itself bends it before one does; or, where what it hangs under
        in the file takes it along here too, bends it after them, or a node tree reads it."""
        obj = node.obj
        worn = [modifier for modifier in obj.modifiers if self.states.on(modifier) or Bends.placed(modifier)]  # a hidden one is stated too
        last = max((at for at, modifier in enumerate(worn) if modifier.type == "ARMATURE"), default=0)
        if any(map(Bends.placed, worn[:last])):
            return True
        over, parent = {held.obj for held in self._over_it(node)}, obj.parent
        while parent is not None and parent not in over:
            parent = parent.parent
        return parent is not None and (any(map(Bends.placed, worn[last + 1 :])) or obj in self._read_in_trees)

    @cached_property
    def _read_in_trees(self) -> Set[Any]:
        """Each object sent that a node tree reads."""
        import bpy

        return {held for held, users in bpy.data.user_map(subset=self._sent).items() if any(isinstance(user, bpy.types.NodeTree) for user in users)}

    @cached_property
    def _read_by_channel(self) -> Set[Any]:
        """Each object whose own place, turn or size a driver of what is sent reads as its
        channels hold it, not as it stands in the world."""
        read = set()
        for block in AnimLayers.blocks(self._sent):
            for var in (var for curve in getattr(block.animation_data, "drivers", ()) for var in curve.driver.variables):
                for end in var.targets:
                    single = var.type == "SINGLE_PROP" and end.data_path.partition("[")[0] in self.PLACES
                    if single or var.type == "TRANSFORMS" and end.transform_space != "WORLD_SPACE" and not end.bone_target:
                        read.add(end.id)
        return read

    def _on_arm(self, node: Stated) -> bool:
        """Whether *node*'s object is hung on an armature it is skinned to, as Blender hangs one."""
        return node.obj.parent_type == "OBJECT" and node.obj.parent in self._skins_of(node)

    #: What places an object, as its curves name it.
    PLACES = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")
    #: What says a turn: each spelling of it, the one in force and the turn itself.
    TURNS = frozenset(("rotation_euler", "rotation_quaternion", "rotation_axis_angle", "rotation_mode", "turn"))

    #: Each constraint that can set its owner's channels outright, and how it says it adds
    #: the owner's own instead (:meth:`rests_under`).
    ADDS_OWN = {
        "COPY_LOCATION": lambda con: con.use_offset,
        "COPY_ROTATION": lambda con: con.mix_mode != "REPLACE",
        "COPY_SCALE": lambda con: con.use_offset or con.use_add,
        "COPY_TRANSFORMS": lambda con: con.mix_mode != "REPLACE",
        "TRACK_TO": lambda con: False,
    }

    @classmethod
    def rests_under(cls, owner: Any, bone: bool = False, turner: Any = None) -> bool:
        """Whether *owner* (an object, or a pose bone with *bone*) holds its own channels
        beneath its constraints, those of the empty that turns for it (*turner*,
        ``NodeUtils.turners``) after its own, as Maya holds a constrained node's own in the constraint's
        rest: each constraint sets what it sets outright (a copy that replaces), or is an
        object's Child Of, whose inverse takes up its own channels; and the first sets it
        whole, by an influence nothing drives, or lets go of it altogether where its weights
        are none (``RigUtils.on_or_off``), as Maya's does. An aim is one with what turns the
        node beside it (``RigGraphExtractor.of_aim``). False where its own channels count in where
        it stands (a copy that adds them, a weight below one), or nothing holds it."""
        # but how its own turn counts, and what its own channels are held within
        cons = [con for con in (RigUtils.rig_constraints(owner) if hasattr(owner, "constraints") else ()) if con.enabled and not RigUtils.is_own_limit(owner, con) and not (bone and RigUtils.counts(con))]
        cons += [con for con in (() if turner is None else turner.constraints) if con.enabled]
        aims = [con for con in cons if con.type == "TRACK_TO"]
        if aims:
            beside = [con for aim in aims for con in RigGraphExtractor.of_aim(owner, aim)]
            cons = [con for con in cons if con not in beside]
        if not cons:
            return False
        for con in cons:
            if con.type == "CHILD_OF" and not bone or con.type == "GEOMETRY_ATTRIBUTE" and con.mix_mode == "REPLACE" and not con.mix_scl:
                continue  # the latter a rivet's, or a motion path's (``PlacingGroup``)
            adds = cls.ADDS_OWN.get(con.type)
            if adds is None or adds(con):
                return False
        first = cons[0]
        if first.type == "CHILD_OF":
            return True
        data = first.id_data
        path = f"{first.path_from_id()}.influence"
        anim = data.animation_data
        driven = any(curve.data_path == path and not curve.mute for curve in [*AnimUtils.get_fcurves(data), *(anim.drivers if anim is not None else ())])
        return RigUtils.on_or_off(first) if driven else first.influence >= 1.0 - 1e-6

    @classmethod
    def added_to(cls, obj: Any) -> bool:
        """Whether a constraint of the object *obj* adds to its own channels (a hand moves it
        beside what holds it): they count from its own frame, which its world is no measure of."""
        cons = [con for con in (RigUtils.rig_constraints(obj) if hasattr(obj, "constraints") else ()) if con.enabled and not RigUtils.is_own_limit(obj, con)]
        return any(con.type in cls.ADDS_OWN and cls.ADDS_OWN[con.type](con) for con in cons)

    @classmethod
    def give_back(cls, given: Iterable[Tuple[Any, Mapping[str, Any]]]) -> List[Tuple[Any, Mapping[str, Any]]]:
        """Give each of *given* (:meth:`hold_rests`) that nothing holds any more the own
        channels it had: its constraint was taken back. Returns those still held."""
        turners, left = NodeUtils.turners(), []
        for target, had in given:
            own = cls._as_it_rests(target, had)
            said = any(name in ptk.MaNodes.RESTED for name in own)
            if any(con.enabled for con in RigUtils.rig_constraints(target)) if said else cls.rests_under(target, hasattr(target, "bone"), turners.get(target)):
                left.append((target, had))
                continue
            for name, values in own.items():
                if said:
                    target.pop(name, None)
                else:
                    setattr(target, name, values)
        return left

    @staticmethod
    def _as_it_rests(target: Any, own: Mapping[str, Any]) -> Dict[str, Any]:
        """The channels *own*, told on the axes the pose bone *target* rested on (``axes``), on
        those it rests on now (``RigGraphBuilder.turned_since``)."""
        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        own = dict(own)
        axes = own.pop("axes", None)
        turned = None if axes is None else RigGraphBuilder.turned_since(target, axes)
        return own if turned is None else RigGraphBuilder.own_on(own, turned)

    @classmethod
    def hold_rests(cls, rests: Iterable[Tuple[Tuple[str, str], Mapping[str, Any]]]) -> List[Tuple[Any, Dict[str, Any]]]:
        """Give each target of *rests* (``[((object, its bone or ""), {channel: values})]``,
        ``_NodeLanding.rests``) those own channels where it holds them beneath its
        constraints (:meth:`rests_under`), but what a key, a driver or an IK moves
        (:meth:`_moved_own`), standing where it
        stands: an object's Child Of takes the change up in its inverse (its world is
        ``target @ inverse @ channels``), where none moves. A turn the build spells in another mode since is
        given whole (``turn``), in that mode. One whose own channels are a hand's, added to
        where its constraint puts it (``RigGraphBuilder._hand_moves``), holds its rest by
        Maya's name (``said``); so does a size its constraint mirrors another way. Each it gave, with the channels it had."""
        import bpy
        from mathutils import Quaternion

        from blendertk.rig_utils.rig_graph_build import RigGraphBuilder

        given, turners = [], NodeUtils.turners()
        for (name, bone), own in rests:
            obj = bpy.data.objects.get(name)
            target = obj.pose.bones.get(bone) if bone and obj is not None and obj.pose is not None else obj
            said = own.get("said") or {}
            if target is None:
                continue
            own = cls._as_it_rests(target, own)
            if said and any(con.enabled and con.type in cls.ADDS_OWN and cls.ADDS_OWN[con.type](con) for con in target.constraints):
                for name, values in said.items():
                    target[name] = values
                given.append((target, dict.fromkeys(said)))
                continue
            moved = cls._moved_own(target, bool(bone))
            if not cls.rests_under(target, bool(bone), turners.get(target)) or moved and any(con.enabled and con.type == "CHILD_OF" for con in target.constraints):
                continue
            before, own = target.matrix_basis.copy(), {name: values for name, values in own.items() if name != "said" and name not in moved}
            had = {name: tuple(getattr(target, name)) for name in own if name not in ("turn", "rotation_mode")}
            had["rotation_mode"] = target.rotation_mode
            if bone:
                had["axes"] = RigGraphBuilder.rested(target)
            if "scale" in own and any(con.enabled and con.type == "COPY_SCALE" for con in RigUtils.rig_constraints(target)):
                rest, own["scale"] = own["scale"], tuple(map(math.copysign, own["scale"], target.scale))  # a copied size leaves the axes it mirrors the node's own
                if tuple(rest) != own["scale"] and "restScale" in said:
                    target["restScale"] = said["restScale"]
                    given.append((target, {"restScale": None}))
            turn, mode = Quaternion(own.pop("turn", (1.0, 0.0, 0.0, 0.0))), own.pop("rotation_mode", target.rotation_mode)
            if mode != target.rotation_mode:  # each turn it holds is its own: the one it turns by, whole
                own = {name: own[name] for name in ("location", "scale", "rotation_euler") if name in own}
                if target.rotation_mode == "QUATERNION":
                    target.rotation_quaternion = turn
                elif target.rotation_mode == "AXIS_ANGLE":
                    axis, angle = turn.to_axis_angle()
                    target.rotation_axis_angle = (angle, *axis)
                else:
                    own["rotation_euler"] = turn.to_euler(target.rotation_mode, target.rotation_euler)
            for name, values in own.items():
                setattr(target, name, values)
            if not bone:
                after = target.matrix_basis.inverted_safe()
                for con in target.constraints:
                    if con.enabled and con.type == "CHILD_OF":
                        con.inverse_matrix = con.inverse_matrix @ before @ after
            given.append((target, had))
        return given

    @classmethod
    def _moved_own(cls, target: Any, bone: bool) -> Set[str]:
        """Which of *target*'s own channels a key or a driver in force moves, a turn whole
        (:attr:`TURNS`). So is the turn of a bone an IK turns: it holds the angle its joint
        prefers, where a file says the one the solve left it at."""
        data = target.id_data
        anim = data.animation_data
        stem = f"{target.path_from_id()}." if bone else ""
        paths = {curve.data_path for curve in [*AnimUtils.get_fcurves(data), *(anim.drivers if anim is not None else ())] if not curve.mute}
        moved = {name for name in cls.PLACES if stem + name in paths}
        solved = bone and RigUtils.in_ik(data, target.name)
        return moved | cls.TURNS if solved or moved & cls.TURNS else moved

    def placing(self, owner: Any) -> bool:
        """Whether anything moves *owner*, an object or a pose bone, against what it hangs under
        (``RigUtils.moves``), or an empty turns for it (:attr:`turners`)."""
        return RigUtils.moves(owner) or owner in self.turners

    def is_moved(self, obj: Any) -> bool:
        """Whether anything moves the object *obj*, or what it hangs under."""
        while obj is not None:
            if self.placing(obj):
                return True
            obj = obj.parent
        return False

    def _over(self, obj: Any) -> Optional[Stated]:
        """What the object *obj* hangs under: its parent, or the bone of it that holds it.
        The armature that stands for Maya's world is no node: what hangs under it hangs
        under what it does."""
        above = NodeUtils.held_by(obj)
        if above is None:
            return None
        if obj.parent_type == "BONE" and (above, obj.parent_bone) in self.nodes:
            return self.nodes[above, obj.parent_bone]
        return self._over(above) if self.is_world(above) else self.nodes.get(above)

    @staticmethod
    def _was_world(node: Optional[Stated]) -> bool:
        """Whether *node* is a file's root that a person moved, keyed, held or hung under something
        (``RigRoot``): a group of the file's own axes and unit, so that what hangs from it is
        stated as it is at the top of the file."""
        return node is not None and not node.bone and not node.shown and RigRoot.is_root(node.obj)

    def _level(self, node: Optional[Stated]) -> bool:
        """Whether *node* has the file's own axes where its object has the scene's, so that what hangs
        from it is stated as at the top of the file."""
        return node is not None and node.carries or self._was_world(node)

    @staticmethod
    def is_world(obj: Any) -> bool:
        """Whether *obj* stands for no node of a file: a root at rest (``RigRoot.at_rest``), or an
        armature that is Maya's world (``NodeUtils.is_world``). What hangs under it hangs under
        what it does, the world where that is nothing."""
        return RigRoot.at_rest(obj) or NodeUtils.is_world(obj)

    def _arms(self, node: Stated) -> List[Any]:
        """The armatures sent that the object of *node* is skinned to: each an Armature
        modifier that is on names and binds it by at least one bone (:meth:`_influences`)."""
        worn = () if node.bone or node.shown else node.obj.modifiers
        held = [m.object for m in worn if m.type == "ARMATURE" and self.states.on(m) and m.object in self._sent and m.use_vertex_groups]
        return [arm for arm in held if self._influences(node.obj, arm)]

    def _skins_of(self, node: Stated) -> List[Any]:
        """The armatures (:meth:`_arms`) whose bones alone place the mesh *node* draws: none
        for one its object moves too (:meth:`own_move`), one that may move against its armature
        (:meth:`strays`), nor one whose skin counts from it wherever it stands (*Relative
        Space*: Local), which each stand as any object does."""
        arms = self._arms(node)
        if not arms or self.own_move(node.obj) is not None or self.strays(node.obj):
            return []
        local = (self.skin_set(node.obj, CoreUtils.strip_dup_suffix(m.name)).get("relativeSpaceMode") == ptk.MaSkin.LOCAL for m in node.obj.modifiers if m.type == "ARMATURE")
        return [] if any(local) else arms

    @staticmethod
    def skin_set(obj: Any, name: str) -> Dict[str, Any]:
        """``{setting: value}`` of the skin that lands as the modifier called *name* on *obj*,
        which *obj* carries under that name (``MaMaking._skin_set``)."""
        return {key.rpartition(".")[2]: value for key, value in obj.items() if key.rpartition(".")[0] == name}

    def own_move(self, obj: Any) -> Optional[OwnMove]:
        """The places of the skinned mesh *obj* where its object moves it beside its skin
        (``OwnMoves.read``), read once: what shapes a mesh is switched off while it is stated.
        One that plays is on, wherever the scene stands as this is asked (``ModifierStates.on``)."""
        if obj not in self._own_moves:
            self._own_moves[obj] = OwnMoves.read(obj, self.states.on)
        return self._own_moves[obj]

    def strays(self, obj: Any) -> bool:
        """Whether the skin of the mesh *obj* counts from it, over its armature, at each frame, as
        Blender's modifier does: something moves one of the two and not the other, or more
        than its skin counts on where it stands (:meth:`_seat`); or its skin is off, now or at times
        (``ModifierStates``), and it stands by itself then."""
        if obj not in self._astray:
            skins = [m for m in obj.modifiers if m.type == "ARMATURE" and self.states.on(m) and m.object in self._sent]
            self._astray[obj] = self.own_move(obj) is None and any(self.states.holds(m) or self._placed_apart(obj, m.object) for m in skins)
        return self._astray[obj]

    def _placed_apart(self, one: Any, other: Any) -> bool:
        """Whether anything places one of two objects and not the other: what moves it or what
        it hangs under, a bone and points of a mesh among those."""

        def over(obj: Any) -> Iterator[Tuple[Any, str, Tuple[int, ...]]]:  # a bone by its name: Blender makes one anew each time it is asked
            while obj is not None:
                held = obj.parent
                yield obj, "", tuple(obj.parent_vertices) if held is not None and obj.parent_type.startswith("VERTEX") else ()
                bone = held.pose.bones.get(obj.parent_bone) if held is not None and obj.parent_type == "BONE" else None
                yield from ((held, above.name, ()) for above in ((bone, *bone.parent_recursive) if bone is not None else ()))
                obj = held

        def moves(obj: Any, bone: str, points: Tuple[int, ...]) -> bool:
            return bool(points) or self.placing(obj.pose.bones[bone] if bone else obj)

        return any(moves(*at) for at in {*over(one)} ^ {*over(other)})

    # ------------------------------------------------------------------ places
    def _reads(self, nodes: List[Stated]) -> Dict[Any, Callable[[], Any]]:
        """What is read of *nodes* at each frame, each the numbers of one thing in one call."""
        import bpy

        def rows(held: Any, name: str, width: int) -> Callable[[], Any]:
            return lambda: self.rows(held, name, width, "f4")

        wanted = dict.fromkeys(node.obj for node in nodes)
        stands = self._stand_at(wanted)
        at = [i for i, obj in enumerate(bpy.data.objects) if obj in stands]
        every = rows(bpy.data.objects, "matrix_world", 16)
        own = rows(bpy.data.objects, "matrix_basis", 16)
        reads: Dict[Any, Callable[[], Any]] = {"world": lambda: every().reshape(-1, 16)[at].ravel(), "channels": lambda: own().reshape(-1, 16)[at].ravel()}
        for obj in wanted:
            if Carried.values(obj) is not None:
                reads["carried", obj] = lambda obj=obj: Carried.values(obj).astype("f4")
            for name, read in (*Bends.reads(obj), *HookStating.reads(obj)):
                reads["bend", obj, name] = lambda read=read: np.array(read(), "f4")
            for name, read in self.states.reads(obj):
                reads["state", obj, name] = lambda read=read: np.array(read(), "f4")
            if (points := PointKeys.reads(obj)) is not None:
                reads["points", obj] = points
            if obj.type == "CURVES" and any(modifier.show_viewport for modifier in obj.modifiers):
                reads["hair", obj] = lambda obj=obj: self._reach(obj)
            sized = self._sized_apart(obj)
            if obj in sized or NodeTail.of(obj):
                reads["ends", obj] = lambda obj=obj: np.array(NodeTail.past(obj, self._basis(obj)), "f4").T.ravel()
            if NodeTail.pivot(obj) is not None:
                reads["hinge", obj] = lambda obj=obj: self._hinge_now(obj)
            keys = getattr(obj.data, "shape_keys", None)
            reads["angles", obj] = lambda obj=obj: np.array((obj.rotation_euler, obj.scale), "f4").ravel()
            if obj.type == "ARMATURE":
                reads[obj] = rows(obj.pose.bones, "matrix", 16)
                reads["bone angles", obj] = rows(obj.pose.bones, "rotation_euler", 3)
                reads["bone scales", obj] = rows(obj.pose.bones, "scale", 3)
                reads["bone channels", obj] = rows(obj.pose.bones, "matrix_basis", 16)
                if less := tuple(pose.name for pose in obj.pose.bones if pose in sized):
                    reads["bone ends", obj, less] = lambda obj=obj, less=less: np.concatenate([np.array(self._basis(obj.pose.bones[name]), "f4").T.ravel() for name in less])
                owned = tuple(self._own_poses(obj))  # those a file states by their own channels
                if owned:
                    reads["own", obj, owned, self._owned_by(obj)] = lambda obj=obj, owned=owned: self._own_rows(obj, owned)
            elif keys:
                reads[keys] = rows(keys.key_blocks, "value", 1)
                reads["mutes", keys] = rows(keys.key_blocks, "mute", 1)
            if self.mixes(self.nodes.get(obj)):
                reads["stands", obj] = lambda obj=obj: np.array(RigUtils.own_frame(obj) @ NodeTail.past(obj, obj.matrix_basis), "f4").T.ravel()
        shown = [key for key, node in self._shown(nodes)]
        if shown:

            def placed() -> Any:
                at = dict(self._placed())
                return np.stack([at.get(key, np.eye(4)) for key in shown]).astype("f4").transpose(0, 2, 1).ravel()

            reads["placed"] = placed
        return reads

    @staticmethod
    def _basis(owner: Any) -> Any:
        """The own channels of *owner* as a matrix, a size of 0 as :attr:`LOST`."""
        return RigUtils.sized_basis(owner, ScenePlaces.LOST)

    @classmethod
    def _sized_apart(cls, obj: Any) -> List[Any]:
        """Which of *obj* and its pose bones have a size of 0, or one that plays and may come to it."""
        owners, played = (obj, *(obj.pose.bones if obj.type == "ARMATURE" else ())), cls._sizes_played(obj)
        return [owner for owner in owners if owner in played or not all(owner.scale)]

    @staticmethod
    def _sizes_played(obj: Any) -> List[Any]:
        """Which of *obj* and its pose bones have a size that is keyed or driven."""
        anim = obj.animation_data
        played = {curve.data_path for curve in [*AnimUtils.get_fcurves(obj), *(anim.drivers if anim is not None else ())] if curve.data_path.endswith("scale")}
        return [owner for owner in (obj, *(obj.pose.bones if obj.type == "ARMATURE" else ())) if owner.path_from_id("scale") in played] if played else []

    @staticmethod
    def _size_curves(owner: Any) -> Optional[Dict[int, Any]]:
        """``{axis: the curve that plays it}`` of the size of *owner*, an object or a pose bone: ``None`` where a driver or
        strips play it too, or may, for no curve says then what it comes to."""
        anim, path = owner.id_data.animation_data, owner.path_from_id("scale")
        if anim is None or len(anim.nla_tracks) or any(curve.data_path == path for curve in anim.drivers):
            return None
        return {curve.array_index: curve for curve in AnimUtils.get_fcurves(owner.id_data) if curve.data_path == path and not curve.mute}

    def _size_keys(self, curves: Optional[Mapping[int, Any]]) -> Optional[List[List[float]]]:
        """What the keys of *curves* (:meth:`_size_curves`) say of each axis, none of one that stays, at the ends of the
        scene's span too, for one may go on past its keys; ``None`` where they do not say all that plays."""
        if curves is None or any(len(curve.modifiers) or not len(curve.keyframe_points) for curve in curves.values()):
            return None
        said: List[List[float]] = [[], [], []]
        for axis, curve in curves.items():
            row = np.empty(2 * len(curve.keyframe_points), "f4")
            curve.keyframe_points.foreach_get("co", row)
            said[axis] = [*row[1::2].tolist(), *map(curve.evaluate, self.span)]
        return said

    def _unsized(self, owner: Any) -> Any:
        """Which axes of *owner*, an object or a pose bone, have no size now by its own channels
        (``ptk.MaMatrix.unsized``, in the file's unit, which one at the top of the file holds in them)."""
        if getattr(owner, "bone", None) is not None:
            return ptk.MaMatrix.unsized(np.array(owner.scale) * NodeUtils.bound_size(owner.bone))
        return ptk.MaMatrix.unsized(np.array(owner.scale) * owner.delta_scale * (1.0 if RigRoot.above(owner) is not None else self.scale))

    @staticmethod
    def _hinge_now(obj: Any) -> Any:
        """The two of :attr:`Stated.hinge` as they are now, in a row."""
        off, stand = (np.array(row, "f8") for row in NodeTail.pivot(obj))
        return np.concatenate((np.array(obj.delta_location, "f8") + stand + off, off))

    def _stand_at(self, objects: Iterable[Any]) -> Set[Any]:
        """*objects*, and what turns for each of them (:attr:`turners`): where it stands and turns."""
        return {held for obj in objects for held in (obj, self.turners.get(obj, obj))}

    def _own_poses(self, arm: Any) -> Dict[str, Any]:
        """``RigUtils.own_poses`` of *arm*'s bones, by each switch that is stated (:attr:`led`)
        and each constraint taken in part (:attr:`mixed`)."""
        bones = self._bones_of(arm) if self.led is not None or self.mixed or self._limited() else ()
        only = None if self.led is None else {name for name, node in bones if node.id in self.led}
        return RigUtils.own_poses(arm, only, {name for name, node in bones if self.mixes(node)}, whole={name for name, node in bones if self._told_whole(node)})

    def _owned_by(self, arm: Any) -> Tuple[Any, ...]:
        """What else than the scene says how *arm*'s bones stand by their own channels (:meth:`_own_poses`)."""
        held = {node.id for _name, node in self._bones_of(arm)}
        return (self.led is None, *(frozenset(held.intersection(ids or ())) for ids in (self.led, self.mixed, self._limited(), self.stacked)))

    def _told_whole(self, node: Stated) -> bool:
        """Whether *node* is a bone whose program works out how much it takes of its parent
        (``StackProgram``): its own channels are stated under the whole of it, as set."""
        return node.id in self.stacked and node.bone is not None and RigUtils.takes_part(node.owner)

    def _own_now(self, arm: Any) -> Dict[str, Any]:
        """:meth:`_own_poses` at this frame, worked out once for all who ask of one armature in
        a row: each channel of each of its bones is measured by them."""
        said = arm.name_full, self.scene.frame_current_final, self.led is None, len(self.mixed)
        if self._own_read[0] != said:
            self._own_read = said, self._own_poses(arm)
        return self._own_read[1]

    def mixes(self, node: Optional[Stated]) -> bool:
        """Whether *node* takes a constraint in part (:attr:`mixed`), over channels of its own
        that say where they alone stand it."""
        if node is None or not (node.id in self.mixed or node.id in self._limited()):
            return False
        return node.bone is not None or RigUtils.own_frame(node.obj) is not None

    def _limited(self) -> Set[str]:
        """The ids of the nodes nothing but limits holds (``RigUtils.only_limited``), no empty that
        turns for one (:attr:`turners`) either: a file states what each is set to, and the limits,
        where Maya's hold it as those here do (:meth:`limits_alike`)."""
        if self._within is None:
            only = (node for node in self.nodes.values() if node.owner is not None and node.owner not in self.turners and RigUtils.only_limited(node.owner))
            self._within = {node.id for node in only if self.limits_alike(node.owner)}
        return self._within

    def limits_alike(self, owner: Any) -> bool:
        """Whether the limits of *owner*'s own channels hold it in Maya as they do here (``OwnLimits``), over
        what is sent. Where they do not, a file says where it stands, frame by frame."""
        self.own_limits(owner)
        return self._alike[owner]

    def own_limits(self, owner: Any) -> OwnLimits:
        """How the limits of *owner*'s own channels hold it, over what is sent."""
        if owner not in self._own_limits:
            told = lambda one: OwnLimits(one, [(range(self.span[0], self.span[1] + 1), CoreUtils.animating_fcurves(one.id_data))] if self.span else ())  # noqa: E731
            limits = {owner: told(owner)}
            if limits[owner].led:  # read off the scene as it plays, so all there are at once
                others = {node.owner: None for node in self.nodes.values() if node.owner is not None and node.owner not in self._own_limits and any(con.type in RigUtils.LIMITS.values() for con in node.owner.constraints)}
                limits.update((other, told(other)) for other in others if other != owner)
                OwnLimits.read_driven(limits.values())
            self._alike.update((one, held.alike()) for one, held in limits.items())
            self._own_limits.update(limits)
        return self._own_limits[owner]

    def _bones_of(self, arm: Any) -> List[Tuple[str, Stated]]:
        """``(its name, its node)`` of each bone of *arm*."""
        return [(bone.name, self.nodes[arm, bone.name]) for bone in arm.data.bones if (arm, bone.name) in self.nodes]

    def _own_rows(self, obj: Any, names: Sequence[str]) -> Any:
        """The poses of *obj*'s bones *names* by their own channels now (:meth:`_own_poses`),
        each by its columns, as Blender gives a pose bone's."""
        poses = self._own_poses(obj)
        return np.concatenate([np.array(poses[name], "f4").T.ravel() for name in names])

    @staticmethod
    def _reach(obj: Any) -> Any:
        """How far the hair *obj* reaches now, its modifiers and all, each way from its
        origin, and about where its points stand: what says it moves (nothing where it
        draws none)."""
        held = Curves.grown(obj)  # its curves live as long as it does
        curves = held.curves
        if curves is None or not len(curves.points):
            return np.zeros(9, "f4")
        points = np.empty(len(curves.points) * 3, "f4")
        curves.position_data.foreach_get("vector", points)
        points = points.reshape(-1, 3)
        return np.concatenate((points.min(axis=0), points.max(axis=0), points.mean(axis=0, dtype="f8"))).astype("f4")

    def _shown(self, nodes: Iterable[Stated]) -> List[Tuple[Any, Stated]]:
        """Those of *nodes* that stand only through what shows them, by their keys."""
        wanted = {node for node in nodes if node.shown}
        return [(key, node) for key, node in self.nodes.items() if node in wanted] if wanted else []

    def _moving(self, nodes: List[Stated], reads: Dict[Any, Callable[[], Any]], restated: Sequence[Tuple[Any, Any, Any]] = ()) -> List[int]:
        """The frames to play: those that move what *nodes* and what is *restated* of them are played
        for (:meth:`_played_for`), and of those that move any of *nodes*, :attr:`LOOKED`."""
        import bpy

        played, whole = self._played_for(nodes, reads), self._made_of(nodes)
        for what, data, _read in restated:
            held = what[0] if isinstance(what, tuple) else what
            played.update(block for block in (data, held) if isinstance(block, bpy.types.ID))
        self.looked = []
        if whole <= played:
            return self._playing_of(whole, reads)
        read = self._reads([node for node in nodes if node.obj in played])
        read.update((what, reads[what]) for what in reads if not isinstance(what, (str, tuple)) and what in played)
        frames, every = self._playing_of(played, read) if played else [], self._frames_in(self._keyed(whole))
        self.looked = [every[at] for at in np.unique(np.linspace(0, len(every) - 1, self.LOOKED).astype(int))] if every else []
        return sorted({*frames, *self.looked})

    #: At how many of the frames that move what is not played frame by frame it is looked at.
    LOOKED = 9

    def _frames_in(self, spans: Optional[Iterable[Tuple[int, int]]]) -> List[int]:
        """The frames of :attr:`span` in *spans* (:meth:`_keyed`), all of them for ``None``."""
        start, end = self.span
        if spans is None:
            return list(range(start, end + 1))
        return sorted({frame for first, last in spans for frame in range(max(first, start), min(last, end) + 1)})

    def _playing_of(self, held: Set[Any], reads: Dict[Any, Callable[[], Any]]) -> List[int]:
        """The frames that move the data-blocks *held*: those between two keys that differ, where
        *reads* are measured to stand still at the others, else all of :attr:`span`."""
        start, end = self.span
        every = list(range(start, end + 1))
        spans = self._keyed(held)
        if spans is None:
            return every
        busy = np.isin(every, self._frames_in(spans))
        edges = np.flatnonzero(np.diff(np.concatenate(([1], busy, [1])).astype("i1")))
        gaps = [(int(a), int(b) - 1) for a, b in zip(edges[::2], edges[1::2])]  # each still run's first and last

        def stands(at: int) -> Any:
            go(every[at])
            return np.concatenate([read() for read in reads.values()] + [self.replays.now()])

        with CoreUtils.frames_played(self.scene) if gaps else contextlib.nullcontext() as go:
            for first, last in sorted(gaps, key=lambda gap: gap[0] - gap[1])[: self.PROBED]:
                still = stands(first - 1 if first else last)
                for at in {first, first + (last - first) * 3 // 8, last}:
                    if not np.allclose(stands(at), still, rtol=1e-6, atol=1e-6, equal_nan=True):
                        return every
        return [frame for frame, moves in zip(every, busy) if moves]

    def _behind(self, held: Iterable[Any]) -> Set[Any]:
        """The data-blocks *held*, and all they stand by: what they hang under, follow and
        read, what that does, and the actions of each."""
        import bpy

        reads: Dict[Any, List[Any]] = {}
        for used, users in bpy.data.user_map().items():
            for user in users:
                reads.setdefault(user, []).append(used)
        going = list(held)
        seen = set(going)
        while going:
            for held in reads.get(going.pop(), ()):
                if held not in seen:
                    seen.add(held)
                    going.append(held)
        return seen

    #: What Blender works out frame by frame with no key: a modifier's kind, a node's.
    RUN_BY_FRAME = frozenset({
        "BUILD", "CLOTH", "DYNAMIC_PAINT", "FLUID", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "PARTICLE_SYSTEM", "SOFT_BODY", "WAVE",
        "GeometryNodeInputSceneTime", "GeometryNodeSimulationInput",
    })

    @classmethod
    def runs(cls, data: Any) -> bool:
        """Whether the data-block *data* holds what plays by the frame alone (:attr:`RUN_BY_FRAME`,
        a rigid body, a driver that reads the frame)."""
        for held in filter(None, (data, getattr(data, "node_tree", None))):
            for curve in getattr(getattr(held, "animation_data", None), "drivers", ()):
                read = {str(target.data_path) for var in curve.driver.variables for target in var.targets}
                if re.search(r"\bframe\b", curve.driver.expression) or any(path.startswith("frame_") for path in read):
                    return True
            if any(node.bl_idname in cls.RUN_BY_FRAME for node in getattr(held, "nodes", ())):
                return True
        modifiers = getattr(data, "modifiers", ())
        return getattr(data, "rigid_body", None) is not None or any(modifier.type in cls.RUN_BY_FRAME for modifier in modifiers)

    def _keyed(self, held: Iterable[Any]) -> Optional[List[Tuple[int, int]]]:
        """``(first, last)`` frame of each change the keys behind the data-blocks *held* state; ``None``
        where something plays that no plain curve does: a curve that repeats, a strip, a
        driver that reads the frame, a simulation."""
        import bpy

        behind = self._behind(held)
        if any(map(self.runs, behind)):
            return None
        if any(map(AnimLayers.strips_play, behind)):
            return None
        actions = (held for held in behind if isinstance(held, bpy.types.Action))
        return self._changes(curve for action in actions for curve in AnimUtils._slot_fcurves(action))

    @staticmethod
    def _changes(curves: Iterable[Any]) -> Optional[List[Tuple[int, int]]]:
        """``(first, last)`` frame of each change the *curves* state; ``None`` where one repeats, or goes on.
        What only holds one within limits (``AnimUtils.held_between``) has it change at no other."""
        spans = set()
        for curve in curves:
            keys = curve.keyframe_points
            if curve.mute or len(keys) < 2:
                continue
            if curve.extrapolation == "LINEAR" or len(curve.modifiers) > (AnimUtils.held_between(curve) is not None):
                return None
            at, before, after = (np.empty(len(keys) * 2, "f4") for _ in range(3))
            how = np.empty(len(keys), "i4")
            for name, rows in (("co", at), ("handle_left", before), ("handle_right", after), ("interpolation", how)):
                keys.foreach_get(name, rows)
            times, values = at[::2], at[1::2]
            # Constant, linear and Bezier are Blender's first three; its eases may swing between equals.
            swings = (how[:-1] > 2) | (how[:-1] == 2) & ((after[1:-2:2] != values[:-1]) | (before[3::2] != values[1:]))
            for i in np.flatnonzero((values[1:] != values[:-1]) | swings):
                last = math.ceil(times[i + 1])
                spans.add((last - 1 if how[i] == 0 else math.floor(times[i]), last))
        return list(spans)

    def _read(self, nodes: List[Stated], reads: Dict[Any, Callable[[], Any]], frames: List[int]) -> Dict[Any, Any]:
        """Read where each of *nodes* stands now and then at each of *frames*, and return what
        else plays, ``{what: its values at each}``."""
        import bpy

        wanted = {node.obj for node in nodes}
        stands = self._stand_at(wanted)
        index = {obj: i for i, obj in enumerate(obj for obj in bpy.data.objects if obj in stands)}
        shown = {node: i for i, (_key, node) in enumerate(self._shown(nodes))}
        values = self._seen(reads, frames, {"world": tuple(index), "channels": tuple(index), "placed": tuple(key for key, _node in self._shown(nodes))})

        def matrices(what: Any, which: int) -> Any:  # Blender gives each by its columns
            rows = values[what][:, which * 16 : which * 16 + 16]
            rows = rows if (rows[1:] != rows[0]).any() else rows[:1]
            return rows.reshape(-1, 4, 4).transpose(0, 2, 1).astype("f8")

        self._mark_beginnings(list(index), values["world"])
        own, ends = ({(what[1], name): matrices(what, at) for what in values if isinstance(what, tuple) and what[0] == kind for at, name in enumerate(what[2])} for kind in ("own", "bone ends"))

        def stood(obj: Any) -> Any:
            obj = self.turners.get(obj, obj)
            return matrices("world", index[obj]) if obj in index else np.array(obj.matrix_world, "f8")[None]

        set_as = _SetAs(matrices, stood)
        places = {obj: {bone.name: i for i, bone in enumerate(obj.pose.bones)} for obj in wanted if obj.type == "ARMATURE"}
        for node in nodes:
            if node.bone:
                at = places[node.obj][node.bone.name] * 3
                node.angles, node.scales = (values[what, node.obj][:, at : at + 3] for what in ("bone angles", "bone scales"))
                node.channels = ends.get((node.obj, node.bone.name))
                node.channels = matrices(("bone channels", node.obj), at // 3) if node.channels is None else node.channels
            else:
                node.angles, node.scales = np.split(values["angles", node.obj], 2, axis=1)
                rows = values.get(("hinge", node.obj)) if not node.shown else None
                node.hinge = None if rows is None else tuple(np.split(rows if (rows[1:] != rows[0]).any() else rows[:1], 2, axis=1))
            world = matrices("placed", shown[node]) if node.shown else stood(node.obj)
            if node.bone:
                world = world @ set_as.pose(node.obj, node.bone)
                node.right = self._joint(node.bone)
                world = world @ node.right
            elif not node.shown:
                world = set_as.under(node.obj) @ world
                node.channels = matrices(("ends", node.obj), 0) if ("ends", node.obj) in values else matrices("channels", index[node.obj])
                if ("carried", node.obj) in values:  # Maya places it beneath its shear too (``Carried``)
                    rows = values["carried", node.obj].astype("f8")
                    node.skew = Carried.beneath(rows if (rows[1:] != rows[0]).any() else rows[:1])
                    world, node.channels = world @ node.skew, node.channels @ node.skew
                if node.obj.type == "LATTICE":  # its node sizes a unit cube
                    node.right = NodeUtils.lattice_cube(node.obj)
                    world = world @ node.right
                if self.by_channels(node):  # its armature's motion is its joints' there
                    world = world[:1]
            elif node.still is not None:
                # Its armature's motion reaches it through its joints alone, as Maya's skin
                # does under a node that stands still: it stays where it is bound.
                world = world[:1]
            node.world = self.upright @ world
            node.none = np.linalg.norm(world[:, :3, :3], axis=1) < self.UNSIZED if node.bone else None
        self._by_own(nodes, set_as, _SetAs(matrices, stood, own), own, {what[1]: matrices(what, 0) for what in values if isinstance(what, tuple) and what[0] == "stands"}, self._by_shear(nodes, values), stood)
        # A node that takes nothing of what it hangs under is placed by its own channels, as
        # a root's place it (a parent's inverse is no channel), and so is what it holds under
        # it, and a mesh on an armature it does not hang under there. What that leaves between there and where it stands here, its skin is bound
        # through (``MaStating._skin``): a skin alone places it, so it shows as it does here.
        for node in nodes:
            if self.by_channels(node):
                told = self._channeled(node)[None]
                stands = self._stood_at(node.obj)[None] if self._arms(node) and node.obj in self.sizeless else node.world[:1]
                node.base, node.world = stands @ np.linalg.inv(told), told
        return values

    #: A size under this is none: what a file's 0 lands as is not quite that.
    UNSEEN = 1e-9

    def _mark_beginnings(self, objects: List[Any], rows: Any) -> None:
        """Keep where what hangs on each of *objects* begins (:attr:`begins`, :attr:`sizeless`), of the *rows* of their
        places, now and at each frame played: the first frame at which it has a size to speak of, all it comes to
        measured (``ptk.MaEval.SIZED``). A rig is bound where it begins, whatever frame its scene is measured at
        (``_MaStatingInternal._standing``), at which it may have none: nothing rests in a place of no size. One that never has
        one stands as if it had, for whatever that is, its joints and its skin take it alike."""
        places = rows.reshape(len(rows), len(objects), 4, 4).transpose(0, 1, 3, 2).astype("f8")  # Blender gives each by its columns
        sizes = np.linalg.norm(places[:, :, :3, :3], axis=2)
        most = sizes.max(axis=0)
        sized = (sizes >= ptk.MaEval.SIZED * most).all(axis=2) & (most >= self.UNSEEN).all(axis=1)
        sized[0] = False  # now is none of the frames
        began, each = sized.argmax(axis=0), np.arange(len(objects))
        self.begins.update(zip(objects, began.tolist()))
        then = sizes[began, each]
        self.sizeless.update((objects[at], places[began[at], at]) for at in np.flatnonzero((sizes[0] < then / self.FLAT).any(axis=1)).tolist())
        never = {objects[at]: places[0, at] for at in np.flatnonzero((then < self.UNSEEN).any(axis=1)).tolist()}

        def as_sized(obj: Any) -> Any:
            if obj not in self.sizeless:
                over, stands = obj.parent, np.eye(4)
                if over in never and obj.parent_type in ("OBJECT", "ARMATURE") and min(map(abs, obj.matrix_basis.to_scale())) >= self.UNSEEN:
                    stands = as_sized(over) @ np.array(obj.matrix_parent_inverse) @ np.array(obj.matrix_basis)
                else:
                    stands[:3, 3] = never[obj][:3, 3]
                self.sizeless[obj] = stands
            return self.sizeless[obj]

        for obj in never:
            as_sized(obj)

    @classmethod
    def _lost(cls, now: Any, then: Any) -> Any:
        """Which of the places *now* (4 x 4s) have no size along an axis, for what they have in *then* (:attr:`FLAT`)."""
        sizes, had = (np.linalg.norm(places[:, :3, :3], axis=1) for places in (now, then))
        return (sizes < had / cls.FLAT).any(axis=1)

    def _begins(self, obj: Any) -> int:
        """The row of its places at which what hangs on *obj* begins (:attr:`begins`), 0 where nothing plays it: now."""
        return self.begins.get(self.turners.get(obj, obj), 0)

    def _stood_at(self, obj: Any) -> Any:
        """Where *obj* stands now, in the file's axes; where it has no size now, where what hangs on it begins."""
        there = self.sizeless.get(self.turners.get(obj, obj)) if self.sizeless else None
        return self.upright @ (np.array(obj.matrix_world) if there is None else there)

    def _seen(self, reads: Mapping[Any, Callable[[], Any]], frames: List[int], among: Mapping[Any, Any]) -> Dict[Any, Any]:
        """``{what: its values now and at each of *frames*}`` of all *reads* read, and with it what :attr:`replays`
        state there. The scene is played for what was not read at those frames before (:attr:`seen`): what is read
        says of what it is, or *among* does."""
        seen = self.seen
        if seen.frames != tuple(frames):
            seen.frames, seen.rows = tuple(frames), {}
        said = {("said", what): read for what, read in self.replays.reads().items()} if frames else {}
        asked = {what: (what, among.get(what)) for what in (*reads, *said)}
        new = {what: read for what, read in (*reads.items(), *said.items()) if asked[what] not in seen.rows}
        rows: Dict[Any, List[Any]] = {what: [read()] for what, read in new.items()}
        with CoreUtils.frames_played(self.scene) if new and frames else contextlib.nullcontext() as go:
            for frame in frames if new else ():
                go(frame)
                for what, read in new.items():
                    rows[what].append(read())
        for what in list(rows):
            held = rows.pop(what)
            if what not in said:
                held = np.stack(held)
                held.flags.writeable = False  # another round's too
            seen.rows[asked[what]] = held
        self.replays.keep({what[1]: seen.rows[asked[what]][1:] for what in said})
        return {what: seen.rows[asked[what]] for what in reads}

    @staticmethod
    def _by_shear(nodes: List[Stated], values: Mapping[Any, Any]) -> Dict[Any, Any]:
        """``{object: what takes it, in the frame of what it hangs under, to where Maya has it at
        each frame}`` of each object under one whose shear plays: hung through that shear as it
        stood once (``Carried.hang``), as no parent inverse plays, where Maya's node takes it
        as it goes."""
        out = {}
        for node in nodes:
            above = node.obj.parent if not node.bone and not node.shown and node.obj.parent_type == "OBJECT" else None
            rows = values.get(("carried", above)) if above is not None else None
            hung = Carried.hung(node.obj) if rows is not None and (rows[1:] != rows[0]).any() else None
            if hung is not None:
                out[node.obj] = Carried.beneath(rows.astype("f8")) @ np.linalg.inv(hung)
        return out

    def _by_own(self, nodes: List[Stated], played: _SetAs, stated: _SetAs, bones: Mapping[Any, Any], objects: Mapping[Any, Any], slid: Mapping[Any, Any], stood: Callable[[Any], Any]) -> None:
        """Stand each of *nodes* the file states by its own channels where those stand it,
        and all under it with it, so that each keeps its place over what it hangs under.

        Parameters:
            played, stated: Each bone's pose as it plays, and by its own channels.
            bones: The ``(armature, bone name)`` of each bone stated so, and of each under one.
            objects: ``{object: where its own channels stand it}`` of each object stated so.
            slid: What each object under a shear that plays is moved by (:meth:`_by_shear`).
            stood: Where an object stands, at each frame."""
        if not bones and not objects and not slid:
            return
        wanted, moves = set(nodes), {}
        for node in self._down():
            if node not in wanted or node.world is None:
                continue
            root = node
            while root.bone and root.bone.parent and (node.obj, node.bone.name) in bones:
                root = self.nodes[root.obj, root.bone.parent.name]  # its pose holds those of the bones above it
            over = None if node.free else moves.get(root.above)
            node.moved = None if over is None else over[0]
            was, turn = node.world, None  # *was*: by its own channels, which no inverse of a flat place says
            if node.bone and (node.obj, node.bone.name) in bones:
                world, pose = stood(node.obj), stated.pose(node.obj, node.bone)
                turn = self._taking(world @ played.pose(node.obj, node.bone), world @ pose)
                was = self.upright @ world @ pose @ node.right
            elif not node.bone and not node.shown and node.obj in objects:
                own = played.under(node.obj) @ objects[node.obj]
                turn = self._taking(played.under(node.obj) @ stood(node.obj), own)
                was = self.upright @ (own if node.skew is None else own @ node.skew) @ node.right
            if not node.bone and not node.shown and node.obj in slid:
                node.slid = slid[node.obj]
                above = played.under(node.obj) @ stood(node.obj.parent)
                moved = self._taking(above, above @ slid[node.obj])
                was = was if turn is None else self.upright @ moved @ np.linalg.inv(self.upright) @ was
                turn = moved if turn is None else moved @ turn
                if (np.abs(slid[node.obj][0] - np.eye(4)) > self.A_MOVE).any():  # the shear is another now: what it hangs through is moved with it
                    hung = self.upright @ moved[0] @ np.linalg.inv(self.upright)
                    node.moved = hung if node.moved is None else node.moved @ hung
            by_own = was is not node.world
            if by_own:
                was = was if over is None else over @ was
            if turn is not None:
                turn = self.upright @ turn @ np.linalg.inv(self.upright)
                over = turn if over is None else over @ turn
            if over is not None:
                node.world, moves[node], node.led = was if by_own else over @ was, over, over[0]

    #: A size below this is none to Blender itself: it points no way.
    UNSIZED = 3e-18
    #: How long an axis with a size of 0 is read, where its channels say which way it points: a mark, for no unit makes
    #: it one there is (:meth:`_least_kept`).
    LOST = 1e-30
    #: A frame this much longer one way than another is flat: it has no inverse to count from, for of what
    #: lies along the short one single precision keeps nothing.
    FLAT = 1e6

    @classmethod
    def _flat(cls, frames: Any) -> Any:
        """Which of *frames* (4 x 4s) are flat (:attr:`FLAT`), or of no size at all: whatever way they turn or
        lean, so a turned node under a flat one is as flat as that. How small one is makes it no flatter: what
        stands for a size of 0 (:attr:`Stated.real`) is to be none in them."""
        ways = frames[:, :3, :3]
        whole = np.sqrt((ways * ways).sum(axis=(1, 2)))
        least = whole / cls.FLAT
        flat = 2.0 * np.abs(np.linalg.det(ways)) <= least * whole * whole  # the volume is the three lengths' product
        if flat.any():
            flat[flat] = np.linalg.svd(ways[flat], compute_uv=False)[:, 2] <= least[flat]
        return flat

    @classmethod
    def _inverse(cls, frames: Any) -> Any:
        """The inverse of each of *frames* (4 x 4s), of a flat one (:meth:`_flat`) the nearest there
        is: it says nothing of the way it is flat along."""
        flat = cls._flat(frames)
        if not flat.any():
            return np.linalg.inv(frames)
        out = np.tile(np.eye(4), (len(frames), 1, 1))
        out[~flat] = np.linalg.inv(frames[~flat])
        into, sizes, way = np.linalg.svd(frames[flat][:, :3, :3])
        kept = sizes > sizes[:, :1] / cls.FLAT
        back = (way.transpose(0, 2, 1) * np.divide(1.0, sizes, out=np.zeros_like(sizes), where=kept)[:, None, :]) @ into.transpose(0, 2, 1)
        out[flat, :3, :3], out[flat, :3, 3] = back, -(back @ frames[flat][:, :3, 3:])[:, :, 0]
        return out

    @classmethod
    def _taking(cls, was: Any, now: Any) -> Any:
        """What takes each of the places *was* to where it is *now*, and all that hangs there with it: nothing at all where both
        are one, however flat (:meth:`_flat`). Of one that is, it says no more than what its axes point: the way each
        that is flat goes, never how much longer it is *now*, for of how far along it something hangs single precision keeps nothing."""
        flat = cls._flat(was)
        if not flat.any():
            return now @ np.linalg.inv(was)
        size, long = (np.linalg.norm(places[:, :3, :3], axis=1) for places in (was, now))
        thin = (size > 0.0) & (size <= size.max(axis=1, keepdims=True) / cls.FLAT)
        by, most = (np.concatenate((np.divide(1.0, held, out=np.ones_like(held), where=thin), np.ones((len(held), 1))), axis=1)[:, None, :] for held in (size, np.maximum(size, long)))
        return np.eye(4) + (now * most - was * by) @ cls._inverse(was * by)

    def by_channels(self, node: Stated) -> bool:
        """Whether its channels alone place *node* (:meth:`_channeled`), whatever its object hangs on."""
        return node.still is not None and (node.still.free or node in self._hung)

    def _channeled(self, node: Stated) -> Any:
        """Where the file places *node* of a group that takes nothing of what it hangs under
        (:attr:`Stated.still`): its channels alone, under those of each node of the group
        over it, the highest of them a root's. So it does a mesh its armature alone holds here,
        under what it hangs under there."""
        return self._channeled_in(node) @ np.array(NodeTail.past(node.obj, node.obj.matrix_basis), "f8")

    def _channeled_in(self, node: Stated) -> Any:
        """The frame the channels of *node* are told in (:meth:`_channeled`): the place of what it
        hangs under there. One on an armature that is no node there, and that names no such
        place, has them in that armature's own, which hold the file's axes and unit. Of what one takes nothing of,
        its size (:meth:`_even_size`) and the turn a file's root stands up by (:meth:`_stood_up`) alone count, as those
        are where it hangs as it is: a root's own channels, its unit and its axes the file's."""
        if node is not node.still:
            return self._channeled(node.above)
        above, arm = self.upright if node.free or node.above is None else node.above.world[0], node.obj.parent
        if node.free and arm in self.nodes and node.obj.parent_type == "OBJECT" and np.allclose(node.obj.matrix_parent_inverse, np.eye(4), atol=1e-6):
            stood = np.eye(4)
            stood[:3, :3] = (np.array(self.raised.turn) if self._stood_up(node) else np.eye(3)) * self._even_size(arm)
            return above @ stood
        if arm is None or arm in self.nodes or node in self._hung:
            return above
        return above @ np.array(arm.matrix_parent_inverse @ arm.matrix_basis @ node.obj.matrix_parent_inverse, "f8")

    def _even_size(self, obj: Any) -> float:
        """The one size the object *obj* stands at in the world, as a file's root holds its unit. 1 where it, or what it
        hangs under, has none, and where it is sized unevenly: what takes none of its turns can say no such size, whose
        axes they turn, and a skeleton read as bound at it is another."""
        sizes, above = np.linalg.norm(np.array(obj.matrix_world, "f8")[:3, :3], axis=0), obj
        while above is not None:
            if self._unsized(above).any():
                return 1.0
            above = above.parent
        return float(sizes.mean()) if np.ptp(sizes) <= 1e-4 * sizes.max() else 1.0

    @staticmethod
    def _frame_of(node: Stated) -> Optional[Stated]:
        """What the place of *node* is told over: the node it hangs under, standing where the
        still frame its channels count from in that one is (:attr:`Stated.within`), or that
        frame alone where it takes nothing of one; ``None`` for the file's own space."""
        over = node.above if node.above is not None and node.above.world is not None and not node.free else None
        if node.within is None:
            return over
        framed = Stated("", None) if over is None else copy.copy(over)
        framed.world = node.within[None] if over is None else over.world @ node.within
        framed.real = None if framed.real is None else framed.real @ node.within
        framed.summed = None if framed.summed is None else framed.summed @ np.abs(node.within)
        return framed

    def _now_under(self, over: Stated, frame: Any) -> Any:
        """*frame*, a place now, over *over* as that stands now (:meth:`under`)."""
        return self.under(over.world[:1], frame[None], real=over.sized[:1])[0]

    def _stand(self) -> None:
        """Part each node's place over its parent into what the format states."""
        for node in self._down(self._waits):
            if node.world is None:  # nothing hangs under it that is to be stated
                continue
            held = dict(vars(node))
            local = self._stand_one(node)
            if not self._off_plane(node, self._frame_of(node), local):
                continue
            if node.id in (self.led or ()):
                self.held_off.add(node.id)
            else:  # no channels say that: it takes nothing of what it hangs under
                vars(node).update(held, free=True)
                self.lifted.append(node)
                self._stand_one(node)

    def _off_plane(self, node: Stated, over: Optional[Stated], local: Any) -> bool:
        """Whether *local*, the places of the object *node* over *over*, are off the plane of that where it is sized
        to nothing (:meth:`_flat`): a constraint of Blender's works in the world, where all that hangs so is flat in Maya."""
        if over is None or node.bone is not None or all(node.stands):
            return False
        real = over.sized
        flat = self._flat(real)
        if not flat.any():
            return False
        size, there = (np.linalg.norm(places[:, :3, :3], axis=1) for places in (over.world, real))
        thin = there <= there.max(axis=1, keepdims=True) / self.FLAT
        along = np.abs(local[:, :3]) * (size * (thin & flat[:, None]))[:, :, None]  # how far the axes it is flat along take it
        along = along[:, :, slice(3) if node.stands[1] else slice(3, 4) if node.stands[0] else slice(4)]  # what its own channels say needs none of that
        return bool(along.max() > self.STILL * max(1.0, np.abs(node.world).max()))

    def _stand_one(self, node: Stated) -> Any:
        """Part the place of *node* over what it hangs under into what the format states (:attr:`Stated.place`); returns that place."""
        node.within, node.sides, node.point = None, None, np.eye(4)
        above = self._frame_of(node)
        node.within = self._frame_within(node, above)
        over = self._frame_of(node)
        if node.base is not None and above is not None:
            # One its channels alone place (:meth:`_channeled`) is measured from what it
            # hangs under as that is stated: from that node's own point, where it has one.
            # A skinned mesh's hold its still frame too (``SceneLanding._stand_skin``);
            # any other's count from it, as its parent's inverse holds that.
            told = (above if self._arms(node) else over).world[:1] @ np.array(NodeTail.past(node.obj, node.obj.matrix_basis), "f8")
            node.base, node.world = node.base @ node.world[:1] @ np.linalg.inv(told), told
        # It turns from a rest (a joint's, or the orient one placed as a joint is rests at),
        # and where its type says so, by a rotate axis no slot here held (:meth:`_aligned`).
        oriented = None if node.joint else self._orient_turn(node)
        given = self._given_axis(node)
        if given is not None:
            node.tilt = np.reshape(ptk.MaMatrix.rotation(np.radians(given)), (4, 4))[:3, :3].T
        rest = self._rested(node, over) if node.joint else oriented
        if rest is not None:
            # A rest holds no angles: its half turn is spelled as a writer spells one, positive.
            orient = _Turns.half_up(np.degrees(self._eulers(rest[None])))[0]
            node.orient = np.where(np.abs(orient) > self._rests_within(node, over), orient, 0.0)
        if given is None:
            node.tilt = self._aligned(node)
        node.crossed = self._crossed(node, over, oriented)
        node.carries = node.crossed is not None and node.tilt is None and node.owner is node.obj and node.obj in self.handles
        if node.carries:
            node.tilt = np.array(node.crossed.turn).T
        if node.tilt is not None and not node.tilted and (node.joint or node.carries or oriented is not None):  # any other stands turned by it
            node.point = self._turned(node.tilt)
        if node.bone is not None:
            node.point = node.point @ self._sized_at(node.bone)
        node.world = node.world @ node.point
        node.pivot = self._pivot_of(node, over)
        if node.pivot is not None:  # the node stands at its own point, what it holds measured from there
            moved = self._moved(-node.pivot[0])
            node.point, node.world = node.point @ moved, node.world @ moved
        local = self._local(node, over)
        if node.joint and over is not None and over.joint and node.bone.get(ptk.MaNodes.ASIDE):
            # Given the switch where its bone takes its parent's size with the rest: it sets
            # that aside again while it stands still, so its own is as it was given.
            node.apart = node.apart or bool(np.allclose(over.place[2], over.place[2][:1], rtol=1e-5, atol=0.0))
        if node.apart:  # its parent's own size is not its own (InheritType 2)
            local = self._sized_along(local, self._sizes(over))
        # What the scene's own single precision leaves in a place that never moves: of its own channels, or of two places in the world.
        reach = np.abs(local[:, :3, 3]).max() if node.stands[1] else max(np.abs(held.world[:, :3, 3]).max() for held in (node, over or node))
        size = np.linalg.norm(local[:, :3, :3], axis=1)
        spread = np.ptp(local, axis=0)
        over_size = 1.0 if over is None or node.stands[1] else self._least(over.sized)
        if (spread[:3, 3] <= self.STILL * reach / over_size).all() and (spread[:3, :3] <= self.STILL * size[0]).all():
            local = local[:1]
        node.order = self._order(node)
        # The up axis change stands before the turn: it is the node's rotate axis, so
        # each of its angles is its object's own, about the axis Maya has there.
        node.axis = given if node.crossed is None else np.array(node.crossed.stand) if node.tilt is None else None
        if node.axis is None and node.tilt is not None and not node.carries:
            turn = node.tilt if node.crossed is None else np.array(node.crossed.turn) @ node.tilt
            node.axis = np.degrees(self._eulers(turn[None]))[0]
        node.place = self._stated_place(node, over, self._as_far(over, local), node.angles[: len(local)], node.scales, played=True)
        self._sizes_told(node, over, local)
        if self._was_world(node):  # what hangs from it is told in the file's axes and unit
            back = np.linalg.inv(self.upright)
            node.axis, node.world, node.real = None, node.world @ back, None if node.real is None else node.real @ back
            node.summed = None if node.summed is None else node.summed @ np.abs(back)
        return local

    #: How far a constraint holds a node in one of no size, in that one's own units, that no person sets one.
    FAR = ptk.MaNodes.FAR

    @classmethod
    def _as_far(cls, over: Optional[Stated], local: Any) -> Any:
        """*local*, the places of a node over *over*, as far off in it, and as large, as Maya has what a constraint holds away from
        one of no size, which stands smaller there (:attr:`Stated.larger`): what is so far off (:attr:`FAR`) no channel set, but where it
        stays so while that one has a size too: Maya parents a node under one of none so, by its own channels."""
        if over is None or over.larger is None:
            return local
        size, move = np.abs(local[:, :3, :3]).max(axis=(1, 2)), np.abs(local[:, :3, 3]).max(axis=1)
        most = np.stack((size, size, size, move), axis=1)
        far = most > cls.FAR
        if np.ptp(over.larger) > 0.0:  # a part at a time: a handle that a constraint moves keeps the size of its own
            far &= np.ptp(most, axis=0) > cls.STILL * most.max(axis=0)
        by = np.where(far, over.larger[: len(local), None], 1.0)
        return np.concatenate((local[:, :3] * by[:, None, :], local[:, 3:]), axis=1)

    def _sizes_told(self, node: Stated, over: Optional[Stated], local: Any) -> None:
        """Note of *node*, which stands at *local* over *over*, what of it no size of its own, nor of what it hangs under,
        leaves (:attr:`Stated.real`, :attr:`Stated.larger`, :attr:`Stated.summed`)."""
        none, size = node.place[2] == 0.0, np.linalg.norm(local[:, :3, :3], axis=1)
        above, reach = (None, None) if over is None else (over.real, self._summed(over))
        node.larger = None if over is None else over.larger
        if none.any():
            whole = np.concatenate((~none, np.ones((len(none), 1), bool)), axis=1)[:, None, :]
            local = local * whole
            node.real = node.world * whole
            landed = np.where((none & (size > ptk.MaMatrix.LEAST * 2.0)).all(axis=1), ptk.MaMatrix.LANDED / ptk.MaMatrix.LEAST, 1.0)
            if (landed != 1.0).any():
                node.larger = landed if node.larger is None else node.larger * landed
        if above is not None:
            if node.bone is not None and (node.apart or self._sets_aside(node)):  # that one's own size is none of its: what they all hang under is
                while over is not None and over.bone is not None:
                    over = over.above
                above = None if over is None or over.real is None else over.real
                gone = np.zeros(1, bool) if above is None else ~above[:, :3, :3].any(axis=(1, 2))
                node.real = node.sized * np.where(gone[:, None, None], np.array([0.0, 0.0, 0.0, 1.0]), 1.0) if gone.any() else node.real
            else:
                node.real = above @ local
        if node.real is not None:
            node.summed = np.abs(local) if reach is None else reach @ np.abs(local)

    @staticmethod
    def _summed(node: Stated) -> Any:
        """How large the numbers are where *node* stands is the sum of (:attr:`Stated.summed`)."""
        return np.abs(node.world) if node.summed is None else node.summed

    def _hangs(self, node: Stated) -> Optional[Tuple[Any, Any]]:
        """``(back, rest)``, by how *node* hangs in Blender alone, which no size over it touches: what undoes
        the point the file states what it hangs under from (its still frame in that one with it), and where
        its own channels count from under that one. ``None`` where it hangs by no such way: on points, on
        what is no node of the file, by its channels alone."""
        above, bone, obj = node.above, node.bone, node.obj
        if above is None or above.world is None or node.free or node.shown or above.shown or node.base is not None:
            return None
        held = above.right @ above.point if above.skew is None else above.skew @ above.right @ above.point
        if bone is not None:
            if above.obj is not obj or above.bone != bone.parent:
                return None
            rest = NodeUtils.bone_rest(bone)
            held = held if bone.parent is None else NodeUtils.bone_rest(above.bone) @ held
        else:
            by_bone = obj.parent_type == "BONE" and bool(obj.parent_bone)
            if above.obj is not obj.parent or not (by_bone or obj.parent_type == "OBJECT") or by_bone != (above.bone is not None):
                return None
            rest = np.array(RigUtils.rest_under(obj), "f8")
            rest = rest if node.slid is None else node.slid @ rest
        if self._was_world(above):  # it is told in the file's axes and unit
            held = held @ np.linalg.inv(self.upright)
        return np.linalg.inv(held if node.within is None else held @ node.within), rest

    def _own_place(self, node: Stated, over: Optional[Stated]) -> Optional[Tuple[Any, Tuple[Any, Any], Tuple[bool, bool]]]:
        """``(the place of *node* over *over* at each frame, what its own channels stand between in it, whether
        its turn and size are those, whether where it is)`` by those channels and how it hangs
        (:meth:`_hangs`), each as near as single precision tells: a constraint may move or turn it from
        there. ``None`` where it hangs otherwise. A size of nothing counts for none: its axis points the
        way they have it, where the matrix lost it."""
        hangs = None if over is None or node.channels is None else self._hangs(node)
        if hangs is None:
            return None
        (back, rest), after, taken = hangs, node.right @ node.point, self._taken(node, over)
        channels = self._least_kept(back @ rest, node.channels)
        local = self._sized_along(back @ rest @ channels @ after, taken)
        near = self._summed(over) @ self._sized_along(np.abs(back) @ np.abs(rest) @ np.abs(channels) @ np.abs(after), np.abs(taken))
        reach = near[:, :3].max(axis=1, keepdims=True)  # an axis at a time: what turns the whole spreads its error over the three rows
        slack = self.STILL * reach + self._of_none(over.world, over.sized, local)[:, :3]
        slack[:, :, :3] += np.where(self._none_along(local), near[:, :3, :3], 0.0)  # nor does one with no size of its own say its turn
        alike = (np.abs(over.world @ local - node.world)[:, :3] <= slack).all(axis=(0, 1))
        return local, (back @ rest, after), (bool(alike[:3].all()), bool(alike[3]))

    @classmethod
    def _least_kept(cls, frame: Any, channels: Any) -> Any:
        """*channels* in *frame*, each axis that is but the mark of a size of 0 (:attr:`LOST`) as long there as Maya makes that
        (``ptk.MaMatrix.LEAST``)."""
        long = np.linalg.norm(channels[:, :3, :3], axis=1)
        lost = long < cls.LOST * 1e3
        if not lost.any():
            return channels
        there = np.linalg.norm((frame @ channels)[:, :3, :3], axis=1)
        by = np.where(lost, ptk.MaMatrix.LEAST / np.where(there > 0.0, there, 1.0), 1.0)
        return channels * np.concatenate((by, np.ones((len(by), 1))), axis=1)[:, None, :]

    @staticmethod
    def _none_along(local: Any) -> Any:
        """Which axes of each of *local*, places over what a node hangs under, have no size of its own: broadcast over their rows."""
        return ptk.MaMatrix.unsized(np.linalg.norm(local[:, :3, :3], axis=1))[:, None, :]

    @staticmethod
    def _of_none(over: Any, real: Any, local: Any) -> Any:
        """How much of *over* @ *local* is what stands for sizes of 0 in *over*, which *real* has none of: a place there is told by no app."""
        return np.abs(over - real) @ np.abs(local)

    def _place_over(self, node: Stated, over: Optional[Stated], told: Optional[Tuple] = None) -> Any:
        """The place of *node* over *over*, at each frame: by its own channels wherever those stand it
        where it stands (:meth:`_own_place`), else divided out of the two places. Divided out, what each
        holds of single precision counts as many times over as *over* stands squeezed: a chain of
        joints each sized unevenly, whose rig alone takes those sizes back, would state noise, and
        one sized to nothing says nothing of what it holds. *told*: what :meth:`_own_place` says, where that is known."""
        if over is None:
            return node.world
        told = told or self._own_place(node, over)
        if told is not None and all(told[2]):
            return told[0]
        local = self.under(over.world, node.world, None if told is None else told[0], over.sized)
        if told is None or not any(told[2]):
            return local
        rows = max(len(local), len(told[0]))
        local, own = (np.array(np.broadcast_to(place, (rows, 4, 4))) for place in (local, told[0]))
        part = (slice(None), slice(3), slice(3)) if told[2][0] else (slice(None), slice(3), 3)  # what stands it elsewhere leaves it this
        local[part] = own[part]
        return local

    def _local(self, node: Stated, over: Optional[Stated]) -> Any:
        """:meth:`_place_over` for *node* to be stated by, which has said then how its channels stand
        it there (:attr:`Stated.sides`)."""
        told, channels = self._own_place(node, over), node.channels
        local = self._place_over(node, over, told)
        whole = told is not None and all(told[2])
        node.stands = (False, False) if told is None else told[2]
        if whole and (over.real is not None or self._none_along(local).any()):  # an axis Blender has nothing of keeps its way
            node.world = over.world @ local
        elif over is None and channels is not None and (np.linalg.norm(channels[:, :3, :3], axis=1) < self.LOST * 1e3).any():
            node.world = self._ways_kept(node, channels)
        # A bone with its Local Location off moves along the axes of what it hangs under, before its rest turns it: no place it
        # is moved to stands between the same two, though where it is not moved it does.
        slides = node.bone is None or node.bone.use_local_location
        node.channels, node.sides = None, told[1] if whole and slides else None  # a row a frame: read once
        return node.world if over is None else local

    def _ways_kept(self, node: Stated, channels: Any) -> Any:
        """Where *node*, a root with a size of 0, stands by its own *channels*, which keep the way each axis points,
        where those stand it where it stands (:attr:`Stated.world`, whose axis of no size points none)."""
        if node.bone is None:
            frame = RigUtils.own_frame(node.obj)
        else:
            frame = None if node.bone.parent is not None else np.array(node.obj.matrix_world, "f8") @ NodeUtils.bone_rest(node.bone)
        if frame is None:
            return node.world
        frame = self._as_stated(node, self.upright @ np.array(frame, "f8"))
        world = frame @ self._least_kept(frame, channels) @ node.right @ node.point
        near = self.STILL * np.abs(world).max(axis=(1, 2), keepdims=True)
        lost = np.concatenate((np.linalg.norm(node.world[:, :3, :3], axis=1) == 0.0, np.zeros((len(node.world), 1), bool)), axis=1)[:, None, :]
        return world if (np.abs(np.where(lost, 0.0, world - node.world)) <= near).all() else node.world

    @classmethod
    def _sizes(cls, node: Stated) -> Any:
        """The size *node* is stated at, a row a frame or one, as Maya makes a matrix of it (``ptk.MaMatrix.sizes``)."""
        sizes = node.place[2]
        return np.where(np.abs(sizes) < ptk.MaMatrix.LEAST, ptk.MaMatrix.LEAST, sizes)

    @staticmethod
    def _sized_along(places: Any, sizes: Any) -> Any:
        """*places* (4 x 4s), the axes of each sized by *sizes* along those it stands in, a row each or one
        for all: it stands where it stood."""
        by = np.ones((len(sizes), 4, 4))
        by[:, :3, :3] = sizes[:, :, None]
        return places * by

    def _taken(self, node: Stated, over: Stated) -> Any:
        """How many times larger *node* stands than a bone that takes the size of the one above it would,
        along the axes of *over*, that one, a row a frame or one: 1 for any other node, and along
        an axis of no size at all, of which Blender has nothing to set aside."""
        if node.bone is None or node.bone.parent is None or not self._sets_aside(node):
            return np.ones((1, 3))
        taken = np.array(NodeUtils.bound_size(node.bone.parent), "f8") / self._sizes(over)
        return taken if over.none is None or not over.none.any() else np.where(over.none, 1.0, taken)

    def _stated_place(
        self, node: Stated, over: Optional[Stated], local: Any, angles: Optional[Sequence[float]] = None, scales: Any = None, played: bool = False
    ) -> Tuple[Any, Any, Any, Any]:
        """``(translate, rotate in degrees, scale, shear)`` the format states *node* by at
        each of *local*, its places over *over* (4 x 4s) from its own point: the one parting
        of a place, which :meth:`_stand` states a node by and ``MaStating.held`` measures a
        channel by. Its order, rotate axis and pivot are :meth:`_stand`'s; *angles* and *scales* are what
        its channels hold, once or at each, its own now where None (:meth:`_own_angles`). With
        *played* the places are its own at each frame, and a point it turns about that plays is
        where it is then."""
        turn, shear, size = self._signed(node, *self._parted(local[:, :3, :3]), scales)
        whole = turn
        if node.joint:  # a joint turns from its rest, as its bone is posed from it
            turn = self._rested(node, over).T @ turn
            if node.within is not None and not ptk.MaNodes.rests_in(node.within):
                shear = np.zeros_like(shear)  # that frame's: no bone holds it, so its place was told without
        elif node.orient is not None:  # one placed as a joint is turns from its orient
            turn = self._orient_turn(node).T @ turn
        if node.tilt is not None:  # its rotate axis turns it before its own turn
            turn = turn @ node.tilt.T
        if node.crossed is not None:  # as the up axis change does, last
            turn = turn @ np.array(node.crossed.turn).T
        move = local[:, :3, 3]
        if node.pivoted is not None:  # its own point off the one it turns about, as that turn has it
            pivot, shift, hinge, slide = (rows if played and len(rows) == len(local) else rows[:1] for rows in node.pivoted)
            turned, sized = (whole @ (pivot - hinge - slide)[:, :, None])[:, :, 0], (local[:, :3, :3] @ hinge[:, :, None])[:, :, 0]
            move = move - (pivot + shift) + turned + sized
        elif node.pivot is not None:  # its translate: to the point it turns about, less how far that stands off
            center, offset = node.pivot
            move = move + local[:, :3, :3] @ center - offset
        own = self._own_angles(node, angles)
        if self._was_world(node):  # its size is told along the file's axes, and is no unit's
            size, shear = size @ np.abs(np.array(self.crossing.turn)).T / self.scale, np.zeros_like(shear)
        turned = self._eulers(turn, node.order, own)
        if played and len(turn) > 1 and (own is None or not np.array_equal(turned, own)):
            # Its frames are spelled from the first of them, whichever the scene stands at; now, as what its
            # own angles are set to has it, or where those play too, as the nearest of its frames.
            now, run = turned[:1], self._eulers(turn[1:], node.order, None if own is None else own[1:])
            if own is not None and np.ptp(own, axis=0).any():
                nearest = int(np.abs(turn[1:] - turn[:1]).sum(axis=(1, 2)).argmin())
                now = self._eulers(turn[[nearest + 1, 0]], node.order, run[nearest])[1:]
            turned = np.concatenate((now, run))
        turned = np.degrees(turned)
        # A turn with no angles of its own (a quaternion's) is spelled from above a negative
        # half turn: a half turn either way is one spelling, the one a landing reads back.
        spelled, small = self._sizeless(turned if own is not None else _Turns.half_up(turned), own, size, node.order), np.abs(size)
        none = ptk.MaMatrix.unsized(small)  # told of 0, of which Maya makes its least: what leans is told by that, beside an axis of some size
        shear = shear * np.where(none & (small > 0.0) & ~none.all(axis=1, keepdims=True), small / ptk.MaMatrix.LEAST, 1.0)[:, [1, 2, 2]]
        return move, spelled, np.where(none, 0.0, size), shear

    @staticmethod
    def _sizeless(turned: Any, own: Optional[Any], size: Any, order: str = "xyz") -> Any:
        """*turned* (degrees, a row a place, in *order*) with a turn for each place whose *size* leaves none
        to read (a character that pops in by its size): that of the nearest place that has one,
        and as much further as the node's own angles turn (*own*, in radians) between the two. A place
        of one size left keeps the turn that points it where it is, but where those angles do too."""
        lost = np.count_nonzero(size, axis=1) < 2
        if not lost.any():
            return turned
        own = np.broadcast_to(np.zeros((1, 3)) if own is None else np.degrees(own), turned.shape)
        for row in np.flatnonzero(np.count_nonzero(size, axis=1) == 1):
            left = 4 * int(np.flatnonzero(size[row])[0])
            now, by_own = (np.array(ptk.MaMatrix.rotation(np.radians(turns[row]), ptk.MaMatrix.ORDERS.index(order))[left : left + 3]) for turns in (turned, own))
            lost[row] = np.abs(now - by_own).max() <= ptk.MaMatrix.SAME_TURN
        if not lost.any():
            return turned
        at, told = np.flatnonzero(lost), np.flatnonzero(~lost)
        if not len(told):
            return own.copy()
        near = told[np.abs(told[None] - at[:, None]).argmin(1)]
        turned = turned.copy()
        turned[at] = turned[near] + own[at] - own[near]
        return turned

    #: A skew of a place below this is none: what single precision leaves of a square one.
    SKEWED = 1e-5

    def _frame_within(self, node: Stated, over: Optional[Stated]) -> Optional[Any]:
        """The still frame in *over*, what *node* hangs under, its channels count from
        (:attr:`Stated.within`): the one it was given (``ptk.MaNodes.WITHIN``), else its object's
        parent's inverse where that stands it skewed, as no channels of a node say, or turns
        it while something plays, reads or limits them, as those of no other frame are: under it
        each channel is its object's, keyed as it was set. ``None`` for none: where its
        channels hold the place whole and still they alone say it, as most readers of a scene know a
        node by them (Maya's own FBX export among them). One that takes nothing of what it
        hangs under, and hangs from the file's moved root here, has that root's place in it."""
        obj, given = node.obj, node.owner.get(ptk.MaNodes.WITHIN) if node.owner is not None else None
        told = None
        if hasattr(given, "__len__") and not isinstance(given, str) and len(given) == 16:
            told = np.reshape([float(value) for value in given], (4, 4)).T
            told = told if abs(np.linalg.det(told)) > 1e-9 else None
        root = self.nodes.get(obj.parent) if node.free and node.owner is obj else None
        if self._was_world(root) and root.world is not None and len(root.world) == 1:
            # A root a person moved takes it along here, and there it takes nothing of what it hangs under.
            told = root.world[0] if told is None else root.world[0] @ told
        if over is None or node.owner is not obj or node.still is not None or obj.parent_type in self.NO_FRAME_OF:
            return told
        held = [con for con in RigUtils.rig_constraints(obj) if con.enabled and not RigUtils.is_own_limit(obj, con)]
        if self._skins_of(node) or node.base is not None:
            return told
        frame, node.within = self._hung_in(node, over), told
        shear, node.within = self._parted(self._place_over(node, self._frame_of(node))[:, :3, :3])[1], None
        sizes = np.linalg.norm(frame[:3, :3], axis=0)
        # What hangs from one of the file's own axes is told in those, as at the top of it.
        turned = not self._level(over) and np.abs(frame[:3, :3] - np.diag(sizes)).max() > self.SKEWED * sizes.max()
        skewed = np.abs(shear).max() > self.SKEWED and not held
        if not skewed and not (turned and (RigUtils.moves(obj) or obj in self._read_by_channel)):
            return told
        return told if np.linalg.cond(frame[:3, :3]) > self.FLAT else frame

    #: A part of a pivot's point or move below this, of the largest of its parts, is none:
    #: what a matrix read back leaves (``MaStating.NO_CHANNEL_OFFSET`` measures another
    #: thing: a channel's offset, in its own units).
    NO_PIVOT_OFFSET = 1e-7
    #: A parent's inverse turned or sized by no more than this is a move alone.
    A_MOVE = 1e-6
    #: How an object hangs where its parent's frame is no one frame: on its points.
    NO_FRAME_OF = ("VERTEX", "VERTEX_3")

    @staticmethod
    def _moved(by: Any) -> Any:
        """A move *by*, as a matrix."""
        place = np.eye(4)
        place[:3, 3] = by
        return place

    def right_of(self, node: Stated) -> Any:
        """What stands between *node*'s own frame in the file and that of its object, or its
        bone, here: where a point of this is in that."""
        if node.bone:
            return np.linalg.inv(self._joint(node.bone) @ self._axes(node) @ self._sized_at(node.bone))
        right = np.eye(4) if node.pivot is None else self._moved(node.pivot[0])
        return right if node.tilt is None or node.orient is None and not node.carries else right @ np.linalg.inv(self._turned(node.tilt))

    def _pivot_of(self, node: Stated, over: Optional[Stated]) -> Optional[Tuple[Any, Any]]:
        """``(center, offset)`` of *node* under *over* where it turns about a point apart
        from its translate, else ``None``. Blender turns an object about its origin, which
        its delta location stands apart from its location, and a bone about its head, which
        rests apart from its parent; Maya, about the node's pivot. So the point is stated as
        the pivot, *offset* from the translate, and what the node holds is measured back
        from it by *center*: the point itself, along the node's own axes (a root's are not
        the file's: :attr:`Stated.crossed`), but for points several nodes draw, which
        the first of them centers (the others' pivots are moved from there to their own), and
        for a node that was told where they were moved from (``NodeUtils.MAYA_ORIGIN_PROP``).
        Where the node's channels are measured a move away from what it hangs under (its
        parent's inverse), that move is in *offset* too: Maya's rotate pivot translate,
        which leaves the translate the location as it was set. One whose object turns about
        a point off its origin says all of it: :meth:`_hinge_of`."""
        node.pivoted = None
        if node.hinge is not None:
            return self._hinge_of(node, over)
        point, move, data = self._offset_of(node, over)
        for held in (point, move):
            held[np.abs(held) <= self.NO_PIVOT_OFFSET * max(1.0, float(np.abs(held).max()))] = 0.0
        offset = point + move
        cross = self._cross(node)
        point = point @ cross  # in the node's axes: the change undone
        # What single precision leaves of an offset counts by how far off what it hangs under stands.
        reach = 1.0 if over is None else max(1.0, float(np.abs(self._now_under(over, np.eye(4))[:3, 3]).max()))
        none = np.abs(offset).max() <= self.PIVOT_NEAR * reach
        keeps, own = none and self._keeps_pivots(node, over), self._own_center(node)
        if keeps and own is not None:
            return own, self._pivoted(node, self._given_pivots(node), cross)
        told, drawn = self._told_pivots(node, over, offset @ cross), node.obj.get(NodeUtils.MAYA_ORIGIN_PROP) if node.bone is None else None
        if drawn is not None:  # another node's point: its own pivots are told from where its points were
            point = np.array(drawn, "f8")
        elif told is not None:
            point = told[1]
        center = point if data is None else self._centers.setdefault(data, point)
        if keeps and (drawn is not None or told is None or not ptk.MathUtils.is_near(point, center, self.PIVOT_NEAR)):
            rotate, moved, size, slide = self._given_pivots(node)
            return center, self._pivoted(node, [rotate + center - point, moved, size + center - point, slide], cross)
        if told is not None and ptk.MathUtils.is_near(point, center, self.PIVOT_NEAR):
            rotate, moved, *size = told[0]  # the second counts along the axes it hangs in
            node.pivots = [rotate, cross @ (rotate + moved) - rotate, *size]
            return center, offset
        return (center, offset) if center.any() or offset.any() else None

    def _hinge_of(self, node: Stated, over: Optional[Stated]) -> Tuple[Any, Any]:
        """:meth:`_pivot_of` for a node whose object turns about a point that stands off its origin
        (:attr:`Stated.hinge`): that point is its rotate pivot, and it sizes about its origin, or
        about the same point where what it draws is drawn from its own frame (a camera, a light, a
        lattice). Maya's four of it are kept at each frame (:attr:`Stated.pivoted`): those it was
        given (``ptk.MaNodes.APART``) where they still say it."""
        obj, (about, off) = node.obj, node.hinge
        frame, move = self._counted_in(node, over)
        cross = self._cross(node)
        ways = frame[:3, :3]
        about, off = (about @ ways.T + move) @ cross, self._in_own(node, off)
        local = self._place_over(node, over)
        size = self._signed(node, *self._parted(local[:, :3, :3]), node.scales)[2]
        size = size if (np.ptp(size, axis=0) > self.STILL * np.abs(size).max()).any() else size[:1]
        off = np.cbrt(abs(np.linalg.det(ways))) * off * np.sign(size[0])  # turned as its size mirrors it
        reach = self.PIVOT_NEAR * max(1.0, float(np.abs(about).max()), float(np.abs(off).max()))
        given, center = self._given_pivots(node), self._own_center(node)
        own = center is not None
        if not own:
            center = self._centers.get(obj.data) if obj.data is not None else None
            if center is None and given is not None:  # where the points it draws were moved from, as its pivots have it
                rows = given[2] + (given[0] - given[2] - given[3] - off) / size
                center = given[2] if np.ptp(rows, axis=0).max() > reach or np.abs(rows[0] - given[2]).max() <= reach else rows[0]
            elif center is None:
                center = self._cleared((about - off)[0])
            if obj.data is not None:
                self._centers[obj.data] = center
        if given is not None and all(np.abs(a - b).max() <= reach for a, b in zip(ptk.MaNodes.hinged(given, size, center), (about, off))):
            return center, self._pivoted(node, given, cross)
        return center, self._pivoted(node, ptk.MaNodes.unhinged(about, off, size, center, one=own or len(about) > 1 or len(off) > 1), cross)

    @staticmethod
    def _cross(node: Stated) -> Any:
        """What the up axis change turns the axes of *node* by against the file's own."""
        return np.eye(3) if node.crossed is None or node.carries else np.array(node.crossed.turn)

    @staticmethod
    def _in_own(node: Stated, vector: Any) -> Any:
        """*vector*, or a row of each, told along the axes of *node*'s object, along the node's own."""
        return vector @ node.tilt if node.carries else vector

    def _pivoted(self, node: Stated, pivots: Sequence[Any], cross: Any) -> Any:
        """Have *node* say Maya's four *pivots*, once or at each frame, the second then along the axes it
        hangs in, *cross* what the up axis change turned them by; where the point it turns about is told to stand."""
        pivot, moved, *size = (np.atleast_2d(rows) for rows in pivots)
        node.pivoted = pivot, (pivot + moved) @ cross.T - pivot, *size
        node.pivots = [self._cleared(rows[0]) for rows in node.pivoted]
        return (node.pivoted[0] + node.pivoted[1])[0]

    @staticmethod
    def _own_center(node: Stated) -> Optional[Any]:
        """Where the object of *node* has its origin in what it draws, where that is told from a frame of
        its own (a camera, a light; a lattice's stands in its unit cube); ``None`` for one whose points
        may be measured from any."""
        if node.obj.type in NodeUtils.CENTERED_TYPES:
            return None
        return np.linalg.inv(np.array(NodeUtils.lattice_cube(node.obj), "f8"))[:3, 3] if node.obj.type == "LATTICE" else np.zeros(3)

    def _keeps_pivots(self, node: Stated, over: Optional[Stated]) -> bool:
        """Whether *node*, whose object says nothing of them, was given pivots (``ptk.MaNodes.APART``)
        it is told by all the same: where nothing turns or sizes it, any pivots stand it as it
        stands, its translate as far from there. The scene says so of one that hangs under what
        its object does; of any other, where it stands in it does."""
        if node.bone is not None or node.shown or node.base is not None or self._given_pivots(node) is None:
            return False
        obj = node.obj
        if over is self._over(obj) and (over is not None or obj.parent is None) and obj.parent_type not in self.NO_FRAME_OF and not self.placing(obj):
            return True
        local = self._place_over(node, over)
        axes = local[:, :3, :3]
        return bool((np.ptp(axes, axis=0) <= self.STILL * np.linalg.norm(axes[0], axis=0)).all())

    @classmethod
    def _cleared(cls, point: Any) -> Any:
        """*point* with each part of it that is what a matrix read back leaves (:attr:`NO_PIVOT_OFFSET`) none."""
        return np.where(np.abs(point) <= cls.NO_PIVOT_OFFSET * max(1.0, float(np.abs(point).max())), 0.0, point)

    @classmethod
    def _given_pivots(cls, node: Stated) -> Optional[List[Any]]:
        """Maya's four pivots as *node* was given them (``ptk.MaNodes.APART``), ``None`` where it was not."""
        given = [node.owner.get(name) for name in ptk.MaNodes.APART] if node.owner is not None else [None]
        if any(isinstance(value, (type(None), str, int, float)) or len(value) != 3 for value in given):
            return None
        return [cls._in_own(node, np.array(value, "f8")) for value in given]

    #: How near where a node stands is to where its given pivots stand it, of their reach:
    #: what single precision leaves of it.
    PIVOT_NEAR = 1e-5

    def _told_pivots(self, node: Stated, over: Optional[Stated], offset: Any) -> Optional[Tuple[Any, Any]]:
        """``(Maya's four pivots, the one point they are about)`` where *node* was given them
        (``ptk.MaNodes.APART``) and still stands *offset* from its translate, as they stand
        it; ``None`` where it was given none, was moved since, or that takes its size, which plays."""
        held, pivots = node.owner, self._given_pivots(node)
        if pivots is None:
            return None
        local = self._place_over(node, over)[:1]
        _turn, shear, size = self._signed(node, *self._parted(local[:, :3, :3]), node.scales)  # as Maya has it: a root's holds the unit too
        ridden = [held.get(name) for name in ptk.MaNodes.CARRIED]  # what its object holds of a shear, its place has not
        about = ptk.MaNodes.about(pivots, None if self.plays(held, "scale") else size[0], shear[0] if ridden == [None] * 3 else [float(value or 0.0) for value in ridden])
        reach = max(1.0, *(float(np.abs(value).max()) for value in pivots))
        if about is None or np.abs(about[1] - offset).max() > self.PIVOT_NEAR * reach:
            return None
        return pivots, about[0]

    def _offset_of(self, node: Stated, over: Optional[Stated]) -> Tuple[Any, Any, Any]:
        """``(how far the point *node* turns about stands from where its channels place
        it, how far those are measured from *over*, the data whose points it draws)``;
        nothing where its place is no pivot's to state."""
        none = np.zeros(3)
        if node.bone is not None:
            if node.joint:
                return none, none.copy(), None
            shape = node.obj.pose.bones[node.name].custom_shape
            data = shape.data if shape is not None else None
            # A transform's bone rests at the point it turns about, a skeleton under it or
            # none: its pose is the node's channels, so where it rests is the pivot.
            rest = NodeUtils.bone_rest(node.bone)
            above = self.nodes.get((node.obj, node.bone.parent.name)) if node.bone.parent else None
            if above is not None:  # from its parent's own point, as that one rests
                base = NodeUtils.bone_rest(above.bone) @ self._joint(above.bone) @ self._sized_at(above.bone)
                if above.pivot is not None:
                    base = base @ self._moved(-above.pivot[0])
                return (np.linalg.inv(base) @ rest)[:3, 3], none, data
            hangs = self._hangs(node) if over is not None else None
            if hangs is not None:
                return self._now(hangs[0] @ rest)[:3, 3], none, data
            frame = self._as_stated(node, self.upright @ np.array(node.obj.matrix_world, "f8"))
            if over is not None:
                frame = self._now_under(over, frame)
            return (frame @ rest)[:3, 3], none, data
        obj = node.obj
        if node.shown:
            return none, none.copy(), obj.data
        frame, move = self._counted_in(node, over)
        point = none
        if obj.type in NodeUtils.CENTERED_TYPES and not obj.is_instancer and not self.plays(obj, "delta_location") and any(obj.delta_location):
            point = frame[:3, :3] @ np.array(obj.delta_location, "f8")
        return point, move, obj.data

    def _counted_in(self, node: Stated, over: Optional[Stated]) -> Tuple[Any, Any]:
        """``(the frame the channels of the object *node* is count from, in that of *over*; how far
        that is moved there)``."""
        obj, move, frame = node.obj, np.zeros(3), self._hung_in(node, over)
        # Its parent's inverse, past what holds that parent's own point, where it is a move
        # alone: the node's own channels then place it, a skin's and a vertex's never do.
        placed = over is not None and node.still is None and obj.parent_type not in self.NO_FRAME_OF and not self._skins_of(node)
        if placed and (np.abs(frame[:3, :3] - np.eye(3)) <= self.A_MOVE).all():
            move = frame[:3, 3].copy()
        return frame, move

    def _hung_in(self, node: Stated, over: Optional[Stated]) -> Any:
        """The frame the channels of the object *node* is count from now, in that of *over*: by how it hangs
        there (:meth:`_hangs`), else divided out of where the two stand."""
        hangs = self._hangs(node) if over is not None else None
        if hangs is not None:
            return self._now(hangs[0] @ hangs[1])
        frame = self._channeled_in(node) if self.by_channels(node) else self._as_stated(node, self.upright @ self._channel_frame(node.obj))
        return frame if over is None else self._now_under(over, frame)

    @staticmethod
    def _now(places: Any) -> Any:
        """The first of *places*, a row now and at each frame read, or the one that stands still."""
        return places if places.ndim == 2 else places[0]

    @staticmethod
    def _as_stated(node: Stated, frame: Any) -> Any:
        """*frame*, a place now of what *node* hangs under, as the file states that: by that one's
        own channels, where a constraint or a driver plays it from there (:attr:`Stated.moved`)."""
        return frame if node.moved is None else node.moved @ frame

    @staticmethod
    def _channel_frame(obj: Any) -> Any:
        """Where *obj*'s channels are measured from: what it hangs under (a bone's end),
        through its parent's inverse."""
        frame = RigUtils.own_frame(obj)
        return np.array(frame if frame is not None else obj.parent.matrix_world @ obj.matrix_parent_inverse, "f8")

    @staticmethod
    def plays(held: Any, name: str) -> bool:
        """Whether the channel *name* of *held*, an object or a pose bone, is keyed or driven."""
        obj, path = held.id_data, held.path_from_id(name)
        anim = obj.animation_data
        return any(fc.data_path == path and not fc.mute for fc in [*AnimUtils.get_fcurves(obj), *(anim.drivers if anim is not None else ())])

    #: How much of an axis lies across the others, of its length, where single precision alone leaves it.
    ACROSS = 1e-5

    @staticmethod
    def _parted(frames: Any) -> Tuple[Any, Any, Any]:
        """``(turn, shear, size)`` of each of the 3 x 3 *frames*, as the format holds a place
        (``ptk.MaMatrix.parts_each``, for many at once): its size along each axis, what skews
        it (xy, xz, yz: under a size that is not even, a turned node stands skewed), then
        its turn. A mirrored one has every size below zero. Each frame's axes are its
        columns, as Blender has them, where the file model's are its rows."""
        size, shear, turn = ptk.MaMatrix.parts_each(frames.transpose(0, 2, 1), across=ScenePlaces.ACROSS)
        return turn.transpose(0, 2, 1), shear, size

    def _signed(self, node: Stated, turn: Any, shear: Any, size: Any, scales: Any = None) -> Tuple[Any, Any, Any]:
        """*turn*, *shear* and *size* (:meth:`_parted`) of *node*, each frame told mirrored
        along the axes its own size is below zero on, a bone's times what it was bound at. A
        matrix says a place is mirrored, never along which axes (one size below zero and a
        half turn is the same place as three, and two are none and a half turn), so the node's
        own channels say: it returns sized and turned as it is set. *scales*: what those hold, once or at each frame,
        now where ``None``."""
        held = node.owner
        if held is None:
            return turn, shear, size
        own = np.array(held.scale, "f8")[None] if scales is None else np.asarray(scales, "f8")
        own = np.where((own if len(own) == len(size) else own[:1]) < 0.0, -1.0, 1.0)
        if node.joint:  # along its joint's axes: each of the bone's, the joint's it lies along
            own = np.sign(own @ np.abs(self._joint(node.bone)[:3, :3]).T)
        elif node.carries:
            own = np.sign(own @ np.abs(node.tilt))
        if node.bone is not None:
            own = own * np.sign(NodeUtils.own_bound_size(node.bone))
        told = np.where((size < 0.0).any(1), -1.0, 1.0)[:, None]  # a mirrored one along all three
        flip = np.where(own.prod(1, keepdims=True) == told, own * told, 1.0)  # from every axis mirrored, or none, to its own alone
        return turn * flip[:, None, :], shear * flip[:, [0, 0, 1]] * flip[:, [1, 2, 2]], size * flip

    @classmethod
    def _least(cls, frames: Any) -> float:
        """The least size along any axis of the 4 x 4 *frames* that has one, else 1."""
        sizes = np.linalg.norm(frames[:, :3, :3], axis=1)
        sized = sizes[sizes > sizes.max(axis=1, keepdims=True) / cls.FLAT]
        return float(sized.min()) if sized.size else 1.0

    @classmethod
    def under(cls, over: Any, world: Any, own: Any = None, real: Any = None) -> Any:
        """*world* over *over*, frame by frame (``inv(over) @ world``; either may be one
        frame). A frame where *over* is flat (:meth:`_flat`: scaled from nothing to pop in) says
        nothing of how far what is under it is off: that holds the place of the nearest frame where *over* is
        not, where it stands so and turned so; else, and with none at all, the one :meth:`_under_flat` tells, by *own*.
        *real*: *over* with nothing of an axis of no size (:attr:`Stated.real`), where what stands for one is in it."""
        real = over if real is None else real
        flat = cls._flat(real)
        if not flat.any():
            return np.linalg.inv(over) @ world
        frames = max(len(over), len(world), len(real))
        flat, over, world, real = np.broadcast_to(flat, frames), *(np.broadcast_to(rows, (frames, 4, 4)) for rows in (over, world, real))
        good, out = np.flatnonzero(~flat), np.zeros((frames, 4, 4))
        if len(good):
            nearest = good[np.abs(good[None, :] - np.arange(frames)[:, None]).argmin(axis=1)]
            out = np.linalg.inv(over[nearest]) @ world[nearest]
            reach = (np.abs(over) @ np.abs(out))[:, :3].max(axis=1, keepdims=True)
            slack = cls.STILL * reach + cls._of_none(over, real, out)[:, :3] * (0.0, 0.0, 0.0, 1.0)
            flat = flat & (np.abs(over @ out - world)[:, :3] > slack).any(axis=(1, 2))
        if flat.any():
            own = own if own is None or len(own) == frames else np.broadcast_to(own[:1], (frames, 4, 4))
            out[flat] = cls._under_flat(over[flat], world[flat], own if own is None else own[flat], real[flat])
        return out

    @classmethod
    def _under_flat(cls, over: Any, world: Any, own: Any, real: Any) -> Any:
        """*world* over *over* (:meth:`under`), a row each, where *over* is flat: as far along the way an axis of it
        points as that is small (a constraint stands a node off the plane it hangs in, as Maya does), and
        of what single precision leaves there none, which nothing says: what its *own* channels have there, where
        given. Where its axes have no ways of their own, the nearest there is."""
        size, there = (np.linalg.norm(places[:, :3, :3], axis=1) for places in (over, real))
        ways = over[:, :3, :3] / np.where(size > 0.0, size, 1.0)[:, None, :]
        out, told = cls._inverse(over) @ world, np.abs(np.linalg.det(ways)) > 1.0 / cls.FLAT
        if told.any():
            back = np.linalg.inv(ways[told])
            rows = np.concatenate((back @ world[told][:, :3, :3], back @ (world[told] - over[told])[:, :3, 3:]), axis=2)
            reach = np.concatenate((np.abs(back) @ np.abs(world[told][:, :3, :3]), np.abs(back) @ (np.abs(world[told]) + np.abs(over[told]))[:, :3, 3:]), axis=2)
            thin = there[told] <= there[told].max(axis=1, keepdims=True) / cls.FLAT
            lost = np.abs(rows) <= cls.STILL * reach
            lost[:, :, :3] = lost[:, :, :3].all(axis=2, keepdims=True)  # how much of its turn lies along an axis is told or not as a whole
            lost &= thin[:, :, None]
            out[told, :3] = np.where(lost, 0.0 if own is None else own[told][:, :3], rows / size[told][:, :, None])
        return out

    @staticmethod
    def _joint(bone: Any) -> Any:
        """*bone*'s frame turned into its node's: its joint's, by the turn its two words name
        (``NodeUtils.joint_turn``: a quarter turn, undone by its transpose), and no turn
        where it stands for a transform."""
        return np.array(NodeUtils.joint_turn(bone)).T

    def _rest(self, arm: Any, bone: Any, square: bool = False, stands: Any = None) -> Any:
        """Where *bone*'s node rests: its joint, or the transform it stands for (*square*: ``NodeUtils.bone_rest``), its
        armature where it *stands*, as it does now."""
        stands = self.upright @ np.array(arm.matrix_world) if stands is None else stands
        return stands @ NodeUtils.bone_rest(bone, square) @ self._joint(bone)

    def _axes(self, node: Stated) -> Any:
        """The turn from where the bone of *node* rests to the axes its node is stated by: its
        rotate axis, where its rest does not hold that already (:attr:`Stated.tilt`)."""
        return np.eye(4) if node.tilt is None or node.tilted else self._turned(node.tilt)

    def _bound_at(self, node: Stated) -> Any:
        """Where the joint of *node*'s bone rests as it is stated, its rotate axis and the size
        it was bound at with it: what a skin holds it bound by. Square: a size of what it hangs under
        is read off it as it lands, and what that is off by is there again in each trip."""
        return self._rest(node.obj, node.bone, True, self._stood_at(node.obj)) @ self._axes(node) @ self._sized_at(node.bone)

    def joint_of(self, arm: Any, name: str) -> Optional[Stated]:
        """The node whose joint the bone *name* of *arm* moves a mesh for: its own, or that of the joint
        it stands in for (``StandIns``), where that is sent."""
        return self.nodes.get(StandIns.joint(arm, name)) or self.nodes.get((arm, name))

    def _bound_by(self, arm: Any, name: str) -> Any:
        """Where the joint of :meth:`joint_of` was bound, as the bone *name* of *arm* has it."""
        node = self.joint_of(arm, name)
        if node.obj is arm:
            return self._bound_at(node)
        return self._stood_at(arm) @ StandIns.stood(arm, name) @ self._joint(node.bone) @ self._axes(node) @ self._sized_at(node.bone)

    @staticmethod
    def _sized_at(bone: Any) -> Any:
        """The size the node of *bone* was bound at (``NodeUtils.bound_size``), as a matrix:
        no rest holds one, so what stands at the bone is counted from it."""
        return np.diag([*NodeUtils.bound_size(bone), 1.0])

    def _rested(self, node: Stated, over: Optional[Stated]) -> Any:
        """The turn the joint of *node*'s bone turns from: its bone's rest (:meth:`_rest_turn`), or
        the orient it was given where it was bound turned from that."""
        given = node.bone.get(ptk.MaNodes.ORIENT)
        if hasattr(given, "__len__") and not isinstance(given, str) and len(given) == 3:
            return np.reshape(ptk.MaMatrix.rotation(np.radians([float(v) for v in given])), (4, 4))[:3, :3].T
        return self._rest_turn(node, over)

    def _rest_turn(self, node: Stated, over: Optional[Stated]) -> Any:
        """The turn the bone of *node* rests at over what its joint hangs under, *over*: a
        bone of its own armature as that one rests, any other node where it stands now."""
        rest = self._rest(node.obj, node.bone)
        hangs = self._hangs(node) if over is not None and not over.bone else None
        if hangs is not None:
            rest = self._now(hangs[0] @ hangs[1]) @ self._joint(node.bone)
        elif over is not None:
            above, real = over.world[0], over.sized[:1]
            if over.bone and over.obj is node.obj:  # its turn alone is asked, and what its size mirrors
                stood, own = (np.diag([*signs, 1.0]) for signs in NodeUtils.rest_signs(node.bone))
                above, rest = self._rest(over.obj, over.bone) @ self._axes(over) @ stood, rest @ own
                above, real = above if node.within is None else above @ node.within, None
            elif over.led is not None:  # it is stated where its own channels stand it, not where it plays
                rest = over.led @ rest
            rest = self.under(above[None], rest[None], real=real)[0]
        if node.tilted:  # its rest holds its rotate axis too, which its orient does not
            rest = rest @ self._turned(node.tilt.T)
        return self._parted(rest[None, :3, :3])[0][0]

    def _rests_within(self, node: Stated, over: Optional[Stated]) -> float:
        """How near none, in degrees, an angle of the orient of *node* is none: what single
        precision leaves of a turn, a bone's of its rest over that of the bone above
        (``NodeUtils.rest_within``)."""
        if node.bone is None:
            return math.degrees(self.STILL)
        if node.bone.get(ptk.MaNodes.ORIENT) is not None:  # held as it was given
            return 0.0
        bones = (node.bone, over.bone) if over is not None and over.bone and over.obj is node.obj else (node.bone,)
        return math.degrees(NodeUtils.rest_within(*bones))

    def _down(self, waits: Callable[[Stated], bool] = lambda _node: False) -> Iterator[Stated]:
        """Every node, each after the one it hangs under, and those that *waits* tells of after
        all that hang under none of them."""
        below: Dict[Optional[Stated], List[Stated]] = {}
        for node in self.nodes.values():
            below.setdefault(node.above, []).append(node)
        ready, late = below.get(None, []), []
        while ready:
            late += filter(waits, ready)
            ready = [node for node in ready if not waits(node)]
            yield from ready
            ready = [node for over in ready for node in below.get(over, ())]
            if not ready and late:
                ready, late, waits = late, [], lambda _node: False

    def _waits(self, node: Stated) -> bool:
        """Whether *node* draws points that others draw too, and only its given pivots tell its own
        (:meth:`_keeps_pivots`): the one those were moved for says from where, so it is stated first."""
        obj = node.obj
        if node.bone is not None or obj.data is None or obj.data.users < 2 or obj.type not in NodeUtils.CENTERED_TYPES:
            return False
        return node.hinge is None and not any(obj.delta_location) and self._given_pivots(node) is not None

    def _crossed(self, node: Stated, over: Optional[Stated], oriented: Optional[Any]) -> Optional[Any]:
        """The up axis change that stands as the rotate axis of *node*, a root: the axes its
        channels turn about here, to the file's. They are the scene's, or a Y-up scene's
        where it stands up in a delta rotation (:meth:`_stood_up`), so a node is stated
        alike from either. ``None`` where the two are up alike, and for one that stands no
        such way: under another, a joint, one an orient holds the change of."""
        if over is not None and not self._level(over) or node.bone or oriented is not None:
            return None
        crossing = self.raised if self._stood_up(node) else self.crossing
        return None if self.up == ("y" if crossing is self.raised else "z") else crossing

    @staticmethod
    def _given_axis(node: Stated) -> Optional[Any]:
        """The rotate axis, in degrees, *node* ends turned by (``NodeTail.turn``), as the one it was
        given spells it; else the one it landed with where nothing here holds it
        (``_NodeLanding.keep_axes``), or a person gave it: ``None`` for none."""
        turn = None if node.bone is not None or node.shown else NodeTail.turn(node.obj)
        if turn is not None:
            turn, given = np.array(turn, "f8"), node.obj.get(ptk.MaNodes.AXIS)
            if hasattr(given, "__len__") and not isinstance(given, str) and len(given) == 3:
                said = np.array([float(v) for v in given])
                if np.abs(np.reshape(ptk.MaMatrix.rotation(np.radians(said)), (4, 4))[:3, :3].T - turn).max() < 1e-5:
                    return said
            return np.degrees(ScenePlaces._eulers(turn[None]))[0]
        for held in (node.obj,) if node.bone is None else (node.bone, node.obj.pose.bones[node.name]):
            axis = held.get(ptk.MaNodes.AXIS)
            if hasattr(axis, "__len__") and not isinstance(axis, str) and len(axis) == 3 and any(axis):
                node.tilted = held == node.bone
                return np.array([float(v) for v in axis])
        return None

    @staticmethod
    def _aligned(node: Stated) -> Optional[Any]:
        """The rotate axis *node* is stated with, as the turn (3 x 3) that undoes its orient as
        that is stated, where its type is one HumanIK makes every control and effector of
        (``ptk.MaHumanIk.ALIGNED``): it rests aligned with what holds it, as HumanIK builds
        it. No slot here holds a rotate axis (a bone rests at its orient, an object placed as
        a joint is at its delta rotation), so its type says it. ``None`` for any other node."""
        if node.orient is None or not node.orient.any():
            return None
        rest = np.reshape(ptk.MaMatrix.rotation(np.radians(node.orient)), (4, 4))[:3, :3]
        return rest if NodeUtils.stands_for(node.bone if node.bone is not None else node.obj) in ptk.MaHumanIk.ALIGNED else None

    @staticmethod
    def _turned(turn: Any) -> Any:
        """A turn (3 x 3), as a matrix."""
        place = np.eye(4)
        place[:3, :3] = turn
        return place

    def _orient_turn(self, node: Stated) -> Optional[Any]:
        """The orient *node* rests at, where it is an object placed as a joint is
        (``NodeUtils.oriented``: HumanIK's effector): its delta rotation, which Blender
        composes after its rotation as Maya composes a joint orient after the rotate, so its
        channels are the node's own; at the scene's root, in the file's axes (the up axis
        change stands in it there too). ``None`` for any other node."""
        obj = node.obj
        if node.bone is not None or node.shown or not NodeUtils.oriented(obj):
            return None
        delta = obj.delta_rotation_euler if len(obj.rotation_mode) == 3 else obj.delta_rotation_quaternion
        turn = np.array(delta.to_matrix(), "f8")
        return turn if RigRoot.above(obj) is not None else self.standing @ turn

    def _stood_up(self, node: Stated) -> bool:
        """Whether *node*, a root of the file, stands up in a delta rotation: its object's
        own, or that of what its object hangs under here (the armature that stands for
        Maya's world is no node, and stands up for all it holds). Blender composes a delta
        after the rotation (``delta @ rotation``), so where it is what stands a Y-up scene
        up (:attr:`raised`: a root of a Maya file lands so, ``_NodeLanding._stand_up``),
        each rotation channel turns about Maya's own axis."""
        held = None if node.shown else node.obj
        while held is not None and RigRoot.above(held) is not None:
            held = held.parent
        if held is None or held.rotation_mode == "AXIS_ANGLE":  # whose delta the scene does not give
            return False
        delta = held.delta_rotation_quaternion if held.rotation_mode == "QUATERNION" else held.delta_rotation_euler
        return bool(np.allclose(np.array(delta.to_matrix()), np.array(self.raised.turn), atol=1e-6))

    def _order(self, node: Stated) -> str:
        """The order *node* turns in, as Maya spells it: its object's or its bone's rotation
        mode (``YXZ`` is ``yxz``; a quaternion's, the one its own limits read it in, else the
        one it landed with (``_NodeLanding.keep_orders``), else ``xyz``, Maya's own), its axes the
        file's where the up axis change stands in its place (:attr:`Stated.crossed`)."""
        mode = str(getattr(node.owner, "rotation_mode", "XYZ")).lower()
        if sorted(mode) != ["x", "y", "z"]:
            mode = RigUtils.limit_order(node.owner).lower()
            if not mode:
                held = node.owner.get(ptk.MaNodes.ORDER) if node.owner is not None else None
                return held if held in ptk.MaMatrix.ORDERS else "xyz"
        if node.joint:  # about its joint's axes: each of the bone's, the joint's it lies along
            turn = self._joint(node.bone)
            mode = "".join("xyz"[int(np.abs(turn["xyz".index(axis), :3]).argmax())] for axis in mode)
        return mode if node.crossed is None else node.crossed.order(mode)

    def _own_angles(self, node: Stated, angles: Optional[Sequence[float]] = None) -> Optional[Any]:
        """The angles *node*'s object or bone holds in its channels (*angles*, its own where
        None), each about the axis of its node it turns: Maya's X, Y, Z, in radians. What
        :meth:`_eulers` spells the node's turn nearest, so its angles are stated as they were
        set: one turn has many spellings, and a matrix holds none. ``None`` where it turns in
        no order (a quaternion), or is no object of its own."""
        held = node.owner
        if held is None or len(held.rotation_mode) != 3:
            return None
        own = np.array(held.rotation_euler if angles is None else angles, "f8")
        if node.joint:  # each of the bone's axes, as its joint has it
            return own @ self._joint(node.bone)[:3, :3]
        return own if node.crossed is None else own @ np.array(node.crossed.turn).T

    @staticmethod
    def _eulers(turn: Any, order: str = "xyz", near: Optional[Any] = None) -> Any:
        """The angles of each of the matrices *turn* (axes as columns) in *order* (Maya's
        spelling: ``yxz`` turns about Y first), each as *near* spells it
        (:meth:`_own_angles`) where that is the same turn, else nearest the last, the first
        the least way from zero (``ptk.MaMatrix.euler_each``)."""
        return ptk.MaMatrix.euler_each(turn.transpose(0, 2, 1), ptk.MaMatrix.ORDERS.index(order), near)

    # ------------------------------------------------------------------ what a node is
    @staticmethod
    def own(held: Any) -> Iterator[Tuple[str, Any]]:
        """``(name, value)`` of each property a person, or a tool, gave *held* that a
        file has a place for (``NodeUtils.given_properties``): never the transfer's own
        marks, each stated as what it says (the node, a joint's axes). A list of numbers
        stays one; any other is its words."""
        given = NodeUtils.given_properties(held.keys())
        for name, value in held.items():
            if name not in given or NodeUtils.locator_says(held, name):
                continue
            listed = getattr(value, "to_list", None)
            value = listed() if listed else value
            if isinstance(value, list) and value and not all(isinstance(v, (int, float)) for v in value):
                value = str(value)
            if isinstance(value, (str, int, float, list)) and value != []:
                yield name, value

    def stated(self, modifier: Any, whole: bool = False) -> bool:
        """Whether the file states what *modifier* does as a node or a value of its own, so
        what its object draws is read without it: an armature's skin and what has the object
        move it too (:meth:`own_move`), a shear its object carries (``Carried``), what bends it
        as Maya does (``Bends``), what draws a NURBS surface of its points (``SurfaceStating``), what
        shows its cage smooth (:meth:`smooth`). *whole*: the last
        alone, for a mesh stated with what deforms it."""
        held = self.smooth(modifier.id_data)
        if held is not None and modifier.name in held.worn or whole:
            return held is not None and modifier.name in held.worn
        return modifier.type == "ARMATURE" or self.moves_own(modifier) or Carried.is_effect(modifier) or self.surfaces.stated(modifier) or self.bends.stated(modifier)

    def smooth(self, obj: Any) -> Optional[Smooth]:
        """What shows the cage of *obj* smooth (``Smooths.of``), read once: it is switched off
        while the cage is read. ``None`` where nothing bends the cage and something stands on
        what is shown of it: the file then holds the smooth mesh, on which that stands as here.
        (On a cage that a skin bends it stands near: a skin of the smooth mesh is another.)"""
        if obj not in self._smooths:
            held = Smooths.of(obj, self._rendered)
            if held is not None and held.how.shown and self._holds_up(obj):
                self._smooths[obj] = None
                bent = any(self.states.on(modifier) and self.stated(modifier) for modifier in obj.modifiers)
                held = held if bent else None
            self._smooths[obj] = held
        return self._smooths[obj]

    def _holds_up(self, obj: Any) -> bool:
        """Whether something of the scene stands on the surface *obj* draws: on a point of it, by
        a constraint, or by a node group that reads its mesh."""
        import bpy

        if self._stood_on is None:
            held = self._stood_on = set()
            for other in bpy.data.objects:
                if other.parent_type in ("VERTEX", "VERTEX_3"):
                    held.add(other.parent)
                for owner in (other, *(other.pose.bones if other.pose else ())):
                    held |= {con.target for con in owner.constraints if con.type == "SHRINKWRAP" or getattr(con, "subtarget", "") and getattr(con.target, "type", "") == "MESH"}
                for modifier in other.modifiers:
                    held |= set() if Instances.is_one(modifier) else set(NodeGroup.surfaces(modifier))
        return obj in self._stood_on

    def moves_own(self, modifier: Any) -> bool:
        """Whether *modifier* is one of the two that have an object move its skinned mesh too."""
        held = self.own_move(modifier.id_data) if modifier.type == "NODES" else None
        return held is not None and modifier.name in held.worn

    @staticmethod
    def rows(held: Any, what: str, width: int, kind: str) -> Any:
        """The property *what* of every one of *held*, *width* numbers each, in one read."""
        rows = np.empty(len(held) * width, kind)
        held.foreach_get(what, rows)
        return rows

    @classmethod
    def moves(cls, mesh: Any) -> Iterator[Tuple[Any, Any, Any]]:
        """``(shape key, the points it moves, by how much)`` of each shape key of *mesh*, or
        of a Curve, whose points are the file's (``Curves.shape``), less what it is told from.
        One that moves none is told by a point that stays, where the mesh has one."""
        held: Dict[str, Any] = {}

        def points(key: Any) -> Any:
            if key.name not in held:
                own = hasattr(mesh, "splines")
                held[key.name] = np.array(Curves.shape(Curves.placed(mesh, Curves.settled(mesh, Curves.key_rows(key)))).points) if own else cls.rows(key.points, "co", 3, "f4").reshape(-1, 3)
            return held[key.name]

        none = len(getattr(mesh, "vertices", "some")) == 0  # whose keys Blender counts points of that are not there
        for key in mesh.shape_keys.key_blocks[1:] if mesh.shape_keys else ():
            if none:
                yield key, np.zeros(0, "i8"), np.zeros((0, 3))
                continue
            moves = points(key).astype("f8") - points(key.relative_key)
            at = np.flatnonzero(moves.any(axis=1))
            at = at if len(at) else np.zeros(1, "i8")
            yield key, at, moves[at]

    @staticmethod
    def masks(obj: Any) -> Dict[str, Tuple[str, Any]]:
        """``{shape key: (the vertex group it is held to, how much of it each point takes)}``
        of each of *obj*'s shape keys that names one of its groups."""
        keys, mesh = obj.data.shape_keys, obj.data
        points = getattr(mesh, "points" if obj.type == "LATTICE" else "vertices", ())  # a curve's are in no group
        out = {key.name: (key.vertex_group, np.zeros(len(points))) for key in keys.key_blocks if obj.vertex_groups.get(key.vertex_group)}
        held = {obj.vertex_groups[name].index: name for name, _shares in out.values()}
        shares = {name: next(rows for group, rows in out.values() if group == name) for name in held.values()}
        for at, vertex in enumerate(points if held else ()):
            for group in vertex.groups:
                if group.group in held:
                    shares[held[group.group]][at] = group.weight
        return {key: (name, shares[name]) for key, (name, _own) in out.items()}

    @staticmethod
    def weights(obj: Any, mesh: Any, arm: Any) -> Dict[str, Tuple[List[int], List[float]]]:
        """``{bone of arm: (the points it moves, how much of each)}``."""
        names = {group.index: group.name for group in obj.vertex_groups if group.name in arm.data.bones}
        held: Dict[str, Tuple[List[int], List[float]]] = {}
        for vertex in mesh.vertices:
            for group in vertex.groups:
                if group.weight and group.group in names:
                    rows = held.setdefault(names[group.group], ([], []))
                    rows[0].append(vertex.index)
                    rows[1].append(group.weight)
        return held

    @staticmethod
    def _influences(obj: Any, arm: Any) -> List[Any]:
        """The bones of *arm* that bind *obj*, in the order of its vertex groups: each a group
        of *obj* names that deforms. A Maya influence is such a group, and an empty one is
        bound with no weight (Blender's own Armature Deform With Empty Groups)."""
        bones = arm.data.bones
        return [bones[group.name] for group in obj.vertex_groups if group.name in bones and bones[group.name].use_deform]

    def volume(self, obj: Any, arm: Any) -> bool:
        """Whether *obj*'s skin to *arm* keeps its volume (dual quaternions)."""
        return any(m.type == "ARMATURE" and self.states.on(m) and m.object == arm and m.use_deform_preserve_volume for m in obj.modifiers)
