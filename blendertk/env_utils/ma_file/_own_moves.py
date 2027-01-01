# !/usr/bin/python
# coding=utf-8
"""A skinned mesh that its own object moves too.

Maya deforms a skinned mesh in the world its joints stand in, then stands it where its transform
is: a mesh moved since it was bound, itself or by a group over it, moves by its skin and by its
transforms (``ptk.PlacedNodes.twice``). Blender's Armature modifier takes the mesh as it stands
into the skin, so the object's move comes first there, and is lost or bends the wrong way.

The object stands where its transform does, on the parent the file gives it, its channels its
own, and one small group is worn on either side of the Armature modifier: *Bind Place* takes the
mesh from where the object stands to where it was bound, in the armature's own space, and *Own
Move* takes what the armature makes of it from where the skin counts to where the object stands.
Both follow the object live, keyed or not, and nothing is baked.
"""

from __future__ import annotations

from typing import Any, Callable, List, NamedTuple, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.rig_utils._rig_utils import RigUtils


class PlaceInputs:
    """A place given to a node group as an object and four inputs: where it stands in that
    object's space (none: the world), any 4 x 4 a scene has. One made *of* no object's space is
    the four alone."""

    NAMES = ("Location", "Rotation", "Scale", "Shear")
    #: Beside a place of the world, the input that says how long a centimeter of the file is there.
    CENTIMETER = ("centimeter", "NodeSocketFloat", 0.01)

    def __init__(self, name: str = "", of: Optional[str] = "Object"):
        """*name* leads each input's, *of* names the object's."""
        self.object = of
        self.names = tuple(f"{name} {part}".strip() for part in self.NAMES)

    def inputs(self) -> List[Tuple[Any, ...]]:
        """Its inputs, as ``NodeGroup`` takes them."""
        move, turn, size, shear = self.names
        return [
            *([(self.object, "NodeSocketObject", None)] if self.object else ()),
            (move, "NodeSocketVector", None, {"subtype": "TRANSLATION"}),
            (turn, "NodeSocketRotation", None),
            (size, "NodeSocketVector", (1.0, 1.0, 1.0)),
            (shear, "NodeSocketVector", None),
        ]

    def wired(self, make: Wiring) -> Any:
        """The place in the world, as it stands now."""
        matrix = lambda a, b: make.node("FunctionNodeMatrixMultiply", a, b)  # noqa: E731
        move, turn, size, shear = (make.given[name] for name in self.names)
        xy, xz, yz = make.parts(shear)
        slant = make.node("FunctionNodeCombineMatrix", None, None, None, None, xy, None, None, None, xz, yz)
        place = matrix(make.node("FunctionNodeCombineTransform", move, turn), matrix(slant, make.node("FunctionNodeCombineTransform", None, None, size)))
        return matrix(make.node("GeometryNodeObjectInfo", make.given[self.object]), place) if self.object else place

    def give(self, modifier: Any, obj: Optional[Any], place: Any) -> None:
        """Set *modifier*'s to *place*, a 4 x 4 of columns, in the space of *obj*."""
        inputs = NodeInputs(modifier)
        if obj is not None:
            inputs[self.object] = obj
        size, shear, turn, move = ptk.MaMatrix.parts(np.asarray(place, dtype=np.float64).T.ravel().tolist())
        for name, value in zip(self.names, (move, ptk.MaMatrix.euler(turn), size, shear)):
            inputs[name] = [float(part) for part in value]

    def read(self, modifier: Any) -> Tuple[Optional[Any], np.ndarray]:
        """``(the object, the place in its space)`` *modifier* is given."""
        inputs = NodeInputs(modifier)
        move, turn, size, shear = ([float(part) for part in inputs[name]] for name in self.names)
        place = ptk.MaMatrix.product(ptk.MaMatrix.scaling(size), ptk.MaMatrix.shearing(shear), ptk.MaMatrix.rotation(turn), ptk.MaMatrix.translation(move))
        return inputs[self.object] if self.object else None, np.array(place).reshape(4, 4).T


class OwnMove(NamedTuple):
    """The two places of a skinned mesh its object moves too, each a 4 x 4 of columns."""

    #: The object its first Armature modifier deforms by.
    armature: Any
    #: Where the mesh was bound, in the armature object's space.
    bound: np.ndarray
    #: The object its skin counts from; ``None`` for the world.
    space: Optional[Any]
    #: Where the mesh's own points stand in that one's space, as the skin counts.
    counted: np.ndarray
    #: The names of its two modifiers.
    worn: Tuple[str, str]


