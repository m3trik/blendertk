# !/usr/bin/python
# coding=utf-8
"""A NURBS surface whose points are a mesh's (:class:`NurbsCage`): what Blender's own surface
object has no weights, no modifiers and no knots of its own for.

The mesh is the net of the surface's points, one vertex each, so a skin, shape keys, a lattice or
a hand moves them as it does any mesh's. A Geometry Nodes group of no Python, *NURBS Surface*
(:data:`SURFACE`), last on it, draws the surface those points give (``ptk.MaNurbsSurface``'s
formula, exact), and hands the points on beside it for what rides the surface: *Surface Rivet*
(:data:`SURFACE_RIVET`) stands an object at a place of it, told by how far along each of its two
ways it is, and turns it with the surface there.

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, PlacingGroup, Wiring

#: The attributes of a cage's vertices: the knots of each way, by their number, and how hard each
#: point pulls. None: the knots stand evenly, held at an open end, and all pull alike. Of a way that
#: comes round, one turn of its knots, from where it starts to where it does again: the rest are
#: those, a turn on or back. So there are more vertices than either way has knots to say, always, and
#: the number after the last knot is less than that: a net a person gives or takes points of has as
#: many knots as before, which are none of its own (:data:`SAID`), and stands on even ones.
KNOTS, WEIGHT = ("knot_u", "knot_v"), "nurbs_weight"
#: Those of the points beside the drawn surface: its knot along U of each one's number, that along
#: V, and how hard the point pulls; and, on each, the degree along U and V, the points along each,
#: whether each comes round, and whether any pulls harder than another.
NET, SIDES = "surface_net", "surface_sides"


class _SurfaceWiring(Wiring):
    """The formula of the groups here, which is ``ptk.MaNurbsSurface``'s. How much each of the
    ``degree + 1`` points along a way has of a place, and how that changes there, is one matrix
    (:data:`BASIS`): the first eight numbers the shares, the last eight the changes. A tree is
    worked out anew each frame and each node of it costs, so a formula is written out to the
    highest degree Maya has, and what a lower one leaves of it is never asked for."""

    #: How near two points of its edges are one, of how far off they stand: what single precision leaves.
    ONE = 1e-6
    #: The highest degree Maya makes a surface of.
    HIGHEST = 7
    #: The points past a net's own that hold but knots: a way that comes round has more of these than
    #: it has points, by twice its degree less one.
    SPARE = 2 * HIGHEST

    # ------------------------------------------------------------------------- words
    def _named(self, name: str, kind: str = "FLOAT") -> Any:
        return self.node("GeometryNodeInputNamedAttribute", name, data_type=kind)

    def _store(self, geometry: Any, name: str, value: Any, kind: str = "FLOAT", domain: str = "POINT") -> Any:
        return self.node("GeometryNodeStoreNamedAttribute", geometry, None, name, value, data_type=kind, domain=domain)

    def _at(self, geometry: Any, field: Any, index: Any, kind: str = "FLOAT") -> Any:
        """The *field* of the one point *index* of *geometry*."""
        return self.node("GeometryNodeSampleIndex", geometry, field, index, data_type=kind, domain="POINT")

    def _whole(self, op: str, *feeds: Any) -> Any:
        """One sum of whole numbers."""
        return self.node("FunctionNodeIntegerMath", *feeds, operation=op)

    def _scaled(self, way: Any, by: Any) -> Any:
        return self.each("SCALE", way, by)

    def _is(self, op: str, a: Any, b: Any, kind: str = "INT") -> Any:
        return self.node("FunctionNodeCompare", a, b, data_type=kind, operation=op)

    def _both(self, op: str, *feeds: Any) -> Any:
        return self.node("FunctionNodeBooleanMath", *feeds, operation=op)

    def _either(self, test: Any, yes: Any, no: Any, kind: str = "FLOAT") -> Any:
        return self.node("GeometryNodeSwitch", test, no, yes, input_type=kind)

    def _points(self, count: Any) -> Any:
        """*count* points of no size: Blender draws one of any as a ball."""
        return self.node("GeometryNodePoints", count, None, 0.0)

    def _count(self, geometry: Any, kind: str) -> Any:
        return self.node("GeometryNodeAttributeDomainSize", geometry, component=kind)

    def _mix(self, share: Any, low: Any, high: Any) -> Any:
        return self.node("ShaderNodeMix", share, low, high, data_type="FLOAT")

    def _sum(self, geometry: Any, field: Any, kind: str = "FLOAT") -> Any:
        return self.node("GeometryNodeAttributeStatistic", geometry, None, field, data_type=kind, domain="POINT", out=2)

    def _rounded(self, number: Any) -> Any:
        return self.node("FunctionNodeFloatToInt", number, rounding_mode="ROUND")

    def _matrix(self, *numbers: Any) -> Any:
        return self.node("FunctionNodeCombineMatrix", *numbers, *[0.0] * (16 - len(numbers)))

    def _numbers(self, matrix: Any) -> List[Any]:
        made = self.tree.nodes.new("FunctionNodeSeparateMatrix")
        self.tree.links.new(matrix, made.inputs[0])
        return list(made.outputs)

    def _picked(self, index: Any, held: Dict[int, Any]) -> Any:
        """The one of *held* whose number is *index*, 0 where none is: the rest is not worked out."""
        made = self.tree.nodes.new("GeometryNodeIndexSwitch")
        made.data_type = "FLOAT"
        while len(made.index_switch_items) <= max(held):
            made.index_switch_items.new()
        self.feed(made, index, *(held.get(at) for at in range(max(held) + 1)))
        return made.outputs[0]

    # ------------------------------------------------------------------- along one way
    def basis(self) -> None:
        """The whole of :data:`BASIS`: how much each point has of the *Place* in the span *First* of
        the *Knots*, how that changes there, and how the change does (Cox and de Boor's; *The NURBS
        Book*, A2.2 and A2.3)."""
        given, one = self.given, self.one
        degree, sides, places = given["Degree"], range(1, self.HIGHEST + 1), range(self.HIGHEST + 1)
        middle = self._whole("ADD", given["First"], degree)
        apart = {at: self.part(APART, given["Points"], given["Knot"], middle, at, given["Place"]) for at in sides}
        held, values, parts, turns = [1.0], {}, {}, {}
        for turn in sides:
            rows = [self.part(TURN, share, apart[row + 1][1], apart[turn - row][0]) for row, share in enumerate(held)]
            held = [rows[0][0], *(one("ADD", this[0], last[1]) for this, last in zip(rows[1:], rows)), rows[-1][1]]
            for row in range(turn + 1):
                values.setdefault(row, {})[turn] = held[row]
                parts.setdefault(row, {})[turn] = rows[row][2] if row < turn else 0.0
                if turn > 1 and row < turn:  # how the shares of the degree below change, over the same spans
                    slope = one("SUBTRACT", parts[row - 1][turn - 1] if row else 0.0, parts[row][turn - 1])
                    turns.setdefault(row, {})[turn] = one("DIVIDE", one("MULTIPLY", slope, turn - 1.0), one("ADD", apart[row + 1][1], apart[turn - row][0]))
        values, parts, turns = ([self._picked(degree, rows[row]) if row in rows else 0.0 for row in places] for rows in (values, parts, turns))
        slopes, bends = ([one("MULTIPLY", one("SUBTRACT", rows[row - 1] if row else 0.0, rows[row]), degree) for row in places] for rows in (parts, turns))
        self.give(self._matrix(*values, *slopes), self._matrix(*bends))

    def apart(self) -> None:
        """The whole of :data:`APART`: how far the *Place* is past the *At*-th knot below it, and how
        far before the one above."""
        given, whole = self.given, self._whole
        knots = [self._at(given["Points"], given["Knot"], at) for at in (whole("SUBTRACT", given["Middle"], given["At"]), whole("SUBTRACT", whole("ADD", given["Middle"], given["At"]), 1))]
        self.give(self.one("SUBTRACT", given["Place"], knots[0]), self.one("SUBTRACT", knots[1], given["Place"]))

    def turn(self) -> None:
        """The whole of :data:`TURN`: what a *Share* of one degree hands to its own of the next, to
        the one after that, and the part of it the two are of."""
        given, one = self.given, self.one
        part = one("DIVIDE", given["Share"], one("ADD", given["Above"], given["Below"]))
        self.give(one("MULTIPLY", part, given["Above"]), one("MULTIPLY", part, given["Below"]), part)

    def said(self) -> None:
        """The whole of :data:`SAID`: whether the numbers *Knot* of *Points* are the knots of a way of
        *Count* points: the first so many, as :meth:`NurbsCage.said` tells them."""
        given, whole, both = self.given, self._whole, self._both
        index, knot, degree = self.node("GeometryNodeInputIndex"), given["Knot"], given["Degree"]
        before = lambda by: self._at(given["Points"], knot, whole("SUBTRACT", index, by))  # noqa: E731
        ends = both("AND", self._is("GREATER_THAN", index, 0), self._is("LESS_THAN", knot, before(1), "FLOAT"))
        ends = both("OR", ends, both("AND", self._is("GREATER_EQUAL", index, degree), self._is("LESS_EQUAL", knot, before(degree), "FLOAT")))
        run = self.node("GeometryNodeAttributeStatistic", given["Points"], ends, index, data_type="FLOAT", domain="POINT", out=3)
        self.give(self._is("EQUAL", self._rounded(run), whole("ADD", given["Count"], self._either(given["Cyclic"], 1, whole("SUBTRACT", degree, 1), "INT"))))

    def _spans(self, points: Any, degree: Any, cyclic: Any) -> Any:
        """How many spans a way of so many *points*, each once, has."""
        return self._either(cyclic, points, self._whole("SUBTRACT", points, degree), "INT")

    def side(self) -> None:
        """The whole of :data:`SIDE`: the places along one way the surface is drawn at, each span of a
        length in *Resolution* parts, each with its basis, its span (``first``) and how far along it
        is (``share``); and how many they are."""
        given, one, whole = self.given, self.one, self._whole
        index, degree, parts = self.node("GeometryNodeInputIndex"), given["Degree"], whole("MAXIMUM", given["Resolution"], 1)
        knot = lambda at: self._at(given["Points"], given["Knot"], at)  # noqa: E731
        low, high = (lambda first: knot(whole("ADD", first, whole("SUBTRACT", degree, 1)))), (lambda first: knot(whole("ADD", first, degree)))
        spans = self._store(self._points(self._spans(given["Count"], degree, given["Cyclic"])), "first", index, "INT")
        first = self._named("first", "INT")
        spans = self.node("GeometryNodeDeleteGeometry", spans, self._is("LESS_EQUAL", high(first), low(first), "FLOAT"), domain="POINT")
        many = self._count(spans, "POINTCLOUD")
        last = whole("SUBTRACT", many, 1)
        count = whole("ADD", whole("MULTIPLY", many, parts), 1)
        which = whole("MINIMUM", whole("DIVIDE", index, parts), last)
        along = one("DIVIDE", whole("SUBTRACT", index, whole("MULTIPLY", which, parts)), parts)
        places = self._store(self._points(count), "first", self._at(spans, first, which, "INT"), "INT")
        place = self._mix(along, low(first), high(first))
        places = self._store(places, "basis", self.part(BASIS, given["Points"], given["Knot"], degree, first, place)[0], "FLOAT4X4")
        start, end = low(self._at(spans, first, 0, "INT")), high(self._at(spans, first, last, "INT"))
        self.give(self._store(places, "share", one("DIVIDE", one("SUBTRACT", place, start), one("SUBTRACT", end, start))), count)

    def spot(self) -> None:
        """The whole of :data:`SPOT`: the basis of the one place *Share* of the way along, held within
        0 to 1, the span it is in, and how far the way's knots run."""
        given, whole = self.given, self._whole
        index, points, knot, degree = self.node("GeometryNodeInputIndex"), given["Points"], given["Knot"], given["Degree"]
        before = whole("SUBTRACT", degree, 1)
        last = whole("ADD", before, self._spans(given["Count"], degree, self._is("GREATER_THAN", given["Cyclic"], 0.5, "FLOAT")))
        start, end = self._at(points, knot, before), self._at(points, knot, last)
        place = self._mix(self.node("ShaderNodeClamp", given["Share"]), start, end)
        within = self._both("AND", self._is("GREATER_EQUAL", index, degree), self._is("LESS_THAN", index, last))
        past = self._both("AND", within, self._both("AND", self._is("LESS_EQUAL", knot, place, "FLOAT"), self._is("LESS_THAN", knot, end, "FLOAT")))
        first = self._rounded(self._sum(points, self._either(past, 1.0, 0.0)))
        basis, bends = self.part(BASIS, points, knot, degree, first, place)
        self.give(basis, first, bends, self.one("SUBTRACT", end, start))

    # ------------------------------------------------------------------- the surface
    def mixed(self) -> None:
        """The whole of :data:`MIXED`: for each point it is asked of, the mean of the ``degree + 1``
        of *Points* from *First* on, by the shares of *Basis*: every *Step*-th from *From* on, round
        after *Count* of them; and what they pull together."""
        given = self.given
        shares, weighted = self._numbers(given["Basis"]), given["Weighted"]
        place, weight = None, None
        for at in range(self.HIGHEST + 1):
            part, share = self.part(TAKEN, given["Points"], shares[at], given["First"], at, given["Count"], given["Step"], given["From"], weighted)
            if place is None:
                place, weight = part, share
                continue
            has = self._is("GREATER_EQUAL", given["Degree"], at)  # what a lower degree has not is not worked out
            place, weight = self._either(has, self.each("ADD", place, part), place, "VECTOR"), self._either(has, self.one("ADD", weight, share), weight)
        self.give(self._either(weighted, self._scaled(place, self.one("DIVIDE", 1.0, weight)), place, "VECTOR"), self._either(weighted, weight, 1.0))

    def taken(self) -> None:
        """The whole of :data:`TAKEN`: one point's part of :data:`MIXED`, and how hard it pulls there."""
        given, whole = self.given, self._whole
        which = whole("MODULO", whole("ADD", given["First"], given["At"]), given["Count"])
        which = whole("ADD", whole("MULTIPLY", which, given["Step"]), given["From"])
        pull = self._at(given["Points"], self.parts(self._named(NET, "FLOAT_VECTOR"))[2], which)
        share = self._either(given["Weighted"], self.one("MULTIPLY", pull, given["Share"]), given["Share"])
        self.give(self._scaled(self._at(given["Points"], self.node("GeometryNodeInputPosition"), which, "FLOAT_VECTOR"), share), share)

    def net(self) -> None:
        """The whole of :data:`NET_OF`: the *Cage* as points that hold all that what rides them
        reads (:data:`NET`, :data:`SIDES`), with :attr:`SPARE` more where the first is, for each knot
        to have its own."""
        given, whole, index = self.given, self._whole, self.node("GeometryNodeInputIndex")
        across = whole("MAXIMUM", given["Points U"], 1)
        down = whole("DIVIDE", self._count(given["Cage"], "MESH"), across)
        points = own = self.node("GeometryNodeMeshToPoints", given["Cage"], None, None, 0.0)
        knots = []
        for name, count, letter in zip(KNOTS, (across, down), "UV"):
            degree, cyclic, knot = given[f"Degree {letter}"], given[f"Cyclic {letter}"], self._named(name)
            even = whole("ADD", whole("SUBTRACT", index, degree), 1)
            held = whole("MINIMUM", whole("MAXIMUM", even, 0), whole("SUBTRACT", count, degree))
            said = lambda at: self._at(own, knot, at)  # noqa: B023, E731
            turn = self.one("MULTIPLY", whole("DIVIDE_FLOOR", even, count), self.one("SUBTRACT", said(count), said(0)))
            round_ = self.one("ADD", said(whole("FLOORED_MODULO", even, count)), turn)
            stated = self.part(SAID, own, knot, degree, count, cyclic)[0]
            knots.append(self._either(stated, self._either(cyclic, round_, said(index)), self._either(cyclic, even, held, "INT")))
        weight = self._named(WEIGHT)
        weighted = self._at(own, weight.node.outputs["Exists"], 0, "BOOLEAN")
        spare = self.node("GeometryNodeSetPosition", self._points(self.SPARE), None, self._at(own, self.node("GeometryNodeInputPosition"), 0, "FLOAT_VECTOR"))
        points = self._all(own, spare)
        points = self._store(points, NET, self.three(*knots, self._either(weighted, weight, 1.0)), "FLOAT_VECTOR")
        sides = [number for letter, count in zip("UV", (across, down)) for number in (given[f"Degree {letter}"], count, given[f"Cyclic {letter}"])]
        self.give(self._store(points, SIDES, self._matrix(*sides, weighted), "FLOAT4X4"), across, down, weighted)

    def surface(self) -> None:
        """The whole of a *NURBS Surface*, from the net the cage is to what is drawn, its points
        beside it."""
        given, whole, index = self.given, self._whole, self.node("GeometryNodeInputIndex")
        cage = given["Geometry"]
        points, across, down, weighted = self.part(NET_OF, cage, given["Points U"], given["Degree U"], given["Degree V"], given["Cyclic U"], given["Cyclic V"])
        knots = self.parts(self._named(NET, "FLOAT_VECTOR"))
        (along_u, many_u), (along_v, many_v) = (
            self.part(SIDE, points, knot, given[f"Degree {letter}"], count, given[f"Cyclic {letter}"], given[f"Resolution {letter}"])
            for knot, letter, count in zip(knots, "UV", (across, down))
        )
        row, spot = whole("DIVIDE", index, many_v), whole("MODULO", index, many_v)
        first, basis = self._named("first", "INT"), self._named("basis", "FLOAT4X4")
        # Each row of points along V at each place there, then those along U.
        told = lambda side, at: (self._at(side, basis, at, "FLOAT4X4"), self._at(side, first, at, "INT"))  # noqa: E731
        place, weight = self.part(MIXED, points, *told(along_v, spot), given["Degree V"], down, 1, whole("MULTIPLY", row, down), weighted)
        rows = self.node("GeometryNodeSetPosition", self._points(whole("MULTIPLY", across, many_v)), None, place)
        rows = self._either(weighted, self._store(rows, NET, self.three(0.0, 0.0, weight), "FLOAT_VECTOR"), rows, "GEOMETRY")
        # The last edge of a way that comes round is its first: the same places, to the last bit.
        round_row, round_spot = (whole("MODULO", at, whole("SUBTRACT", many, given[f"Cyclic {letter}"])) for at, many, letter in ((row, many_u, "U"), (spot, many_v, "V")))
        place, _weight = self.part(MIXED, rows, *told(along_u, round_row), given["Degree U"], across, many_v, round_spot, weighted)
        grid = self.node("GeometryNodeMeshGrid", 1.0, 1.0, many_u, many_v)
        grid = self.node("GeometryNodeSetPosition", grid, None, place)
        shares = self.three(self._at(along_u, self._named("share"), row), self._at(along_v, self._named("share"), spot), 0.0)
        shares = self.node("GeometryNodeFieldOnDomain", shares, data_type="FLOAT_VECTOR", domain="POINT")
        grid = self._store(grid, "UVMap", shares, "FLOAT2", "CORNER")
        self.give(self._joined(self._sewn(grid, row, spot, many_u, many_v), cage, points))

    def _sewn(self, grid: Any, row: Any, spot: Any, many_u: Any, many_v: Any) -> Any:
        """*grid*, its edges one where they meet, and one that is drawn to a point that: as near as
        the places there tell, which by the shares of the points tell less the farther off they stand."""
        edge = [self._is("EQUAL", at, end) for at, many in ((row, many_u), (spot, many_v)) for end in (0, self._whole("SUBTRACT", many, 1))]
        edge = self._both("OR", self._both("OR", edge[0], edge[1]), self._both("OR", edge[2], edge[3]))
        stands = self.node("GeometryNodeAttributeStatistic", grid, None, self.node("GeometryNodeInputPosition"), data_type="FLOAT_VECTOR", domain="POINT").node
        least, most = (self.each("ABSOLUTE", next(held for held in stands.outputs if held.enabled and held.name == name)) for name in ("Min", "Max"))
        reach = self.each("LENGTH", self.each("MAXIMUM", least, most))
        return self.node("GeometryNodeMergeByDistance", grid, edge, None, self.one("MULTIPLY", reach, self.ONE))

    def _joined(self, grid: Any, cage: Any, points: Any) -> Any:
        """*grid* wearing the first material of the *cage*, and the *points* beside it. A mesh made
        here has no material of what wears the group, one that is joined to it has: so the grid is
        joined to the cage's bare vertices, which go again."""
        grid = self.node("GeometryNodeSetShadeSmooth", grid, None, None, True)
        bare = self.node("GeometryNodeDeleteGeometry", cage, True, domain="EDGE", mode="EDGE_FACE")
        both = self._all(bare, grid)
        both = self.node("GeometryNodeDeleteGeometry", both, self._is("LESS_THAN", self.node("GeometryNodeInputIndex"), self._count(cage, "MESH")), domain="POINT")
        return self._all(self.node("GeometryNodeSetMaterialIndex", both, None, 0), points)

    def _all(self, *held: Any) -> Any:
        """All of *held* as one geometry, the parts of each kind in this order."""
        join = self.tree.nodes.new("GeometryNodeJoinGeometry")
        for one in reversed(held):  # the last to be linked comes first
            self.tree.links.new(one, join.inputs[0])
        return join.outputs[0]

    # ---------------------------------------------------------------- a place of it
    def place(self) -> None:
        """The whole of :data:`PLACE`: where the place told is, in the surface's own space, how
        that goes along U and along V, for the whole of either, and how those two go on: along U, U
        along V, along V."""
        given, one, whole, each = self.given, self.one, self._whole, self.each
        points, index, net = given["Points"], self.node("GeometryNodeInputIndex"), self._named(NET, "FLOAT_VECTOR")
        knots, sides = self.parts(net), self._numbers(self._at(points, self._named(SIDES, "FLOAT4X4"), 0, "FLOAT4X4"))
        degrees, counts, weighted = [self._rounded(number) for number in sides[0:6:3]], [self._rounded(number) for number in sides[1:6:3]], self._is("GREATER_THAN", sides[6], 0.5, "FLOAT")
        (over_u, first_u, more_u, reach_u), (over_v, first_v, more_v, reach_v) = (self.part(SPOT, points, knots[at], degrees[at], counts[at], sides[3 * at + 2], given[f"{'UV'[at]} Value"]) for at in range(2))
        wide = whole("ADD", degrees[1], 1)
        row, spot = whole("DIVIDE", index, wide), whole("MODULO", index, wide)
        which = [whole("MODULO", whole("ADD", first, at), count) for first, at, count in ((first_u, row, counts[0]), (first_v, spot, counts[1]))]
        which = whole("ADD", whole("MULTIPLY", which[0], counts[1]), which[1])
        half = self.HIGHEST + 1
        (value_u, slope_u), (value_v, slope_v) = (
            [self._picked(at, dict(enumerate(numbers[start : start + half]))) for start in (0, half)] for numbers, at in ((self._numbers(over_u), row), (self._numbers(over_v), spot))
        )
        # What each point has of the place, of the way along U and of that along V, as one vector.
        slope_u, slope_v = one("MULTIPLY", slope_u, reach_u), one("MULTIPLY", slope_v, reach_v)
        share = self.three(one("MULTIPLY", value_u, value_v), one("MULTIPLY", slope_u, value_v), one("MULTIPLY", value_u, slope_v))
        share = self._either(weighted, self._scaled(share, self.parts(self._at(points, net, which, "FLOAT_VECTOR"))[2]), share, "VECTOR")
        near = self._store(self._points(whole("MULTIPLY", whole("ADD", degrees[0], 1), wide)), "share", share, "FLOAT_VECTOR")
        near = self.node("GeometryNodeSetPosition", near, None, self._at(points, self.node("GeometryNodeInputPosition"), which, "FLOAT_VECTOR"))
        share = self._named("share", "FLOAT_VECTOR")
        sums = [self._sum(near, self._scaled(self.node("GeometryNodeInputPosition"), part), "FLOAT_VECTOR") for part in self.parts(share)]
        weights = self.parts(self._sum(near, share, "FLOAT_VECTOR"))
        over = one("DIVIDE", 1.0, weights[0])
        middle = self._scaled(sums[0], over)
        ways = [self._scaled(each("SUBTRACT", way, self._scaled(middle, weight)), over) for way, weight in zip(sums[1:], weights[1:])]
        placed = [self._either(weighted, held, plain, "VECTOR") for held, plain in zip((middle, *ways), sums)]
        # How the two ways go on is worked out only where it is asked for.
        bend_u, bend_v = (
            one("MULTIPLY", self._picked(at, dict(enumerate(self._numbers(numbers)[:half]))), one("MULTIPLY", reach, reach)) for numbers, at, reach in ((more_u, row, reach_u), (more_v, spot, reach_v))
        )
        more = self.three(one("MULTIPLY", bend_u, value_v), one("MULTIPLY", slope_u, slope_v), one("MULTIPLY", value_u, bend_v))
        more = self._either(weighted, self._scaled(more, self.parts(self._at(points, net, which, "FLOAT_VECTOR"))[2]), more, "VECTOR")
        near = self._store(near, "share", more, "FLOAT_VECTOR")
        sums, more = [self._sum(near, self._scaled(self.node("GeometryNodeInputPosition"), part), "FLOAT_VECTOR") for part in self.parts(share)], self.parts(self._sum(near, share, "FLOAT_VECTOR"))
        for plain, weight, (a, b) in zip(sums, more, ((0, 0), (0, 1), (1, 1))):
            less = each("ADD", self._scaled(middle, weight), each("ADD", self._scaled(ways[b], weights[1 + a]), self._scaled(ways[a], weights[1 + b])))
            placed.append(self._either(weighted, self._scaled(each("SUBTRACT", plain, less), over), plain, "VECTOR"))
        self.give(*placed)

    # ------------------------------------------------------------- the one nearest
    #: How often the place found is gone on from: past this it stands within what single precision tells.
    TURNS = 3

    def slopes(self) -> None:
        """The whole of :data:`SLOPES`: how the square of the way from the *Goal* of the world to the
        place told changes along U and along V, halved, and that square; how those two change (along U,
        U along V, along V), and the part of that a flat surface has; and what :data:`PLACE` gives."""
        given, each = self.given, self.each
        place, *ways = self.part(PLACE, given["Points"], given["U Value"], given["V Value"])
        away = each("SUBTRACT", self.node("FunctionNodeTransformPoint", place, given["World"]), given["Goal"])
        along, beside, *bends = (self.node("FunctionNodeTransformDirection", way, given["World"]) for way in ways)
        dot = lambda a, b: each("DOT_PRODUCT", a, b)  # noqa: E731
        flat = self.three(dot(along, along), dot(along, beside), dot(beside, beside))
        bend = each("ADD", flat, self.three(*(dot(way, away) for way in bends)))
        self.give(self.three(*(dot(way, away) for way in (along, beside, away))), bend, flat, place, *ways[:2])

    def nearer(self) -> None:
        """The whole of :data:`NEARER`: where Newton's next step takes a *Spot* whose *Slopes* change by
        *Bend* (along U twice, U and V, V twice), or, where that is no hollow, by *Flat*: a way that comes
        round goes on past its end, one that does not is held there."""
        given, one, both = self.given, self.one, self._both
        less = lambda a, b: self._is("LESS_THAN", a, b, "FLOAT")  # noqa: E731
        spot, slopes, rounds, bend = (self.parts(given[name]) for name in ("Spot", "Slopes", "Round", "Bend"))
        size = lambda held: (one("MULTIPLY", held[0], held[2]), one("MULTIPLY", held[1], held[1]))  # noqa: E731
        free = []
        for at, way, turns in zip(spot, slopes, rounds):
            held = both("OR", both("AND", self._is("LESS_EQUAL", at, 0.0, "FLOAT"), less(0.0, way)), both("AND", self._is("GREATER_EQUAL", at, 1.0, "FLOAT"), less(way, 0.0)))
            free.append(self.where(both("AND", held, less(turns, 0.5)), 0.0, 1.0))
        slopes = [one("MULTIPLY", way, share) for way, share in zip(slopes, free)]
        alone = one("MULTIPLY", *free)  # none where one way is held: the other goes by itself
        whole, mixed = size([bend[0], one("MULTIPLY", bend[1], alone), bend[2]])
        hollow = both("AND", less(0.0, self.where(less(0.5, free[0]), bend[0], 1.0)), less(0.0, self.where(less(0.5, free[1]), bend[2], 1.0)))
        hollow = both("AND", hollow, both("OR", less(alone, 0.5), less(mixed, one("MULTIPLY", whole, 1.0 - 1e-5))))
        bend = self.parts(self._either(hollow, given["Bend"], given["Flat"], "VECTOR"))
        bend[1] = one("MULTIPLY", bend[1], alone)
        whole, mixed = size(bend)
        square = less(mixed, one("MULTIPLY", whole, 1.0 - 1e-5))  # else its two ways are one there
        bend[1], whole = self.where(square, bend[1], 0.0), self.where(square, one("SUBTRACT", whole, mixed), whole)
        steps = [one("DIVIDE", one("SUBTRACT", one("MULTIPLY", bend[1], slopes[1 - at]), one("MULTIPLY", bend[2 - 2 * at], slopes[at])), whole) for at in range(2)]
        # Where one way would end past its end, it is held at that, and the other goes as it does there.
        rounds = [less(0.5, turns) for turns in rounds[:2]]
        held = [one("SUBTRACT", self.where(turns, on, self.node("ShaderNodeClamp", on)), at) for at, on, turns in ((at, one("ADD", at, step), turns) for at, step, turns in zip(spot, steps, rounds))]
        beside = [one("DIVIDE", one("ADD", slopes[at], one("MULTIPLY", bend[1], held[1 - at])), one("MULTIPLY", bend[2 * at], -1.0)) for at in range(2)]
        past = self._is("GREATER_THAN", one("ABSOLUTE", one("SUBTRACT", held[0], steps[0])), 1e-7, "FLOAT")
        steps = self.where(past, held[0], beside[0]), self.where(past, beside[1], held[1])
        there = [one("ADD", at, step) for at, step in zip(spot, steps)]
        self.give(self.three(*(self.where(turns, one("FRACT", at), self.node("ShaderNodeClamp", at)) for at, turns in zip(there, rounds))))

    def nearest(self) -> None:
        """The whole of :data:`NEAREST`: the place of the surface that is nearest to the *Goal* as the
        *World* has both, as Maya looks for it: from the one nearest on what is drawn, by the way down
        from there (Newton's)."""
        given, one = self.given, self.one
        shape = self.tree.nodes.new("GeometryNodeSeparateComponents")
        self.tree.links.new(given["Shape"], shape.inputs[0])
        points, mesh = shape.outputs["Point Cloud"], shape.outputs["Mesh"]
        mesh = self.node("GeometryNodeSetPosition", mesh, None, self.node("FunctionNodeTransformPoint", self.node("GeometryNodeInputPosition"), given["World"]))
        spot = self.node("GeometryNodeSampleNearestSurface", mesh, self._named("UVMap", "FLOAT_VECTOR"), None, given["Goal"], data_type="FLOAT_VECTOR")
        sides = self._numbers(self._at(points, self._named(SIDES, "FLOAT4X4"), 0, "FLOAT4X4"))
        rounds = self.three(sides[2], sides[5], 0.0)

        def told(spot: Any) -> List[Any]:
            return self.part(SLOPES, points, given["World"], given["Goal"], *self.parts(spot)[:2])

        held = [spot, *told(spot)]
        for _turn in range(self.TURNS):
            there = self.part(NEARER, held[0], held[1], rounds, *held[2:4])[0]
            now = [there, *told(there)]
            nearer = self._is("LESS_EQUAL", self.parts(now[1])[2], one("MULTIPLY", self.parts(held[1])[2], 1.0 + 1e-6), "FLOAT")
            held[2:4] = [self._scaled(bend, 4.0) for bend in held[2:4]]  # a step that comes no nearer is none, and the next a shorter one
            held = [self._either(nearer, new, old, "VECTOR") for new, old in zip(now, held)]
        self.give(held[0], *held[4:])

    def _laid(self, name: str = "Surface") -> Tuple[Any, Any]:
        """``(the points of the surface given as *name*, in its own space; what takes that into the
        space of what wears the group)``."""
        shape = self.placed(name)
        shape.transform_space = "ORIGINAL"
        parts = self.tree.nodes.new("GeometryNodeSeparateComponents")
        self.tree.links.new(shape.outputs["Geometry"], parts.inputs[0])
        return parts.outputs["Point Cloud"], self.placed(name).outputs["Transform"]

    def rivet(self) -> None:
        """The whole of a *Surface Rivet*, as ``ptk.MaRivet.frame`` has a follicle: its X the way U
        runs, its Z off the surface, on the side its own space has that."""
        given, each = self.given, self.each
        points, space = self._laid()
        place, along, beside, *_bends = self.part(PLACE, points, given["U Value"], given["V Value"])
        off = each("CROSS_PRODUCT", along, beside)
        reverse = self.node("FunctionNodeTransposeMatrix", self.node("FunctionNodeInvertMatrix", space))
        along, off = (self.node("FunctionNodeTransformDirection", way, by) for way, by in ((along, space), (off, reverse)))
        off = self._scaled(off, self.where(given["Flip Direction"], -1.0, 1.0))
        turn = self.node("FunctionNodeAxesToRotation", off, along, primary_axis="Z", secondary_axis="X")
        turn = self.node("FunctionNodeRotateRotation", turn, given["Offset Rotate"], rotation_space="LOCAL")
        place = each("ADD", self.node("FunctionNodeTransformPoint", place, space), given["Offset Translate"])
        self.stand(self.node("FunctionNodeCombineTransform", place, turn), SURFACE_RIVET.STANDS)


