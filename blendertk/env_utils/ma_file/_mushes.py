# !/usr/bin/python
# coding=utf-8
"""Maya's ``deltaMush`` both ways (``ptk.MaMush``).

One is a node group by Maya's formula (:data:`MUSH`), live with no Python. Blender's Corrective
Smooth smooths a mesh by the same steps and lays its detail back in another frame: it is stated
as the ``deltaMush`` of its settings, which bends near to it, and is one again at home, by what
only Blender says of it.
"""

from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.env_utils.ma_file._late_shapes import FramedGroup
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.node_utils._node_groups import NodeInputs, Wiring
from blendertk.rig_utils._deform_numbers import DeformNumbers


class _Mush(FramedGroup):
    """The node group that moves a mesh's points as a ``deltaMush`` does (``ptk.MaMush.moved``)."""

    #: The settings it takes, by Maya's names.
    SETTINGS = ("smoothingIterations", "smoothingStep", "pinBorderVertices", "displacement")

    def __init__(self) -> None:
        kinds = {int: "NodeSocketInt", float: "NodeSocketFloat", bool: "NodeSocketBool"}
        settings = [(name, kinds[type(own)], own) for name, (_short, own) in ptk.MaMush.SETTINGS.items() if name in self.SETTINGS]
        super().__init__("maya_deltaMush", [*settings, Shares.INPUT, ("envelope", "NodeSocketFloat", 1.0), (self.INTO, "NodeSocketBool", False), *self.BETWEEN.inputs()], self._wired)

    @classmethod
    def _wired(cls, w: Wiring) -> None:
        """Both the mesh and the mesh at rest are made smooth first; how far that stands from
        itself so smoothed is said in the frame its smooth mesh has at each point, and laid on the
        other in its own. A point no face holds (a lattice's) stays, as it does in Maya."""
        frame, position = cls._frame(w, cls.BETWEEN.wired(w)), w.node("GeometryNodeInputPosition")
        around = w.node("GeometryNodeInputMeshVertexNeighbors")
        alone = w.node("GeometryNodeFieldOnDomain", w.one("COMPARE", w.node("GeometryNodeInputMeshEdgeNeighbors"), 1.0, 0.1), domain="EDGE", data_type="FLOAT")
        pinned = w.times(w.given["pinBorderVertices"], w.one("GREATER_THAN", alone, 0.0))
        goes = w.times(w.given["smoothingStep"], ptk.MaMush.SHARE, w.one("SUBTRACT", 1.0, pinned))
        # a blur gives a point 1 and each neighbor this, then takes their mean
        weight = w.one("DIVIDE", goes, w.times(around, w.one("SUBTRACT", 1.0, goes)))
        now, rest = w.node("FunctionNodeTransformPoint", position, w.node("FunctionNodeInvertMatrix", frame)), cls._held(w, cls.REST)
        smooth = {name: w.node("GeometryNodeBlurAttribute", held, w.given["smoothingIterations"], weight, data_type="FLOAT_VECTOR") for name, held in (("now", now), ("rest", rest))}
        kept = w.tree.nodes.new("GeometryNodeCaptureAttribute")
        for name in smooth:
            kept.capture_items.new("VECTOR", name)
        w.feed(kept, w.given["Geometry"], **smooth)
        smooth = [kept.outputs[name] for name in smooth]
        detail = w.each("SUBTRACT", rest, smooth[1])
        here, there = (cls._axes(w, held) for held in smooth)
        point = smooth[0]
        for axis, was in zip(here, there):
            share = w.times(w.given["displacement"], w.node("ShaderNodeVectorMath", detail, was, operation="DOT_PRODUCT"))
            point = w.each("ADD", point, w.each("MULTIPLY", axis, w.three(share, share, share)))
        faced = w.one("GREATER_THAN", w.node("GeometryNodeInputMeshVertexNeighbors", out=1), 0.0)
        share = w.times(w.given[Shares.INPUT[0]], w.given["envelope"], faced)
        moved = w.each("SUBTRACT", w.node("FunctionNodeTransformPoint", point, frame), position)
        w.give(w.node("GeometryNodeSetPosition", kept.outputs["Geometry"], None, None, w.each("MULTIPLY", moved, w.three(share, share, share))))

    @staticmethod
    def _axes(w: Wiring, points: Any) -> Tuple[Any, Any, Any]:
        """The frame at each of *points*: up is what the corners of its faces span, along is the
        way to the next point of the first of them."""
        unit = lambda held: w.each("NORMALIZE", held)  # noqa: E731

        def beside(corner: Any, turn: int) -> Any:
            """The point *turn* on from that of the face corner *corner*."""
            at = w.node("GeometryNodeOffsetCornerInFace", corner, turn) if turn else corner
            return w.node("GeometryNodeFieldAtIndex", points, w.node("GeometryNodeVertexOfCorner", at), domain="POINT", data_type="FLOAT_VECTOR")

        corner = w.node("GeometryNodeInputIndex")
        own, after, before = (beside(corner, turn) for turn in (0, 1, -1))
        spans = w.each("CROSS_PRODUCT", w.each("SUBTRACT", after, own), w.each("SUBTRACT", before, own))
        up = unit(w.node("GeometryNodeFieldOnDomain", spans, domain="CORNER", data_type="FLOAT_VECTOR"))
        first = w.node("GeometryNodeCornersOfVertex", w.node("GeometryNodeInputIndex"))
        side = unit(w.each("CROSS_PRODUCT", up, w.each("SUBTRACT", beside(first, 1), points)))
        return w.each("CROSS_PRODUCT", side, up), up, side


