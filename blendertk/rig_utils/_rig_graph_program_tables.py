# !/usr/bin/python
# coding=utf-8
"""The tables a program reads (``ptk.RigProgram.lookup``), in Blender: data, not nodes.

A table's numbers are attributes of the mesh its program's modifier is on, a point a value
(:class:`_ProgramTable`), where the Spreadsheet shows them; what reads one is a node group a
file holds once, whatever its size.

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

import functools
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

from blendertk.node_utils._node_groups import NodeGroup, Wiring


class _ProgramTable(NodeGroup):
    """The node group that reads a table of one form and count of axes: the sum of its values,
    each by its weight on every axis. Of points, that is how near a value's point lies to where
    the axis is read, between the two points beside it; of a series, the Chebyshev polynomial
    of its degree.

    Table *k* is the attribute ``table<k>`` of the program's mesh, and where each value stands
    along an axis (its point, or its degree) ``table<k>.<axis>``. Points of the mesh past a
    table's last hold zeros of its first.
    """

    NAMES = {"axes": "Table", "domain": "Series"}

    @classmethod
    @functools.lru_cache(maxsize=None)
    def of(cls, form: str, axes: int) -> "_ProgramTable":
        """The one group of *form* (``axes`` or ``domain``, the table's own word) and *axes*."""
        return cls(form, axes)

    def __init__(self, form: str, axes: int):
        self.form, self.axes = form, axes
        inputs: List[Tuple[Any, ...]] = [("Table", "NodeSocketString", "table")]
        for axis in range(axes):
            inputs.append((f"At {axis}", "NodeSocketFloat", 0.0))
            if form == "domain":
                inputs += [(f"Low {axis}", "NodeSocketFloat", -1.0), (f"High {axis}", "NodeSocketFloat", 1.0)]
        super().__init__(self.NAMES[form], inputs, self._formula, gives=[("Value", "NodeSocketFloat")])

    @classmethod
    def like(cls, tree: Any) -> Iterator["_ProgramTable"]:
        """The one *tree* may be, by its inputs (:meth:`is_one` says whether it is)."""
        names = [name for name, _socket in cls._face(tree)]
        axes = sum(name.startswith("At ") for name in names)
        if axes and "Table" in names:
            yield cls.of("domain" if "Low 0" in names else "axes", axes)

    def _formula(self, w: Wiring) -> None:
        held = w.node("GeometryNodeInputNamedAttribute", w.given["Table"])
        for axis in range(self.axes):
            named = w.node("FunctionNodeReplaceString", f"table.{axis}", "table", w.given["Table"])
            stands = w.node("GeometryNodeInputNamedAttribute", named)
            held = w.one("MULTIPLY", held, (self._near if self.form == "axes" else self._degree)(w, axis, stands))
        w.give(self._over(w, "Sum", held))

    @staticmethod
    def _over(w: Wiring, what: str, value: Any, where: Any = None) -> Any:
        """*what* of *value* over the mesh's points, *where* it holds."""
        made = w.tree.nodes.new("GeometryNodeAttributeStatistic")
        w.feed(made, w.given["Geometry"], where, value)
        return made.outputs[what]

    def _near(self, w: Wiring, axis: int, stands: Any) -> Any:
        at = w.node("ShaderNodeClamp", w.given[f"At {axis}"], self._over(w, "Min", stands), self._over(w, "Max", stands))
        low = self._over(w, "Max", stands, w.node("FunctionNodeCompare", stands, at, operation="LESS_EQUAL"))
        high = self._over(w, "Min", stands, w.node("FunctionNodeCompare", stands, at, operation="GREATER_EQUAL"))
        share = w.one("DIVIDE", w.one("SUBTRACT", at, low), w.one("SUBTRACT", high, low))
        weights = (low, w.one("SUBTRACT", 1.0, share)), (high, share)
        return w.total(*(w.one("MULTIPLY", w.node("FunctionNodeCompare", stands, point, 0.0, operation="EQUAL"), weight) for point, weight in weights))

    def _degree(self, w: Wiring, axis: int, stands: Any) -> Any:
        at, low, high = (w.given[f"{name} {axis}"] for name in ("At", "Low", "High"))
        whole = w.one("DIVIDE", w.one("SUBTRACT", w.one("SUBTRACT", w.one("MULTIPLY", at, 2.0), low), high), w.one("SUBTRACT", high, low))
        return w.one("COSINE", w.one("MULTIPLY", stands, w.one("ARCCOSINE", w.node("ShaderNodeClamp", whole, -1.0, 1.0))))

    # -- the data ---------------------------------------------------------------------

    @classmethod
    def hold(cls, mesh: Any, tables: Sequence[Mapping[str, Any]]) -> None:
        """Hold *tables* on the empty *mesh*, in order."""
        held = [cls._points(table) for table in tables]
        count = max(map(len, held), default=0)
        mesh.vertices.add(count)
        for k, rows in enumerate(held):
            rows = rows + [(*rows[0][:-1], 0.0)] * (count - len(rows))
            for column, name in enumerate([*(f"table{k}.{axis}" for axis in range(len(rows[0]) - 1)), f"table{k}"]):
                mesh.attributes.new(name, "FLOAT", "POINT").data.foreach_set("value", [row[column] for row in rows])

    @classmethod
    def _points(cls, table: Mapping[str, Any]) -> List[Tuple[float, ...]]:
        """Each value of *table* after where it stands on each axis."""

        def walk(nested: Any, axis: int, at: Tuple[float, ...]) -> List[Tuple[float, ...]]:
            if not isinstance(nested, (list, tuple)):
                return [(*at, float(nested))]
            points = table["axes"][axis] if "axes" in table else range(len(nested))
            return [row for point, inner in zip(points, nested) for row in walk(inner, axis + 1, (*at, float(point)))]

        return walk(table["values"] if "axes" in table else table["terms"], 0, ())

    def call(self, node: Any) -> Tuple[int, Optional[List[List[float]]]]:
        """``(the table the group's *node* reads, a series' domain)``."""
        number = int(str(node.inputs["Table"].default_value)[len("table") :])
        if self.form == "axes":
            return number, None
        return number, [[float(node.inputs[f"{end} {axis}"].default_value) for end in ("Low", "High")] for axis in range(self.axes)]

    @classmethod
    def held(cls, mesh: Any, number: int, axes: int, domain: Optional[List[List[float]]] = None) -> Dict[str, Any]:
        """Table *number* as *mesh* holds it (:meth:`hold`): of points, or a series over its
        *domain*."""
        columns = []
        for name in [*(f"table{number}.{axis}" for axis in range(axes)), f"table{number}"]:
            columns.append([0.0] * len(mesh.vertices))
            mesh.attributes[name].data.foreach_get("value", columns[-1])
        values: Dict[Tuple[float, ...], float] = {}
        for row in zip(*columns):  # the first there: those past the table's last repeat its first
            values.setdefault(row[:-1], row[-1])
        points = [sorted({at[axis] for at in values}) for axis in range(axes)]

        def nested(at: Tuple[float, ...]) -> Any:
            return values[at] if len(at) == axes else [nested((*at, point)) for point in points[len(at)]]

        return {"axes": points, "values": nested(())} if domain is None else {"domain": domain, "terms": nested(())}