class _Part(NodeGroup):
    """A part of the node groups here, out of sight as Blender hides what a point leads."""

    WIRING = _SurfaceWiring

    def __init__(self, name: str, takes: Dict[str, str], wire: Callable[[Any], None], gives: Dict[str, str]) -> None:
        inputs, outputs = ([(name, f"NodeSocket{kind}") for name, kind in held.items()] for held in (takes, gives))
        super().__init__(f".{name}", [(*row, None) for row in inputs], wire, mesh=False, gives=outputs)


_WAY = {"Points": "Geometry", "Knot": "Float", "Degree": "Int"}
SAID = _Part("Knots Said", {**_WAY, "Count": "Int", "Cyclic": "Bool"}, _SurfaceWiring.said, {"Said": "Bool"})
APART = _Part("Knots Apart", {"Points": "Geometry", "Knot": "Float", "Middle": "Int", "At": "Int", "Place": "Float"}, _SurfaceWiring.apart, {"Below": "Float", "Above": "Float"})
TURN = _Part("B-Spline Turn", {"Share": "Float", "Above": "Float", "Below": "Float"}, _SurfaceWiring.turn, {"Own": "Float", "Next": "Float", "Part": "Float"})
BASIS = _Part("B-Spline Basis", {**_WAY, "First": "Int", "Place": "Float"}, _SurfaceWiring.basis, {"Basis": "Matrix", "Bends": "Matrix"})
SIDE = _Part("Surface Side", {**_WAY, "Count": "Int", "Cyclic": "Bool", "Resolution": "Int"}, _SurfaceWiring.side, {"Places": "Geometry", "Count": "Int"})
SPOT = _Part("Surface Spot", {**_WAY, "Count": "Int", "Cyclic": "Float", "Share": "Float"}, _SurfaceWiring.spot, {"Basis": "Matrix", "First": "Int", "Bends": "Matrix", "Reach": "Float"})
TAKEN = _Part(
    "Surface Point Taken",
    {"Points": "Geometry", "Share": "Float", "First": "Int", "At": "Int", "Count": "Int", "Step": "Int", "From": "Int", "Weighted": "Bool"},
    _SurfaceWiring.taken,
    {"Place": "Vector", "Share": "Float"},
)
MIXED = _Part(
    "Surface Points Mixed",
    {"Points": "Geometry", "Basis": "Matrix", "First": "Int", "Degree": "Int", "Count": "Int", "Step": "Int", "From": "Int", "Weighted": "Bool"},
    _SurfaceWiring.mixed,
    {"Place": "Vector", "Weight": "Float"},
)
NET_OF = _Part(
    "Surface Net",
    {"Cage": "Geometry", "Points U": "Int", "Degree U": "Int", "Degree V": "Int", "Cyclic U": "Bool", "Cyclic V": "Bool"},
    _SurfaceWiring.net,
    {"Points": "Geometry", "Across": "Int", "Down": "Int", "Weighted": "Bool"},
)
_PLACED = {"Place": "Vector", "Along U": "Vector", "Along V": "Vector"}
PLACE = _Part(
    "Surface Place",
    {"Points": "Geometry", "U Value": "Float", "V Value": "Float"},
    _SurfaceWiring.place,
    {**_PLACED, "Bend U": "Vector", "Bend UV": "Vector", "Bend V": "Vector"},
)


