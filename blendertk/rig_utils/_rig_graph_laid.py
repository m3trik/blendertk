# !/usr/bin/python
# coding=utf-8
"""What a curve or a NURBS surface lays, and what a mesh lays axis after axis, in Blender, both ways (a
``transform/surface`` record of a ``curve``, of a surface's cage, or with ``by_axis``).

A node a mesh lays by its whole place is Blender's own Shrinkwrap, which takes no curve, and a mesh
made of one, or of a surface, has the node step from point to point of it. What a constraint takes along over a
ground that stands still, a car's wheels, Maya lays another way (``ptk.MaEval.by_axis``): by its
whole place, then again by each axis of that alone, from where the last left it. No stack of
Blender's constraints does, for each step reads the place the node was given, which a constraint
has moved it from. So it is one Geometry Nodes group of no Python, *Surface by Axis*
(:data:`BY_AXIS`), a scene's nodes share. The place it was given is an empty's, on which what
places the node is built (``RigGraphBuilder._head_stand``), and the group stands in the frame that
one's channels are told in, which are the axes Maya goes by. On a NURBS surface it is one of its own
(:data:`ON_SURFACE`), for the finding of a place there is a formula as long again.

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import pythontk as ptk

from blendertk.node_utils._node_groups import NodeInputs, PlacingGroup, Wiring
from blendertk.node_utils._nurbs_surface import NEAREST, NurbsCage
from blendertk.rig_utils._rig_graph_paths import CURVE_TANGENT
from blendertk.rig_utils._rig_graph_rivets import _RigGraphRivetReading, _RigGraphRivetsInternal
from blendertk.rig_utils._rig_utils import RigUtils


class _ByAxisWiring(Wiring):
    """The formula of the *Surface by Axis* node group (:data:`BY_AXIS`), ``ptk.MaEval``'s."""

    #: The point's attribute that holds where the node is laid.
    STANDS = "laid"

    def lay(self) -> None:
        """The whole of it: the nearest place of the surface to the whole place the node is given,
        then to that one's along each axis in turn, where one is said."""
        given, each = self.given, self.each
        shape, frame = self.placed("Surface"), self.placed("Surface").outputs["Transform"]
        shape.transform_space = "ORIGINAL"  # as it is told, so one that stands still is sorted once for all frames
        surface = shape.outputs["Geometry"], frame, self.node("FunctionNodeInvertMatrix", frame), shape.outputs["Transform"]
        place, held = self.placed("Place").outputs["Location"], lambda spot: each("MINIMUM", each("MAXIMUM", spot, given["Least"]), given["Most"])
        stands = self._nearest(*surface, held(place))
        for axis in map(given.__getitem__, _ByAxis.AXES):
            along = self._toward(stands, self._nearest(*surface, held(self._toward(stands, place, axis))), axis)
            stands = self.node("GeometryNodeSwitch", self.one("GREATER_THAN", each("LENGTH", axis), 0.0), stands, along, input_type="VECTOR")
        self.stand(self.node("FunctionNodeCombineTransform", stands), self.STANDS)

    def _toward(self, one: Any, other: Any, axis: Any) -> Any:
        """The place *one*, but along *axis* the *other*."""
        return self.each("ADD", one, self.each("MULTIPLY", self.each("SUBTRACT", other, one), axis))

    def _nearest(self, shape: Any, frame: Any, back: Any, world: Any, spot: Any) -> Any:
        """The place of *shape*, which stands at *frame* (*back* the way there undone), nearest to
        *spot*; a *hook*, as :class:`_OnSurfaceWiring` has it of a surface. Here, of a mesh looked for in its own space, as Maya does and as a Shrinkwrap does; of a
        curve in the *world* it has there, as Maya does (:data:`CURVE_TANGENT`)."""
        spot = self.node("FunctionNodeTransformPoint", spot, back)
        faces = self.node("GeometryNodeProximity", shape, None, spot, target_element="FACES")
        curve = self.part(CURVE_TANGENT, self.given["Surface"], world, self.node("FunctionNodeCombineTransform", self.node("FunctionNodeTransformPoint", spot, world)))[1]
        curve = self.node("FunctionNodeTransformPoint", curve, self.node("FunctionNodeInvertMatrix", world))
        drawn = self.one("GREATER_THAN", self.node("GeometryNodeAttributeDomainSize", shape, component="CURVE"), 0.0)
        return self.node("FunctionNodeTransformPoint", self.node("GeometryNodeSwitch", drawn, faces, curve, input_type="VECTOR"), frame)


class _OnSurfaceWiring(_ByAxisWiring):
    """The same on a NURBS surface, whose cage is the object given (``_nurbs_surface``)."""

    def _nearest(self, shape: Any, frame: Any, back: Any, world: Any, spot: Any) -> Any:
        """Its base's *hook*: the place of the surface nearest to *spot* in the *world* it has there, as
        Maya looks for it."""
        goal = self.node("FunctionNodeTransformPoint", self.node("FunctionNodeTransformPoint", spot, back), world)
        return self.node("FunctionNodeTransformPoint", self.part(NEAREST, shape, world, goal)[1], frame)


