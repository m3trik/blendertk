# !/usr/bin/python
# coding=utf-8
"""Utility-node networks in Blender: the RigGraph records a Maya rig's math is
stated in, built from constraints, drivers and helper empties.

Record kinds a stock Blender has no single equivalent for, each built from
primitives whose result is EXACT, not approximate (``transform/matrix``, schema
7.4, is ``_rig_graph_matrices``'):

- ``channel/expr`` (schema 7.2): a Blender driver per plug, in Blender's SIMPLE
  expression subset (no Python, so no script trust): the grammar's ``select``,
  ``**``, ``%`` and ``//`` are rewritten to ``if``/``pow``/``fmod``/``floor``.
- measures: a ``distance`` is a ``LOC_DIFF`` variable; an ``arc_length`` and a
  ``parameter`` are the place along x of an empty that a node group on the curve
  itself stands there (``_rig_graph_paths``).
- ``points/skin`` on a CURVE (schema 15.6): no carrier ships a curve skin (the
  FBX importer lands a curve as an empty), so the curve is rebuilt from the
  record: an empty per CV that an ``ARMATURE`` constraint deforms as the skin
  does (linear or dual quaternion), over a hidden armature posed by each
  influence's ``joint @ bind``; then a BEZIER curve, which a NURBS of degree 3
  or less is span by span, each of its points hooked to a ``COPY_LOCATION``
  stack over the CVs' empties, by the weights that make it that curve.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import ast
import math
import re
from contextlib import contextmanager
from typing import Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.node_utils.properties import Properties
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._rig_graph_settings import SettingPlugs
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shape_weights import ShapeWeights
from blendertk.rig_utils._stand_ins import StandIns
from blendertk.rig_utils._whole_numbers import WholeNumbers


class _RigGraphNetworksInternal:
    """The builders for matrix networks, expressions, measures and curve
    skins. Mixed into the RigGraph builder, whose resolution and tracking
    (``_object``, ``_bone``, ``_anchor``, ``_track``) they use."""

    #: What Maya calls the node that is a constraint of one channel, and any other.
    _KINDS = {("translate",): "pointConstraint", ("rotate",): "orientConstraint", ("scale",): "scaleConstraint"}
    #: What it calls the node of any other record, by its op; of a rivet, by its ``kind``.
    _MADE = {"path": "motionPath", "surface": "geometryConstraint", "follicle": "follicle", "constraint": "pointOnPolyConstraint"}
    #: How a constraint taken in part mixes its turn with its node's own, where that is angle
    #: by angle: 0, by the name Maya's ``pairBlend`` has for it.
    _TURNS = "rotInterpolation"
    #: How a constraint mixes the turns of several, where Maya does so by where its node last stood
    #: (``RigGraphBuilder._PLAYED``): Maya's index of the way, by its name for it.
    _WAY = "interpType"
    #: What marks a node laid on a surface whose place no channel of its own sets in its source
    #: (``RigGraph`` ``walks``): Maya counts such a one from where it last stood.
    _WALKS = "walks"
    #: How much of a constraint its owner's own channels are added to, keyed for several copies
    #: of it (``RigGraphBuilder._take``), as its property is called (:meth:`_own_name`).
    _ADDED = "added"
    #: And one that holds how much of an axis its node takes where that is not as much as of the rest, for
    #: which Maya gives the node no attribute.
    _TAKEN = "taken"
    #: How the property is called that holds the keys of a number in the math that drives a channel
    #: (``<channel>.<role>.keys``, :meth:`_keyed_beside`): the driver's own, no attribute of a person's.
    _BESIDE = "keys"
    #: What a driver that mixes a constraint's angle with its node's own calls how much of the
    #: constraint's it takes (``RigGraphBuilder._turn_apart``).
    SHARE = "share"
    #: The property of a stand that holds the angles Maya spells the turn it holds nearest to.
    NEAREST = "nearest"
    #: How the property of a stand, or of what places a ride, is called that holds the angles its
    #: node rests at, as the node's own channels hold them, where its turn does not tell them.
    RESTS = "rests"
    #: The property of an empty that holds the angles a constraint turns a node by
    #: (``RigGraphBuilder._angle_held``).
    ANGLES = "rotate"
    #: What a driver's expression calls the frame its scene stands at.
    NOW = "frame"
    #: Pieces Blender evaluates a rebuilt curve in, all its spans together: a
    #: chain is laid along them, and where a joint's up vector runs nearly down
    #: the chain what its aim is off turns it ten times as far (a hose's first
    #: joint, 3 degrees at 48).
    CURVE_PIECES = 512
    #: Blender cuts a driver expression longer than this, and says nothing.
    _EXPR_MAX = 255
    _ANGLE_CHANNELS = ("rotate.x", "rotate.y", "rotate.z")
    #: How far a rotation matrix entry may move and still stand: what keys
    #: kept in single precision leave (``ptk.Quaternion.turning_axes``).
    TURN_HELD = 1e-6
    #: The tag (``obj["rig_graph"]``) on each object a build makes for itself, by what it
    #: is: a step of a network, the space a constraint copies, the frame of a joint whose
    #: bone points another way, the twin an object turns on, and what holds the whole of a
    #: constraint its node takes in part (:attr:`MIX`), where a node stands in another's
    #: frame (:attr:`PLACE`), where a node's origin stands (:attr:`HEAD`), what turns for an object
    #: beneath it (:attr:`TURNER`), and what stands on a path for another record to read
    #: (:attr:`RIDER`). The extractor
    #: reads each back as the node it stands for. A bone a control is drawn at (:attr:`DRAWN`)
    #: is read as nothing: no rig reads it. A space whose turn a lone bone's solve starts from
    #: (:attr:`TURN`) is read with that solve.
    HELPER, SPACE, FRAME, TWIN, MIX, DRAWN, PLACE, POINT, HEAD, TURN = "helper", "space", "frame", "twin", "mix", "drawn", "place", "point", "head", "turn"
    #: The empty that stands off a node by its own channels, the numbers of an offset that plays.
    OFFSET = "offset"
    RIDER = "rider"
    TURNER = NodeUtils.TURNER
    #: The tag of what holds the pieces of one driver's math (:meth:`_express`): each a
    #: number of its own, driven, that the driver reads. Read as part of that driver's.
    MATH = "math"
    #: That of the empty whose place is the turn a chain's fold stands a bone at (``IkFold.KIND``).
    FOLD = "fold"
    #: The mark of the empty that holds what drivers play of an object's constraints
    #: (:meth:`_own_stand`), and the property of it that is that object; of a :attr:`HEAD`, the
    #: object, and the bone of it, whose origin it stands at.
    PLUGS, OF, BONE = "plugs", "of", "bone"
    #: Maya axis vector -> Blender TRACK_TO axis enums.
    _TRACK_AXIS: Dict[Tuple[int, int, int], str] = {
        (1, 0, 0): "TRACK_X",
        (0, 1, 0): "TRACK_Y",
        (0, 0, 1): "TRACK_Z",
        (-1, 0, 0): "TRACK_NEGATIVE_X",
        (0, -1, 0): "TRACK_NEGATIVE_Y",
        (0, 0, -1): "TRACK_NEGATIVE_Z",
    }
    #: A transform channel of the graph -> its data path and index on an object.
    _CHANNEL_PATH: Dict[str, Tuple[str, Optional[int]]] = {
        "translate.x": ("location", 0),
        "translate.y": ("location", 1),
        "translate.z": ("location", 2),
        "rotate.x": ("rotation_euler", 0),
        "rotate.y": ("rotation_euler", 1),
        "rotate.z": ("rotation_euler", 2),
        "scale.x": ("scale", 0),
        "scale.y": ("scale", 1),
        "scale.z": ("scale", 2),
    }
    #: A transform channel of the graph -> the driver variable's transform type reading it.
    _TRANSFORM_VAR: Dict[str, str] = {
        "translate.x": "LOC_X",
        "translate.y": "LOC_Y",
        "translate.z": "LOC_Z",
        "rotate.x": "ROT_X",
        "rotate.y": "ROT_Y",
        "rotate.z": "ROT_Z",
        "scale.x": "SCALE_X",
        "scale.y": "SCALE_Y",
        "scale.z": "SCALE_Z",
    }
    #: The copy constraint that holds each kind of channel.
    _COPIES: Dict[str, str] = {"translate": "COPY_LOCATION", "rotate": "COPY_ROTATION", "scale": "COPY_SCALE"}
    _COPIED: Dict[str, str] = {ctype: channel for channel, ctype in _COPIES.items()}

    def _shared_group(self, table: Any) -> Any:
        """The node group *table* (a ``NodeGroup``), and those its nodes are of, held by each
        record that uses it (:meth:`_share`); one the scene came with is its own."""
        import bpy

        before = set(bpy.data.node_groups)
        own = {group.name for group in before if not self._held_elsewhere("node_group", group)}
        try:
            tree = self._alive(self._groups.get(table)) or table.tree()  # looked for once a build: a long one is told by all its nodes
        finally:  # each group made, by a make that raised included, goes with the record
            for group in set(bpy.data.node_groups) - before:
                self._share(group, "node_group")
        self._groups[table] = tree
        for group in table.groups(tree):
            if group.name not in own:
                self._share(group, "node_group")
        return tree

    def _networks_reset(self, rig: Any) -> None:
        self._rig = rig
        self._source = dict(rig.source or {})
        #: What takes the source's world to Blender's: its up axis turned onto +Z and its
        #: unit scaled to the scene's, as the carrier's importer applied at the payload's roots.
        #: A unit the length table does not hold counts as centimeters.
        self._crossing = ptk.SceneCrossing(
            self._source.get("up_axis") or "y", ptk.MathUtils.metres_per_unit(self._source.get("linear_unit", "cm"), 0.01), "z", self.linear_unit()
        )
        self._derived: Dict[str, Any] = {}
        #: What stands for a node while what it rides is built, and what that is turned by past the
        #: source's axes: ``{node id: (stand, turn)}`` (:meth:`RigGraphBuilder._ride_in_part`).
        self._steads: Dict[str, Tuple[Any, Any]] = {}
        #: By a record's id, the object whose node group says where what it moves stands.
        self._hosts: Dict[str, Any] = {}
        #: ``[(an empty, the id of a ride's record)]``: it says whether that rests, read off that
        #: object of the record's (``RigGraphBuilder._tell_rests``).
        self._rests_told: List[Tuple[Any, str]] = []
        #: ``{table: its node group}`` of each this build has used (:meth:`_shared_group`).
        self._groups: Dict[Any, Any] = {}
        #: ``{id of a derived node on a path: the record that says it is}`` (:meth:`_build_path`).
        self._ways: Dict[str, Any] = {}
        #: ``{a curve: ((how long its path's clock is, where it stands), what moves that)}``, as
        #: what follows it by that clock set it (:meth:`_run_by`).
        self._clocks: Dict[str, Tuple[Tuple[float, Any], List[Tuple[str, Any, Any]]]] = {}
        #: ``{(a record, an object, a bone of it, keys): the property there that holds them}``
        #: (:meth:`_keyed_beside`).
        self._beside: Dict[Tuple[Optional[str], Any, str, str], str] = {}
        #: ``{(a record, a curve, what it is of): (the helper, the property there that holds what it
        #: gives)}`` (:meth:`_keys_apart`): one for all the record drives by it.
        self._lifted: Dict[Tuple[Optional[str], str, str], Tuple[Any, str]] = {}
        #: ``{(a curve, how it is said to turn what follows it): whether it does}`` (:meth:`_rolls_so`).
        self._rolls_told: Dict[Tuple[str, str], bool] = {}
        #: ``{a Curve a path runs down: how many steps it was drawn in in Blender}``, as it is
        #: again once the rig is measured (:meth:`RigGraphBuilder.settle`).
        self._drawn_in: Dict[Any, int] = {}
        #: ``{id of a record that has its node follow a path: what the path is called}``.
        self._path_names: Dict[str, str] = {}
        #: ``(id, space, its constants) -> what the build made for it``, each as :meth:`_track`
        #: takes it, the empty first (:meth:`_place_stand`; by what one rides and how,
        #: :meth:`_riding`), and of each empty its angles'
        #: holder first (:meth:`_stood_number`).
        self._place_stands: Dict[Tuple[Any, ...], List[Tuple[str, Any, Any]]] = {}
        self._place_turns: Dict[str, List[Tuple[str, Any, Any]]] = {}
        #: Beside each, the one turned as Maya takes its turn from it (:meth:`_place_told`); the
        #: records that read a part of a place, and those that read it as Maya tells it.
        self._place_splits: Dict[str, List[Tuple[str, Any, Any]]] = {}
        self._parts_read: Set[Any] = set()
        self._parts_split: Set[Any] = set()
        #: Of each node whose angles a constraint gives and a driver reads, the same
        #: (``RigGraphBuilder._angle_held``).
        self._held_angles: Dict[str, List[Tuple[str, Any, Any]]] = {}
        #: ``{an object's name: the empty that stands in the world as it does in its bone}`` (:meth:`_told_in_bone`).
        self._told_there: Dict[str, List[Tuple[str, Any, Any]]] = {}
        #: ``{node id: (what its constraint is built on, what tells an angle of it to a driver)}``
        #: of each whose turn is mixed angle by angle (``RigGraphBuilder._turn_apart``).
        self._mixed_angles: Dict[str, Tuple[Any, Callable[[Any, int], str]]] = {}
        #: ``{plug: (node id, property)}``: what holds a record's own number (:meth:`_homes_of`).
        self._homes: Dict[str, Tuple[str, str]] = {}
        #: ``node id -> kinds of channel`` a record other than a channel's drives (:meth:`_held`), or one
        #: that is beneath what its node holds of its own (``blend``): none by
        #: one that moves its node by its offset parent matrix.
        self._held_kinds: Dict[str, Set[str]] = {}
        for record in rig.records:
            if record.shape == "channel" and "blend" in record.params:  # its own are added to that
                node_id, channel = ptk.RigGraph.split_plug(str(record.target))
                self._held_kinds.setdefault(node_id, set()).add(channel.partition(".")[0])
            beneath = record.shape == "channel" or record.op == "stack" or "offset_parent" in record.writes()  # its node's own channels as set
            for target in () if beneath else record.target_ids():
                self._held_kinds.setdefault(target, set()).update(record.writes(), ("translate",) if target in record.moved_ids() else ())
        self._identity_obj: Optional[Any] = None
        self._unit_obj: Optional[Any] = None  # (:meth:`_unit`)
        self._root_obj: Optional[Any] = None  # (:meth:`_root`)
        self._own_reads: List[Tuple[Any, Tuple[Any, str, int], str]] = []  # (:meth:`_own_space`)
        self._far: Optional[Any] = None  # (:meth:`_far_ready`)
        self._axis_map: Dict[Tuple[Any, str], Dict[str, int]] = {}
        #: ``(armature, bone) -> matrix``, the joint's frame in the own of a bone its chain's solve
        #: aimed (``_orient_chain``).
        self._aimed: Dict[Tuple[Any, str], Any] = {}
        #: ``(armature, bone) -> matrix``, the joint's axes in the bone's own, of
        #: each bone the import pointed at its children and the records leave so;
        #: an object's or a bone's undrawn rotate axis, where its records only read
        #: it whole, keyed by the object or the bone (``_turn_back``).
        self._pointed: Dict[Any, Any] = {}
        #: ``(armature, bone) -> matrix``, where the joint of each bone a solve aimed
        #: rests, in the armature's space (:meth:`_joint_frame`).
        self._joint_rest: Dict[Tuple[Any, str], Any] = {}
        #: ``(armature, bone) -> matrices``, how a twin made for a chain (``_twin_chain``) is posed, which no
        #: update has told Blender of yet: as its bone is (:meth:`_posed`).
        self._twins_pose: Dict[Tuple[Any, str], Tuple[Any, Any]] = {}
        #: ``(armature, twin) -> bone``, the bone whose own channels move and size a twin (``_follow``).
        self._follows: Dict[Tuple[Any, str], str] = {}
        #: The empty that holds how far a chain's goal stands, by the name of the helper where the
        #: chain starts (``_RigGraphFoldsInternal._reach_told``).
        self._reaches: Dict[str, Any] = {}
        #: Top-level objects whose rotation is the source's own (:meth:`_own_rotation`).
        self._owned: List[Any] = []
        #: ``node id -> empty`` holding the plugs of a node that arrived as no
        #: object or bone (:meth:`_stand_in`).
        self._stand_ins: Dict[str, Any] = {}
        #: ``plug -> record`` whose math each driver reading the plug takes in
        #: (:meth:`_feeding`).
        self._feeds: Dict[str, Any] = {}
        #: The record that drives each plug one does, for what its number may come to (:meth:`_weighs_past`).
        self._channel_drives: Dict[str, Any] = {str(record.target): record for record in rig.records if record.shape == "channel" and record.op in ("expr", "linear", "curve")}

    # ------------------------------------------------------------- frames
    def _g(self) -> Any:
        """Blender world = G @ source world (column vectors): :attr:`_crossing`, whole."""
        from mathutils import Matrix

        return Matrix(self._crossing.matrix)

    def _g_turn(self) -> Any:
        """The turn of :meth:`_g` alone, as the swap of axes it is (a quarter turn about
        X spelled by its angle holds a cosine of 4e-8, and every frame made of it)."""
        from mathutils import Matrix

        return Matrix(self._crossing.turn).to_4x4()

    def _g_scale(self) -> float:
        return self._crossing.scale

    def _angle_scale(self) -> float:
        """What an angle of the source's is multiplied by to be radians."""
        return 1.0 if str(self._source.get("angular_unit", "deg")).lower().startswith("rad") else math.radians(1.0)

    def _carried(self, obj: Any, channel: str, node_id: Optional[str] = None) -> Tuple[str, float]:
        """``(channel, factor)``: where a source transform channel of *obj*
        (the node *node_id*) lands in Blender, and what its value is
        multiplied by there. Under another object the carrier left the
        channels in source units (the same channel, 1). A top-level object
        holds the import's frame (:meth:`_g`) in its own channels: a translate
        lands on the axis the frame turns it onto, in meters, and a scale is
        multiplied by the frame's factor. A rotation lands on the axis its node's
        rotate axis turns its own onto, its sign with it, where that is an up axis
        change (:meth:`_turned_through`: one made in Blender, or in a scene up another way).
        Any other mixes with the frame's turn until :meth:`_own_rotation` moves
        the turn out of it, after which each rotation channel is the source's own."""
        if obj is None or RigRoot.above(obj) is not None:
            return channel, 1.0
        kind, _, axis = channel.partition(".")
        crossing = self._crossing
        if kind == "scale":
            return channel, crossing.scale
        through = crossing if kind == "translate" else self._turned_through(obj, node_id) if kind == "rotate" else None
        if kind == "rotate" and through is None:
            self._own_rotation(obj, node_id)
        if through is None or axis not in "xyz":
            return channel, 1.0
        landed, sign = through.axis(axis)
        return f"{kind}.{landed}", sign * crossing.scale if kind == "translate" else sign

    def _turned_through(self, obj: Any, node_id: Optional[str]) -> Optional[ptk.SceneCrossing]:
        """What takes each axis the node of the top-level *obj* turns about to the one *obj*
        does, where that node states an up axis change as its rotate axis
        (``rest.rotate_axis``: a root made in a scene up another way than its file); ``None``
        where it states none. Such a node landed where it stands with no turn of its own
        (``_NodeLanding._stand_up``: with no delta where the change undoes the import's turn,
        as a root made in Blender does in a Y-up file, else with the two), in its node's
        order spelled about the axes the change undone turns each onto. Each angle of the
        node is then one of the object's own, its sign the axis's."""
        from mathutils import Euler, Matrix

        rest = (getattr(self._rig.node(node_id), "rest", None) or {}) if node_id else {}
        if not rest.get("rotate_axis") or len(obj.rotation_mode) != 3:
            return None
        about = Euler([math.radians(float(a)) for a in rest["rotate_axis"]], "XYZ").to_matrix().to_4x4()
        raised = ptk.SceneCrossing()
        for undone in (raised, raised.back):
            if not self._is_identity(Matrix(undone.turn).to_4x4() @ about, self.TURN_HELD):
                continue
            stands = self._g_turn() @ about @ obj.delta_rotation_euler.to_matrix().to_4x4().inverted()
            ordered = undone.order(str(rest.get("rotate_order") or "xyz")).upper()
            return undone if self._is_identity(stands, self.TURN_HELD) and obj.rotation_mode == ordered else None
        return None

    def _own_rotation(self, obj: Any, node_id: Optional[str] = None) -> None:
        """Make a top-level object's rotation channels the source's own (once):
        the import's turn (:meth:`_g`) moves into its delta rotation, which
        Blender composes before them in one order (``delta @ rotation``), and
        its rotation, each key included, becomes what is left, in the source's
        rotate order. A driver then writes a channel as the source states it,
        and one reading it reads the raw channel (an euler variable does). The
        object stands where it stood at every frame, so the edit outlives the
        build: a demoted record leaves it, and :meth:`build` states it.

        The turn left changes which channel moves (a turn about the source's Y
        lands on Blender's Z), so the channels that turn are keyed again and
        the ones that stand lose their curves. It is worked in double precision
        against the delta as Blender keeps it: near a lock, single precision
        spreads the two outer angles into motion of their own
        (``ptk.Quaternion.turning_axes`` holds them)."""
        if any(obj == owned for owned in self._owned):
            return
        turn = self._g().to_3x3().normalized()
        if self._is_identity(turn.to_4x4()) or self._stands_up(obj, turn):
            return
        if obj.rotation_mode in ("QUATERNION", "AXIS_ANGLE"):
            raise ptk.RigRefusal(
                f"{obj.name} is top-level and turns by {obj.rotation_mode}: its "
                "rotation holds the import's turn, so no channel is its own"
            )
        rest = dict(getattr(self._rig.node(node_id), "rest", None) or {}) if node_id else {}
        order = str(rest.get("rotate_order") or obj.rotation_mode).upper()
        was = obj.rotation_mode
        quat = ptk.Quaternion

        def turned(angles: Sequence[float], mode: str) -> List[List[float]]:
            return quat.to_matrix(quat.from_euler(mode.lower(), [math.degrees(a) for a in angles]))

        delta = [float(a) for a in turn.to_euler(order)]  # as Blender keeps it: mathutils is single precision
        undo = [list(row) for row in zip(*turned(delta, order))]  # a turn's inverse is its transpose
        lead = ptk.MathUtils.matrix_product(undo, turned(obj.delta_rotation_euler, was))
        curves = {
            fc.array_index: fc
            for fc in Fcurves.get_fcurves(obj)
            if fc.data_path == "rotation_euler"
        }

        def own(values: Sequence[float], near: Optional[Sequence[float]]) -> Tuple[float, ...]:
            angles = quat.matrix_euler(order.lower(), ptk.MathUtils.matrix_product(lead, turned(values, was)))
            return quat.euler_near(order.lower(), angles, near)  # degrees

        still = own(list(obj.rotation_euler), None)
        near = None
        rewritten = []
        for time in sorted({kp.co[0] for fc in curves.values() for kp in fc.keyframe_points}):
            values = [curves[i].evaluate(time) if i in curves else obj.rotation_euler[i] for i in range(3)]
            near = own(values, near)
            rewritten.append((time, near))
        turning = quat.turning_axes(order.lower(), [still] + [euler for _time, euler in rewritten], self.TURN_HELD)
        template = max(curves.values(), key=lambda fc: len(fc.keyframe_points), default=None)
        made = {index: None for index in turning if index not in curves}
        for index in made:  # a channel the turn left moving, its curve made where it is keyed
            obj.keyframe_insert("rotation_euler", index=index, frame=rewritten[0][0])
            made[index] = next(
                fc for fc in Fcurves.get_fcurves(obj) if fc.data_path == "rotation_euler" and fc.array_index == index
            )
        animation = obj.animation_data
        for index in range(3):
            fc = curves.get(index) or made.get(index)
            if fc is None:
                continue
            if index not in turning:  # it stands: it holds its value, and no curve
                Fcurves.remove_fcurve(animation.action, animation.action_slot, fc)
                continue
            keys = {kp.co[0]: kp for kp in fc.keyframe_points}
            shape = {kp.co[0]: kp for kp in template.keyframe_points} if template is not None else {}
            for time, euler in rewritten:
                value = math.radians(euler[index])
                kp = keys.get(time)
                if kp is None or index in made:
                    kp = kp or fc.keyframe_points.insert(time, value, options={"FAST"})
                    kp.co[1] = value
                    if time in shape:  # a new curve plays between its keys as the landed one did
                        kp.interpolation = shape[time].interpolation
                    kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
                    continue
                shift = value - kp.co[1]
                kp.co[1] = value
                kp.handle_left[1] += shift
                kp.handle_right[1] += shift
            fc.update()
        obj.rotation_mode = order
        obj.delta_rotation_euler = delta
        obj.rotation_euler = [math.radians(a) for a in still]
        self._owned.append(obj)

    @staticmethod
    def _stands_up(obj: Any, turn: Any) -> bool:
        """Whether *obj* holds *turn* in its delta rotation already, as a root of a Maya
        file lands (``_NodeLanding._stand_up``): its rotation channels are the source's own."""
        if obj.rotation_mode == "AXIS_ANGLE":  # whose delta the scene does not give
            return False
        delta = obj.delta_rotation_quaternion if obj.rotation_mode == "QUATERNION" else obj.delta_rotation_euler
        held = delta.to_matrix()
        return all(abs(held[row][column] - turn[row][column]) <= 1e-6 for row in range(3) for column in range(3))

    @staticmethod
    def _row_matrix(values: Sequence[float]) -> Any:
        """A source matrix as 16 row-major floats -> its ROW-convention Matrix."""
        from mathutils import Matrix

        v = [float(x) for x in values]
        return Matrix([v[0:4], v[4:8], v[8:12], v[12:16]])

    @staticmethod
    def _is_identity(matrix: Any, tolerance: float = 1e-9) -> bool:
        return all(
            abs(matrix[i][j] - (1.0 if i == j else 0.0)) <= tolerance
            for i in range(4)
            for j in range(4)
        )

    # ------------------------------------------------------------ helpers
    is_helper = staticmethod(NodeSwitches.is_helper)

    @classmethod
    def stands_anywhere(cls, helper: Any) -> bool:
        """Whether *helper*, one a build made, is right wherever it is put, so that it hangs in nothing:
        one that tells or holds numbers (:attr:`PLACE`, :attr:`MATH`, a fold's: ``IkFold.KIND``), one whose
        own channels are the change of worlds, under what a path in the world gives it
        (:attr:`RIDER`), or a bone far off along one of the world's axes (:meth:`_far_bone`)."""
        return helper.get("rig_graph") in (cls.PLACE, cls.RIDER, cls.MATH, cls.FOLD) or helper.type == "ARMATURE" and cls.FAR_BONE in helper.data.bones

    def _helper(self, name: str, parent: Any = None, kind: str = HELPER) -> Any:
        """An empty holding one step of a built network, of the *kind* its readers know it by; tracked."""
        helper = RigUtils.make_frame(name, parent, kind)
        self._unread.add(helper.name)
        return self._track("object", None, helper)

    def _host(self, name: str, mesh: Any = None) -> Any:
        """The object that wears a tree of the build's own on *mesh*, else on one with no point;
        in no render, tagged, tracked."""
        import bpy

        host = bpy.data.objects.new(name, mesh or bpy.data.meshes.new(name))
        host["rig_graph"], host.hide_render = self.HELPER, True
        RigUtils.lock_place(host)
        RigUtils.helper_collection().objects.link(host)
        self._unread.add(host.name)
        return self._track("object", None, host)

    @staticmethod
    def _alive(made: Any) -> Any:
        """*made*, or None where it is gone (taken back with a record)."""
        if made is None:
            return None
        try:
            made.name
        except ReferenceError:
            return None
        return made

    def _identity(self) -> Any:
        """One empty at the world origin, wherever a rig is put: what hangs a constant ahead
        of a place told in the world. Each record reading it holds it (``_share``)."""
        found = self._alive(self._identity_obj)
        if found is not None:
            return self._share(found)
        self._identity_obj = self._helper("rig_graph.identity", kind=self.PLACE)
        return self._identity_obj

    def _unit(self) -> Any:
        """One empty of the source unit's size, in which a place told in a node's own frame, a
        number of that unit, stands no farther off than the rig is big (:meth:`_stand_copying`)."""
        found = self._alive(self._unit_obj)
        if found is not None:
            return self._share(found)
        self._unit_obj = self._helper("rig_graph.unit", kind=self.PLACE)
        self._unit_obj.scale = (self._g_scale(),) * 3
        return self._unit_obj

    def _own_space(self, held: Any, fc: Any, name: str) -> str:
        """The space the variable *name* of the driver *fc* reads the channels of *held* in, an object
        or a pose bone, as its constraints leave them: its local one. Blender's takes its own turn out of
        an object that hangs in nothing (a car that moves along Z read as still), so of one it is the
        world while the build stands, and its local one once it hangs from the root (:meth:`_hang_read`)."""
        if held != held.id_data or held.parent is not None:
            return "LOCAL_SPACE"
        self._root()
        self._own_reads.append((held, (fc.id_data, fc.data_path, fc.array_index), name))
        return "WORLD_SPACE"

    def _hang_read(self) -> None:
        """Hang each top a variable reads the channels of (:meth:`_own_space`) from the root, and have
        it read them there: what it says is no place in the world, whatever the rig is put under."""
        root = self._alive(self._root_obj)
        for held, (owner, path, index), name in self._own_reads:
            if not (root and self._alive(held) and self._alive(owner) and owner.animation_data):
                continue
            fc = owner.animation_data.drivers.find(path, index=index)
            var = fc.driver.variables.get(name) if fc is not None else None
            if var is not None and var.targets[0].id == held:
                RigRoot.take(held, root)
                var.targets[0].transform_space = "LOCAL_SPACE"
        self._own_reads.clear()

    def _root(self) -> Any:
        """The file's root (:class:`RigRoot`): what a node at the top of its source hangs in, the
        world now, and whatever a person puts it under once it has landed. Each record whose
        node is told in that holds it; the landing hangs the tops from it (``RigRoot.hang``)."""
        import bpy

        found = self._alive(self._root_obj)
        if found is not None:
            return self._share(found)
        self._root_obj = RigRoot.of(bpy.context.collection)  # one a top counts from already
        if self._root_obj is not None:
            return self._root_obj
        self._root_obj = RigRoot.make()
        self._root_obj["rig_graph"] = self.FRAME  # a helper, until a top hangs from it
        RigUtils.lock_place(self._root_obj)
        self._track("object", None, self._root_obj)
        self._unread.add(self._root_obj.name)
        return self._root_obj

    def _feeding(self, rig: Any, record_ids: Sequence[str]) -> Dict[str, Any]:
        """``{plug: record}``: each ``expr`` or ``linear`` record driving a plug of
        a node the graph lists that arrives as no object or bone (a constraint,
        which arrives as the constraints its record builds: its weight through a
        ``reverse``), where every record reading the plug reads it through a
        driver's expression. Its math goes into each of those drivers
        (:meth:`_inlined`), as a Blender rigger writes one, and no object holds
        the plug (:meth:`_stand_in`)."""
        records = [record for record in map(rig.record, record_ids) if record is not None]
        feeds: Dict[str, Any] = {}
        # The way a handle's pole vector points is said where its pole stands, whatever node holds it.
        points = {plug for record in records for path, plug in record.plug_paths() if path.startswith("params.pole_ref.")}
        # How much of a constraint a node takes is the constraint's word, so too.
        shares = {
            self._share_plug(record.target["id"], record.op, channels, self._points_by(record))
            for record in records
            if f"{record.shape}/{record.op}" in ("transform/blend", "transform/aim") and ptk.RigGraph.is_plug(record.params.get("blend"))
            for channels in [record.target.get("channels") or ()]
        }
        # So are how much of an IK its chain takes and how far that is twisted: a word of no node of
        # the graph, or on the first joint of one led by its goal's distance; and whether its
        # pole holds it, which what switches either of two off works out.
        for record in records:
            if record.op == "ik":
                shares |= {plug for path, plug in record.plug_paths() if path == "sources.weight" and rig.node(ptk.RigGraph.split_plug(plug)[0]) is None}
            if f"{record.shape}/{record.op}" == "transform/ik":
                led = self._share_plug(record.target["chain"][0], "aim", ("rotate",)) if "bend" in record.params else None
                shares |= {plug for path, plug in record.plug_paths() if path in ("params.blend", "params.twist") and (rig.node(ptk.RigGraph.split_plug(plug)[0]) is None or plug == led)}
        for record in records:
            if record.shape != "channel" or record.op not in ("expr", "linear"):
                continue
            node_id, channel = ptk.RigGraph.split_plug(record.target)
            if (
                channel in self._CHANNEL_PATH
                or channel == "visibility"
                or rig.node(node_id) is None
                and str(record.target) not in shares
                or node_id in self._nowhere  # a material's: built where the material holds it (:meth:`_past`)
                or str(record.target) not in shares | points
                and (self._own_object(node_id) is not None or self._bone(node_id) is not None)
            ):
                continue
            feeds[str(record.target)] = record
        for record in records:  # a curve reads one variable as it is: the plug keeps its holder
            if f"{record.shape}/{record.op}" not in ("channel/expr", "channel/linear", "transform/blend", "transform/aim", "transform/path", "transform/stack", "idle/stack"):
                read = {s.get("plug") for s in record.sources} | {plug for path, plug in record.plug_paths() if not path.startswith("params.pole_ref.") and not (record.op == "ik" and path.startswith(("params.blend", "params.twist", "sources.weight")))}
                for plug in read & set(feeds):
                    del feeds[plug]
        return feeds

    def _homes_of(self, rig: Any, record_ids: Sequence[str]) -> Dict[str, Tuple[str, str]]:
        """``{plug: (node id, property)}``: each number of a constraint or a motion path that
        the record it arrives as reads by its own plug (a weight a driven key plays, how much of
        it an object takes, the angle of a chain's pole), as one of the node that record moves, a
        chain's the last it turns, called as Maya calls it (:meth:`_own_name`): on its bone, or
        beside its object (:meth:`_own_stand`). Of several that read one, the one it is named for has it.
        A plug of any other node that arrives as no object or bone has a stand-in (:meth:`_stand_in`)."""
        homes: Dict[str, Tuple[str, str]] = {}
        others: Dict[str, Tuple[str, str]] = {}
        records = [record for record in map(rig.record, record_ids) if record is not None]
        called = {record.id: ptk.UsdLayers.spelled(record.name) for record in records if record.name}  # as an id spells it
        for record in records:
            chain = record.target.get("chain") if record.op == "ik" else None
            moved = chain[-1] if chain else record.target.get("id") if record.shape in ("transform", "idle") else None
            if not moved or self._own_object(moved) is None and self._bone(moved) is None:
                continue
            share = None if chain else self._share_plug(moved, record.op, record.target.get("channels") or (), self._points_by(record))
            for path, plug in record.plug_paths():
                node_id, attr = ptk.RigGraph.split_plug(plug)
                if path.startswith("params.blend") and plug == share:
                    homes.setdefault(plug, (moved, attr))  # how much of it the node takes, or of an axis: a word of its own
                over, _slash, leaf = node_id.rpartition("/")
                own = over in (moved, *(chain or ())) or leaf == called.get(record.id) or record.op == "path" and leaf not in called.values()
                if own and node_id != moved and node_id not in self._nowhere and self._own_object(node_id) is None and self._bone(node_id) is None:
                    held = homes if leaf == called.get(record.id) else others
                    held.setdefault(plug, (moved, self._own_name(record, attr, re.sub(r"^.*W(\d+)$", r"w\1", attr))))
        return {**others, **homes}

    def _own_stand(self, node_id: str) -> Any:
        """The empty that holds the numbers :meth:`_homes_of` gives the object *node_id*, which
        the extractor reads as that object's. Beside it, not on it: Blender 5.1 may lose what
        a driver gives a property of an object while another gives one of its channels or
        constraints a value (a race of its threads, measured: 1 frame in 6000 of a weight
        driven on what its constraint moves stood at the frame before; none on an empty of its
        own, on a bone, or where the property is keyed)."""
        stand = self._stand_in(node_id, "")
        stand["rig_graph"], stand[self.OF] = self.PLUGS, self._own_object(node_id)
        return stand

    @classmethod
    def _maya_kind(cls, op: str, channels: Collection[str] = (), by: str = "target") -> str:
        """What Maya calls the node that is a record of *op* setting *channels*: the first of the
        two, where a size is copied beside a place or a turn; an aim's, or a rivet's, *by* what it is
        told apart (:meth:`_points_by`)."""
        if op == "aim":
            return ptk.MaEval.AIMS[by]
        first = tuple(name for name in channels if name != "scale") or tuple(channels)
        return cls._MADE.get(by if op == "rivet" else op) or cls._KINDS.get(first, "parentConstraint")

    @staticmethod
    def _points_by(record: Any) -> str:
        """The role of what an aim, the *record*, points its node by (``ptk.MaEval.AIMS``); of a rivet its kind."""
        if record.op == "rivet":
            return record.params["kind"]
        return next((str(source["role"]) for source in record.sources if source.get("role") in ptk.MaEval.AIMS), "target")

    def _own_name(self, record: Any, *attrs: str) -> str:
        """What a property of the node *record* moves is called that holds a number of the
        constraint itself, the first of *attrs* a Blender name has room for: ``<constraint>.<attr>``,
        by its name, or where the source gave it none, or a longer one than fits, by its kind.
        No name of Maya's holds a dot, so none a person gave is taken for one."""
        names = filter(None, (record.name, self._maya_kind(record.op, record.target.get("channels") or (), self._points_by(record))))
        tried = [f"{name}.{attr}" for name in names for attr in attrs]
        return next((said for said in tried if len(said.encode()) <= SettingPlugs.NAMED), tried[-1])

    def _inlined(self, expr: str, sources: Sequence[Dict[str, Any]], feeds: Optional[Mapping[str, Any]] = None) -> Tuple[str, List[Dict[str, Any]]]:
        """*expr* over *sources*, each plug a record feeds (:meth:`_feeding`, or *feeds*) read
        as that record's math over its own sources; a source two read is one
        variable."""
        feeds = self._feeds if feeds is None else feeds
        sources = [dict(source) for source in sources]
        roles = {source.get("role") for source in sources}

        def plain(source: Dict[str, Any]) -> Dict[str, Any]:
            return {key: value for key, value in source.items() if key != "role"}

        for _depth in range(16):  # a record feeding one that feeds
            read = ptk.RigExpr.names(expr)
            source = next((s for s in sources if s.get("plug") in feeds and s.get("role") in read), None)
            if source is None:
                break
            sources.remove(source)
            feeder = feeds[source["plug"]]
            first = str(feeder.sources[0].get("role") or "a") if feeder.sources else "a"
            if feeder.op == "linear":
                scale, offset = float(feeder.params.get("scale", 1.0)), float(feeder.params.get("offset", 0.0))
                inner = f"{first} * {scale!r} + {offset!r}"
            else:
                inner = str(feeder.params["expr"])
            names: Dict[str, str] = {}
            for given in feeder.sources:
                same = next((s for s in sources if plain(s) == plain(given)), None)
                if same is None:
                    role = f"{source['role']}_{given.get('role') or 'a'}"
                    while role in roles:
                        role += "_"
                    roles.add(role)
                    same = dict(given, role=role)
                    sources.append(same)
                names[str(given.get("role") or "a")] = same["role"]
            inner = ptk.RigExpr.inlined(inner, names)
            expr = ptk.RigExpr.inlined(expr, {source["role"]: f"({inner})"})
        return self._clocked(expr, sources)

    @classmethod
    def _clocked(cls, expr: str, sources: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        """*expr* over *sources* with the frame the scene stands at (``ptk.RigGraph.CLOCK``) as
        a driver says it, by Blender's own word for it (:attr:`NOW`), which no variable may
        take."""
        clocks = {str(source["role"]): cls.NOW for source in sources if source.get("measure") == ptk.RigGraph.CLOCK["measure"]}
        if not clocks:
            return expr, sources
        sources = [source for source in sources if source.get("role") not in clocks]
        roles, other = {source.get("role") for source in sources}, f"{cls.NOW}_"
        while other in roles:
            other += "_"
        names = {**clocks, **({cls.NOW: other} if cls.NOW in roles else {})}
        return ptk.RigExpr.inlined(expr, names), [dict(source, role=names.get(source.get("role"), source.get("role"))) for source in sources]

    def _stand_in(self, node_id: str, channel: str) -> Optional[Any]:
        """The empty holding the plugs of a node the graph lists that arrived
        as no object or bone -- a constraint, which arrives as the constraints
        its record builds -- as properties, so a record driving one of its
        plugs and the record reading it meet there, where no driver's
        expression can take that record's math in (:meth:`_feeding`: a driven
        key reads it). None for a node the graph does not list, for a transform
        channel and for visibility: a node that never arrived has no place of
        its own to move, and nothing to show."""
        if channel in self._CHANNEL_PATH or channel == "visibility" or self._rig.node(node_id) is None:
            return None
        stand = self._alive(self._stand_ins.get(node_id))
        if stand is not None:
            return self._share(stand)  # each record meeting there holds it
        stand = self._helper(f"{self._rig.leaf(node_id)}.plugs")
        self._stand_ins[node_id] = stand
        return stand

    def _ref(self, term: Tuple[str, Any]) -> Tuple[Any, Optional[str]]:
        """``(object, bone)`` a matrix term reads: a helper, or a node id
        (an object, a bone, or a derived node's helper)."""
        kind, value = term
        if kind == "node":
            return value, None
        if isinstance(value, str) and value.startswith("#"):
            helper = self._derived.get(value)
            if helper is None:
                raise ptk.RigRefusal(f"derived node {value!r} was not built")
            return helper, None
        return self._anchor(value)

    def _child_of(self, owner: Any, term: Tuple[str, Any], constant: Any) -> Any:
        target, bone = self._ref(term)
        con = owner.constraints.new("CHILD_OF")
        con.target = target
        if bone:
            con.subtarget = bone
        con.set_inverse_pending = False
        con.inverse_matrix = constant
        return con

    # ------------------------------------------------------- expressions
    def _build_expr(self, record: Any, params: Dict[str, Any]) -> None:
        """``channel/expr``: one driver on the target plug (a switch: one on each flag that
        says it, or on its property, :meth:`_switch_slot`); none where each driver reading the
        plug takes its math in (:meth:`_feeding`)."""
        if str(record.target) in self._feeds:
            return
        past = self._past(str(record.target))
        if past is not None:  # a number of its own: each place that holds it, in its own unit
            for path, index, *unit in past[1]:
                expr = self._in_slider(past[0], path, ptk.RigExpr.in_unit("expr", params, unit)["expr"])
                self._scalar_driver(past[0], path, index, expr, record.sources)
            return
        switch = self._switch_slot(str(record.target))
        if switch is not None:
            for path in switch[1]:
                self._scalar_driver(switch[0], path, None, params["expr"], record.sources)
            return
        owner, path, index, factor, rest = self._driven_at(record)
        expr = params["expr"] if not rest else f"({params['expr']}) {'-' if rest > 0.0 else '+'} {abs(rest)!r}"
        expr = expr if factor == 1.0 else f"({expr}) * {factor!r}"
        self._scalar_driver(owner, path, index, expr, record.sources)
        self._keep_off_none(record, owner, path, index, factor)

    def _switch_node(self, plug: str) -> Optional[Tuple[Any, str]]:
        """``(object, bone name)`` of the node a switch *plug* shows: its own object,
        else the bone it arrived as; ``None`` for a plug
        that is no switch, of a node or of what one draws (``NodeSwitches``)."""
        node_id, channel = self._split(plug)
        if ptk.MaNodes.SHOWN not in (channel, self._drawn_attr(channel)):
            return None
        obj = self._own_object(node_id)
        if obj is not None:
            return obj, ""
        bone = self._bone(node_id)
        if bone is None:
            raise ptk.RigRefusal(f"no object or bone to show or hide for {plug!r}")
        return bone[0], bone[1]

    def _switch_slot(self, plug: str) -> Optional[Tuple[Any, Tuple[str, ...], bool]]:
        """``(the data-block, the paths, whether they say hidden)`` a switch *plug* stands on
        here (``NodeSwitches.slot``); ``None`` for any other, and for the switch of what a node
        draws where that stands on a property of its data, as each attribute of it does."""
        node, drawn = self._switch_node(plug), bool(self._drawn_attr(self._split(plug)[1]))
        slot = NodeSwitches.slot(*node, drawn=drawn) if node is not None else None
        return None if slot is None or drawn and not slot[2] and slot[0] is not node[0] else slot

    def _past(self, plug: str) -> Optional[Tuple[Any, List[Tuple[str, Optional[int], float, float]]]]:
        """``(the data-block, each place in it, with the scale and the offset that make the
        plug's number the place's)`` a plug of a node that stands nowhere is driven at, or a
        light's, a camera's or a mesh's own number (:meth:`_stated`), or an end of a limit
        (:meth:`_limit_place`); ``None`` for any other plug. A
        material's (``ptk.RigNode.MATERIAL``): the places ``MatManifest.held`` gives on its
        node tree, made where its map had none, and what was keyed there of it as it plays
        goes: the driver plays it. What making a place adds to the tree, and the links it cuts,
        are the record's: taken back with it (:meth:`remove`)."""
        from blendertk.mat_utils.mat_manifest import MatManifest

        node_id, channel = self._split(plug)
        name = self._nowhere.get(node_id)
        if name is None:
            return self._stated(plug, node_id, channel) or self._limit_place(plug, node_id, channel)
        mat, places = self._material(name), None
        if mat is not None:
            tree = mat.node_tree
            nodes, links = {node.name for node in tree.nodes}, self._tree_links(tree)
            places = MatManifest.held(mat, channel, self._rig.node(node_id).rest)
            made = tuple(node.name for node in tree.nodes if node.name not in nodes)
            if made:
                self._track("tree_nodes", tree, (made, tuple(links - self._tree_links(tree))))
        if not places:
            raise ptk.RigRefusal(f"a material holds no {plug!r}")
        for path, index, *_unit in places:
            self._unkey(tree, path, index)
        return tree, [(path, None if index < 0 else index, *unit) for path, index, *unit in places]

    def _material(self, name: str) -> Optional[Any]:
        """The material of the shader *name*: what the scene's maker made of it, where it says of
        any; else the one of that name the objects built on wear (Blender numbers a name taken
        already). ``None`` for none."""
        if self._shaders:
            return self._shaders.get(name)
        numbered = re.compile(re.escape(name) + r"\.\d{3,}")
        return self._worn.get(name) or next((held for worn, held in self._worn.items() if numbered.fullmatch(worn)), None)

    def _stated(self, plug: str, node_id: str, channel: str) -> Optional[Tuple[Any, List[Tuple[str, Optional[int], float, float]]]]:
        """Where the plug ``stated.<word>`` of the node *node_id* is driven, as :meth:`_past` says
        it (:meth:`_stated_number`), its keys gone. ``None`` for any other channel."""
        held = self._stated_number(plug, node_id, channel)
        if held is None:
            return None
        holder, path, times = held
        word = channel.partition(".")[2]
        paths = [path] if not word.endswith(f":{ptk.MaDeformNumbers.STATE}") else [at for at, (own, _times) in self.numbers_of(self._own_object(node_id))[holder].items() if own == word]
        for path in paths:  # a node state shows a modifier in the view and in a render, each by itself, and mutes a shape key and its in-betweens
            self._unkey(holder, path, -1)
        return holder, [(path, None, 1.0 / times, 0.0) for path in paths]

    def _stated_number(self, plug: str, node_id: str, channel: str) -> Optional[Tuple[Any, str, float]]:
        """``(the data-block, its property, what its number is times there)`` that is the plug
        ``stated.<word>`` (``ptk.RigNode.STATED``) of the node *node_id*: of the light, the camera
        or the mesh it draws, or of what deforms that (:meth:`numbers_of`). ``None`` for any
        other channel."""
        kind, _dot, word = channel.partition(".")
        if kind != ptk.RigNode.STATED:
            return None
        obj = self._own_object(node_id)
        for holder, numbers in self.numbers_of(obj).items():
            for path, (own, times) in numbers.items():
                if own == word and times:
                    return holder, path, times
        raise ptk.RigRefusal(f"no light, camera or mesh holds {plug!r}")

    def _in_slider(self, holder: Any, path: str, expr: str) -> str:
        """*expr* as the driver of a shape key's value says it, the slider holding it to what
        *expr* does last, a ``clamp`` by two numbers, or to nothing; as it is for any other."""
        if getattr(holder, "id_type", "") != "KEY" or not path.endswith("].value"):
            return expr
        block, held = holder.path_resolve(path.rpartition(".")[0]), ptk.RigExpr.clamped(expr)
        expr, low, high = held if held and -ShapeWeights.MOST <= held[1] < held[2] <= ShapeWeights.MOST else (expr, -ShapeWeights.MOST, ShapeWeights.MOST)
        self._set_slider(block, low, high)
        return expr

    def _set_slider(self, block: Any, low: float, high: float) -> None:
        """Have the slider of the shape key *block* go from *low* to *high*, given back with the record."""
        self._track("attrs", block, {name: getattr(block, name) for name in ("slider_min", "slider_max", "value")})
        ShapeWeights.slide(block, low, high)

    @staticmethod
    def numbers_of(obj: Any) -> Dict[Any, Dict[str, Tuple[str, float]]]:
        """``{a data-block: {a property of it: (its word, what its number is times there)}}`` of
        what *obj* draws: of a light (``LightStatements.stated``) or a camera
        (``CamUtils.stated``) its data, of a mesh the values of its ``Key``, and what mutes them
        (``ShapeWeights.stated``), and *obj* itself, which wears what deforms it
        (``DeformNumbers``; a curve and a lattice too). None of anything else."""
        keys, kind, found = ShapeWeights.of(obj), getattr(obj, "type", ""), {}
        if keys is not None:
            found[keys] = ShapeWeights.stated(keys)
        elif kind == "LIGHT":
            from blendertk.light_utils.light_statements import LightStatements

            found[obj.data] = LightStatements.stated(obj)
        elif kind == "CAMERA":
            from blendertk.cam_utils._cam_utils import CamUtils

            found[obj.data] = CamUtils.stated(obj.data)
        if kind in ("MESH", "CURVE", "LATTICE"):
            found[obj] = DeformNumbers.of(obj)
        return found

    def _unkey(self, tree: Any, path: str, index: int) -> None:
        """Take the keys off a number of *tree*, a node tree or another data-block, given
        back with the record (:meth:`remove`)."""
        keyed = {fc.array_index: fc for fc in Fcurves.get_fcurves(tree) if fc.data_path == path}
        if max(index, 0) in keyed:
            curves = {at: Fcurves.get_key_curves([fc])[0] for at, fc in keyed.items()}
            self._track("curves", tree, (path, curves, tuple(keyed)))
            others = {at: curve for at, curve in curves.items() if at != max(index, 0)}
            if all(len({key.value for key in curve.keys}) < 2 for curve in others.values()):
                others = {}  # they were keyed beside it alone (``Replays.land``)
            self._lay_curves(tree, path, others, tuple(keyed))

    def _drawn(self, node_id: str) -> Any:
        """What holds the attributes of what the node *node_id* draws (``ptk.RigNode.DRAWN``):
        its object's data, or that of the object its bone is drawn by; ``None`` where it
        draws nothing that arrived."""
        obj, bone = self._own_object(node_id), self._bone(node_id)
        return NodeSwitches.data(obj) if obj is not None else NodeSwitches.data(*bone) if bone is not None else None

    @staticmethod
    def _drawn_attr(channel: str) -> str:
        """The attribute the plug *channel* names of what its node draws; ``""`` for any other."""
        kind, _dot, attr = channel.partition(".")
        return attr if kind == ptk.RigNode.DRAWN else ""

    @staticmethod
    def _tree_links(tree: Any) -> Set[Tuple[str, str, str, str]]:
        """Each link of node *tree*, as ``(from node, its output, to node, its input)``
        by name and socket identifier: what stays the same while nodes come and go."""
        return {(ln.from_node.name, ln.from_socket.identifier, ln.to_node.name, ln.to_socket.identifier) for ln in tree.links}

    def _channel_target(self, plug: str) -> Tuple[Any, str, Optional[int], float, float]:
        """``(owner, data path, index, factor, rest)`` a channel plug is driven at,
        the value it holds where it rests (:meth:`_at_rest`, taken off first) and
        what a source value is multiplied by there: an object's
        channel (a top-level one's through the import's frame,
        :meth:`_carried`) or custom property, a pose bone's channel (on the
        axis of the bone its joint's lies along, :meth:`_landed_axis`; on a
        bone a spline chain re-oriented, through its axis map), the property of
        what a node draws (:meth:`_drawn`; its keys, what a rig drives as it
        plays, go: the driver plays it), or the property of a node that arrived
        as neither (:meth:`_stand_in`)."""
        node_id, channel = self._split(plug)
        attr = self._drawn_attr(channel)
        if attr:
            holder = self._drawn(node_id)
            if holder is None:
                holder = self._stand_in(node_id, channel)
            if holder is None:
                raise ptk.RigRefusal(f"{plug}: nothing drawn holds it")
            name, at = self._slot(holder, node_id, channel) or (Properties.named(holder, attr) or attr, None)
            self._ensure_prop(holder, name)
            self._unkey(holder, f'["{name}"]', -1 if at is None else at)
            return holder, f'["{name}"]', at, 1.0, 0.0
        obj, home = self._own_object(node_id), plug in self._homes
        holder = self._own_stand(node_id) if home and obj is not None else None
        factor = 1.0
        if holder is None and obj is not None:
            holder = obj
            if channel in self._CHANNEL_PATH:
                channel, factor = self._carried(obj, channel, node_id)
        if holder is None and obj is None and self._bone(node_id) is None:
            holder = self._stand_in(node_id, channel)
        if holder is not None:
            if channel in self._CHANNEL_PATH:
                path, index = self._CHANNEL_PATH[channel]
                return holder, path, index, factor, 0.0
            slot = self._slot(holder, node_id, channel)
            if slot is not None:
                return holder, f'["{slot[0]}"]', slot[1], 1.0, 0.0
            name = Properties.named(holder, channel) or channel
            self._ensure_prop(holder, name)
            self._hold_own(holder, node_id, channel)
            return holder, f'["{name}"]', None, 1.0, 0.0
        bone = self._bone(node_id)
        if bone is not None and channel not in self._CHANNEL_PATH:  # a property of its own
            pose = bone[0].pose.bones[bone[1]]
            if channel in RigUtils.bends():
                path, index = RigUtils.bends()[channel]
                return bone[0], f'pose.bones["{bone[1]}"].{path}', index, 1.0, 0.0
            slot = self._slot(pose, node_id, channel)
            if slot is not None:
                return bone[0], f'pose.bones["{bone[1]}"]["{slot[0]}"]', slot[1], 1.0, 0.0
            name = Properties.named(pose, channel) or channel
            self._ensure_prop(pose, name)
            self._hold_own(pose, node_id, channel)
            return bone[0], f'pose.bones["{bone[1]}"]["{name}"]', None, 1.0, 0.0
        if bone is None or channel not in self._CHANNEL_PATH:
            raise ptk.RigRefusal(f"no drivable channel for {plug!r}")
        armature, name = bone
        path, index = self._CHANNEL_PATH[channel]
        mapped = self._axis_map.get((armature, name))
        if path == "location":
            ways = self._slides(bone, node_id)
            runs = [at for at in range(3) if abs(ways[at][index]) > self._ALONG]
            if len(runs) != 1:
                raise ptk.RigRefusal(f"{plug}: runs along no one axis of {name}'s location")
            index, factor = runs[0], math.copysign(1.0, ways[runs[0]][index]) * self._bound_over(bone)[index]
        elif mapped is not None:
            if not channel.startswith("scale."):
                raise ptk.RigRefusal(f"{plug}: only scale maps onto a re-oriented bone")
            index = mapped[channel[-1]]
        else:
            index, factor = self._landed_axis(bone, index)
        if path == "rotation_euler":
            self._turn_in_order(node_id, bone)
        elif path == "scale":  # a size has no sign of its axis, and counts from the one it was bound at
            factor = 1.0 / self._bound_at(bone)["xyz".index(channel[-1])]
        return armature, f'pose.bones["{name}"].{path}', index, factor, self._at_rest(node_id, channel, bone)

    def _at_rest(self, node_id: str, channel: str, bone: Tuple[Any, str]) -> float:
        """The value *channel* of node *node_id* holds where its *bone* rests: a bone's
        channels count from its rest. A joint, or a group a joint hangs under, rests where
        it was bound, its move there; a transform's other bone rests where its own
        channels count from (none). Turns and sizes are taken as at none: a joint bound
        turned is a gap of its own."""
        armature, name = bone
        if not channel.startswith("translate."):
            return 0.0
        held = armature.data.bones[name]
        if NodeUtils.is_transform_bone(held) and all(NodeUtils.is_transform_bone(b) for b in held.children_recursive):
            return 0.0
        rest = getattr(self._rig.node(node_id), "rest", None) or {}
        return float((rest.get("translate") or (0.0, 0.0, 0.0))["xyz".index(channel[-1])])

    @staticmethod
    def _bound_at(bone: Tuple[Any, str]) -> Tuple[float, float, float]:
        """The size the node of *bone* was bound at (``NodeUtils.own_bound_size``): its own scale
        is the bone's times this."""
        return NodeUtils.own_bound_size(bone[0].data.bones[bone[1]])

    def _bound_over(self, bone: Tuple[Any, str]) -> Tuple[float, float, float]:
        """The size what *bone* hangs under was bound at (``NodeUtils.bound_size``): a place under
        it is told in its frame, and the bone's location is this times that."""
        above = bone[0].data.bones[bone[1]].parent
        return (1.0, 1.0, 1.0) if above is None else NodeUtils.bound_size(above)

    #: How far off an axis a direction may stand and still run along it: single precision's.
    _ALONG = 1e-5

    #: The plug of a node that says its still frame (``RigNode.rest``).
    STILL = "offset_parent"

    def _still(self, node_id: str) -> Any:
        """The still frame the own channels of the node *node_id* count from in what it hangs in, as
        its source states it (``rest.offset_parent``): the identity for most."""
        from mathutils import Matrix

        node = self._rig.node(node_id)
        rows = (node.rest or {}).get(self.STILL) if node is not None else None
        return Matrix.Identity(4) if rows is None else Matrix([rows[at : at + 4] for at in range(0, 16, 4)]).transposed()

    def _slides(self, bone: Tuple[Any, str], node_id: str) -> Any:
        """How the location of *bone*, which the joint *node_id* landed as, holds that one's
        translate: ``location = this (3x3) @ translate``, but for where it rests. A translate is
        told in the axes of the joint above, by its still frame there (:meth:`_still`), a location
        in the bone's own, or with its Local Location off in those of the bone above
        (``RigUtils.location_axes``)."""
        from mathutils import Matrix

        armature, name = bone
        held, over = armature.data.bones[name], Matrix.Identity(4)
        if held.parent is not None:  # as its landing says it stands; one no record touches is not measured
            above = armature, held.parent.name
            over = self._joints[above][0] if self._landing is not None and above in self._joints else self._joint_frame(*above)
        over = (over @ self._still(node_id)).to_3x3().normalized()
        return RigUtils.location_axes(held).transposed() @ over

    def _landed_axis(self, bone: Tuple[Any, str], axis: int) -> Tuple[int, float]:
        """The axis of *bone* that its joint's axis *axis* lies along, and the
        sign it has there: the joint's own, unless the bone stays pointed
        another way (:attr:`_pointed`)."""
        turn = self._pointed.get(bone)
        if turn is None:
            return axis, 1.0
        along = turn.col[axis]
        index = max(range(3), key=lambda i: abs(along[i]))
        return index, math.copysign(1.0, along[index])

    def _turn_in_order(self, node_id: str, bone: Tuple[Any, str]) -> None:
        """Have *bone* turn about its axes in the order its joint does (as the
        graph states it, else as the bone landed)."""
        pose = bone[0].pose.bones[bone[1]]
        order = self._order_on(node_id, bone)
        if order:
            self._track("attrs", pose, self._channels(pose))
            pose.rotation_mode = order

    def _order_on(self, node_id: str, bone: Tuple[Any, str]) -> str:
        """The order the joint *node_id* turns in, told on the axes of its *bone*; none where
        the graph states none and the bone has one."""
        rest = getattr(self._rig.node(node_id), "rest", None) or {}
        order = rest.get("rotate_order") or ("" if len(bone[0].pose.bones[bone[1]].rotation_mode) == 3 else "xyz")
        return "".join("XYZ"[self._landed_axis(bone, "xyz".index(a))[0]] for a in str(order).lower())

    def _scalar_driver(
        self,
        owner: Any,
        path: str,
        index: Optional[int],
        expr: str,
        sources: Sequence[Dict[str, Any]],
        bind: Optional[Any] = None,
    ) -> Any:
        """A driver on ``owner.<path>[index]`` computing *expr* over
        *sources* (a record's): plugs, distances and arc lengths, each one
        variable in source units, and the frame, a word of Blender's own (:meth:`_clocked`).
        An angle target is driven in radians, and one that holds whole numbers alone, or on
        and off, as Maya takes a fraction there (:class:`WholeNumbers`). Numbers keyed in time
        are a constraint's own keys where they say how strong it is and whether it works, and
        no driver of both (:meth:`_strength_apart`), else properties the driver reads, or what a
        curve gives at the frame (:meth:`_keys_apart`) on a helper of the build's.

        Parameters:
            bind: Called with the driver's F-curve before *expr* is set, to add
                the variables no record source states (a measured turn
                between two of the build's own helpers)."""
        expr, sources = self._averaged(*self._slid(*self._turned_apart(*self._inlined(expr, sources))))
        holder = getattr(owner, "id_data", None) or owner
        if path.endswith((".influence", ".weight")) or path == "influence":
            expr = ptk.RigExpr.unheld(expr)  # Blender keeps either from none to all itself
        read = ptk.RigExpr.names(expr)
        if any(ptk.RigGraph.is_keyed(source.get("weight")) for source in sources if source.get("role") in read):
            at = path if owner == holder else owner.path_from_id(path)
            if at.endswith(".influence") and self._strength_apart(holder, at, expr, [source for source in sources if source.get("role") in read]):
                return None
            expr, sources = self._timed(holder, at, index, expr, sources)
        kind = WholeNumbers.kind(owner, path, index)
        expr, sources, curve = self._keys_apart(owner, expr, sources, not kind and bind is None)
        fc = RigUtils._driver_add(owner, path, index)
        self._drivers.append(holder)
        self._track("driver", holder, fc)
        if bind is not None:
            bind(fc)
        wrap: Dict[str, str] = {}
        used = {n.id for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Name)}
        for source in sources:
            role = source.get("role")
            if role not in used:
                continue
            wrap.update(self._bind_var(fc, role, source))
        if kind:
            read = {var.name: WholeNumbers.read(var) for var in fc.driver.variables}
            held = {name: ptk.RigExpr.counts(wrap.get(name, "{}").format("v"), {"v": what}) for name, what in read.items()}
            expr = WholeNumbers.driven(kind, expr, held)
        angle = path.endswith("rotation_euler")
        self._express(fc, self._said(expr, wrap, angle and curve is None))
        if curve is not None:
            self._land(fc, curve.with_values_mapped(math.radians(1.0)) if angle else curve)
        return fc

    #: Blender takes two keys of a curve that stand no farther apart than this for one.
    KEYS_APART = 0.01

    def _keys_apart(
        self, owner: Any, expr: str, sources: Sequence[Dict[str, Any]], alone: bool
    ) -> Tuple[str, List[Dict[str, Any]], Optional[ptk.KeyCurve]]:
        """*expr* over *sources* for a driver on *owner*, each number a key curve gives in it
        (``keyed``) read off a hidden empty (:attr:`MATH`) that holds it: driven there through
        that curve, as Blender keys a driver, or keyed where the clock is all it goes by.
        Third, where the whole is what one gives, scaled and moved, and *alone* lets it: the
        curve the driver itself goes through, over the expression told."""
        expr, lifted = ptk.RigExpr.lifted(expr)
        if not lifted:
            return expr, list(sources), None
        curves = {str(source["role"]): ptk.KeyCurve.from_dict(source["keys"]) for source in sources if "keys" in source}
        sources, whole, host = [source for source in sources if "keys" not in source], ptk.RigExpr.affine(expr) if alone else None, None
        for name, (keys, over) in lifted.items():
            curve, reads = curves[keys], ptk.RigExpr.affine(over)
            timed = reads is not None and reads[0] == self.NOW and reads[1] > 0.0
            if timed:
                curve = curve.with_times_mapped(1.0 / reads[1], -reads[2] / reads[1])
            else:  # keys closer than Blender keeps apart stand ten times as far, or a hundred
                near, times = min((b.time - a.time for a, b in zip(curve.keys, curve.keys[1:])), default=1.0), 1.0
                # A step to the next key's value jumps a hair after its key (``KeyCurve._with_jumps``).
                jumps = any(key.interpolation == "stepnext" for key in curve.keys)
                while 0.0 < near * times < (10.0 if jumps else 2.0 * self.KEYS_APART):
                    times *= 10.0
                curve, over = (curve, over) if times == 1.0 else (curve.with_times_mapped(times), f"({over}) * {times!r}")
            if whole is not None and whole[0] == name and not timed:
                return over, sources, curve.with_values_mapped(*whole[1:])
            of = ptk.RigExpr.names(over)
            key = (self._current, repr(curve.to_dict()), repr((over, [source for source in sources if source.get("role") in of])))
            at = self._lifted.get(key)
            if at is None or self._alive(at[0]) is None:
                if host is None:
                    host = self._helper(f"{getattr(owner, 'name', 'driver')}.math", kind=self.MATH)
                path, host[name] = f'["{name}"]', 0.0
                at = self._lifted[key] = host, path
                if timed:
                    self._key(host, path, {"keys": curve.to_dict()})
                else:
                    self._land(self._scalar_driver(host, path, None, over, sources), curve)
            sources.append({"at": at, "role": name})
        return expr, sources, None

    @staticmethod
    def _land(fc: Any, curve: ptk.KeyCurve) -> None:
        """Have the driver *fc* give what *curve* makes of the number its expression does."""
        Fcurves.land_key_curve(fc, curve)
        fc.update()

    def _strength_apart(self, holder: Any, path: str, expr: str, sources: Sequence[Dict[str, Any]]) -> bool:
        """Set the constraint of *holder* whose influence is at the data *path* as strong as *expr*
        over *sources* is, by its ``influence`` and its ``mute``, each keyed or driven by what
        is its own: what is all or nothing says whether it works, the rest how strong it is.
        Whether it was: not where *expr* is no such product, or neither is keyed."""
        keyed = {source["role"]: source["weight"] for source in sources if ptk.RigGraph.is_keyed(source.get("weight"))}

        def given(role: str, value: float) -> str:
            return ptk.RigExpr.reduce(ptk.RigExpr.inlined(expr, {role: repr(value)}))

        for role, curve in keyed.items():
            none, whole = given(role, 0.0), given(role, 1.0)
            if ptk.RigGraph.switches(curve) and repr(0.0) in (none, whole):
                strong, works = (whole, role) if none == repr(0.0) else (none, f"1.0 - {role}")
            elif none == repr(0.0) and ptk.RigExpr.reduce(f"({expr}) - {role} * ({whole})") == repr(0.0) and ptk.RigExpr.counts(whole, self._held_as(sources)) == ptk.RigExpr.TRUTH:
                strong, works = role, whole
            else:
                continue
            for name, said in (("influence", strong), ("mute", f"1.0 - ({works})")):
                at, fit = f"{path.rpartition('.')[0]}.{name}", ptk.RigExpr.affine(said)
                if fit is None or fit[0] and fit[0] not in keyed:
                    self._scalar_driver(holder, at, None, said, sources)
                elif fit[0]:
                    self._key(holder, at, {"keys": ptk.KeyCurve.from_dict(keyed[fit[0]]["keys"]).with_values_mapped(*fit[1:]).to_dict()})
                else:
                    setattr(holder.path_resolve(at.rpartition(".")[0]), name, fit[2])
            return True
        return False

    def _held_as(self, sources: Iterable[Mapping[str, Any]]) -> Dict[str, str]:
        """``{role: what the plug it reads holds}`` (:meth:`WholeNumbers.kind`) of each of
        *sources* that reads one."""
        out: Dict[str, str] = {}
        for plug, role in ((source["plug"], source["role"]) for source in sources if "plug" in source):
            if self._switch_slot(plug) is not None:
                out[role] = WholeNumbers.TRUTH
            elif not self._drawn_attr(self._split(plug)[1]):
                try:
                    out[role] = WholeNumbers.kind(*self._channel_target(plug)[:3])
                except ptk.RigRefusal:
                    continue
        return out

    def _timed(self, holder: Any, path: str, index: Optional[int], expr: str, sources: Sequence[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        """*expr* over *sources*, for a driver of the data *path* of *holder*, each number of it keyed
        in time a property's beside what is driven (:meth:`_keyed_beside`), or, of a
        helper, no node of the scene to hold them, read as any key curve is."""
        read = ptk.RigExpr.names(expr)
        keyed = {str(source["role"]): source["weight"]["keys"] for source in sources if source.get("role") in read and ptk.RigGraph.is_keyed(source.get("weight"))}
        if not NodeSwitches.is_helper(holder):
            return expr, [self._keyed_beside(holder, path, index, source) if source.get("role") in keyed else source for source in sources]
        expr = ptk.RigExpr.inlined(expr, {role: f"keyed({role}, {self.NOW})" for role in keyed})
        return expr, [{"role": source["role"], "keys": keyed[source["role"]]} if source.get("role") in keyed else source for source in sources]

    def _keyed_beside(self, holder: Any, path: str, index: Optional[int], source: Dict[str, Any]) -> Dict[str, Any]:
        """*source*, of what drives the data *path* of *holder*, where it is keyed in time as the
        plug that holds its keys: a property of the object or the bone that is driven, one for
        all the record being built drives there by those keys (the copies one constraint is)."""
        if not ptk.RigGraph.is_keyed(source.get("weight")):
            return source
        node = re.match(r'pose\.bones\["(?:[^"\\]|\\.)*"\]', path)
        stem, leaf = node.group() if node else "", re.sub(r"\W+", "_", path.rpartition(".")[2]).strip("_")
        owner, key = holder.path_resolve(stem) if stem else holder, (self._current, holder, stem, repr(source["weight"]["keys"]))
        at = self._beside.get(key)
        if at is None:
            named = f"{leaf}{index or ''}.{source['role']}"
            said = next(name for name in (f"{named}{at}.{self._BESIDE}" for at in ("", *range(2, len(owner.keys()) + 3))) if name not in owner)
            at = self._beside[key] = f'{stem}["{said}"]'
            self._ensure_prop(owner, said)
            self._key(holder, at, source["weight"])
        return {"at": (holder, at), "role": source["role"]}

    #: The angle between two nodes' turns, over the four numbers of each one's quaternion: the graph
    #: has no measure of it, and one node in the other's frame would be sheared by its size.
    TURNED_APART = "2.0 * acos(min(abs({0}w * {1}w + {0}x * {1}x + {0}y * {1}y + {0}z * {1}z), 1.0))"

    @classmethod
    def told_apart(cls, expr: str, sources: Dict[str, Dict[str, Any]]) -> Tuple[str, Dict[str, Dict[str, Any]]]:
        """*expr* over *sources* (``{name: source}``) with each angle between two nodes' turns
        (a source of measure ``turn``: Blender's *Rotational Difference*, ``id`` and ``to``)
        told by the numbers of the two (:attr:`TURNED_APART`), each a ``place`` of its own."""
        apart: Dict[str, str] = {}
        read: Dict[str, Dict[str, Any]] = {}
        for name, source in sources.items():
            if source.get("measure") != "turn":
                read[name] = source
                continue
            ends = [f"{name}_{end}_" for end in ("one", "other")]
            apart[name] = cls.TURNED_APART.format(*ends)
            read.update({f"{end}{axis}": {"measure": "place", "id": source[key], "part": f"q{axis}"} for end, key in zip(ends, ("id", "to")) for axis in "wxyz"})
        return (ptk.RigExpr.inlined(expr, apart) if apart else expr), read

    def _turned_apart(self, expr: str, sources: Sequence[Dict[str, Any]]) -> Tuple[str, Sequence[Dict[str, Any]]]:
        """:meth:`told_apart` back: *expr* over *sources* with each arc cosine of the numbers of
        two quaternions as half of the ``turn`` between the two they are (its ``ends``), where a
        variable reads each off its node as it stands (:meth:`_place_read_off`)."""
        told: Dict[str, Tuple[str, Tuple[str, str]]] = {}  # {role: (part, what it is of)}
        stood: Dict[Tuple[str, str], Tuple[Any, str]] = {}
        numbers = [s for s in sources if s.get("measure") == "place" and str(s.get("part")) in ("qw", "qx", "qy", "qz")]
        for source in numbers if len(numbers) >= 8 else ():
            target, bone, space = self._place_read_off(source) or (None, "", "")
            if space == "WORLD_SPACE":
                stood[target.name_full, bone] = target, bone
                told[str(source.get("role"))] = str(source["part"]), (target.name_full, bone)
        made: Dict[Tuple[Tuple[str, str], Tuple[str, str]], str] = {}

        def terms(node: ast.AST) -> Iterator[ast.AST]:
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                yield from terms(node.left)
                yield from terms(node.right)
            else:
                yield node

        def within(node: ast.AST, called: str) -> List[ast.AST]:
            """What the function *called* is given in *node*; nothing where that is no call of it."""
            return node.args if isinstance(node, ast.Call) and getattr(node.func, "id", "") == called else []

        def ends(node: ast.AST) -> Optional[Tuple[Tuple[str, str], Tuple[str, str]]]:
            """The two whose turns lie *node* apart, twice over."""
            for given in within(node, "acos"):
                bounded = within(given, "min")
                sums = [one for part in bounded for one in within(part, "abs")]
                if len(bounded) != 2 or len(sums) != 1 or not any(isinstance(part, ast.Constant) and part.value == 1 for part in bounded):
                    return None
                pairs = [[told.get(getattr(side, "id", "")) for side in (term.left, term.right)] if isinstance(term, ast.BinOp) and isinstance(term.op, ast.Mult) else [None] for term in terms(sums[0])]
                if any(None in pair or pair[0][0] != pair[1][0] for pair in pairs) or sorted(pair[0][0] for pair in pairs) != ["qw", "qx", "qy", "qz"]:
                    return None
                between = [(one[1], other[1]) for one, other in pairs]
                return between[0] if len({frozenset(pair) for pair in between}) == 1 else None
            return None

        class Read(ast.NodeTransformer):
            def visit_Call(self, node: ast.Call) -> ast.AST:
                pair = ends(node)
                if pair is None:
                    return self.generic_visit(node)
                return ast.parse(f"{made.setdefault(pair, f'turn_{len(made)}')} / 2.0", mode="eval").body

        apart = Read().visit(ast.parse(expr, mode="eval")) if told else None
        if not made:
            return expr, sources
        text = ptk.RigExpr.reduce(ast.unparse(apart))
        read = ptk.RigExpr.names(text)
        turns = [{"measure": "turn", "ends": [stood[one] for one in pair], "role": name} for pair, name in made.items()]
        return text, [*(s for s in sources if str(s.get("role")) in read), *turns]

    def _averaged(self, expr: str, sources: Sequence[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        """*expr* and its *sources* with the one size three of a node's make (``ptk.RigExpr.mean_size``) as
        what Blender tells it by, an *Average Scale*: the source of the first, marked ``mean``."""

        def sized(source: Dict[str, Any]) -> Tuple[str, Any]:
            """``(the axis of a node's size *source* reads, all else it says)``; no axis where it reads none."""
            node_id, channel = self._split(source["plug"]) if isinstance(source.get("plug"), str) and "measure" not in source else ("", "")
            part = str(source.get("part")) if source.get("measure") == "place" else ""
            own = channel.startswith("scale.") and not self._held(node_id, channel) and (self._own_object(node_id) or self._own_bone(node_id)) is not None
            axis = channel[-1] if own else part[1] if part[:1] == "s" else ""
            return axis, (node_id, {key: value for key, value in source.items() if key not in ("role", "part", "plug")})

        out = list(sources)
        for names in ptk.RigExpr.mean_sizes(expr):
            read = [sized(source) for name in names for source in sources if source.get("role") == name]
            if sorted(axis for axis, _of in read) == ["x", "y", "z"] and all(of == read[0][1] for _axis, of in read):
                mean = "_".join(("mean", *names))
                expr = ptk.RigExpr.swapped(expr, ptk.RigExpr.mean_size(*names), mean)
                out.append({**next(source for source in sources if source.get("role") == names[0]), "role": mean, "mean": True})
        return expr, out

    def _slid(self, expr: str, sources: Sequence[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        """*expr* and its *sources* with each sum of a joint's translates that runs along one
        axis of its bone's location (a bone at a slant to what it hangs under) read as that:
        what a ``vectorProduct`` of the translate gives in the other app."""
        slants: Dict[str, Tuple[Tuple[Any, str], int, str]] = {}
        for source in sources:
            node_id, channel = self._split(source["plug"]) if isinstance(source.get("plug"), str) and "measure" not in source else ("", "")
            bone = self._bone(node_id) if channel.startswith("translate.") and self._own_object(node_id) is None and source["plug"] not in self._homes else None
            if bone is not None and not self._held(node_id, channel):
                slants[str(source["role"])] = bone, "xyz".index(channel[-1]), node_id
        if len(slants) < 2:
            return expr, list(sources)
        read: Dict[str, Dict[str, Any]] = {}
        named: Dict[Tuple[Any, int], List[str]] = {}  # {a bone's axis: the names of what it is read for}
        slides, along = self._slides, self._ALONG

        def slide(bone: Tuple[Any, str], by: Mapping[str, float]) -> Optional[str]:
            """What *by*, how much of each translate of *bone* there is, comes to of its location."""
            ways, over = slides(bone, slants[next(iter(by))][2]), self._bound_over(bone)
            parts = [sum(size * ways[at][slants[name][1]] / over[slants[name][1]] for name, size in by.items()) for at in range(3)]
            at = max(range(3), key=lambda i: abs(parts[i]))
            if len(by) < 2 or any(abs(part) > along * abs(parts[at]) for i, part in enumerate(parts) if i != at):
                return None
            rests = [size * self._at_rest(slants[name][2], f"translate.{'xyz'[slants[name][1]]}", bone) for name, size in by.items()]
            rest = sum(rests) if abs(sum(rests)) > along * max(map(abs, rests)) else 0.0
            named.setdefault((bone, at), []).extend(by)
            role = f"slide_{list(named).index((bone, at))}"
            read[role] = {"measure": "slide", "bone": bone, "axis": at}
            size = float(f"{parts[at]:.6g}")  # a round one but for the single precision the ways are held in
            return f"({role} * {size if abs(size - parts[at]) < 3e-7 * abs(size) else parts[at]!r} + {rest!r})"

        class Read(ast.NodeTransformer):
            def visit_BinOp(sum_, node: ast.BinOp) -> ast.AST:  # noqa: N805
                terms, way, first = [], 1.0, node
                while isinstance(first, ast.BinOp) and isinstance(first.op, (ast.Add, ast.Sub)):
                    terms.insert(0, ("+" if isinstance(first.op, ast.Add) else "-", first.right))
                    first = first.left
                if not terms:
                    return sum_.generic_visit(node)
                moved: Dict[Tuple[Any, str], Dict[str, float]] = {}
                left, plus = [], 0.0
                for sign, term in [("+", first), *terms]:
                    way, held = 1.0 if sign == "+" else -1.0, ptk.RigExpr.linear(ast.unparse(term))
                    bones = {slants[name][0] if name in slants else None for name in held[0]} if held else set()
                    if len(bones) != 1 or None in bones:
                        left.append(f"{sign} ({ast.unparse(sum_.visit(term))})")
                        continue
                    plus += way * held[1]
                    by = moved.setdefault(*bones, {})
                    for name, size in held[0].items():
                        by[name] = by.get(name, 0.0) + way * size
                for bone, by in moved.items():
                    left.append(f"+ {slide(bone, by) or ' + '.join(f'{name} * {size!r}' for name, size in by.items())}")
                return ast.parse(f"0 {' '.join(left)} + {plus!r}", mode="eval").body

        text = ast.unparse(Read().visit(ast.parse(expr, mode="eval")))
        if not read:
            return expr, list(sources)
        text, left = ptk.RigExpr.reduce(text), ptk.RigExpr.names(text)
        called: Dict[str, str] = {}
        for role, names in zip(read, named.values()):  # by a name it was read for, where that is read no more
            called[role] = next((name for name in names if name not in left and name not in called.values()), role)
        return ptk.RigExpr.inlined(text, called), [*(s for s in sources if s.get("role") in left), *({**one, "role": called[role]} for role, one in read.items())]

    def _express(self, fc: Any, text: str) -> None:
        """Have the driver of *fc* compute *text* over the variables it has. What is longer
        than Blender takes in one (:attr:`_EXPR_MAX`) is worked out in pieces
        (``ptk.RigExpr.parted``), each a driven number of one hidden empty
        (:attr:`MATH`) that the driver reads, as a rigger chains them."""
        parts: Dict[str, str] = {}
        if len(text) > self._EXPR_MAX:
            text, parts = ptk.RigExpr.parted(text, self._EXPR_MAX)
        variables, said = fc.driver.variables, [(fc, text)]
        if parts:
            host = self._helper(f"{getattr(fc.id_data, 'name', 'driver')}.math", kind=self.MATH)
            for name in parts:
                host[name] = 0.0
            for name, piece in parts.items():
                held = RigUtils._driver_add(host, f'["{name}"]', None)
                self._track("driver", host, held)
                said.insert(-1, (held, piece))
            self._drivers.append(host)
            for held, piece in said:
                for name in ptk.RigExpr.names(piece):
                    if name in parts:
                        RigUtils.add_prop_var(held, name, host, f'["{name}"]')
                    elif held is not fc and name in variables:  # the frame is no variable
                        self._same_var(held.driver.variables.new(), variables[name])
            for var in [var for var in variables if var.name not in ptk.RigExpr.names(text)]:
                variables.remove(var)
        for held, piece in said:
            held.driver.type = "SCRIPTED"
            held.driver.expression = piece
            if getattr(held.driver, "is_simple_expression", True) is False:
                raise ptk.RigRefusal(f"{piece!r} is not a simple expression (it would need script trust)")

    @staticmethod
    def _same_var(var: Any, other: Any) -> None:
        """Have the driver variable *var* read what *other* reads, by its name."""
        var.name, var.type = other.name, other.type
        for slot, held in zip(var.targets, other.targets):
            if var.type == "SINGLE_PROP":
                slot.id_type = held.id_type
            slot.id = held.id
            for said in ("data_path", "bone_target", "transform_type", "transform_space", "rotation_mode"):
                if getattr(slot, said) != getattr(held, said):
                    setattr(slot, said, getattr(held, said))

    @classmethod
    def _said(cls, expr: str, wrap: Dict[str, str], angle: bool) -> str:
        """*expr* as a driver's expression says it (``ptk.RigExpr.to_python``, the words a
        driver runs with no script): each variable read as *wrap* has it read, the value
        given in radians where it drives an *angle*, every factor folded
        (``ptk.RigExpr.through``), as a rigger writes one: of the forms that compute it,
        the one whose numbers take the fewest digits (``radians(spin * -2.5)``,
        ``degrees(a)``, ``a``). A read no factor holds stays as written."""
        reads: Dict[str, Tuple[float, float]] = {}
        for role, template in wrap.items():
            held = ptk.RigExpr.affine(template.format(role))
            if held is None or held[0] != role:
                text = ptk.RigExpr.to_python(expr, wrap)
                return f"radians({text})" if angle else text
            _role, scale, offset = held  # graph = blender * scale + offset
            reads[role] = (1.0 / scale, -offset / scale)
        turned = [role for role, template in wrap.items() if "degrees(" in template]
        forms = []
        for spoken in ((), turned) if turned else ((),):  # a turn read as it is, or in degrees
            kept = {role: tuple(math.degrees(n) for n in read) if role in spoken else read for role, read in reads.items()}
            for radians in (False, True) if angle else (False,):
                text = ptk.RigExpr.through(expr, kept, (math.radians(1.0) if angle and not radians else 1.0, 0.0))
                text = ptk.RigExpr.to_python(text, dict.fromkeys(spoken, "degrees({})"))
                forms.append(f"radians({text})" if radians else text)
        return min(forms, key=cls._digits)  # the first of the roundest: as read, before a wrap

    @staticmethod
    def _digits(expr: str) -> int:
        """How many digits *expr*'s numbers take: the fewer, the rounder it reads."""
        numbers = (n.value for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Constant))
        return sum(len(f"{abs(float(v)):.15g}".replace(".", "").strip("0") or "0") for v in numbers)

    def _bind_var(self, fc: Any, name: str, source: Dict[str, Any]) -> Dict[str, str]:
        """Bind variable *name* to *source*; returns how the expression must
        wrap it to read in source units (``{name: template}``)."""
        measure = source.get("measure")
        if "at" in source:  # a property of the build's own (:meth:`_keyed_beside`, :meth:`_keys_apart`)
            RigUtils.add_prop_var(fc, name, *source["at"], id_type=source["at"][0].id_type)
            return {}
        if measure == ptk.RigGraph.CLOCK["measure"]:
            return {name: self.NOW}
        if measure in ("distance", "turn"):
            var = fc.driver.variables.new()
            var.name, var.type = name, "LOC_DIFF" if measure == "distance" else "ROTATION_DIFF"
            apart = measure == "distance"  # how far they stand apart is told by the two themselves, whichever way either's axes run
            for slot, (target, bone) in zip(var.targets, source.get("ends") or [self._anchor(source[end], position=apart) for end in ("id", "to")]):
                slot.id = target
                if bone:
                    slot.bone_target = bone
                slot.transform_space = "WORLD_SPACE"
            return {name: "({} / %r)" % self._g_scale()} if measure == "distance" else {}
        if measure == "slide":
            (armature, bone), at = source["bone"], source["axis"]
            RigUtils.add_prop_var(fc, name, armature, f'pose.bones["{bone}"].location[{at}]')
            read = self._limits_read(fc, name, armature.pose.bones[bone], "location", at)
            return {name: read} if read != "{}" else {}
        if measure == "place":
            return self._place_var(fc, name, source)
        if measure in ("arc_length", "parameter"):
            var = fc.driver.variables.new()
            var.name, var.type = name, "TRANSFORMS"
            var.targets[0].id, var.targets[0].transform_type, var.targets[0].transform_space = self._along_of(source), "LOC_X", "WORLD_SPACE"
            return {name: "({} / %r)" % self._g_scale()} if measure == "arc_length" and not source.get("space") else {}
        if measure is not None:
            raise ptk.RigRefusal(f"no measure {measure!r}")
        node_id, channel = self._split(source["plug"])
        if (self._current, source["plug"]) in self._inward and self._held(node_id, channel):
            raise ptk.RigRefusal(f"{node_id}: a limit goes by its own {channel}, which a constraint of it sets")
        if source.get("mean"):  # its own three (:meth:`_averaged`), as they are set
            obj, bone = self._own_object(node_id), self._own_bone(node_id)
            RigUtils.add_transform_var(fc, name, bone[0] if bone else obj, "SCALE_AVG", "TRANSFORM_SPACE").targets[0].bone_target = bone[1] if bone else ""
            told = self._bound_at(bone) if bone else [1.0 / self._carried(obj, f"scale.{axis}", node_id)[1] for axis in "xyz"]
            by = round(abs(math.prod(told)) ** (1.0 / 3.0), 9)
            return {} if by == 1.0 else {name: "({} * %r)" % by}
        switch = self._switch_slot(source["plug"])
        if switch is not None:
            owner, paths, hides = switch
            RigUtils.add_prop_var(fc, name, owner, paths[0], id_type=owner.id_type)
            return {name: "(1 - {})"} if hides else {}
        number = self._stated_number(source["plug"], node_id, channel)
        if number is not None:
            holder, path, times = number
            if channel.endswith(f":{ptk.MaDeformNumbers.STATE}"):
                raise ptk.RigRefusal(f"{source['plug']} is held as on or off alone")
            RigUtils.add_prop_var(fc, name, holder, path, id_type=holder.id_type)
            return {} if times == 1.0 else {name: "({} * %r)" % times}
        limit = self._limit_at(source["plug"], node_id, channel)
        if limit is not None:
            return self._setting_var(fc, name, *limit)
        drawn = self._drawn(node_id) if self._drawn_attr(channel) else None
        if drawn is not None:
            RigUtils.add_prop_var(fc, name, drawn, self._number_prop(drawn, node_id, channel), id_type=drawn.id_type)
            return {}
        obj, home = self._own_object(node_id), source["plug"] in self._homes
        holder = self._own_stand(node_id) if home and obj is not None else None
        obj = holder or obj
        if self._drawn_attr(channel):
            obj = holder = self._stand_in(node_id, channel)
        if obj is None and self._bone(node_id) is None:
            obj = holder = self._stand_in(node_id, channel)
        if obj is None:
            bone = self._bone(node_id)
            if bone is None:
                raise ptk.RigRefusal(f"no readable plug {source['plug']!r}")
            if channel not in self._TRANSFORM_VAR:  # a property of its own, on its pose bone
                pose = bone[0].pose.bones[bone[1]]
                path, index = RigUtils.bends().get(channel, ("", None))
                read = f".{path}" + ("" if index is None else f"[{index}]") if path else self._number_prop(pose, node_id, channel)
                RigUtils.add_prop_var(fc, name, bone[0], f'pose.bones["{bone[1]}"]{read}')
                return {}
            path, index = self._CHANNEL_PATH[channel]
            pose = bone[0].pose.bones[bone[1]]
            size = self._bound_at(bone)[index] if path == "scale" else 1.0
            sized = (lambda read: read) if size == 1.0 else (lambda read: f"({read} * {size!r})")
            if path == "location":
                return self._place_read(fc, name, node_id, channel, bone, index, self._at_rest(node_id, channel, bone), self._held(node_id, channel))
            # One that stays pointed along another of its joint's axes is read on that one.
            index, sign = self._landed_axis(bone, index)
            if path == "scale" and bone in self._axis_map:  # so is the size of one its chain's solve aimed
                index = self._axis_map[bone][channel[-1]]
            signed = (lambda read: read) if sign > 0 or path == "scale" else (lambda read: f"-{read}")
            turned = self._turning(node_id, channel[-1]) if path == "rotation_euler" and len(pose.rotation_mode) == 3 else ()
            if turned:
                RigUtils.add_prop_var(fc, name, *self._angle_held(node_id, index, turned))
                return {name: signed("degrees({})")}
            if (
                not self._held(node_id, channel)
                and bone not in self._axis_map
                and (path != "rotation_euler" or len(pose.rotation_mode) == 3)
            ):
                # The channel as it is set, as Maya reads a plug, where the bone's
                # axes are the node's: Blender reads a pose bone's own channel
                # before its parent moves, where its finished pose waits on the
                # parent (a loop where the reader drives it; RIG_GRAPH 15.24).
                read = self._channel_read(fc, name, node_id, channel, pose, path, index)
                read = signed(f"degrees({read})") if channel in self._ANGLE_CHANNELS else sized(read)
                return {name: read} if read != "{}" else {}
            var = fc.driver.variables.new()
            var.name, var.type = name, "TRANSFORMS"
            var.targets[0].id, var.targets[0].bone_target = bone[0], bone[1]
            var.targets[0].transform_type = self._TRANSFORM_VAR[f"{channel[:-1]}{'xyz'[index]}"]
            var.targets[0].transform_space = "LOCAL_SPACE"
            if path == "rotation_euler" and len(pose.rotation_mode) != 3:  # which holds no angles: those of its joint's order
                var.targets[0].rotation_mode = self._order_on(node_id, bone)
            if sign < 0 and channel in self._ANGLE_CHANNELS:
                return {name: "-degrees({})"}
            if size != 1.0:
                return {name: sized("{}")}
        elif channel in self._TRANSFORM_VAR:
            factor, apart, within = 1.0, 0.0, "{}"
            if holder is None:  # its own stand reads in source units
                channel, factor = self._carried(obj, channel, node_id)
            path, index = self._CHANNEL_PATH[channel]
            turn = channel in self._ANGLE_CHANNELS
            turned = self._turning(node_id, self._split(source["plug"])[1][-1]) if turn and holder is None and len(obj.rotation_mode) == 3 else ()
            if turned:
                RigUtils.add_prop_var(fc, name, *self._angle_held(node_id, index, turned))
            elif (turn and obj.rotation_mode not in ("QUATERNION", "AXIS_ANGLE")) or (
                not turn and holder is None and not self._held(node_id, channel)
            ):
                # The channel itself, as Maya reads a plug and a driver made in Blender
                # reads one. An object's transform variable reads its whole matrix: a
                # top-level one's delta rotation in its turn (270 degrees read as -90),
                # the pivot it stands at (its Delta Location, 15.25) in its place.
                within = self._channel_read(fc, name, node_id, self._split(source["plug"])[1], obj, path, index)
            else:
                # Where something else places it: its parent's space, constraints
                # included. Its translate is that place less the pivot it stands at. Of one that
                # hangs on a bone that space is its armature's, however the bone moves.
                there = self._told_in_bone(obj) if obj.parent is not None and obj.parent_type == "BONE" else None
                RigUtils.add_transform_var(fc, name, there or obj, self._TRANSFORM_VAR[channel], self._own_space(obj, fc, name))
                apart = float(obj.delta_location[index]) if path == "location" and there is None else 0.0
            read = "({} - %r)" % apart if abs(apart) > 1e-12 else within
            if turn:
                read = f"degrees({read})"
            if factor != 1.0:
                read = "(%s / %r)" % (read, factor)
            return {name: read} if read != "{}" else {}
        else:
            RigUtils.add_prop_var(fc, name, obj, self._number_prop(obj, node_id, channel))
            return {}
        return {name: "degrees({})"} if channel in self._ANGLE_CHANNELS else {}

    def _place_read(self, fc: Any, name: str, node_id: str, channel: str, bone: Tuple[Any, str], axis: int, rest: float, held: bool) -> Dict[str, str]:
        """Bind variable *name* to the translate *channel* of the joint *node_id*, along *axis*, off the location
        of its *bone* (:meth:`_slides`): the channel as it is set, as Maya reads a plug, or where
        something else places the bone (*held*) as that leaves it. One that runs along no
        one axis of the location is read off each it does."""
        armature, bone_name = bone
        ways, over, parts = self._slides(bone, node_id), self._bound_over(bone)[axis], []
        for at in range(3):
            by = ways[at][axis]
            if abs(by) <= self._ALONG:
                continue
            by = (math.copysign(1.0, by) if abs(abs(by) - 1.0) <= self._ALONG else by) / over
            said, read = f"{name}_{'xyz'[at]}" if parts else name, "{}"
            if held:
                RigUtils.add_transform_var(fc, said, armature, "LOC_" + "XYZ"[at], "LOCAL_SPACE")
                fc.driver.variables[said].targets[0].bone_target = bone_name
            else:
                read = self._channel_read(fc, said, node_id, channel, armature.pose.bones[bone_name], "location", at)
            word = read.format(said) if parts else read
            parts.append(word if by == 1.0 else f"{word} * {by!r}")
        if rest:
            parts.append(repr(rest))
        return {} if parts == ["{}"] else {name: f"({' + '.join(parts)})"}

    @staticmethod
    def _pole_at(pole: Any, bone: Optional[str] = None) -> Any:
        """Where an IK's pole stands in the world: the object *pole*, or its bone *bone*'s
        head."""
        pose = getattr(pole, "pose", None)
        if bone and pose is not None and bone in pose.bones:
            return pole.matrix_world @ pose.bones[bone].head
        return pole.matrix_world.translation.copy()

    @staticmethod
    def _ik_twist(owner: Any, count: int, at: Any, joint: Any) -> float:
        """How far, in degrees, the IK chain of *count* bones (0: to the root) that ends at
        the pose bone *owner* stands its bend off the plane through its pole at *at*,
        turned about the line from the chain's root to its end: Maya's ``twist`` on a
        handle a pole holds (measured: that angle is its twist, to 1e-6), told in what the
        chain hangs in (:meth:`_hung_way`): in the armature, whose uneven size keeps no angle.
        0 where the chain has no bend between its ends. A lone bone's plane is held by an axis
        of its joint's (``MaIk.lone_hinge``), whose axes stand in the bone's own as *joint* (3x3)."""
        from mathutils import Vector

        bones = [owner]
        while bones[-1].parent is not None and (count <= 0 or len(bones) < count):
            bones.append(bones[-1].parent)
        start = bones[-1].head
        axis = owner.tail - start
        reach = axis.length
        if reach < 1e-9:
            return 0.0
        axis = axis / reach

        def off(point: Any) -> Any:
            way = point - start
            return way - axis * axis.dot(way)

        bend = max((off(bone.head) for bone in bones[:-1]), key=lambda way: way.length, default=None)
        if bend is None:
            stands = owner.matrix.to_3x3()
            hinge = stands @ joint @ Vector(ptk.MaIk.lone_hinge(joint[1], ptk.MaIk.LONE))
            bend = axis.cross(hinge) * math.copysign(1.0 / hinge.length, stands.determinant())
            reach = 1.0
        toward = off(owner.id_data.matrix_world.inverted_safe() @ at)
        if bend.length < 1e-6 * reach or toward.length < 1e-9:
            return 0.0
        twist = math.degrees(math.atan2(toward.cross(bend).dot(axis), toward.dot(bend)))
        return 0.0 if abs(twist) < 1e-6 else twist * _RigGraphNetworksInternal._hung_way(bones[-1], world=False)

    @staticmethod
    def _hung_way(bone: Any, world: bool = True, con: Any = None) -> float:
        """Which way a turn goes in what the node of the pose bone *bone* hangs in: -1, the other
        way about, where that stands mirrored in the world, or with no *world* in its armature; or
        in the space the constraint *con* works in, where that has one of its own."""
        over = -1.0 if NodeUtils.mirrored_over(bone.bone) else 1.0
        if bone.parent is not None:
            over *= bone.parent.matrix.determinant()
        if con is not None:
            over *= _RigGraphNetworksInternal._space_way(con)
        return math.copysign(1.0, over * bone.id_data.matrix_world.determinant() if world else over)

    @staticmethod
    def _space_way(con: Any) -> float:
        """-1 where the space of its own that the constraint *con* works in stands mirrored in the
        world, else 1."""
        if con.owner_space != "CUSTOM" or con.space_object is None:
            return 1.0
        way = con.space_object.matrix_world.determinant()
        return math.copysign(1.0, way * con.space_object.pose.bones[con.space_subtarget].matrix.determinant() if con.space_subtarget else way)

    #: A ``place`` measure's part -> the transform a variable reads it by, off what stands
    #: there (:meth:`_place_read_off`). An angle or a quaternion not told by Blender's own pick
    #: is a number an empty holds (:meth:`_stood_number`).
    PLACE_READ: Dict[str, str] = {"t": "LOC_", "s": "SCALE_", "r": "ROT_", "q": "ROT_", "a": "ROT_"}

    def _place_var(self, fc: Any, name: str, source: Dict[str, Any]) -> Dict[str, str]:
        """Bind variable *name* to a ``place`` measure: one part of where node ``id`` stands
        in the frame of ``space``, else in the source's world (RIG_GRAPH_SCHEMA 15.29). An axis
        of its translate in the world, or a number of its matrix, is read off the node itself
        where it is one of Blender's (:meth:`_world_axis`); anything else off an empty that stands there
        (:meth:`_place_stand`), as a rigger reads one node in another's space."""
        part = str(source.get("part") or "")
        if part not in ptk.RigGraph.PLACE_PARTS or source.get("own"):
            raise ptk.RigRefusal(f"a place's {part!r}{' by its own channels' if source.get('own') else ''} is read by no variable")
        plain = self._world_axis(fc, name, source) if part[0] in "tm" and not (source.get("space") or source.get("within")) else None
        if plain is not None:
            return plain
        kind, axis, order = part[0], "AVG" if source.get("mean") else part[1].upper(), str(source.get("order") or "xyz")
        turned = {name: "degrees({})"} if kind in "ra" else {}
        pick = source.get("pick")
        held = self._bone_in_armature(source, spot=kind == "t") if kind in "tm" else None
        if held is not None or kind == "m":
            stand = None if held else self._place_stand(source)
            RigUtils.add_prop_var(fc, name, *(held[0], self._number_path(part, held[1])) if held else (stand, self._number_path(part, among=self._told_among(stand))))
            return {} if source.get("space") else {name: "({} / %r)" % self._g_scale()}
        scaled = {} if source.get("space") else {name: "({} / %r)" % self._g_scale()}
        if kind in "rqh" and not pick or kind == "s" and axis != "AVG" and self._taken_apart():
            RigUtils.add_prop_var(fc, name, *self._stood_number(self._place_stand(source) if kind in "hs" else self._place_told(source), order, part, source.get("half_turns")))
            return turned if kind != "s" else scaled
        at = self._mean_read_off(source) if axis == "AVG" else self._place_read_off(source) if kind != "t" and not self._taken_apart() else None
        if pick == ptk.RigGraph.NEAR and (at is None or self._mode_of(*at[:2]) != order.upper()):
            raise ptk.RigRefusal("a turn told nearest its node's own angles is read off no other")
        if at is None:
            stand = self._place_stand(source) if kind in "ts" else self._place_told(source)
            at = stand, "", self._told_among(stand)
        target, bone, space = at
        slot = RigUtils.add_transform_var(fc, name, target, self.PLACE_READ[kind] + axis, space).targets[0]
        slot.bone_target = bone
        if kind in "rqa":
            slot.rotation_mode = "AUTO" if pick == ptk.RigGraph.NEAR else {"r": order.upper(), "q": "QUATERNION", "a": f"SWING_TWIST_{axis}"}[kind]
            return turned
        return scaled

    @staticmethod
    def _number_path(part: str, bone: str = "", among: str = "WORLD_SPACE") -> str:
        """Where an object's world, its place in what it hangs in (*among*: :meth:`_told_among`), or its
        *bone*'s place in it, holds *part*: a number of a place's matrix (``mxy``), or of where it
        stands (``ty``)."""
        import bpy

        own, axis = "xyz".find(part[-2]), "xyz".index(part[-1])  # (where it stands is the last of the four)
        whole = "matrix_world" if among == "WORLD_SPACE" else "matrix_local"
        return "%s[%d][%d]" % (f'pose.bones["{bpy.utils.escape_identifier(bone)}"].matrix' if bone else whole, own if own >= 0 else 3, axis)

    @staticmethod
    def _told_among(stand: Any) -> str:
        """The space a variable reads what *stand* tells in (:meth:`_stand_copying`)."""
        return "LOCAL_SPACE" if any(held.owner_space == "LOCAL" for held in stand.constraints) else "WORLD_SPACE"

    def _bone_in_armature(self, source: Dict[str, Any], spot: bool = False) -> Optional[Tuple[Any, str]]:
        """``(armature, bone)`` where the ``place`` *source* is a bone's in its own armature, as
        Blender holds it: neither turned from its source's axes, nor told through a constant (of
        the *spot* it stands on alone, no turn of its own says anything)."""
        from mathutils import Matrix

        node_id, space = str(source["id"]), source.get("space")
        bone = self._bone(node_id) if space and self._own_object(node_id) is None and not self._origin_of(node_id) else None
        if bone is None or self._own_object(str(space)) is not bone[0]:
            return None
        frame, within = (self._stated_matrix(source.get(name)) or Matrix.Identity(4) for name in ("frame", "within"))
        turned, stands = (self._frame_of(str(one)) or Matrix.Identity(4) for one in (space, node_id))
        own = stands @ within
        return bone if self._none(Matrix.Translation(own.translation) if spot else own) and self._none(frame @ turned.inverted()) else None

    @staticmethod
    def _mode_of(obj: Any, bone: str) -> str:
        """How *obj* (its *bone*) tells its own turn: an order of angles, or another way."""
        return str((obj.pose.bones[bone] if bone else obj).rotation_mode)

    def _mean_read_off(self, source: Dict[str, Any]) -> Optional[Tuple[Any, str, str]]:
        """:meth:`_place_read_off` for the one size the three of a place make, which no turn between
        changes, nor the way it leans: the node itself, where it is told in the world."""
        from mathutils import Matrix

        turns = [(self._stated_matrix(source.get(name)) or Matrix.Identity(4)).determinant() for name in ("frame", "within")]
        if source.get("space") or abs(turns[0] * turns[1] - 1.0) > 1e-6:
            return self._place_read_off(source)
        target, bone = self._own_bone(str(source["id"])) or self._ref(("world", str(source["id"])))
        return target, bone or "", "WORLD_SPACE"

    def _place_read_off(self, source: Dict[str, Any]) -> Optional[Tuple[Any, str, str]]:
        """``(object, bone, space)`` a variable reads the ``place`` *source* off with nothing
        built: the node itself, in Blender's world or in what it hangs under, where the constants
        the place is told through undo the turns between (:meth:`_place_stand`); ``None`` where
        they do not."""
        from mathutils import Matrix

        node_id, space = str(source["id"]), source.get("space")
        frame, within = (self._stated_matrix(source.get(name)) or Matrix.Identity(4) for name in ("frame", "within"))
        bone, held = self._own_bone(node_id), self._frame_of(node_id)
        if not self._none((within if held is None else held @ within).to_3x3().to_4x4()):  # no part but a place counts from a point
            return None
        if space is None:
            if not self._none(frame @ self._g_turn().transposed()):
                return None
            target, name = bone or self._ref(("world", node_id))
            return target, name or "", "WORLD_SPACE"
        above = self._own_bone(str(space))
        turned = self._frame_of(str(space))
        frame = frame if turned is None else frame @ turned.inverted()
        if bone is not None:
            rest = bone[0].data.bones[bone[1]]
            if above is not None and (above[0] is not bone[0] or rest.parent is None or rest.parent.name != above[1]):
                return None
            if above is None and (rest.parent is not None or self._own_object(str(space)) is not bone[0]):
                return None
            hung = rest.matrix_local if rest.parent is None else rest.parent.matrix_local.inverted() @ rest.matrix_local
            if not rest.use_inherit_rotation:
                return None
            target, name = bone
        else:
            target, name = self._own_object(node_id), ""
            if target is None or above is not None or target.parent is None or target.parent_type != "OBJECT" or target.parent is not self._whole(self._own_object(str(space))) or target is not self._whole(target):
                return None
            hung = target.matrix_parent_inverse
        return (target, name, "LOCAL_SPACE") if self._none((frame @ hung).to_3x3().to_4x4()) else None

    #: What a quaternion's numbers, a shear's and a size's are held under, where an angle's are under its order.
    QUATERNION, SHEAR, SIZE = "quat", "shear", "size"

    def _place_stand(self, source: Dict[str, Any]) -> Any:
        """The empty that stands, in Blender's world, where the ``place`` *source*
        measures: it copies the node's transform told in the frame it is measured in (the
        constraint's *Custom Space*, the node ``space``), over its own, the ``frame`` stated
        after that. Of a place in the source's world, whose turn that is, less the unit's size
        (which the reading takes out), so it stands among what it reads. One for each place,
        which every record reading it holds."""
        from mathutils import Matrix

        node_id, space = str(source["id"]), source.get("space")
        frame, within = (self._stated_matrix(source.get(name)) for name in ("frame", "within"))
        key = (node_id, space, *(tuple(source.get(name) or ()) for name in ("frame", "within")))
        node = self._standing(node_id, within)  # each held by this record too
        beside = self._standing(str(space), frame.inverted()) if space and frame is not None else self._standing(str(space)) if space else None
        over = None if space else (frame or Matrix.Identity(4)) @ self._g_turn().transposed()
        over = None if over is None or self._none(over) else over
        found = self._again(self._place_stands.get(key))
        if found is not None:
            return found
        stand = self._stand_copying(f"{self._rig.leaf(node_id)}.place", node, beside, over)
        self._place_stands[key] = [("object", None, stand), ("constraint", stand, stand.constraints[0])]
        return stand

    def _taken_apart(self) -> bool:
        """Whether the record being built reads a place as Maya takes one apart: only where its
        check found Blender's own parts off (:meth:`RigGraphBuilder.again`), which it may from now on."""
        self._parts_read.add(self._current)
        return self._current in self._parts_split

    def _place_told(self, source: Dict[str, Any]) -> Any:
        """The empty a variable reads the turn of the ``place`` *source* off: the one that stands
        there, or where Blender takes that one's matrix apart another way than Maya (it leans by
        an uneven size, or is mirrored) one beside it that has no size and is turned alone, each
        angle driven by the numbers of the first (``ptk.RigExpr.SPLIT``)."""
        stand = self._place_stand(source)
        if not self._taken_apart():
            return stand
        found = self._again(self._place_splits.get(stand.name))
        if found is not None:
            return found
        told = self._helper(f"{stand.name.rpartition('.place')[0]}.place.parts", kind=self.PLACE)
        told.rotation_mode = "XYZ"
        made = self._place_splits[stand.name] = [("object", None, told)]
        numbers = dict(zip("abcdefghi", (f"m{own}{axis}" for own in "xyz" for axis in "xyz")))
        for index, axis in enumerate("xyz"):
            fc, text = RigUtils._driver_add(told, "rotation_euler", index), ptk.RigExpr.SPLIT[f"r{axis}"]
            for name in sorted(ptk.RigExpr.names(text)):
                RigUtils.add_prop_var(fc, name, stand, self._number_path(numbers[name], among=self._told_among(stand)))
            self._express(fc, text)
            made.append(("driver", told, self._track("driver", told, fc)))
        self._drivers.append(told)
        return told

    def _stand_copying(self, name: str, node: Tuple[Any, Optional[str]], beside: Optional[Tuple[Any, Optional[str]]], over: Any = None) -> Any:
        """The empty *name* that copies *node*, an object or its bone, told in *beside*, or in the
        world, after the constant *over*, by which it hangs on that one's own empty. What it tells
        in *beside* it tells of itself in what it hangs in (:meth:`_unit`, :meth:`_told_among`): its
        world would be the number itself, meters off for as many of the source's units."""
        stand = self._helper(name, parent=self._unit() if beside is not None else self._identity() if over is not None else None, kind=self.PLACE)
        held = self._constrain_to(stand, "COPY_TRANSFORMS", node[0], node[1])
        if beside is not None:
            held.owner_space, held.target_space = "LOCAL", "CUSTOM"
            held.space_object, held.space_subtarget = beside[0], beside[1] or ""
        elif over is not None:
            stand.matrix_parent_inverse = over  # a stored matrix: angles would spell it
            held.mix_mode = "AFTER_FULL"
        return stand

    def _told_in_bone(self, obj: Any) -> Any:
        """The empty that tells where the channels of *obj* say it stands in the bone it hangs on,
        whatever else places it (:meth:`_stand_copying`): no variable reads an object so."""
        from mathutils import Matrix

        counts = RigUtils.rest_under(obj) @ Matrix.Translation(obj.delta_location)
        beside = self._riding(obj.parent, obj.parent_bone, counts)  # held by this record too
        found = self._again(self._told_there.get(obj.name))
        if found is not None:
            return found
        stand = self._stand_copying(f"{obj.name}.told", (obj, None), (beside, None))
        self._told_there[obj.name] = [("object", None, stand), ("constraint", stand, stand.constraints[0])]
        return stand

    def _again(self, made: Optional[List[Tuple[str, Any, Any]]]) -> Any:
        """The first of what an earlier record *made* (an empty, a curve of keys), which the one
        being built holds too, with what moves it and what it hangs in (:meth:`_share`); ``None``
        where there is none, or it went with the last that held it."""
        if not made or not self._held_elsewhere(made[0][0], made[0][2], made[0][1]):
            return None
        for kind, owner, one in made:
            self._share(one, kind, owner)
            above = one.parent if kind == "object" else None
            if above is not None and self._held_elsewhere("object", above):
                self._share(above)
        return made[0][2]

    def _stood_number(self, stand: Any, order: str, part: str, halves: Optional[Dict[str, int]] = None) -> Tuple[Any, str]:
        """``(empty, path)`` of the property that holds *part* of the turn of the empty *stand*
        (:meth:`_place_stand`), an angle in *order* (radians) or a quaternion's number, by the
        source's pick of the two spellings a turn has (``ptk.RigExpr.turn_picked``, *halves* with it; a
        quaternion is the one those angles make in xyz, ``ptk.MaQuaternions``), where a
        variable gives Blender's; or of its shear, which no variable gives, or of its size as
        Maya tells it (``ptk.RigExpr.SPLIT``). An empty of its own holds it: Blender plays no property that
        reads the transform of the object it is on."""
        spelled = {"r": order, "q": self.QUATERNION, "h": self.SHEAR, "s": self.SIZE}[part[0]]
        path, holder = f'["{spelled}.{part}"]', self._again(self._place_turns.get(stand.name))
        if holder is None:
            holder = self._helper(f"{stand.name.rpartition('.place')[0]}.turn", kind=self.PLACE)
            self._place_turns[stand.name] = [("object", None, holder)]
        if path[2:-2] not in holder:
            holder[path[2:-2]] = 0.0
            fc = RigUtils._driver_add(holder, path, None)
            self._drivers.append(holder)
            if part[0] == "r":
                for name, letter in zip("ijk", order.upper()):
                    RigUtils.add_transform_var(fc, name, stand, f"ROT_{letter}", self._told_among(stand)).targets[0].rotation_mode = order.upper()
                text = ptk.RigExpr.turn_picked(order, halves)[order.index(part[1])]
            elif part[0] in "hs":
                for name, number in zip("abcdefghi", (f"m{own}{axis}" for own in "xyz" for axis in "xyz")):
                    RigUtils.add_prop_var(fc, name, stand, self._number_path(number, among=self._told_among(stand)))
                text = ptk.RigExpr.SPLIT[part]
            else:
                for name in "xyz":
                    RigUtils.add_prop_var(fc, name, *self._stood_number(stand, "xyz", f"r{name}", halves))
                made = ptk.MaQuaternions.given("eulerToQuat", f"outputQuat{part[1].upper()}")
                text = ptk.RigExpr.to_python(ptk.RigExpr.reduce(ptk.RigExpr.inlined(made, {f"inputRotate{a.upper()}": a for a in "xyz"})))
            self._express(fc, text)
            self._place_turns[stand.name].append(("driver", holder, self._track("driver", holder, fc)))
        return holder, path

    @staticmethod
    def _stated_matrix(numbers: Optional[Sequence[float]]) -> Any:
        """The 16 *numbers* a record states a constant by (its rows), as Blender's matrix."""
        from mathutils import Matrix

        return Matrix([[float(numbers[column * 4 + row]) for column in range(4)] for row in range(4)]) if numbers else None

    @staticmethod
    def _none(matrix: Any) -> bool:
        """Whether *matrix* moves nothing, but for what single precision leaves."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_graph_matrices import _MatrixTree

        return _MatrixTree.near(matrix, Matrix.Identity(4), _MatrixTree.NOTHING)

    def _standing(self, node_id: str, within: Any = None) -> Tuple[Any, Optional[str]]:
        """``(object, bone)`` standing where the source's matrix of node *node_id* does, after
        the constant *within* its own frame: the bone or the object itself where that undoes
        what stands between the two (:meth:`_frame_of`), else what :meth:`_ref` gives, or an
        empty riding one of them by the constant."""
        held, bone = self._frame_of(node_id), self._own_bone(node_id)
        own = bone or (self._whole(self._own_object(node_id)), None)
        whole = within if held is None else held if within is None else held @ within
        if own[0] is not None and (whole is None or self._none(whole)):
            return own
        if self._origin_of(node_id):  # what :meth:`_ref` gives stands at the point the node turns about
            return self._riding(*own, whole), None
        target, name = self._ref(("world", node_id))
        return (target, name) if within is None or self._none(within) else (self._riding(target, name, within), None)

    def _riding(self, holder: Any, name: Optional[str], held: Any) -> Any:
        """The empty riding *holder*, or its bone *name*, by *held* (:meth:`_rider`): one for
        all the places read there, each record reading one holding it."""
        key = (holder, name, *(number for row in held for number in row))
        rider = self._again(self._place_stands.get(key))
        if rider is None:
            rider = self._rider(holder, name, held)
            self._place_stands[key] = [("object", None, rider)]
        return rider

    def _world_axis(self, fc: Any, name: str, source: Dict[str, Any]) -> Optional[Dict[str, str]]:
        """Bind variable *name* to one axis of where node ``id`` stands in the source's world,
        or to a number of its matrix along one, read through the ``frame`` *source* states.
        Blender's world is the import's frame times the source's (:meth:`_g`), so each axis of
        the place is one of Blender's, signed and sized, plus the frame's move: one World Space
        Transform Channel variable, or the number itself, the rest folded into how it is read.
        ``None`` where it is none: an axis that reads more than one of Blender's, a node Blender
        holds by another point than the source's matrix (``rest.origin``), or one whose own axes
        are not the source's (a bone's)."""
        frame = [float(v) for v in source.get("frame") or ptk.MaMatrix.IDENTITY]
        part = str(source["part"])
        rows, axis = [frame[at : at + 4] for at in range(0, 16, 4)], "xyz".index(part[-1])
        turn, size = self._g_turn(), self._g_scale()
        # placed = source world * frame (rows), the source's world Blender's turned back and sized
        by = [sum(turn[j][i] * rows[i][axis] for i in range(3)) / size for j in range(3)]
        along = [j for j in range(3) if abs(by[j]) > 1e-12]
        if len(along) != 1:
            return None
        node_id = str(source["id"])
        if self._origin_of(node_id):
            return None
        scale, offset = by[along[0]], rows[3][axis]
        if part[0] == "m":
            target, held, offset = self._derived.get(node_id) or self._whole(self._own_object(node_id)), self._frame_of(node_id), 0.0
            if target is None or held is not None and not self._none(held):
                return None
            RigUtils.add_prop_var(fc, name, target, self._number_path(f"{part[:2]}{'xyz'[along[0]]}"))
        else:
            target, bone = (self._derived[node_id], None) if node_id in self._derived else self._anchor(node_id, position=True)
            RigUtils.add_transform_var(fc, name, target, "LOC_" + "XYZ"[along[0]], "WORLD_SPACE")
            if bone:
                fc.driver.variables[name].targets[0].bone_target = bone
        if scale == 1.0 and not offset:
            return {}
        return {name: "({} * %r + %r)" % (scale, offset) if offset else "({} * %r)" % scale}

    def _held(self, node_id: str, channel: str) -> bool:
        """Whether a record other than a channel's drives *channel* of *node_id* (a
        constraint, a solver): it then reads as that leaves it, not as it is set. One
        that only turns a node (an aim, an IK) leaves its place and its size as set."""
        held = self._held_kinds.get(node_id, set())
        return bool(held - {"rotate"}) or (bool(held) and channel.startswith("rotate"))

    def _slot(self, owner: Any, node_id: str, attr: str) -> Optional[Tuple[str, int]]:
        """``(vector, place)`` where *attr*, a slot of a vector the graph names (its
        ``attrs``' ``of`` and ``at``), stands on *owner*: the import keeps a vector whole,
        one property; ``None`` where *attr* is no slot, or *owner* holds no such vector."""
        entry = dict((getattr(self._rig.node(node_id), "attrs", None) or {}).get(attr) or {})
        whole, at = entry.get("of"), entry.get("at")
        whole = Properties.named(owner, whole) if whole else None
        held = owner.get(whole) if whole else None
        if held is None or isinstance(held, str) or not hasattr(held, "__len__") or not 0 <= int(at) < len(held):
            return None
        return str(whole), int(at)

    def _number_prop(self, obj: Any, node_id: str, attr: str) -> str:
        """The data path, on *obj*, of the custom property a driver reads, as a NUMBER: a
        slot of a vector the import kept whole (:meth:`_slot`) is that slot of it; a
        carrier writes an enum as its name (measured on FBX), so it becomes the enum's
        index again, its names its choices."""
        slot = self._slot(obj, node_id, attr)
        if slot is not None:
            return f'["{slot[0]}"][{slot[1]}]'
        said, attr = attr, self._drawn_attr(attr) or attr
        attr = Properties.named(obj, attr) or attr
        node = self._rig.node(node_id)
        entry = dict((getattr(node, "attrs", None) or {}).get(said) or {})
        value = obj.get(attr, entry.get("value", entry.get("default", 0.0)))
        if isinstance(value, str):
            names = entry.get("enum") or {}
            if value not in names:
                raise ptk.RigRefusal(f"{obj.name}[{attr!r}] is {value!r}, not one of {sorted(names)}")
            del obj[attr]
            Properties.give(obj, attr, int(names[value]), {"items": sorted((int(number), word) for word, number in names.items())})
            return f'["{attr}"]'
        self._ensure_prop(obj, attr, float(value))
        self._hold_own(obj, node_id, attr)
        return f'["{attr}"]'

    def _key(self, holder: Any, path: str, value: Mapping[str, Any], index: Optional[int] = None) -> None:
        """Key the data *path* of *holder* (of a vector, the number at *index*) as *value* is
        keyed (``RigGraph.is_keyed``), the keys, tangents and steps the source's own, and have
        it stand as the scene shows it."""
        import bpy

        curve = ptk.KeyCurve.from_dict(value["keys"])
        played = getattr(holder.animation_data, "action", None)
        bag = CoreUtils.bag_of(holder)
        if played != bag.id_data or self._held_elsewhere("action", played):
            self._share(bag.id_data, "action", holder)
        made = bag.fcurves.new(path, index=index or 0)
        made.update_autoflags(holder)  # a whole number rounds between its keys
        self._track("curve", holder, made)  # itself: its path changes with its constraint's name
        Fcurves.land_key_curve(made, curve)
        if not len(made.keyframe_points):
            raise ptk.RigRefusal(f"no key of Blender's says how {path} is keyed")
        owner, _dot, name = path.rpartition(".")
        stands = curve.evaluate(bpy.context.scene.frame_current_final)
        if path.endswith('"]'):
            stem, _bracket, name = path[:-2].rpartition('["')
            (holder.path_resolve(stem) if stem else holder)[bpy.utils.unescape_identifier(name)] = stands
        elif index is not None:
            holder.path_resolve(path)[index] = stands
        else:
            owner = holder.path_resolve(owner) if owner else holder
            setattr(owner, name, bool(stands) if isinstance(getattr(owner, name), bool) else stands)  # a switch takes no number

    def _keyed_weights(self, record: Any, sources: Sequence[Dict[str, Any]]) -> List[Any]:
        """The weights of *sources*, of *record*, each keyed in time as the plug that holds its
        keys: a property of the node it moves, called as Maya calls a weight
        (``<constraint>.<target>W<index>``, :meth:`_own_name`)."""
        weights = []
        for index, source in enumerate(sources):
            weight = source.get("weight", 1.0)
            if ptk.RigGraph.is_keyed(weight):
                plug = self._weight_plug(record, source, index)
                holder, path, _index, _factor, _rest = self._channel_target(plug)
                self._key(holder, path, weight)
                weight = {"plug": plug}
            weights.append(weight)
        return weights

    def _weight_plug(self, record: Any, source: Mapping[str, Any], index: int) -> str:
        """The plug that holds the keys of the weight of *source*, the *index* of *record*'s (:meth:`_keyed_weights`)."""
        leaf = ptk.RigGraph.split_plug(source["id"])[0].rpartition("/")[2]
        return f"{record.target['id']}.{self._own_name(record, f'{leaf}W{index}', f'w{index}')}"

    def _may_let_go(self, target_id: str, weights: Sequence[Any]) -> bool:
        """Whether *weights* (a record's sources') may all be nothing at once: Maya's
        constraint then lets what it drives go to its rest. Keys say where they are, a number
        that it always is; a weight a plug sets may be anywhere. Where every one is a plug's,
        what works them out says whether they are the shares of one whole, which never are:
        their sum (:meth:`_inlined`) is then a number above nothing."""
        plugs = [{"plug": weight["plug"], "role": f"w{index}"} for index, weight in enumerate(weights) if ptk.RigGraph.is_plug(weight)]
        if len(plugs) == len(weights) > 1:
            total = ptk.RigExpr.affine(self._inlined(" + ".join(source["role"] for source in plugs), plugs)[0])
            return total is None or bool(total[0]) or total[2] <= 0.0
        held = [ptk.KeyCurve.from_dict(weight["keys"]) for weight in weights if ptk.RigGraph.is_keyed(weight)]
        fixed = [float(weight) for weight in weights if not isinstance(weight, dict)]
        return bool(plugs or held) and all(weight <= 0 for weight in fixed) and (not held or ptk.RigGraph.reach_none(held))

    def _worked_out(self, target_id: str, weights: Sequence[Any]) -> bool:
        """Whether *weights* are several plugs that math of the rig works out: a constraint's
        own, or one a record feeds (:meth:`_feeding`)."""
        plugs = [weight["plug"] for weight in weights if ptk.RigGraph.is_plug(weight)]
        return len(plugs) == len(weights) > 1 and any(plug in self._feeds or plug.startswith(f"{target_id}/") for plug in plugs)

    def _let_go(self, con: Any, weights: Sequence[Any]) -> None:
        """Have *con*, the first of a constraint's, act wherever any of *weights* (plugs, or a
        number that is none) is above nothing, and leave what it moves at its own channels,
        the rest, where none is."""
        sources = [{"plug": weight["plug"], "role": f"w{index}"} for index, weight in enumerate(weights) if isinstance(weight, dict)]
        self._scalar_driver(con, "influence", None, RigUtils.SWITCH_TAKEN.format(" + ".join(source["role"] for source in sources)), sources)

    @staticmethod
    def _share_plug(node_id: str, op: str, channels: Collection[str], by: str = "target") -> str:
        """The plug that says how much of a constraint (*op*, setting *channels*, *by*: :meth:`_maya_kind`)
        the node *node_id* takes over its own, as Maya calls it (``ptk.MaEval.MIXES``)."""
        mixes = ptk.MaEval.MIXES
        return f"{node_id}.{mixes.get(_RigGraphNetworksInternal._maya_kind(op, channels, by), mixes['parentConstraint'])}"

    def _weight_driver(
        self, con: Any, weights: Sequence[Any], index: int, turn: Optional[Sequence[Any]] = None
    ) -> None:
        """A blend source's driven weight (*weights*, each a number or a plug): its
        constraint's influence is
        ``w_k / (w_0 + ... + w_k)``, the sequential lerp a weighted mean is
        (``ptk.RigExpr.influences``; the first's is whole, never driven).

        Parameters:
            turn: The two spaces, each ``(object, bone)``, of a rotation blend that averages
                (Maya's ``average``: the normalized weighted sum of their
                quaternions). The influence is then the slerp factor that lands
                where that sum does: ``atan2(w1 sin(d/2), w0 + w1 cos(d/2)) / (d/2)``
                for the angle ``d`` between them, which a variable measures.
        """
        names = [f"w{i}" for i in range(index + 1)]
        sources = []
        for i, name in enumerate(names):
            weight = weights[i]
            if isinstance(weight, dict):
                sources.append({"plug": weight["plug"], "role": name})
            else:
                sources.append({"literal": float(weight), "role": name})
        literal = {s["role"]: s["literal"] for s in sources if "literal" in s}
        terms = [repr(literal[n]) if n in literal else n for n in names]
        expr = ptk.RigExpr.influences(terms)[-1]
        bind = None
        if turn is not None:
            first, second = terms
            expr = (
                f"select(d > 1e-6, atan2({second} * sin(d / 2), {first} + {second} * cos(d / 2))"
                f" / (d / 2), {expr})"
            )

            def bind(fc: Any) -> None:
                var = fc.driver.variables.new()
                var.name, var.type = "d", "ROTATION_DIFF"
                for slot, (helper, bone) in zip(var.targets, turn):
                    slot.id, slot.bone_target = helper, bone or ""

        self._scalar_driver(
            con, "influence", None, expr, [s for s in sources if "plug" in s], bind=bind
        )

    # ------------------------------------------------------------ chains
    #: How far off the next joint a bone's tail may stand, in its own lengths, and still
    #: run there: as true as Blender holds a bone, so a chain made there is known for one.
    _STANDS = RigUtils.BONE_NEAR

    def _chain_tails(self, armature: Any, names: Sequence[str], tip: bool, end: Optional[Any]) -> Dict[str, Any]:
        """Where each bone of a chain a solve reaches with is to end, in *armature*'s rest
        space: the next one's head; the last at *end*, or (*tip*) down its joint's own X
        as far as the bone before it runs, and nowhere of its own with neither."""
        rest, tails, length = armature.data.bones, {}, None
        for i, name in enumerate(names):
            head = rest[name].head_local
            if i + 1 < len(names):
                tails[name] = rest[names[i + 1]].head_local.copy()
                length = (tails[name] - head).length
            elif end is not None:
                tails[name] = end.copy()
            elif tip:
                size, down = self._sized_in((armature, name)), self._joint_frame(armature, name).col[0].xyz.normalized()
                tails[name] = head + down * math.copysign(length or rest[name].length, 1.0 if size is None else size[0][0])
        return tails

    def _joint_frame(self, armature: Any, name: str) -> Any:
        """Where the joint of *armature*'s bone *name* rests, in the armature's space (4x4):
        the bone's own rest, turned as arrival pointed it (:attr:`_pointed`), and as it was
        before a solve aimed the bone (``_orient_chain`` keeps it, :attr:`_joint_rest`)."""
        kept = self._joint_rest.get((armature, name))
        if kept is not None:
            return kept
        rest, turn = armature.data.bones[name].matrix_local, self._pointed.get((armature, name))
        return rest @ turn if turn is not None else rest.copy()

    def _runs_whole(self, armature: Any, names: Sequence[str], tip: bool, end: Optional[Any]) -> bool:
        """Whether every bone of the chain runs where its solve wants it already
        (:meth:`_chain_tails`): a chain made in Blender, or one arrival pointed."""
        rest = armature.data.bones
        return all(
            (rest[name].tail_local - tail).length <= self._STANDS * max(rest[name].length, 1e-9)
            for name, tail in self._chain_tails(armature, names, tip, end).items()
        )

    @staticmethod
    def _pose_by(pose: Any, basis: Any, sizes: Iterable[Any]) -> None:
        """Pose the bone *pose* by *basis*, which the pose bones *sizes* alone size: where none does it has no size,
        for what single precision leaves of one reads as a bone whose length plays (``_sized_or_may``)."""
        sized = any(abs(size - 1.0) > 1e-6 for bone in sizes for size in bone.scale)
        pose.matrix_basis = basis
        if not sized:
            pose.scale = (1.0, 1.0, 1.0)

    def _posed(self, armature: Any, name: str) -> Tuple[Any, Any]:
        """``(how the bone *name* stands, how what it hangs from does)`` in the pose, both as they were evaluated
        last: a bone's own channels are what is between the two, and another mode evaluates all of it anew."""
        from mathutils import Matrix

        bone = self._where_now(armature, name).pose.bones[name]
        return bone.matrix.copy(), Matrix() if bone.parent is None else bone.parent.matrix.copy()

    def _orient_chain(self, armature: Any, names: Sequence[str], tip: bool = True, end: Optional[Any] = None) -> Dict[str, Any]:
        """Point each bone of a chain at the next one's head -- Blender's
        spline IK lays bones head to tail along the curve, and its IK puts a
        bone's tail on the goal, while the carrier lands each joint's own axes
        -- keeping each bone's Z (its roll) and its posed frame; one whose X ran
        down the chain turns its Z over, as arrival points such a joint
        (``_NodeLanding.JOINT_TURN``), so it returns as the joint it was. A bone whose
        source X ran down the chain then has Blender Y there: its scale
        channels are remapped (``_axis_map``), its own keys, locks and limits with
        them, and its joint's own frame is kept (:attr:`_aimed`), which the records reading the
        bone read: a constraint holding a node on the turned bone turned that node
        with it (a hose's skin joints, each 90 degrees about the hose). A bone that
        already runs to the next one is left as it stands: a chain made in Blender is
        one, and comes back as it was. Returns the turn each bone stands off how it stood,
        in the axes it had; none where it aimed none anew.

        Parameters:
            tip: Turn the last bone too (along the one before it). False leaves
                it as it arrived: an IK's end joint, which the solve places.
            end: Where the chain ends, in the armature's rest space, where no joint
                stands there (:meth:`_chain_end`): the last bone's tail goes to it.
        """
        from mathutils import Matrix, Vector

        rest = armature.data.bones
        tails = self._chain_tails(armature, names, tip, end)
        aimed = {
            name
            for name, tail in tails.items()
            if (rest[name].tail_local - tail).length > self._STANDS * max(rest[name].length, 1e-9)
        }
        if not aimed:
            return {}  # each runs there already: the chain as it stands (:meth:`_runs_whole`)
        for name in aimed:
            self._joint_rest.setdefault((armature, name), self._joint_frame(armature, name))
        posed = {n: self._twins_pose.pop((armature, n), None) or self._posed(armature, n) for n in names}
        before = {n: rest[n].matrix_local.copy() for n in names}
        ends = {n: Matrix.Translation((0.0, rest[n].length, 0.0)) for n in aimed}
        # those whose location runs along the axes of a bone the aim turns, not their own
        slid = {bone.name: bone.parent.name for bone in rest if not bone.use_local_location and bone.parent is not None and bone.parent.name in aimed}
        with RigUtils._active_mode(armature, "EDIT"):
            edit = armature.data.edit_bones
            # every bone, the one left as it was too: its connection changes
            self._track("orient", armature, [(name, edit[name].matrix.copy(), edit[name].length, edit[name].use_connect) for name in names])
            for name in names:
                bone = edit[name]
                if name not in aimed:
                    continue
                tail, roll_axis = tails[name], bone.z_axis.copy()
                if bone.x_axis.dot((tail - bone.head).normalized()) > 0.999:
                    roll_axis = -roll_axis  # its X ran down the chain: as arrival points that joint
                bone.tail = tail
                bone.align_roll(roll_axis)
            for parent, child in zip(names, names[1:]):
                if parent in aimed and edit[child].parent == edit[parent]:
                    edit[child].use_connect = True
        # one left as it was turns by nothing: the product says what single precision leaves of it
        turns = {name: before[name].inverted() @ rest[name].matrix_local if name in aimed else Matrix.Identity(4) for name in names}
        for obj in armature.children:  # what rides a bone hangs at its tail, on its axes: it stays where it rode
            name = RigUtils.hangs_on(obj)[1]
            if name in aimed:
                was = obj.matrix_parent_inverse.copy()
                self._track("attrs", obj, {"matrix_parent_inverse": was})
                obj.matrix_parent_inverse = (turns[name] @ Matrix.Translation((0.0, rest[name].length, 0.0))).inverted() @ ends[name] @ was
        for con, inverse in StandIns.turned(armature, {name: turns[name] for name in aimed}):
            self._track("attrs", con, {"inverse_matrix": con.inverse_matrix.copy()})
            con.inverse_matrix = inverse
        moves: Dict[str, List[Tuple[int, float]]] = {}
        # Each bone's new pose from its parent's NEW pose, passed in: setting
        # ``PoseBone.matrix`` reads the parent's evaluated pose, which took a
        # whole-scene update per bone (2.7 s a chain on a production module).
        wanted: Dict[str, Any] = {}
        for name in names:
            turn = turns[name]
            wanted[name] = posed[name][0] @ turn
            bone = armature.data.bones[name]
            parent = bone.parent
            size = RigUtils.size_taken(armature.pose.bones[name])  # which is no part of its own
            basis = bone.convert_local_to_pose(
                wanted[name] if size is None else wanted[name] @ size.inverted(),
                bone.matrix_local,
                parent_matrix=wanted[parent.name] if parent is not None and parent.name in wanted else posed[name][1],
                parent_matrix_local=parent.matrix_local if parent else Matrix(),
                invert=True,
            )
            if name in aimed or name in slid:  # the others keep their channels as they were set
                self._track("attrs", armature.pose.bones[name], self._channels(armature.pose.bones[name]))
                self._pose_by(armature.pose.bones[name], basis, (armature.pose.bones[name],))
            axes = [turn.col[k].xyz for k in range(3)]
            if (
                axes[1].dot(Vector((1, 0, 0))) > 0.999
                and abs(axes[0].dot(Vector((0, 1, 0)))) > 0.999
            ):
                self._axis_map[(armature, name)] = {"x": 1, "y": 0, "z": 2}
                moves[name] = [
                    (old, 1.0 if axes[new][old] > 0.0 else -1.0)
                    for new, old in enumerate((1, 0, 2))
                ]
            if not self._is_identity(turn, 1e-6):
                # The joint's frame in the aimed bone's own, off the two rests (the pose is
                # the same turn on from each) and as the swap of axes it is where it is
                # one: a product of where the two stood in the pose carried the posed
                # chain's error into every record that reads the joint.
                held = turn.inverted_safe()
                swap = ptk.RigLanding.exact([list(row) for row in held.to_3x3()])
                if swap is not None:
                    held = Matrix.Translation(held.translation) @ Matrix(swap).to_4x4()
                if held.translation.length <= self._STANDS * max(bone.length, 1e-9):
                    held.translation = (0.0, 0.0, 0.0)  # an aim moves no head: the product's error
                size = self._sized_in((armature, name))
                self._track("spelled", self._aimed, ((armature, name), self._aimed.get((armature, name))))
                self._aimed[(armature, name)] = held if size is None else held @ size
        # a location by the turn of what it runs along, a size by its own bone's
        places = {name: move for name, move in moves.items() if rest[name].use_local_location}
        for name, above in slid.items():
            if above in moves:
                places[name] = moves[above]
                if name not in names:
                    self._slide_over(armature, name, [[sign if at == old else 0.0 for at in range(3)] for old, sign in moves[above]], keys=False)
            else:
                self._slide_over(armature, name, (before[above].inverted() @ rest[above].matrix_local).to_3x3().transposed(), posed=name not in names)
        # 0 and 1 change places: the inverse takes their signs crosswise
        places_back, moves_back = ({n: [(1, m[1][1]), (0, m[0][1]), m[2]] for n, m in of.items()} for of in (places, moves))
        for path, relabeled, back in (("location", places, places_back), ("scale", moves, moves_back)):
            if relabeled:
                self._relabel_keys(armature, relabeled, (path,))
                self._track("keys", armature, (back, (path,)))
        for name in {**moves, **places}:
            limits = self._swap_held(armature.pose.bones[name], moves.get(name), places.get(name))
            self._track("held", armature.pose.bones[name], (moves_back.get(name), places_back.get(name), limits))
        self._evaluate(armature, *armature.children)
        return turns

    def _slide_own(self, bone: Tuple[Any, str]) -> None:
        """Have the location of *bone* run along its own rest, for what turns and moves it as
        one matrix in its own space."""
        armature, name = bone
        held = armature.data.bones[name]
        if held.use_local_location:
            return
        turn = held.matrix_local.to_3x3().normalized().transposed()
        if held.parent is not None:
            turn = turn @ held.parent.matrix_local.to_3x3().normalized()
        self._slide_over(armature, name, turn)
        self._track("attrs", held, {"use_local_location": False})
        held.use_local_location = True

    def _slide_over(self, armature: Any, name: str, turn: Any, posed: bool = True, keys: bool = True) -> None:
        """Have the location of *armature*'s bone *name* told in axes turned from those it was
        told in: each new channel a sum of the old, by the rows of *turn* (3x3). *posed*: as
        it stands; *keys*: as it plays, a sum of curves at the keys of them all."""
        pose = armature.pose.bones[name]
        was = tuple(pose.location)
        if posed:
            self._track("attrs", pose, {"location": was})
            pose.location = [sum(row[at] * was[at] for at in range(3)) for row in turn]
        path = f'pose.bones["{name}"].location'
        curves = {fc.array_index: fc for fc in Fcurves.get_fcurves(armature) if fc.data_path == path} if keys else {}
        if not curves:
            return
        held = {at: Fcurves.get_key_curves([fc])[0] for at, fc in curves.items() if len(fc.keyframe_points)}
        self._track("curves", armature, (path, held))
        times = sorted({t for curve in held.values() for t in curve.times()})
        frames = sorted({*times, *map(float, range(math.ceil(times[0]), math.floor(times[-1]) + 1))}) if times else []
        rows = {at: curve.values_at(frames) for at, curve in held.items()}
        played = [sum(row[at] * rows[at] if at in rows else row[at] * was[at] for at in range(3)) for row in turn]
        self._lay_curves(armature, path, {})
        ptk.KeyCurve.land(
            list(held.items()),
            [(at, True, frames, [float(v) for v in played[at]]) for at in range(3)],
            lambda at, curve: not self._lay_curves(armature, path, {at: curve}, only=(at,)),
        )

    @staticmethod
    def _lay_curves(owner: Any, path: str, held: Mapping[int, Any], only: Sequence[int] = (0, 1, 2)) -> Any:
        """Make the curves of *owner*'s vector at *path* those of *held* (``{index: its
        ``KeyCurve``}``), each other of *only* gone. What ``Fcurves.set_key_curves`` could
        not state."""
        bag = CoreUtils.bag_of(owner)
        for fc in [fc for fc in bag.fcurves if fc.data_path == path and fc.array_index in only]:
            bag.fcurves.remove(fc)
        group = path.split('"')[1] if '"' in path else ""  # a setting of the block's own is in none
        return Fcurves.set_key_curves({bag.fcurves.new(path, index=at, group_name=group): curve for at, curve in held.items()})

    def _rider(self, armature: Any, name: Optional[str], held: Any) -> Any:
        """An empty riding the object *armature*, or its bone *name*, by *held*, a constant in
        that one's own frame: in its parent inverse, a stored matrix (its channels would spell
        the turn in angles, a quarter turn's cosine no longer 0), from the bone's head (Blender
        hangs a bone's child at its tail). A reader states the turn as it is held
        (``RigGraphExtractor._stated``)."""
        from mathutils import Matrix

        frame = self._helper(f"{name or armature.name}.frame", parent=armature if name else self._whole(armature), kind=self.FRAME)  # the extractor reads the bone it rides
        back = Matrix.Identity(4)
        if name:
            frame.parent_type, frame.parent_bone = "BONE", name
            back = Matrix.Translation((0.0, -armature.data.bones[name].length, 0.0))
        frame.matrix_parent_inverse, frame.matrix_basis = back @ held, Matrix.Identity(4)
        return frame

    @staticmethod
    def _spline_turns(params: Dict[str, Any]) -> bool:
        """Whether a ``spline_ik`` record turns its joints: an up reference, or
        a roll or twist that is driven or not zero."""
        twist = params.get("twist") or {}
        values = [twist.get(key, 0.0) for key in ("roll", "start", "end", "scale")]
        return bool(params.get("up_ref")) or any(
            isinstance(v, dict) or abs(float(v)) > 1e-9 for v in values
        )

    def _twin_bones(self, armature: Any, names: Sequence[str], suffix: str, connected: bool = False) -> List[str]:
        """A chain of bones that deform nothing, ``<bone><suffix>``, each where its bone of *names*
        rests and sized from above as that one is, on the tail of the one before where *connected*;
        hidden, tagged, tracked."""
        twins: List[str] = []
        with RigUtils._active_mode(armature, "EDIT"):
            edit = armature.data.edit_bones
            parent = edit[names[0]].parent
            for name in names:
                source, twin = edit[name], edit.new(f"{name}{suffix}")
                twin.head, twin.tail, twin.roll = source.head.copy(), source.tail.copy(), source.roll
                twin.parent, twin.use_connect = parent, connected and bool(twins)
                twin.use_deform, twin.inherit_scale, twin.use_local_location = False, source.inherit_scale, source.use_local_location
                twins.append(twin.name)
                parent = twin
        for name, twin in zip(names, twins):
            RigUtils.hide_bone(armature, twin)
            armature.data.bones[twin]["rig_graph"] = self.HELPER
            RigUtils.take_size_as(armature.pose.bones[twin], armature.pose.bones[name])
        return self._track("bones", armature, twins)

    def _axes_in(self, armature: Any, name: str) -> Any:
        """The axes of its joint in the bone *name*, which a solve may have aimed (:attr:`_aimed`; 3x3)."""
        from mathutils import Matrix

        held = self._aimed.get((armature, name))
        return Matrix.Identity(3) if held is None else held.to_3x3().normalized()

    def _turned_by_constraints(self, armature: Any, chain: Sequence[str], solved: Sequence[str], params: Mapping[str, Any]) -> bool:
        """Whether constraints turn the bones *solved* of *chain* up as *params* say
        (:meth:`_spline_mechanism`): no sign is picked as it plays, and each joint's forward axis runs down
        its bone, its up along that one's X or Z."""
        from mathutils import Vector

        if not params.get("up_ref"):
            return True
        if params.get("up_axis_closest") or any((getattr(self._rig.node(node_id), "rest", None) or {}).get("rotate_axis") for node_id in chain[: len(solved)]):
            return False
        aim, up = Vector(params.get("aim_axis") or (0.0, 1.0, 0.0)), Vector(params.get("up_axis") or (0.0, 1.0, 0.0))
        held = [self._axes_in(armature, name) for name in solved]
        return all(abs((axes @ aim).y) >= 0.999 or not params.get("aim_axis") for axes in held) and all(max(abs((axes @ up)[k]) for k in (0, 2)) >= 0.999 for axes in held)

    def _spline_mechanism(
        self, record: Any, armature: Any, solved: Sequence[str], curve: Any, params: Dict[str, Any]
    ) -> None:
        """A spline chain whose joints TURN as the record says. Blender's
        Spline IK keeps its own minimal twist and solves after every constraint
        on its bones, so nothing can turn them after it: a hidden twin chain
        (``<bone>.spline``) carries the IK, and each solved bone copies its
        twin, aims its up axis at a ``<bone>.up`` helper whose Z is the up
        vector slerped from the start reference to the end one at
        ``t = i / (n - 1)`` (Maya's rule, measured on a tube rig), then rolls
        about the chain (:meth:`_spline_roll`)."""
        from mathutils import Vector

        solved = list(solved)  # the bones the solver turns
        self._evaluate(armature)
        joint_axes = {name: self._axes_in(armature, name) for name in solved}
        twins = self._twin_bones(armature, solved, ".spline", connected=True)
        # The IK reads its bones' own scale (a stretching chain's drivers set
        # it on the real bones): each twin reads its bone's scale CHANNELS, a
        # property, not the bone's result, which reads the twin.
        for name, twin in zip(solved, twins):
            for axis in range(3):
                fc = RigUtils._driver_add(armature.pose.bones[twin], "scale", axis)
                fc.driver.type = "SCRIPTED"
                fc.driver.expression = "s"
                RigUtils.add_prop_var(fc, "s", armature, f'pose.bones["{name}"].scale[{axis}]')
                self._track("driver", armature, fc)
        self._hold_way(curve.data)
        con = RigUtils.add_spline_ik(
            armature,
            twins[-1],
            curve,
            chain_count=len(twins),
            y_scale_mode="BONE_ORIGINAL",
            xz_scale_mode="NONE",
            use_curve_radius=False,
            use_chain_offset=not self._roots(params),
        )
        self._root_told(armature.pose.bones[twins[-1]], params)
        self._drawn_as(curve.data, self._path_words(params))
        self._track("bone_constraint", armature.pose.bones[twins[-1]], con)
        self._end_named(armature.pose.bones[twins[-1]], params)

        up_ref = params.get("up_ref") or {}
        toward = up_ref.get("kind") == "object"  # each joint's up is its own way to an object
        frames = self._up_anchors(record, up_ref) if toward else self._up_frames(record, up_ref, solved[0]) if up_ref else (None, None)
        up_axis = Vector(params.get("up_axis") or (0.0, 1.0, 0.0))
        aim_axis = params.get("aim_axis")
        twist = params.get("twist") or {}
        for i, (name, twin) in enumerate(zip(solved, twins)):
            t = i / (len(solved) - 1) if len(solved) > 1 else 0.0
            pose_bone = armature.pose.bones[name]
            con = RigUtils.add_bone_constraint(
                armature, name, "COPY_TRANSFORMS", target=armature, subtarget=twin
            )
            self._track("bone_constraint", pose_bone, con)
            axes = joint_axes[name]
            sense = 1.0
            if aim_axis:
                sense = 1.0 if (axes @ Vector(aim_axis)).y > 0 else -1.0
            flip = 0.0
            if frames[0] is not None:
                facing = axes @ up_axis
                k = max((0, 2), key=lambda a: abs(facing[a]))
                flip = 0.0 if facing[k] > 0 else 180.0
                aim = self._helper(f"{name}.up")
                turns = [(frame, share) for frame, share in zip(frames, (1.0, t)) if frame is not None and share > 0.0]
                if toward:  # its Z looks from the joint, then swings along the arc between the two ways
                    RigUtils._constraint(aim, "COPY_LOCATION", armature, subtarget=twin)
                    for (held, bone), share in turns:
                        RigUtils._constraint(aim, "DAMPED_TRACK", held, subtarget=bone or "", track_axis="TRACK_Z", influence=share)
                RigUtils._constraint(aim, "COPY_LOCATION", armature, subtarget=twin, head_tail=1.0)
                for frame, share in turns if not toward else ():
                    RigUtils._constraint(aim, "COPY_ROTATION", frame, influence=share)
                con = RigUtils.add_bone_constraint(
                    armature,
                    name,
                    "TRACK_TO",
                    target=aim,
                    track_axis="TRACK_Y",
                    up_axis="UP_X" if k == 0 else "UP_Z",
                    use_target_z=True,
                )
                self._track("bone_constraint", pose_bone, con)
            self._spline_roll(armature, name, twist, i, len(solved), sense, flip)

    def _spline_roll(
        self, armature: Any, name: str, twist: Dict[str, Any], at: int, count: int, sense: float, flip: float
    ) -> None:
        """Roll bone *name*, the one *at* its place of the *count* turned, about its own Y (times
        *sense*, plus *flip* degrees): by ``roll``, and by ``start + (end - start) * t`` at
        ``t = at / (count - 1)``, which a ``start_end`` twist leaves the first out of, or by its
        own of a ramp's ``turns`` times its ``scale``. A TRANSFORM constraint applied after
        the rest, its angle a constant or a driver over the plugs."""
        kind, t = twist.get("distribution", "linear"), at / (count - 1) if count > 1 else 0.0
        shares = {"roll": 1.0}
        if kind == "ramp":
            if len(twist["turns"]) != count:
                raise ptk.RigRefusal("a twist's ramp turns other joints than its chain has")
            shares["scale"] = float(twist["turns"][at])
        elif kind == "linear" or at:
            shares.update(start=1.0 - t, end=t)
        terms = {key: (twist.get(key, 0.0), share) for key, share in shares.items() if abs(share) > 1e-12}
        sources = [{"plug": value["plug"], "role": key} for key, (value, _share) in terms.items() if isinstance(value, dict)]
        still = sense * sum(share * float(value) for value, share in terms.values() if not isinstance(value, dict)) + flip
        if not sources and abs(still) < 1e-9:
            return
        angle = None if sources else still
        moves = " + ".join(source["role"] if shares[source["role"]] == 1.0 else f"{source['role']} * {shares[source['role']]!r}" for source in sources)
        expr = f"{sense!r} * ({moves}) + {still!r}"
        con = RigUtils.add_bone_constraint(
            armature,
            name,
            "TRANSFORM",
            target=self._identity(),
            map_from="LOCATION",
            map_to="ROTATION",
            map_to_y_from="X",
            mix_mode_rot="AFTER",
            owner_space="LOCAL",
        )
        self._track("bone_constraint", armature.pose.bones[name], con)
        if angle is not None:
            con.to_min_y_rot = math.radians(angle)
        else:
            self._scalar_driver(con, "to_min_y_rot", None, f"radians({expr})", sources)

    def _up_anchors(self, record: Any, up_ref: Mapping[str, Any]) -> List[Any]:
        """``[(object, bone), the same or None]``: what a chain's ups point at from its start
        and, where it names two, from its end."""
        anchors = [self._anchor(self._role_source(record, ref["role"])["id"], position=True) for ref in (up_ref, up_ref.get("end")) if ref]
        return anchors + [None] * (2 - len(anchors))

    def _up_frames(self, record: Any, up_ref: Dict[str, Any], leaf: str) -> Tuple[Any, Optional[Any]]:
        """The helpers whose Z is the record's up vector at the start and, for
        a start/end reference, at the end; the end one is the start's frame
        turned the SHORTEST way onto its vector, so blending the two by ``t``
        slerps the vector itself. An ``object_axis`` frame rides its object (its
        whole matrix, as Maya multiplies the up vector by it); an ``axis`` one
        is a world vector through the import's turn (``_g``)."""
        from mathutils import Matrix, Vector

        kind = up_ref.get("kind")
        if kind not in ("axis", "object_axis"):
            raise ptk.RigRefusal(f"spline_ik builds no up reference of kind {kind!r}")
        refs = [up_ref] + ([up_ref["end"]] if up_ref.get("end") else [])
        z = Vector((0.0, 0.0, 1.0))
        frames: List[Any] = []
        first = None  # the start frame's rotation, for a constant end frame
        for index, ref in enumerate(refs):
            helper = self._helper(f"{leaf}.{'up_end' if index else 'up_start'}")
            if kind == "axis":
                vector = (self._g().to_3x3() @ Vector(ref.get("vector") or (0.0, 1.0, 0.0))).normalized()
                rotation = (
                    z.rotation_difference(vector).to_matrix()
                    if first is None
                    else (first @ z).rotation_difference(vector).to_matrix() @ first
                )
                first = rotation if first is None else first
                helper.matrix_world = rotation.to_4x4()
                frames.append(helper)
                continue
            source = next(
                (s for s in record.sources if s.get("role") == ref.get("role")), None
            )
            if source is None:
                raise ptk.RigRefusal(f"spline_ik's up reference names role {ref.get('role')!r}, no source has it")
            world = self._world_matrix(source["id"])
            vector = (world.to_3x3() @ Vector(ref.get("axis") or (0.0, 1.0, 0.0))).normalized()
            origin = Matrix.Translation(world.translation)
            if not frames:
                self._ride([(helper, source["id"], origin @ z.rotation_difference(vector).to_matrix().to_4x4())])
            else:
                # Rides the end object's origin; turned the shortest way from
                # the start frame onto a point riding at the end's vector.
                point = self._helper(f"{leaf}.up_end.point")
                self._ride([(helper, source["id"], origin), (point, source["id"], Matrix.Translation(world.translation + vector))])
                RigUtils._constraint(helper, "COPY_ROTATION", frames[0])
                RigUtils._constraint(helper, "DAMPED_TRACK", point, track_axis="TRACK_Z")
            frames.append(helper)
        return frames[0], (frames[1] if len(frames) > 1 else None)

    # ----------------------------------------------------------- curves
    def _build_curve_skin(self, record: Any, params: Dict[str, Any]) -> None:
        """``points/skin`` on a curve: the curve rebuilt as the joined pieces
        the source NURBS is (:meth:`_bezier_weights`, :meth:`_joined`), its CVs deformed as
        the skin deforms them (``params.method``, in ``ptk.FbxFile``'s words:
        dual quaternion, the weighted sum a record without one means, or as much of each, by
        point, as ``blends`` says). One said to
        be ``clusters`` comes with a hook for each, all there is to it. It is rebuilt where its
        length is read, or its knots are uneven and a point here is a mix of CVs: one none of
        them holds is left where it stands.
        Stands in for what the file's landing made of the node, under its name
        (:meth:`_stand_for`)."""
        import bpy

        target_id = record.target["id"]
        node = self._rig.node(target_id)
        shape = dict(getattr(node, "shape", None) or {})
        weights = params.get("weights") or []
        bind = params.get("bind") or []
        rest = params.get("rest_points") or shape.get("cvs") or []
        old, clusters = self._object(target_id), params.get("clusters")
        drawn = old.data if old is not None and old.type == "CURVE" else None
        if clusters:
            if old is not None and any(modifier.type == "HOOK" for modifier in old.modifiers):
                return
            if drawn is not None and drawn.shape_keys is not None or any(sum(row) > 1.0 for row in weights):
                raise ptk.RigRefusal("a curve that shape keys move too, or that two clusters move at one CV, is rebuilt by neither")
        if not weights or len(weights) != len(rest):
            raise ptk.RigRefusal("a curve skin needs its curve's CVs and their weights")
        influences = [s["id"] for s in record.sources]
        if len(bind) != len(influences):
            raise ptk.RigRefusal("a curve skin needs one bind matrix per influence")
        degree = int(shape.get("degree", 3))
        knots = [float(k) for k in shape.get("knots") or []]
        knots = [knots[0], *knots, knots[-1]]  # Maya stores n + d - 1 knots
        geom = self._row_matrix(params.get("geom_matrix") or self._IDENTITY16).transposed()
        leaf = self._rig.leaf(target_id)
        # One empty per CV, where the skin puts it: an Armature constraint over
        # the influences' deforms, which blends them as a modifier does.
        from mathutils import Matrix, Vector

        # Deformed about the curve's own middle, not the world's origin: a
        # deform holds in single precision, and drops a scale near 1, over the
        # distance its points stand from where it turns them.
        stand = [(geom @ Vector((*point, 1.0))).xyz for point in rest]
        middle = sum(stand, Vector()) / len(stand)
        deforms = self._influence_deforms(record.name or f"{leaf}{self.INFLUENCES}", influences, bind, middle, clusters)
        cvs: List[Any] = []
        blends = params.get("blends") or [float(params.get("method") == "dualQuaternion")] * len(rest)

        def bent(name: str, point: Any, row: Sequence[float], volume: bool) -> Any:
            """An empty the influences take from *point*, by the *row* of its weights."""
            empty = self._helper(name)
            empty.matrix_basis = Matrix.Translation(point - middle)
            con = empty.constraints.new("ARMATURE")
            con.use_deform_preserve_volume = volume
            for bone, weight in zip(deforms.data.bones, row):
                if weight > 1e-9:
                    target = con.targets.new()
                    target.target, target.subtarget, target.weight = deforms, bone.name, weight
            return empty

        for c, (point, row, blend) in enumerate(zip(stand, weights, blends)):
            row, name = [*row, 1.0 - sum(row)] if clusters else row, f"{leaf}.cv{c}"
            if abs(sum(row) - 1.0) > 1e-3:
                raise ptk.RigRefusal(f"CV {c}'s weights sum to {sum(row):.4f}, not 1")
            if blend in (0.0, 1.0):
                cvs.append(bent(name, point, row, bool(blend)))
                continue
            cvs.append(self._helper(name))  # between where each method has it
            for volume, share in ((False, 1.0), (True, blend)):
                con = cvs[-1].constraints.new("COPY_LOCATION")
                con.target, con.influence = bent(f"{name}.{'volume' if volume else 'linear'}", point, row, volume), share

        def between(name: str, stack: Iterable[Tuple[int, float]]) -> Any:
            """An empty held at the CVs' weighted mean."""
            point, total = self._helper(name), 0.0
            for c, weight in stack:
                if weight > 1e-9:
                    total += weight
                    con = point.constraints.new("COPY_LOCATION")
                    con.target = cvs[c]
                    con.influence = weight / total
            return point

        # One that comes round is so here where its ends stand and go as one (an end of Maya's may
        # be torn open: ``ptk.MaCurveShape.going``), and has each of its own pieces' points once.
        pulls = shape.get("weights") or [1.0] * len(rest)
        mixes, reach = self._bezier_weights(knots, degree), max(abs(value) for point in rest for value in point) or 1.0
        pull = [sum(weight * pulls[c] for c, weight in mix.items()) for mix in mixes]
        mixes = [{c: weight * pulls[c] / whole for c, weight in mix.items()} for mix, whole in zip(mixes, pull)]
        told = [[*(value / reach for value in point), *row] for point, row in zip(rest, weights)]
        ends = [[sum(weight * told[c][k] for c, weight in mixes[at].items()) for k in range(len(told[0]))] for at in (0, -1)]
        rounds = shape.get("form", "open") != "open" and all(abs(a - b) <= 1e-5 for a, b in zip(*ends))
        rounds = rounds and len(mixes) > 2 * max(degree, 3) + 1
        controls = [between(f"{leaf}.b{b}", mix.items()) for b, mix in enumerate(mixes[:-1] if rounds else mixes)]
        self._evaluate(*controls, *([old] if old is not None else []))
        # The curve keeps the frame its node landed in (the import's unit scale
        # included): Spline IK measures a curve's length in the curve's own
        # space against bone lengths in the armature's, so a curve in world
        # meters under a centimeter rig fit its chain 100 times too long.
        frame = old.matrix_world.copy() if old is not None else Matrix.Identity(4)
        into = frame.inverted_safe()
        # What the curve is beside its points stays its own: its properties, their keys, how it is drawn.
        data = old.data.copy() if old is not None and old.type == "CURVE" else bpy.data.curves.new(leaf, "CURVE")
        curve = bpy.data.objects.new(leaf, data)
        if data.shape_keys is not None:
            curve.shape_key_clear()
        data.name, data.dimensions = leaf, "3D"
        data.splines.clear()
        data.resolution_u = self.curve_resolution(len(mixes) // max(degree, 3))
        hooked = self._joined(data, [into @ control.matrix_world.translation for control in controls], pull, max(degree, 3), rounds)
        (old.users_collection[0] if old is not None and old.users_collection else RigUtils.helper_collection()).objects.link(curve)
        if old is not None:
            self._stand_for(curve, old, leaf)
        curve.matrix_world = frame
        for control, indices in zip(controls, hooked):
            hook = curve.modifiers.new(control.name, "HOOK")
            hook.object = control
            hook.vertex_indices_set(indices)
            hook.matrix_inverse = control.matrix_world.inverted() @ frame
        if old is None:
            self._track("object", None, curve)
        self._unread.add(curve.name)
        leaf = self._leaf(leaf)
        self._by_leaf[leaf] = [*(held for held in self._by_leaf.get(leaf, ()) if held is not old), curve]
        self._told[target_id] = (curve, "")

    @staticmethod
    def _joined(data: Any, points: Sequence[Any], pull: Sequence[float], degree: int, rounds: bool) -> List[List[int]]:
        """Give the Curve *data* the spline of joined pieces of *degree* whose points are *points*, each
        weighing as much as *pull* says; of one that comes round (*rounds*) the last piece ends in the
        first point again. Returns the numbers a hook has of each. An open one of the third degree
        whose points weigh alike is a Bezier, whose handles are points of it, any other the
        NURBS that stops at the end of every piece (``use_bezier_u``)."""
        if degree != 3 or rounds or any(abs(weight - 1.0) > 1e-9 for weight in pull):
            spline = data.splines.new("NURBS")
            spline.points.add(len(points) - 1)
            for point, place, weight in zip(spline.points, points, pull):
                point.co = (*place, weight)
            spline.order_u, spline.use_endpoint_u, spline.use_bezier_u, spline.use_cyclic_u = degree + 1, True, True, rounds
            return [[at] for at in range(len(points))]
        spline = data.splines.new("BEZIER")
        spline.bezier_points.add(len(points) // 3)
        hooked: List[List[int]] = [[] for _ in points]
        for index, point in enumerate(spline.bezier_points):
            point.handle_left_type = point.handle_right_type = "FREE"
            for side, attr in enumerate(("handle_left", "co", "handle_right")):
                # an end's outer handle stands on its point
                at = min(max(3 * index + side - 1, 0), len(points) - 1)
                setattr(point, attr, points[at])
                hooked[at].append(3 * index + side)
        return hooked

    def _stand_for(self, obj: Any, old: Any, name: str) -> None:
        """Put the new *obj* where *old* is in the scene: under its parent, over what hangs
        under it, as hidden, with its keys, its *name* and its own properties (a person's,
        and what the way back reads of it: the node it hangs on, its Maya type). Its deltas
        are the old one's too: the up axis change and a pivot stand in them."""
        self._track("attrs", old, {"name": old.name})
        self._track("object", None, obj)
        old.name = f"{name}.carrier"
        obj.name = name
        Properties.carry(old, obj)  # a person's, as they are described
        for key in old.keys():
            if key not in obj:
                obj[key] = old[key]
        obj.parent, obj.parent_type, obj.parent_bone = old.parent, old.parent_type, old.parent_bone
        obj.matrix_parent_inverse = old.matrix_parent_inverse
        obj.rotation_mode = old.rotation_mode
        for name in ("delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale"):
            setattr(obj, name, getattr(old, name))
        self._stood[obj.name] = (obj, old)  # as hidden as it, once the build no longer shows it
        self._evaluable.append(obj)
        self._play_as(obj, old)
        for child in list(old.children):
            hung = child.matrix_parent_inverse.copy()  # which a new parent clears
            self._track("attrs", child, {"parent": old, "matrix_parent_inverse": hung})
            child.parent, child.matrix_parent_inverse = obj, hung

    @staticmethod
    def _hang_as(obj: Any, old: Any) -> None:
        """Have *obj* hang on what *old* does, its own channels told in the same frame."""
        obj.parent = old.parent
        obj.parent_type, obj.parent_bone = old.parent_type, old.parent_bone
        obj.matrix_parent_inverse, obj.delta_location = old.matrix_parent_inverse, old.delta_location

    @staticmethod
    def _play_as(obj: Any, old: Any) -> None:
        """Have *obj* play the keys *old* does, the same ones: an edit of them moves both."""
        played = old.animation_data
        if played is not None and played.action is not None:
            own = obj.animation_data_create()
            own.action = played.action
            if played.action_slot is not None:
                own.action_slot = played.action_slot

    #: What a curve skin's hidden armature is called, after its curve, where its source
    #: gave the skin no name (``RigGraphExtractor.curve_skin`` reads that as none).
    INFLUENCES = ".influences"

    #: The bone of a curve's clusters that no handle moves: what a point none holds stays by.
    STAYS = "stays"

    def _influence_deforms(
        self, name: str, influences: Sequence[str], bind: Sequence[Sequence[float]], middle: Any, clusters: Optional[Sequence[Mapping[str, Any]]] = None
    ) -> Any:
        """An armature of one bone per influence, all hidden, named *name* (the skin's), resting
        at the origin and posed by that influence's deform of points given from *middle*
        (the way there, its bind matrix, then its world): what an Armature
        constraint needs to blend influences of any kind, a bone's own rest
        being no skin's bind. Each says that bind: its own channels hold the place it has as bound,
        which its influence carries it from. Those of *clusters* are named as each is, one whose handle
        is a locator too marked so, and :attr:`STAYS` is one more."""
        from mathutils import Matrix

        armature = RigUtils.create_armature(name, collection=RigUtils.helper_collection())
        armature["rig_graph"] = self.HELPER
        RigUtils.lock_place(armature)
        self._track("object", None, armature)
        with RigUtils._active_mode(armature, "EDIT"):
            names = [str(cluster["name"]) for cluster in clusters] + [self.STAYS] if clusters else [f"influence{index}" for index in range(len(influences))]
            for bone_name in names:
                bone = armature.data.edit_bones.new(bone_name)
                bone.head, bone.tail, bone.roll = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0.0
        world = self._g()
        for bone in armature.pose.bones:
            bone.bone["rig_graph"], bone.matrix_basis = self.HELPER, world @ Matrix.Translation(middle)
            RigUtils.hide_bone(armature, bone.name)
        for bone, influence, matrix in zip(armature.pose.bones, influences, bind):
            origin = [-float(v) for v in self._origin_of(influence) or (0.0, 0.0, 0.0)]  # it stands at the point it turns about
            self._child_of(
                bone,
                ("world", influence),
                Matrix.Translation(origin) @ self._row_matrix(matrix).transposed() @ world.inverted(),
            )
        for bone, cluster in zip(armature.pose.bones, clusters or ()):
            if cluster.get("locator"):
                bone.bone[self.LOCATOR] = True
        return armature

    def _far_bone(self, name: str) -> Tuple[Any, str]:
        """``(armature, bone)``: a hidden bone of a helper called *name*, for what has to stand far off
        from all of the scene: no view that frames all reaches for it, as one would for an empty."""
        if self._alive(self._far) is None:
            raise ptk.RigRefusal(f"{name}: no far bone was made ready")
        armature = self._far.copy()
        armature.name = name
        RigUtils.helper_collection().objects.link(armature)
        self._track("object", None, armature)
        return armature, self.FAR_BONE

    @contextmanager
    def _far_ready(self, records: Iterable[Any]) -> Iterator[None]:
        """Have the helper each :meth:`_far_bone` of *records* is a copy of ready before any is built:
        a bone is made in Edit Mode, and going there plays each object's keys over what a build has
        set on it by then (measured on 5.1). It goes again after."""
        import bpy

        if any((record.params.get("up_ref") or {}).get("kind") in ("axis", "object_axis") for record in records if record.key == "transform/path"):
            self._far = armature = RigUtils.create_armature("rig_graph.far", collection=RigUtils.helper_collection())
            armature["rig_graph"] = self.HELPER
            RigUtils.lock_place(armature)
            with RigUtils._active_mode(armature, "EDIT"):
                made = armature.data.edit_bones.new(self.FAR_BONE)
                made.head, made.tail, made.roll = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0.0
            armature.data.bones[self.FAR_BONE]["rig_graph"] = self.HELPER
            RigUtils.hide_bone(armature, self.FAR_BONE)
        try:
            yield
        finally:
            if self._alive(self._far) is not None:
                bones = self._far.data
                bpy.data.objects.remove(self._far)
                if not bones.users:
                    bpy.data.armatures.remove(bones)
            self._far = None

    #: What the bone of a :meth:`_far_bone` is called.
    FAR_BONE = "far"

    #: What a cluster's bone is given where its handle is a locator too.
    LOCATOR = "locator"

    _IDENTITY16 = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]

    @staticmethod
    def _basis(knots: Sequence[float], degree: int, u: float, count: int) -> List[Tuple[int, float]]:
        """``[(cv index, N(u))]`` -- the nonzero B-spline basis at *u*
        (Cox-de Boor, the clamped end included)."""
        last = len(knots) - degree - 2
        span = degree
        while span < last and u >= knots[span + 1]:
            span += 1
        values = [1.0]
        left, right = [0.0] * (degree + 1), [0.0] * (degree + 1)
        for j in range(1, degree + 1):
            left[j] = u - knots[span + 1 - j]
            right[j] = knots[span + j] - u
            saved = 0.0
            next_values = []
            for r in range(j):
                denom = right[r + 1] + left[j - r]
                temp = values[r] / denom if denom else 0.0
                next_values.append(saved + right[r + 1] * temp)
                saved = left[j - r] * temp
            next_values.append(saved)
            values = next_values
        return [(span - degree + k, v) for k, v in enumerate(values) if 0 <= span - degree + k < count]

    @classmethod
    def curve_resolution(cls, spans: int) -> int:
        """How finely Blender is told to evaluate each of the *spans* of a rebuilt curve
        (:attr:`CURVE_PIECES`)."""
        return min(1024, math.ceil(cls.CURVE_PIECES / max(spans, 1)))

    @classmethod
    def _bezier_weights(cls, knots: Sequence[float], degree: int) -> List[Dict[int, float]]:
        """The control points of the joined Bezier pieces a NURBS (unweighted) is, end to end,
        each ``{cv index: its weight}``: as many a span as its degree and one more. A span's
        point ``k`` is the curve's blossom at ``degree - k`` times its start and ``k`` times its
        end, raised to a cubic where the curve is of less."""
        if not 1 <= degree <= RigUtils.MOST_DEGREE:
            raise ptk.RigRefusal(f"Blender has no curve of degree {degree}")

        def mix(*terms: Tuple[float, Dict[int, float]]) -> Dict[int, float]:
            out: Dict[int, float] = {}
            for factor, weights in terms:
                for c, weight in weights.items():
                    out[c] = out.get(c, 0.0) + factor * weight
            return out

        points: List[Dict[int, float]] = []
        for k in range(degree, len(knots) - degree - 1):
            lo, hi = knots[k], knots[k + 1]
            if hi <= lo:
                continue
            span = []
            for ends in range(degree + 1):
                at = [lo] * (degree - ends) + [hi] * ends
                row = {j: {j: 1.0} for j in range(k - degree, k + 1)}
                for r in range(1, degree + 1):
                    for j in range(k, k - degree + r - 1, -1):
                        a = (at[r - 1] - knots[j]) / (knots[j + degree - r + 1] - knots[j])
                        row[j] = mix((1.0 - a, row[j - 1]), (a, row[j]))
                span.append(row[k])
            for d in range(degree, 3):  # degree elevation: the same curve, one point more
                span = (
                    [span[0]]
                    + [
                        mix((i / (d + 1.0), span[i - 1]), (1.0 - i / (d + 1.0), span[i]))
                        for i in range(1, d + 1)
                    ]
                    + [span[d]]
                )
            points += span[1:] if points else span
        return points
