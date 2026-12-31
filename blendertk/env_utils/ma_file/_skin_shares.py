# !/usr/bin/python
# coding=utf-8
"""The *Envelope* of a skin that plays, or of a mesh that moves on its own, both ways.

Maya has a skin take each point so much of the way its joints would, straight there from where the
point is without it (linear and dual quaternion alike, ``ptk.MaSkin.moved``). One share for good of
a mesh that stands where it was bound is a vertex group its Armature modifier takes
(``ptk.MaStack.share``). Any other is a node group on either side of that modifier: :data:`HELD`
holds each point as it is without the skin, :data:`SHARE` goes back to it by what the envelope
leaves, live with no Python.
"""

from typing import Any, Dict, List, NamedTuple, Tuple

import numpy as np
import pythontk as ptk

from blendertk.env_utils.ma_file._late_shapes import FramedGroup
from blendertk.env_utils.ma_file._own_moves import OwnMoves
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.node_utils._node_groups import Wiring
from blendertk.rig_utils._deform_numbers import DeformNumbers

#: The attribute that holds the points between the two.
POINTS = "unskinned_points"


class _Held(FramedGroup):
    """Holds each point as it comes."""

    def __init__(self) -> None:
        super().__init__("maya_skin_held", [], self._wired)

    @staticmethod
    def _wired(w: Wiring) -> None:
        w.give(w.node("GeometryNodeStoreNamedAttribute", w.given["Geometry"], None, POINTS, w.node("GeometryNodeInputPosition"), data_type="FLOAT_VECTOR", domain="POINT"))


class _Share(FramedGroup):
    """Leaves each point *envelope* of the way from where it was held to where it is."""

    places = True

    def __init__(self) -> None:
        super().__init__("maya_skin_envelope", [("envelope", "NodeSocketFloat", 1.0), (self.INTO, "NodeSocketBool", False), *self.BETWEEN.inputs()], self._wired)

    @classmethod
    def _wired(cls, w: Wiring) -> None:
        position = w.node("GeometryNodeInputPosition")
        start = w.node("FunctionNodeTransformPoint", cls._held(w, POINTS), cls._frame(w, cls.BETWEEN.wired(w)))
        w.move(position, start, w.one("SUBTRACT", 1.0, w.given["envelope"]))


HELD, SHARE = _Held(), _Share()


class SkinShares:
    """The skins of one file whose envelope is a step of its own (``ptk.MaStack.eased``), as they
    are made here (:class:`MaMaking`'s part)."""

    def __init__(self, nodes: Any, late: Any):
        """*nodes*: the scene's ``ptk.MaNodes``; *late*: what knows where a mesh stands by a step
        of it (``LateShapes``)."""
        self.nodes, self.late = nodes, late
        self._worn: List[Tuple[Any, Any]] = []  # [(a modifier made, its skinCluster)]

    def hold(self, obj: Any, uid: int) -> bool:
        """Hold the points of *obj*, the mesh node *uid*'s, ahead of its skin, where its envelope
        asks for it: whether it does (:meth:`wear`)."""
        skin = self.nodes.stack(uid).eased
        if skin is None or not self.late.can(obj, uid, skin):
            return False
        HELD.wear(obj, "Skin Held", {})
        return True

    def wear(self, obj: Any, uid: int) -> None:
        """Give *obj* its envelope, once it wears its skin."""
        skin = self.nodes.stack(uid).eased
        modifier = SHARE.wear(obj, ptk.MaDeformNumbers.SKIN, {"envelope": self.nodes.values.number(skin, "envelope", 1.0)})
        self._worn.append((modifier, skin))
        self.late.place(modifier, SHARE, uid, skin)

    def tie(self, shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Say what the envelope of each keys (*shapes*, by ``ptk.MaNodes.weighed``)."""
        for modifier, skin in self._worn:
            DeformNumbers.tie(modifier, skin, self.nodes, shapes)

    @staticmethod
    def past(obj: Any) -> int:
        """As ``OwnMoves.past``, and past the envelope of its skin."""
        at = OwnMoves.past(obj)
        return at + 1 if 0 < at < len(obj.modifiers) and SHARE.worn(obj.modifiers[at]) else at


class Eased(NamedTuple):
    """One modifier the file states as part of its mesh's ``skinCluster``."""

    modifier: Any

    caged = True  # beside a lattice's (``_lattices._Bend``): stated whatever it bends


class SkinShareStating:
    """The modifiers of the scene that are stated as the envelope of a ``skinCluster`` (``Bends``'s
    part)."""

    def __init__(self, places: Any, late: Any):
        """*places*: what states the scene (``ScenePlaces``, played); *late*: ``LateStating``."""
        self.places, self.late = places, late

    def read(self, obj: Any) -> Dict[str, Eased]:
        """``{a modifier's name: it}`` of the two about the one skin of *obj*: the second only where
        both are whole there, the skin takes all of each point by itself, and it goes back to where
        the file would; the first moves nothing."""
        found = {m.name: Eased(m) for m in obj.modifiers if HELD.worn(m)}
        states = self.places.states
        skins, own = [m.name for m in obj.modifiers if m.type == "ARMATURE" and (states.on(m) or not states.off(m))], self.places.own_move(obj)
        if not found or len(skins) != 1 or obj.modifiers[skins[0]].vertex_group:
            return found
        first, last = (obj.modifiers.find(name) for name in (own.worn if own is not None else skins * 2))
        pair = [obj.modifiers[at] for at in (first - 1, last + 1) if 0 <= at < len(obj.modifiers)]
        if len(pair) != 2 or not (HELD.worn(pair[0]) and SHARE.worn(pair[1])) or not all(map(states.whole, pair)):
            return found
        hangs = self.late._hangs(obj)
        frame, (into, between) = self.late._world(obj) if hangs else np.eye(4), SHARE.frame_of(pair[1])
        return {**found, pair[1].name: Eased(pair[1])} if frame is not None and into == hangs and ptk.MathUtils.is_near(frame, between, self.late.NEAR) else found

    def state(self, obj: Any, bends: Any, skin: Any) -> None:
        """Say the envelope of *skin*, the ``skinCluster`` stated of *obj*, where one of *bends*
        gives it."""
        modifier = next((bend.modifier for bend in bends.values() if isinstance(bend, Eased) and SHARE.worn(bend.modifier)), None)
        if modifier is not None:
            Shares.ease(self.places, skin, modifier)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
