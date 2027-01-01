# !/usr/bin/python
# coding=utf-8
"""What ends an object as a node of another app ends (:class:`NodeTail`).

A Blender object turns about its origin, by its own channels alone. Maya's transform goes on past
its own: a fixed turn follows the one its channels hold (its *rotate axis*), and it may turn about a
point apart from the one it is drawn from and sized about (its *rotate pivot*: a light's, a camera's,
or one whose size plays about another), so no channel here is one of its channels, and a key on one
would be a key on every frame of three. Constraints that read nothing hold both here, last in the
object's stack: its channels are then the node's, keyed, driven, limited and set by hand as they are
there.

=================  ==================================================================================
*Rotate Axis*      A Transformation of no input: a fixed turn after the object's own.
*Pivot Stand*      Only where a rig places the object: a Transformation of no input that moves it off
                   the point it turns about, where all before it stand it, as a constraint there does.
*Rotate Pivot*     Blender's own Pivot, about a point that stands off the object's origin.
=================  ==================================================================================

Whoever made them, they say the same: a scene made here that ends an object so has a node that
ends so. One that is set to do any more is a constraint as any other.
"""

from __future__ import annotations

from typing import Any, Collection, Dict, List, Optional, Sequence, Tuple

from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils


class _NodeTailInternal:
    """How each constraint of a tail is known."""

    #: The constraint that turns an object past its own turn: a Transformation of no input, its one
    #: output a fixed turn after the object's (``RigUtils.COUNTED``, which turns a bone before its own).
    TURN: Dict[str, Any] = {
        **{name: value for name, value in RigUtils.COUNTED.items() if name not in ("owner_space", "target_space")},
        "mix_mode_rot": "AFTER",
    }
    #: The one that moves it off the point it turns about: the same, its one output a fixed move
    #: along what its channels count from.
    STAND: Dict[str, Any] = {**{name: value for name, value in TURN.items() if name != "mix_mode_rot"}, "map_to": "LOCATION", "mix_mode": "ADD"}
    #: The one that turns it about a point that stands off its origin, named by none.
    PIVOT: Dict[str, Any] = {"target": None, "use_relative_location": True, "rotation_range": "ALWAYS_ACTIVE"}
    #: What each is called.
    TURN_NAME, STAND_NAME, PIVOT_NAME = "Rotate Axis", "Pivot Stand", "Rotate Pivot"
    #: The name of the hidden empty a root's names, as Blender runs none with no target.
    STILL = "still"

    @classmethod
    def _still(cls) -> Any:
        """The hidden empty that stands still for each root's constraint to name: one for all."""
        held = RigUtils.helper_collection()
        found = next((obj for obj in held.objects if obj.get("rig_graph") == "helper" and obj.name.split(".")[0] == cls.STILL and obj.parent is None), None)
        return found or RigUtils.make_frame(cls.STILL, kind="helper")

    @classmethod
    def _turns(cls, owner: Any, con: Any) -> bool:
        """Whether *con* is a fixed turn after *owner*'s own (:attr:`TURN`)."""
        if not cls._is(con, "TRANSFORM", cls.TURN) or con.target is None:
            return False
        if any(getattr(con, f"to_min_{axis}_rot") != getattr(con, f"to_max_{axis}_rot") for axis in "xyz"):
            return False
        # a root's local space is turned by its own turn, which a turn after that one is no less exact in
        space = "LOCAL" if con.owner_space == "LOCAL" and not cls._on_bone(owner) else RigUtils.in_own_space(owner, con)
        return bool(space) and not RigUtils.settings_that_move(con)

    @staticmethod
    def _is(con: Any, kind: str, held: Dict[str, Any]) -> bool:
        """Whether *con* is a constraint of the type *kind* at work in full, set as *held* says."""
        return con.type == kind and con.enabled and con.influence == 1.0 and all(getattr(con, name) == value for name, value in held.items())

    @classmethod
    def _pivots(cls, owner: Any, con: Any) -> bool:
        """Whether *con* turns *owner* about a point that stands off its origin (:attr:`PIVOT`),
        whatever moves that point."""
        return cls._is(con, "PIVOT", cls.PIVOT) and cls._counts_as(owner, con) and RigUtils.settings_that_move(con) <= {"offset"}

    @classmethod
    def _stands(cls, owner: Any, con: Any) -> bool:
        """Whether *con* moves *owner* off where all before it stand it (:attr:`STAND`), whatever
        moves how far."""
        if not cls._is(con, "TRANSFORM", cls.STAND) or con.target is None or not cls._counts_as(owner, con):
            return False
        ends, moves = [(f"to_min_{axis}", f"to_max_{axis}") for axis in "xyz"], RigUtils.settings_that_move(con)
        return all(getattr(con, least) == getattr(con, most) and (least in moves) == (most in moves) for least, most in ends) and moves <= {name for pair in ends for name in pair}

    @classmethod
    def _one(cls, owner: Any, told: Any) -> Optional[Any]:
        """The one of *owner*'s own (:meth:`NodeTail.of`) that is *told* of (:meth:`_turns` or its like)."""
        return next((con for con in NodeTail.of(owner) if told(owner, con)), None)

    @classmethod
    def _made(cls, owner: Any, kind: str, name: str, held: Dict[str, Any]) -> Any:
        """A new constraint of *owner*'s, last of them, that counts as its channels do."""
        con = owner.constraints.new(kind)
        con.name = name
        for setting, value in held.items():
            setattr(con, setting, value)
        if kind == "TRANSFORM":
            con.target = owner.parent if RigRoot.above(owner) is not None else cls._still()
        # along the world a root turns in; a turn after its own is as exact along the axes that turns
        con.owner_space = "LOCAL" if held is cls.TURN and not cls._on_bone(owner) or RigRoot.is_root(owner.parent) else RigUtils.own_space(owner)
        if con.owner_space == "CUSTOM":
            con.space_object = RigUtils._limit_frame(owner, "location")
        return con

    @classmethod
    def _counts_as(cls, owner: Any, con: Any) -> bool:
        """Whether *con* counts as the channels of *owner* do: its local space does under anything
        but a bone, what stands for a file's world (``RigRoot``) too."""
        if con.owner_space == "LOCAL":
            return owner.parent is not None and not cls._on_bone(owner)
        return bool(RigUtils.in_own_space(owner, con))

    @classmethod
    def _given(cls, owner: Any) -> Optional[Any]:
        """The turn *owner*'s own constraint gives (3 x 3), along its axes as its size mirrors them."""
        from mathutils import Euler

        con = cls._one(owner, cls._turns)
        if con is None:
            return None
        order = con.to_euler_order if con.to_euler_order != "AUTO" else owner.rotation_mode if len(owner.rotation_mode) == 3 else "XYZ"
        return Euler([getattr(con, f"to_min_{axis}_rot") for axis in "xyz"], order).to_matrix()

    @staticmethod
    def _on_bone(owner: Any) -> bool:
        return owner.parent is not None and owner.parent_type == "BONE" and bool(owner.parent_bone)

    #: The constraints a turn after the owner's own is the same before as after: they place or size
    #: it, or set over its whole turn.
    _PASSED = frozenset(("CHILD_OF", "COPY_LOCATION", "COPY_SCALE", "LIMIT_LOCATION", "LIMIT_SCALE", "TRACK_TO"))

    @classmethod
    def _passes(cls, con: Any) -> bool:
        """Whether *con* gives its owner the same place put after a turn of :attr:`TURN` as before it."""
        if con.type in ("COPY_ROTATION", "COPY_TRANSFORMS"):
            whole = all(getattr(con, f"use_{axis}", True) and not getattr(con, f"invert_{axis}", False) for axis in "xyz")
            return whole and con.mix_mode == "REPLACE"
        return con.type in cls._PASSED