class _ByAxis(PlacingGroup):
    """The *Surface by Axis* node group, or, of another *wiring*, the one that is *called* so."""

    STANDS, WITHIN = _ByAxisWiring.STANDS, True
    #: The axes it goes by, each in its turn; one at none is left out.
    AXES = ("First Axis", "Second Axis", "Third Axis")
    #: Past any place: a limit that is none.
    FAR = 1e9
    INPUTS = (
        ("Surface", "NodeSocketObject", None),
        ("Place", "NodeSocketObject", None),
        *((name, "NodeSocketVector", (0.0, 0.0, 0.0)) for name in AXES),
        ("Least", "NodeSocketVector", (-FAR,) * 3),
        ("Most", "NodeSocketVector", (FAR,) * 3),
    )

    def __init__(self, called: str, wiring: type) -> None:
        self.WIRING = wiring
        super().__init__(called, self.INPUTS, wiring.lay, mesh=False)


BY_AXIS, ON_SURFACE = _ByAxis("Surface by Axis", _ByAxisWiring), _ByAxis("NURBS Surface by Axis", _OnSurfaceWiring)


class _RigGraphLaidInternal(_RigGraphRivetsInternal):
    """The builder's half."""

    #: The kind of object the source of each role is that something goes by the shape of.
    SHAPES = {"surface": "MESH", "curve": "CURVE"}

    def _lays_past(self, record: Any) -> bool:
        """Whether *record* lays its node by a group, past the place it is given: a mesh by axes, a
        curve or a NURBS surface always."""
        if record.key != "transform/surface":
            return False
        on = [source for source in record.sources if source.get("role") in self.SHAPES]
        return bool(record.params.get("by_axis")) or any(source["role"] == "curve" or NurbsCage.of(self._own_object(source["id"])) is not None for source in on)

    def _lay_by_axis(self, record: Any, axes: Sequence[str], shape: Any) -> Any:
        """The constraint by which the target of the surface *record* is laid on *shape*, by its
        whole place and then along its channels *axes*, one after another: the target copies what
        rides a *Surface by Axis*, or, on a NURBS surface, its like there, which stands at the place it
        is given where that lets go."""
        node_id = record.target["id"]
        place, owner = self._head_stand(node_id, under=True), self._landed(node_id)
        if place is None:
            raise ptk.RigRefusal(f"{node_id}: laid past the place it is given, and placed by more than constraints that copy")
        given: Dict[str, Any] = {"Surface": shape, "Place": place}
        for name, letter in zip(BY_AXIS.AXES, axes):
            index = self._channel_target(f"{node_id}.translate.{letter}")[2]
            given[name] = tuple(float(index == at) for at in range(3))
        held = RigUtils.limits_of(owner)
        for name, side, none in (("Least", 0, -BY_AXIS.FAR), ("Most", 1, BY_AXIS.FAR)):
            ends = [held.get(("location", index), (None, None))[side] for index in range(3)]
            given[name] = tuple(none if end is None else end for end in ends)
        rider = self._under[self._node_key(node_id)] = self._ride_group(record, BY_AXIS if NurbsCage.of(shape) is None else ON_SURFACE, False, given, {}, beside=place)
        RigUtils.limits_last(owner)  # it is told for what lays its node now that a group holds it
        self._constrain_to(rider, "COPY_LOCATION", place)
        return rider.constraints[-1]  # what lays it is put past what places it (``RigUtils.surface_order``)


class _RigGraphLaidReading(_RigGraphRivetReading):
    """The reader's half."""

    LAYING = (BY_AXIS, ON_SURFACE)
    PLACING = (*_RigGraphRivetReading.PLACING, *LAYING)

    @classmethod
    def lays_by_axis(cls, con: Any) -> Optional[Any]:
        """The modifier of the *Surface by Axis*, or its like on a NURBS surface, the constraint *con*
        lays its owner by, if any."""
        run = cls._runs(con)
        return None if run is None else next(filter(None, (group.modifier(run) for group in cls.LAYING)), None)

    @classmethod
    def lays_on(cls, con: Any) -> Optional[Any]:
        """The object the constraint *con* lays its owner on: a Shrinkwrap's target, or the mesh, the
        curve or the NURBS surface of a group (:attr:`LAYING`)."""
        if con.type == "SHRINKWRAP":
            return con.target
        modifier = cls.lays_by_axis(con)
        return None if modifier is None else NodeInputs(modifier)["Surface"]

    @classmethod
    def _laid_from(cls, con: Any) -> Optional[Any]:
        """The node whose given place the group behind *con* reads (:meth:`_twin_of`), if any."""
        modifier = cls.lays_by_axis(con)
        return None if modifier is None else cls._twin_of(NodeInputs(modifier)["Place"])

    @classmethod
    def _stands_laid(cls, held: Any) -> Optional[Any]:
        """The node that the builder's helper *held* stands for where a *Surface by Axis* lays it;
        None for anything else."""
        return next(filter(None, map(cls._laid_from, held.constraints)), None) if cls._is_part(held) else None

    @classmethod
    def _axes_laid(cls, con: Any) -> List[str]:
        """The channels *con* lays its owner along in turn; none where it does by the whole place."""
        modifier = cls.lays_by_axis(con)
        if modifier is None:
            return []
        inputs = NodeInputs(modifier)
        told = [list(inputs[name]) for name in BY_AXIS.AXES]
        return ["xyz"[axis.index(1.0)] for axis in told if 1.0 in axis]