class OwnMoves:
    """The pair of modifiers that has a skinned mesh move with its object too."""

    #: The modifiers' names, before the skin and after it.
    BEFORE, AFTER = "Bind Place", "Own Move"
    #: The inputs: the place, and whether it is taken back to where the mesh's own object stands.
    PLACE, BACK = PlaceInputs(), "Back"
    GROUP: NodeGroup

    @staticmethod
    def _wire(make: Wiring) -> None:
        matrix = lambda a, b: make.node("FunctionNodeMatrixMultiply", a, b)  # noqa: E731
        inverse = lambda a: make.node("FunctionNodeInvertMatrix", a)  # noqa: E731
        here = make.node("GeometryNodeObjectInfo", make.node("GeometryNodeSelfObject"))
        stood = OwnMoves.PLACE.wired(make)
        taken = make.node("GeometryNodeSwitch", make.given[OwnMoves.BACK], matrix(inverse(here), stood), matrix(inverse(stood), here), input_type="MATRIX")
        make.put(make.node("FunctionNodeTransformPoint", make.node("GeometryNodeInputPosition"), taken))

    @classmethod
    def wear(cls, obj: Any) -> None:
        """Give *obj* the pair, on either side of its Armature modifiers; :meth:`stand` says
        their places, once everything stands."""
        skins = cls._skins(obj)
        for name, at in ((cls.AFTER, skins[-1] + 1), (cls.BEFORE, skins[0])):
            cls.GROUP.wear(obj, name, {cls.BACK: name == cls.AFTER})
            obj.modifiers.move(len(obj.modifiers) - 1, at)

    @classmethod
    def stand(cls, obj: Any, bound: Any, space: Optional[Any], counted: Any, laid_on: bool = False) -> None:
        """Say where *obj* was bound, in its armature's space, and where its skin counts from,
        in that of *space* (``None``: the world). One that something stands on (*laid_on*) reads
        an armature by an empty that stands as it does (``RigUtils.frame_on``): that may move a
        bone of it, and Blender would have the mesh wait for them all."""
        before, after = cls._pair(obj)
        for modifier, held, place in ((before, obj.modifiers[cls._skins(obj)[0]].object, bound), (after, space, counted)):
            cls.PLACE.give(modifier, RigUtils.frame_on(held) if laid_on and held is not None and held.type == "ARMATURE" else held, place)
        obj.update_tag()  # an input set by its key tells Blender nothing

    @classmethod
    def read(cls, obj: Any, on: Callable[[Any], bool] = lambda modifier: modifier.show_viewport) -> Optional[OwnMove]:
        """The places of the skinned mesh *obj* its object moves too; ``None`` for any other,
        one whose pair is not whole or is off among them (*on*: whether a modifier is on)."""
        pair = cls._pair(obj)
        if pair is None or not all(map(on, pair)):
            return None
        (armature, bound), (space, counted) = ((held.parent if held is not None and held.get("rig_graph") == "frame" else held, place) for held, place in map(cls.PLACE.read, pair))
        return OwnMove(armature, bound, space, counted, tuple(modifier.name for modifier in pair))

    @classmethod
    def past(cls, obj: Any) -> int:
        """Where among *obj*'s modifiers it stands where its object does: past the pair, or
        ahead of all of them where it wears none."""
        pair = cls._pair(obj)
        return 0 if pair is None else obj.modifiers.find(pair[1].name) + 1

    @staticmethod
    def _skins(obj: Any) -> List[int]:
        return [at for at, modifier in enumerate(obj.modifiers) if modifier.type == "ARMATURE" and modifier.object is not None]

    @classmethod
    def _pair(cls, obj: Any) -> Optional[Any]:
        """The two modifiers next to *obj*'s skin, one before it and one after."""
        skins = cls._skins(obj) if obj.type == "MESH" else []
        if not skins or not skins[0] or skins[-1] + 1 == len(obj.modifiers):
            return None
        pair = obj.modifiers[skins[0] - 1], obj.modifiers[skins[-1] + 1]
        backs = [bool(NodeInputs(held)[cls.BACK]) if cls.GROUP.worn(held) else None for held in pair]
        return pair if backs == [False, True] else None


OwnMoves.GROUP = NodeGroup(
    "maya_own_move",
    [*OwnMoves.PLACE.inputs(), (OwnMoves.BACK, "NodeSocketBool", False)],
    OwnMoves._wire,
)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