_SEEN = {"Points": "Geometry", "World": "Matrix", "Goal": "Vector", "U Value": "Float", "V Value": "Float"}
SLOPES = _Part("Surface Slopes", _SEEN, _SurfaceWiring.slopes, {"Slopes": "Vector", "Bend": "Vector", "Flat": "Vector", **_PLACED})
NEARER = _Part("Surface Nearer", dict.fromkeys(("Spot", "Slopes", "Round", "Bend", "Flat"), "Vector"), _SurfaceWiring.nearer, {"Spot": "Vector"})
NEAREST = _Part("Surface Nearest", {"Shape": "Geometry", "World": "Matrix", "Goal": "Vector"}, _SurfaceWiring.nearest, {"Spot": "Vector", **_PLACED})


class _Surface(NodeGroup):
    """The *NURBS Surface* node group: the surface the vertices of a mesh are the points of."""

    WIRING = _SurfaceWiring
    INPUTS = (
        ("Points U", "NodeSocketInt", 4, {"min_value": 2}),
        ("Degree U", "NodeSocketInt", 3, {"min_value": 1}),
        ("Degree V", "NodeSocketInt", 3, {"min_value": 1}),
        ("Cyclic U", "NodeSocketBool", False),
        ("Cyclic V", "NodeSocketBool", False),
        ("Resolution U", "NodeSocketInt", 8, {"min_value": 1}),
        ("Resolution V", "NodeSocketInt", 8, {"min_value": 1}),
    )

    def __init__(self) -> None:
        super().__init__("NURBS Surface", self.INPUTS, _SurfaceWiring.surface)


