# !/usr/bin/python
# coding=utf-8
"""What goes by a NURBS surface in a rig graph, in Blender: the frame a pin has on it
(:data:`SURFACE_PIN`), and the way it points an aim that goes by how it faces
(:data:`SURFACE_FACING`). Each is what its like is on a mesh (``_rig_graph_rivets``), read off the
points of the surface's cage (``node_utils._nurbs_surface``), which has no map and no faces."""

from __future__ import annotations

from typing import Any

from blendertk.node_utils._node_groups import NodeGroup
from blendertk.node_utils._nurbs_surface import NEAREST, PLACE, _SurfaceWiring
from blendertk.rig_utils._aim_matrix import WayGroup, WayWiring


class _SurfaceWayWiring(WayWiring, _SurfaceWiring):
    """The formulas of the groups here, which are ``MaNurbsRivet``'s (pythontk's ``ma_rivets``)."""

    def pin(self) -> None:
        """The whole of a *NURBS Surface Pin*: X off the surface, Z the way U runs, in its own space."""
        given, each = self.given, self.each
        points, _space = self._laid()
        place, along, beside, *_bends = self.part(PLACE, points, given["U Value"], given["V Value"])
        turn = self.node("FunctionNodeAxesToRotation", each("CROSS_PRODUCT", along, beside), along, primary_axis="X", secondary_axis="Z")
        self.give(self.node("FunctionNodeCombineTransform", place, turn))

    def faces(self) -> None:
        """The whole of a *NURBS Surface Normal*: the way the surface faces at the place of it nearest to
        the *Place* in the world, on the side it does in its own space, one long, as Maya's
        ``normalConstraint`` weighs it."""
        given, shape = self.given, self.placed("Surface")
        shape.transform_space = "ORIGINAL"
        goal = self.node("FunctionNodeTransformPoint", (0.0, 0.0, 0.0), given["Place"])
        _spot, _place, *ways = self.part(NEAREST, shape.outputs["Geometry"], given["World"], goal)
        reverse = self.node("FunctionNodeTransposeMatrix", self.node("FunctionNodeInvertMatrix", given["World"]))
        self.point(self.each("NORMALIZE", self.node("FunctionNodeTransformDirection", self.each("CROSS_PRODUCT", *ways), reverse)))


class _SurfacePin(NodeGroup):
    """The *NURBS Surface Pin* node group, its inputs named as those of a *UV Pin* are."""

    WIRING = _SurfaceWayWiring
    INPUTS = (
        ("Surface", "NodeSocketObject", None),
        ("U Value", "NodeSocketFloat", 0.5),
        ("V Value", "NodeSocketFloat", 0.5),
    )

    def __init__(self) -> None:
        super().__init__("NURBS Surface Pin", self.INPUTS, _SurfaceWayWiring.pin, mesh=False, gives=(("Matrix", "NodeSocketMatrix"),))


SURFACE_PIN: Any = _SurfacePin()

#: The way a surface points an aim that goes by it (``_AimSpace``), after the ways of those before.
SURFACE_FACING: Any = WayGroup("NURBS Surface Normal", _SurfaceWayWiring, _SurfaceWayWiring.faces, "Surface")


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