MUSH = _Mush()


class Mushes:
    """The delta mushes of one file as they are made here (:class:`MaMaking`'s part)."""

    def __init__(self, nodes: Any, late: Any):
        """*nodes*: the scene's ``ptk.MaNodes``; *late*: what knows where a mesh stands by a step
        of it (``LateShapes``)."""
        self.nodes, self.late = nodes, late
        self._worn: List[Tuple[Any, Any]] = []  # [(a modifier made, its deltaMush)]

    def wear(self, obj: Any, step: Any, uid: int) -> None:
        """Give *obj* the modifier that moves it as the ``deltaMush`` *step* of the mesh node *uid*
        draws does, in its place among what deforms it."""
        values = self.nodes.values
        found = ptk.MaDeforms(values, self.nodes.nodes[uid].shape, self.nodes.mesh(uid)).mushes(step, apart=True)
        if found is None:
            return
        held, shares = found
        envelope, kind = values.number(step, "envelope", 1.0), values.get(step, held.MARK) if held.MARK in step.added else None
        if kind in ("SIMPLE", "LENGTH_WEIGHTED") and envelope == 1.0 and values.source(step, "envelope") is None and (shares == 1.0).all():
            modifier = obj.modifiers.new(step.name, "CORRECTIVE_SMOOTH")
            modifier.smooth_type, modifier.iterations, modifier.factor = kind, held.settings["smoothingIterations"], held.settings["smoothingStep"] * held.SHARE
            modifier.use_pin_boundary, modifier.scale = held.settings["pinBorderVertices"], held.settings["displacement"]
            return
        if not self.late.turns(obj, uid, step):
            return
        obj.add_rest_position_attribute = True
        modifier = MUSH.wear(obj, step.name, {**{name: held.settings[name] for name in MUSH.SETTINGS}, "envelope": envelope})
        Shares.wear(modifier, shares)
        self._worn.append((modifier, step))
        self.late.place(modifier, MUSH, uid, step)

    def tie(self, shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Say what the envelope of each keys (*shapes*, by ``ptk.MaNodes.weighed``)."""
        for modifier, step in self._worn:
            DeformNumbers.tie(modifier, step, self.nodes, shapes)


class Mushed(NamedTuple):
    """One modifier the file states as a ``deltaMush``."""

    modifier: Any
    settings: Mapping[str, Any]
    shares: Optional[Any] = None  # how much it takes of each point; ``None``: all of each
    kind: str = ""  # how Blender's own weighs an edge; empty of one by Maya's formula

    caged = True  # beside a lattice's (``_lattices._Bend``): stated whatever it bends


class MushStating:
    """The modifiers of the scene that are stated as ``deltaMush`` deformers (``Bends``'s part):
    the node group :data:`MUSH`, and a Corrective Smooth that counts from the mesh's own rest,
    smooths each point alike and is set for good."""

    #: How far from one size in all directions a mesh may stand for its smoothing to be the same
    #: in any space.
    NEAR = 1e-5

    def __init__(self, places: Any, shares: Shares):
        """*places*: what states the scene (``ScenePlaces``, played); *shares*: what is painted."""
        self.places, self.shares = places, shares

    def read(self, modifier: Any, skinned: bool) -> Optional[Mushed]:
        """*modifier* as a ``deltaMush``; ``None`` where it is none, or the file cannot hold it.
        *skinned*: a skin moves the mesh before it."""
        own, obj = modifier.type == "CORRECTIVE_SMOOTH", modifier.id_data
        if not (own or MUSH.worn(modifier)) or DeformNumbers.plays(modifier, () if own else ("envelope",)):
            return None
        if own:
            if modifier.rest_source != "ORCO" or modifier.vertex_group or modifier.use_only_smooth or not self._even(obj, skinned):
                return None
            settings = {
                "smoothingIterations": modifier.iterations,
                "smoothingStep": float(f"{modifier.factor / ptk.MaMush.SHARE:.7g}"),
                "pinBorderVertices": modifier.use_pin_boundary,
                "displacement": float(f"{modifier.scale:.7g}"),
            }
            return Mushed(modifier, settings, None, modifier.smooth_type) if 0.0 <= settings["smoothingStep"] <= 1.0 else None
        into, between = MUSH.frame_of(modifier)
        if not obj.add_rest_position_attribute or into != (skinned and self.places.bends.late._hangs(obj)) or not self._even(obj, skinned, between):
            return None
        inputs = NodeInputs(modifier)
        settings = {name: float(f"{inputs[name]:.7g}") if name in ("smoothingStep", "displacement") else inputs[name] for name in MUSH.SETTINGS}
        return Mushed(modifier, settings, Shares.read(modifier))

    def _even(self, obj: Any, skinned: bool, between: Optional[Any] = None) -> bool:
        """Whether the space the points of *obj* are smoothed in is its node's in the file but for
        a turn, a move and a size: a smoothing is the same in both then. *between* takes it to the
        points, or to the world where the mesh hangs on its skeleton; ``None``: it is theirs. A
        lattice, which has no face to smooth, comes out as it was in any."""
        if not len(obj.data.polygons):
            return True
        held, places = np.eye(3)[None] if between is None else np.linalg.inv(between[:3, :3])[None], self.places
        if skinned and places.bends.late._hangs(obj):
            node = np.linalg.inv(places.upright)[:3, :3] @ np.asarray(places.nodes[obj].world, "f8")[:, :3, :3]
            held = np.linalg.inv(np.array(obj.matrix_world, "f8")[:3, :3]) @ node[:1] if between is None else held @ node
        spread = np.swapaxes(held, 1, 2) @ held
        size = np.trace(spread, axis1=1, axis2=2)[:, None, None] / 3.0
        return bool(np.abs(spread / size - np.eye(3)).max() <= self.NEAR)

    def state(self, obj: Any, bend: Mushed, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """As ``Bends.state``."""
        ma, places, modifier = self.places.ma, self.places, bend.modifier
        node = ptk.MaMush.make(ma, ma.free_name(ptk.MaText.spelled(modifier.name), "deltaMush"), bend.settings)
        ma.wire(*last, node, "ip[0].ig")
        ma.wire(held, self.places.parts.OWN[held.type][0], node, "orggeom[0]")
        if bend.kind:
            ma.give(node, ptk.MaMush.MARK, bend.kind)
            return node, "og[0]"
        self.shares.state(held, node.name, node, 0, bend.shares)
        self.shares.ease(places, node, modifier)
        return node, "og[0]"


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
