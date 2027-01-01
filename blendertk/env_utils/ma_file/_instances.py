# !/usr/bin/python
# coding=utf-8
"""One deformed mesh drawn in several places.

Maya draws a shape under each transform it hangs under as its deformers leave it, wherever that
transform stands. Blender's modifiers deform a mesh where its own object stands, so two objects
of one mesh would each be bent by the rig from its own place. The object of each place but the
first wears one modifier instead: its points are those of the first's mesh, live, whether that
one shows or not; its materials stay its own. A mesh shown smooth it shows so itself first
(``Smooths``), for the points it is given are the smooth ones; the points of a NURBS surface are
those beside what that draws (``NurbsCage``), and the copy draws the surface of them itself.
"""

from __future__ import annotations

from typing import Any, Optional

from blendertk.env_utils.ma_file._smooths import Smooths
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.node_utils._nurbs_surface import NurbsCage


class Instances:
    """The objects that draw another's deformed mesh."""

    #: The input that names the object whose mesh is drawn.
    OF = "Object"
    NAME = "Instance"
    #: What draws another's mesh, and what draws the points of another's surface (``NurbsCage``).
    GROUP: NodeGroup
    BY_NET: NodeGroup

    @staticmethod
    def _wire(make: Wiring, by_net: bool = False) -> None:
        """Take each point from the other's mesh, or, *by_net*, from the surface it draws."""
        tree = make.tree
        drawn = tree.nodes.new("GeometryNodeObjectInfo")
        drawn.transform_space = "ORIGINAL"  # in its own space, wherever it stands
        tree.links.new(make.given[Instances.OF], drawn.inputs["Object"])
        shape = drawn.outputs["Geometry"]
        points = make.node(
            "GeometryNodeSampleIndex",
            NurbsCage.net(make, shape)[0] if by_net else shape,
            make.node("GeometryNodeInputPosition"),
            make.node("GeometryNodeInputIndex"),
            data_type="FLOAT_VECTOR",
            domain="POINT",
        )
        make.put(points)

    @classmethod
    def wear(cls, obj: Any, source: Any, by_net: bool = False) -> None:
        """Have *obj* draw the points *source* does, of the same mesh, or, *by_net*, have those of the
        surface *source* draws."""
        (cls.BY_NET if by_net else cls.GROUP).wear(obj, cls.NAME, {cls.OF: source})

    @classmethod
    def is_one(cls, modifier: Any) -> bool:
        """Whether *modifier* is what draws another's mesh, or has the points of another's surface."""
        return cls.GROUP.worn(modifier) or cls.BY_NET.worn(modifier)

    @classmethod
    def source(cls, obj: Any) -> Optional[Any]:
        """The object whose mesh *obj* draws; ``None`` where it draws its own, or where a
        person changed it since: another modifier, a mesh of other points or faces, one shown
        otherwise smooth, or another surface of its points."""
        if obj.type != "MESH":
            return None
        surface = NurbsCage.of(obj)
        shaping = [m for m in obj.modifiers if m.show_viewport and not Smooths.is_one(m) and m != surface]
        if len(shaping) != 1 or not (cls.GROUP if surface is None else cls.BY_NET).worn(shaping[0]):
            return None
        source = NodeInputs(shaping[0])[cls.OF]
        if source is None or source.type != "MESH" or source is obj:
            return None
        if Smooths.look(source) != Smooths.look(obj) or NurbsCage.look(source) != NurbsCage.look(obj):
            return None
        mine, its = obj.data, source.data
        return source if (len(mine.vertices), len(mine.polygons), len(mine.loops)) == (len(its.vertices), len(its.polygons), len(its.loops)) else None


Instances.GROUP = NodeGroup("maya_instance", [(Instances.OF, "NodeSocketObject", None)], Instances._wire)
Instances.BY_NET = NodeGroup("maya_instance_net", [(Instances.OF, "NodeSocketObject", None)], lambda make: Instances._wire(make, True))


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