SURFACE = _Surface()


class _SurfaceRivet(PlacingGroup):
    """The *Surface Rivet* node group, its inputs named as those of a *Rivet* on a mesh are."""

    WIRING, STANDS = _SurfaceWiring, "rivet"
    INPUTS = (
        ("Surface", "NodeSocketObject", None),
        ("U Value", "NodeSocketFloat", 0.5),
        ("V Value", "NodeSocketFloat", 0.5),
        ("Flip Direction", "NodeSocketBool", False),
        ("Offset Translate", "NodeSocketVector", (0.0, 0.0, 0.0)),
        ("Offset Rotate", "NodeSocketRotation", (0.0, 0.0, 0.0)),
    )

    def __init__(self) -> None:
        super().__init__("Surface Rivet", self.INPUTS, _SurfaceWiring.rivet)
        #: The names of its inputs.
        self.taken = frozenset(name for name, *_rest in self.INPUTS)


SURFACE_RIVET = _SurfaceRivet()


class NurbsCage:
    """An object whose mesh is the net of a NURBS surface's points, which its last modifier draws
    (:data:`SURFACE`)."""

    @staticmethod
    def of(obj: Any) -> Optional[Any]:
        """The modifier that draws the surface the vertices of *obj* are the points of; ``None``
        where none does."""
        if obj is None or obj.type != "MESH":
            return None
        return next((modifier for modifier in reversed(obj.modifiers) if SURFACE.worn(modifier)), None)

    @staticmethod
    def net(make: Wiring, shape: Any) -> Tuple[Any, Any]:
        """``(the points of the surface, by the numbers of the vertices they are; how many)`` in the
        geometry *shape* of an object that draws one, wired by *make*. What stands past those holds
        knots alone (:attr:`_SurfaceWiring.SPARE`)."""
        parts = make.tree.nodes.new("GeometryNodeSeparateComponents")
        make.tree.links.new(shape, parts.inputs[0])
        points = parts.outputs["Point Cloud"]
        return points, make.one("SUBTRACT", make.node("GeometryNodeAttributeDomainSize", points, component="POINTCLOUD"), _SurfaceWiring.SPARE)

    @staticmethod
    def dress(obj: Any, surface: Any) -> Any:
        """Have *obj*, whose vertices are the points of *surface* (a ``ptk.MaNurbsSurface``), each
        once, draw it: the modifier that does."""
        cyclic = surface.folds
        for name, knots, degree, comes_round in zip(KNOTS, surface.knots, surface.degrees, cyclic):
            knots = knots[degree - 1 : len(knots) - degree + 1] if comes_round else knots
            NurbsCage.say(obj.data, name, [*knots, *[2.0 * knots[0] - knots[-1]] * (len(obj.data.vertices) - len(knots))])
        if surface.weights is not None:
            NurbsCage.say(obj.data, WEIGHT, surface.weights[surface.own])
        said = {"Points U": surface.single[0], **dict(zip(("Degree U", "Degree V"), surface.degrees)), **dict(zip(("Cyclic U", "Cyclic V"), cyclic))}
        return SURFACE.wear(obj, SURFACE.name, said)

    @staticmethod
    def say(mesh: Any, name: str, numbers: Sequence[float]) -> None:
        """Hold *numbers*, one a vertex of *mesh*, as its attribute *name*."""
        held = mesh.attributes.get(name) or mesh.attributes.new(name, "FLOAT", "POINT")
        held.data.foreach_set("value", np.asarray(numbers, "f4"))

    @classmethod
    def _switched(cls, obj: Any) -> Tuple[Tuple[int, int], Tuple[bool, bool], int]:
        """``(the degree along each way, whether each comes round, the points along U)`` its group on
        *obj* is given."""
        given = NodeInputs(cls.of(obj))
        return tuple(int(given[f"Degree {way}"]) for way in "UV"), tuple(bool(given[f"Cyclic {way}"]) for way in "UV"), max(int(given["Points U"]), 1)

    @classmethod
    def shape(cls, obj: Any) -> Optional[Tuple[Tuple[int, int], Tuple[bool, bool], Tuple[int, int], List[List[float]], Optional[Any]]]:
        """``(its degree along each way, whether each comes round, its points along each, each
        once, its knots along each, as Maya counts them, how hard each point pulls)`` of the
        surface *obj* draws; ``None`` where its vertices are the points of none: no net, or one of
        too few for its degrees. A person who gives a net points, or takes one, need not think of
        its knots: those it has count while they are true of it (:meth:`said`), else even ones."""
        (degrees, cyclic, across), mesh = cls._switched(obj), obj.data
        counts, knots = (across, len(mesh.vertices) // across), []
        fewest = [max(degree, 2) if comes_round else degree + 1 for degree, comes_round in zip(degrees, cyclic)]
        if counts[0] * counts[1] != len(mesh.vertices) or max(degrees) > _SurfaceWiring.HIGHEST or any(count < least for count, least in zip(counts, fewest)):
            return None
        for name, degree, comes_round, count in zip(KNOTS, degrees, cyclic, counts):
            even, stated = np.arange(count + degree - 1 + (degree if comes_round else 0)) - degree + 1.0, cls.said(mesh, name, degree, count, comes_round)
            if not comes_round:
                even = np.clip(even, 0.0, count - degree) if stated is None else stated[: len(even)]
            elif stated is not None:
                turns, at = np.divmod(even.astype(int), count)
                even = stated[at] + turns * (stated[count] - stated[0])
            knots.append(even.tolist())
        return degrees, cyclic, counts, knots, cls.told(mesh, WEIGHT)

    @classmethod
    def look(cls, obj: Any) -> Tuple[Any, ...]:
        """What of the surface *obj* draws its mesh does not hold: two objects of one mesh draw one
        surface where this is one too. Empty where it draws none."""
        drawn_by = cls.of(obj)
        return () if drawn_by is None or not drawn_by.show_viewport else cls._switched(obj)

    @classmethod
    def said(cls, mesh: Any, name: str, degree: int, count: int, comes_round: bool) -> Optional[Any]:
        """The knots *mesh* holds as its attribute *name*, where they are those of a way of *count*
        points (:data:`KNOTS`): as many as it takes, up to the first number that is less than the one
        before it, or no more than that *degree* places before; ``None`` where they are not."""
        held = cls.told(mesh, name)
        if held is None:
            return None
        ends = np.zeros(len(held), bool)
        ends[1:] |= held[1:] < held[:-1]
        ends[degree:] |= held[degree:] <= held[:-degree]
        many = count + (1 if comes_round else degree - 1)
        return held[:many] if np.flatnonzero(ends)[:1].tolist() == [many] else None

    @staticmethod
    def told(mesh: Any, name: str) -> Optional[Any]:
        """The number each vertex of *mesh* holds as its attribute *name*; ``None`` where none."""
        held = mesh.attributes.get(name)
        if held is None or held.data_type != "FLOAT" or held.domain != "POINT":
            return None
        out = np.empty(len(mesh.vertices), "f4")
        held.data.foreach_get("value", out)
        return out.astype("f8")


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