class NodeTail(_NodeTailInternal):
    """The constraints that end an object as a node of another app ends.

    Example:
        >>> NodeTail.set_turn(obj, turn)  # its rotate axis, 3 x 3
        >>> NodeTail.turn(obj) is None  # it ends at its own channels
        False
        >>> NodeTail.set_pivot(obj, (0.0, 0.0, 2.0))  # it turns about a point 2 above its origin
    """

    @classmethod
    def of(cls, owner: Any) -> List[Any]:
        """The constraints that end the object *owner* so, in the order they are solved; none for a pose bone."""
        if getattr(owner, "bone", None) is not None:
            return []
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        held = [con for con in getattr(owner, "constraints", ()) if con.enabled]
        aimed = [one for con in held if con.type in ("TRACK_TO", "DAMPED_TRACK") for one in RigGraphExtractor.of_aim(owner, con)]  # an aim's own offset
        ends: List[Any] = []
        if held and cls._pivots(owner, held[-1]):
            ends.insert(0, held.pop())
            if held and held[-1] not in aimed and cls._stands(owner, held[-1]):
                ends.insert(0, held.pop())
        for con in reversed(held):
            if con not in aimed and cls._turns(owner, con):
                return [con, *ends]
            if not cls._passes(con):
                break
        return ends

    @classmethod
    def holds(cls, owner: Any, con: Any) -> bool:
        """Whether *con* is one of those of *owner* (:meth:`of`), and no part of a rig."""
        return con.type in ("TRANSFORM", "PIVOT") and con in cls.of(owner)

    @classmethod
    def turn(cls, owner: Any) -> Optional[Any]:
        """The turn past the own turn of the object *owner* (3 x 3), along its own axes, whichever of
        them its size mirrors; ``None`` where it ends at its own."""
        held, signs = cls._given(owner), RigUtils.own_signs(owner).to_3x3()
        return None if held is None else signs @ held @ signs

    @classmethod
    def set_turn(cls, owner: Any, turn: Any) -> Any:
        """Turn the object *owner* by *turn* (3 x 3) past its own turn: made last of its
        constraints where it has none."""
        from mathutils import Matrix

        signs = RigUtils.own_signs(owner).to_3x3()  # a mirrored one is turned with none of its mirror
        angles = (signs @ Matrix(turn) @ signs).to_euler("XYZ")
        con = cls._one(owner, cls._turns)
        if con is None:
            con = cls._made(owner, "TRANSFORM", cls.TURN_NAME, cls.TURN)
            cls.last(owner)
        con.to_euler_order = "XYZ"
        for axis, angle in zip("xyz", angles):
            setattr(con, f"to_min_{axis}_rot", angle)
            setattr(con, f"to_max_{axis}_rot", angle)
        return con

    @classmethod
    def last(cls, owner: Any, but: Collection[str] = ()) -> None:
        """Put them after all else that holds *owner*, whatever came since. *but*: the names of
        constraints that are none of them, solved where they stand."""
        if getattr(owner, "bone", None) is None:
            for told in (cls._turns, cls._stands, cls._pivots):
                for con in [con for con in owner.constraints if con.name not in but and told(owner, con)]:
                    owner.constraints.move(list(owner.constraints).index(con), len(owner.constraints) - 1)

    @classmethod
    def past(cls, owner: Any, basis: Any) -> Any:
        """Where *owner* ends with its own channels at *basis*, in what those count from (4 x 4,
        as *basis* is); *basis* itself where it ends at them."""
        from mathutils import Matrix, Vector

        turn, about = cls._given(owner), cls.pivot(owner)
        if about is not None:
            basis = cls._turned(basis, turn) if turn is not None else Matrix(basis)
            off, stand = (Vector(values) for values in about)
            bare = basis.to_3x3()
            bare.normalize()
            basis.translation = basis.translation + stand + off - bare @ off
            return basis
        return basis if turn is None else cls._turned(basis, turn)

    @classmethod
    def pivot(cls, owner: Any) -> Optional[Tuple[Tuple[float, float, float], Tuple[float, float, float]]]:
        """``(how far the point the object *owner* turns about stands off its origin, how far that
        is moved off where all else stands it)``, as they are now; ``None`` where it turns about
        its origin."""
        con = cls._one(owner, cls._pivots)
        if con is None:
            return None
        stand = cls._one(owner, cls._stands)
        return tuple(con.offset), (0.0, 0.0, 0.0) if stand is None else tuple(getattr(stand, f"to_min_{axis}") for axis in "xyz")

    @classmethod
    def pivot_channels(cls, owner: Any) -> List[Tuple[str, int, int, float]]:
        """``[(data path, its index, the axis, factor)]``: the channels of *owner* that hold how far
        the point it turns about stands off its origin (:meth:`pivot`), times how much of it."""
        about, stand = cls._one(owner, cls._pivots), cls._one(owner, cls._stands)
        held = [] if about is None else [(f"{about.path_from_id()}.offset", at, at, 1.0) for at in range(3)]
        return held + [(f"{stand.path_from_id()}.to_{end}_{axis}", 0, at, -1.0) for end in ("min", "max") for at, axis in enumerate("xyz") if stand is not None]

    @classmethod
    def set_pivot(cls, owner: Any, off: Sequence[float], stands: bool = False) -> None:
        """Have the object *owner* turn about the point that stands *off* its origin; with *stands*,
        where all else of it stands that point, as another app's constraint does, its origin then as
        far from there. Both are made last of its constraints where it has none."""
        con = cls._one(owner, cls._pivots) or cls._made(owner, "PIVOT", cls.PIVOT_NAME, cls.PIVOT)
        con.offset = off
        if stands:
            con = next((con for con in owner.constraints if cls._stands(owner, con)), None) or cls._made(owner, "TRANSFORM", cls.STAND_NAME, cls.STAND)
            for end in ("min", "max"):
                for at, axis in enumerate("xyz"):
                    setattr(con, f"to_{end}_{axis}", -off[at])
        cls.last(owner)

    @staticmethod
    def _turned(basis: Any, turn: Any) -> Any:
        """*basis* with *turn* (3 x 3) after its own turn."""
        from mathutils import Matrix

        # past its turn and under its size, uneven or none at all; what that mirrors is in its axes yet
        place = Matrix(basis)
        axes = place.to_3x3()
        size = [axes.col[at].length for at in range(3)]
        bare = Matrix([[axes[row][at] / (size[at] or 1.0) for at in range(3)] for row in range(3)])
        made = (bare @ turn @ Matrix.Diagonal(size)).to_4x4()
        made.translation = place.translation
        return made
