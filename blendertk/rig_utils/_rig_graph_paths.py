# !/usr/bin/python
# coding=utf-8
"""A rig graph's ``transform/path`` record in Blender, both ways (schema 15.37, 15.38).

What follows a curve is Blender's own Follow Path wherever that says all of it: a share of
the curve's length, its front down the curve, its up toward an object or along a direction.
What a Follow Path has no field for (a place counted in the curve's spans, a bank, a twist,
the curve's own normal for up) is one Geometry Nodes group of no Python, *Motion Path*
(:data:`MOTION_PATH`): the inputs a motion path has, by the names Maya gives them, on a
modifier where a person keys them. It reads the curve as it stands, bent by whatever bends
it. A scene holds the group once, however many paths it has.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import contextlib
import math
from types import MappingProxyType
from typing import Any, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.core_utils.units import Units
from blendertk.node_utils._node_groups import NodeInputs, PlacingGroup
from blendertk.rig_utils._aim_matrix import WayGroup, WayWiring
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal
from blendertk.rig_utils._rig_utils import RigUtils


class _PathWiring(WayWiring):
    """The formula of the *Motion Path* node group (:data:`MOTION_PATH`).

    A curve is read as the points Blender draws it by, which stand evenly in the curve's own
    parameter (measured: 6e-7 off). A place between them is on the parabola through the
    nearest three, which gives its slope and its bend with it; a polyline's is on its line.
    A closed Bezier is counted from its last point, as Blender's own paths count it."""

    #: The point's attribute that holds where the path stands and how it is turned.
    MADE = "path"
    #: Into how many points each span of the curve is drawn to be read.
    STEPS = 128
    #: How many of those to each side say how the curve bends: nearer, a bend is lost in the
    #: last digit Blender holds of a place.
    REACH = 4
    #: How many times a place on the curve is brought nearer to one off it, from the nearest place of
    #: the straight steps between its points: each leaves the square of what was left.
    CLOSER = 2
    #: A step along the curve that turns less than this (radians) runs straight: about what
    #: Blender's numbers lose on a point ten meters out.
    STRAIGHT = 2e-4
    #: The point's attribute whose place, along x, is how far along the curve it is, by the curve's
    #: spans (:meth:`closest`) or in length (:meth:`spot`): what the graph calls the measure.
    COUNTED, LONG = "parameter", "arc_length"
    #: How far past an end of what a curve counts, in shares of that, is no place of it: what
    #: Blender's numbers lose of a share.
    PAST = 1e-6

    def path(self) -> None:
        """Wire the group: a point that holds where the path stands."""
        place, slope, bend = self._along()
        self.stand(self.node("FunctionNodeCombineTransform", place, self._turn(place, slope, bend)), self.MADE)

    def pick(self, test: Any, no: Any, yes: Any, kind: str = "FLOAT") -> Any:
        return self.node("GeometryNodeSwitch", test, no, yes, input_type=kind)

    def turned(self, turn: Any, by: Any) -> Any:
        """*by*, then *turn*."""
        return self.node("FunctionNodeRotateRotation", turn, by, rotation_space="LOCAL")

    def facing(self, front: Any, up: Any) -> Any:
        """The turn that takes X down *front* and Z toward *up*."""
        return self.node("FunctionNodeAxesToRotation", front, up, primary_axis="X", secondary_axis="Z")

    def _along(self) -> Tuple[Any, Any, Any]:
        """Where the path stands, the curve's slope there and how that changes, both a step
        of the points it is read by."""
        given, math_ = self.given, self.one
        drawn, count, closed, steps, lined, curved = self._drawn("RELATIVE")
        # how many steps along: by the share of the length, or by the curve's own spans
        run = self.node("GeometryNodeSplineParameter", out=1)
        whole = self.node("GeometryNodeCurveLength", drawn)
        want = math_("MULTIPLY", self.node("ShaderNodeClamp", given["U Value"], 0.0, 1.0), whole)
        passed = self.node("FunctionNodeCompare", run, want, data_type="FLOAT", operation="LESS_EQUAL")
        passed = self.node("GeometryNodeAttributeStatistic", drawn, None, passed, out=2, data_type="FLOAT", domain="POINT")
        last = math_("SUBTRACT", steps, 1.0)
        step = self.node("ShaderNodeClamp", math_("SUBTRACT", passed, 1.0), 0.0, last)
        after = math_("ADD", step, 1.0)
        start = self.node("GeometryNodeSampleIndex", drawn, run, step, data_type="FLOAT", domain="POINT")
        end = self.node("GeometryNodeSampleIndex", drawn, run, after, data_type="FLOAT", domain="POINT")
        end = self.pick(math_("LESS_THAN", after, count), whole, end)
        shared = math_("ADD", step, math_("DIVIDE", math_("SUBTRACT", want, start), math_("SUBTRACT", end, start)))
        counted = math_("DIVIDE", math_("SUBTRACT", given["U Value"], given["First"]), math_("SUBTRACT", given["Last"], given["First"]))
        counted = math_("MULTIPLY", self.node("ShaderNodeClamp", counted, 0.0, 1.0), steps)
        return self._told(drawn, count, closed, steps, lined, self.pick(given["Parametric Length"], shared, counted))

    def _told(self, drawn: Any, count: Any, closed: Any, steps: Any, lined: Any, at: Any) -> Tuple[Any, Any, Any]:
        """Where the curve stands *at* a number of steps along, its slope there and how that changes,
        both a step."""
        math_ = self.one
        last = math_("SUBTRACT", steps, 1.0)
        place, slope, _bend = self._between(drawn, count, closed, steps, at)
        # how it bends there: a cubic's bend runs straight along a span and turns a corner at its
        # ends, so on the line through two points whose reach stays in the span
        reach, long = float(self.REACH), float(self.STEPS)
        first = math_("MULTIPLY", math_("FLOOR", math_("DIVIDE", at, long)), long)
        first = math_("ADD", math_("MINIMUM", first, math_("SUBTRACT", steps, long)), reach)
        one, other = (self._bend(drawn, count, index) for index in (first, math_("ADD", first, long - 2.0 * reach)))
        gone = math_("DIVIDE", math_("SUBTRACT", at, first), long - 2.0 * reach)
        bent = self.each("ADD", one, self.each("SCALE", self.each("SUBTRACT", other, one), gone))
        # a polyline: straight between the two points it is between
        low = self.node("ShaderNodeClamp", math_("FLOOR", at), 0.0, last)
        one, way = self._line(drawn, count, low)
        line = self.each("ADD", one, self.each("SCALE", way, math_("SUBTRACT", at, low)))
        return self.pick(lined, place, line, "VECTOR"), self.pick(lined, slope, way, "VECTOR"), self.pick(lined, bent, (0.0, 0.0, 0.0), "VECTOR")

    def _drawn(self, space: str, named: str = "Curve") -> Tuple[Any, ...]:
        """``(the curve given as the input *named* as the points it is read by, how many, whether it
        is closed, how many steps between them, whether it is a polyline, a Bezier)``, told in
        *space*."""
        math_ = self.one
        info = self.node("GeometryNodeObjectInfo", self.given[named], out=4, transform_space=space)
        # a straight handle would be drawn by one step, not by as many as any other
        free = self.node("GeometryNodeCurveSetHandles", info, handle_type="FREE", mode={"LEFT", "RIGHT"})
        fine = self.node("GeometryNodeSetSplineResolution", free, None, self.STEPS)
        drawn = self.node("GeometryNodeResampleCurve", fine, None, "Evaluated")
        count = self.node("GeometryNodeAttributeDomainSize", drawn, component="CURVE")
        kind = self.node("GeometryNodeInputNamedAttribute", "curve_type", data_type="INT")
        kind = self.node("GeometryNodeSampleIndex", fine, kind, 0, data_type="INT", domain="CURVE")
        lined, curved = (self.node("FunctionNodeCompare", kind, number, data_type="INT", operation="EQUAL") for number in (1, 2))
        closed = self.node("GeometryNodeSampleIndex", drawn, self.node("GeometryNodeInputSplineCyclic"), 0, data_type="BOOLEAN", domain="CURVE")
        begin = math_("MULTIPLY", math_("MULTIPLY", closed, curved), math_("SUBTRACT", count, float(self.STEPS)))
        order = math_("FLOORED_MODULO", math_("SUBTRACT", self.node("GeometryNodeInputIndex"), begin), count)
        drawn = self.node("GeometryNodePointsToCurves", self.node("GeometryNodeCurveToPoints", drawn, mode="EVALUATED"), None, order)
        drawn = self.node("GeometryNodeSetSplineCyclic", drawn, None, closed)
        steps = math_("ADD", math_("SUBTRACT", count, 1.0), closed)
        return drawn, count, closed, steps, lined, curved

    def _between(self, drawn: Any, count: Any, closed: Any, steps: Any, at: Any) -> Tuple[Any, Any, Any]:
        """Where the curve stands *at* a number of steps along, its slope there and how that
        changes, both a step: on the parabola through the nearest point and one to each side."""
        math_ = self.one
        near = math_("ROUND", at)
        near = self.pick(closed, self.node("ShaderNodeClamp", near, 1.0, math_("SUBTRACT", steps, 1.0)), near)
        here, past = self._point(drawn, count, near), math_("SUBTRACT", at, near)
        before = self._point(drawn, count, math_("SUBTRACT", near, 1.0))
        behind = self._point(drawn, count, math_("ADD", near, 1.0))
        rise = self.each("SCALE", self.each("SUBTRACT", behind, before), 0.5)
        bend = self.each("SUBTRACT", self.each("ADD", behind, before), self.each("SCALE", here, 2.0))
        slope = self.each("ADD", rise, self.each("SCALE", bend, past))
        half = self.each("ADD", rise, self.each("SCALE", bend, math_("MULTIPLY", past, 0.5)))
        return self.each("ADD", here, self.each("SCALE", half, past)), slope, bend

    def _line(self, drawn: Any, count: Any, low: Any) -> Tuple[Any, Any]:
        """Where the point *low* of a polyline stands, and the way from there to the next."""
        one = self._point(drawn, count, low)
        return one, self.each("SUBTRACT", self._point(drawn, count, self.one("ADD", low, 1.0)), one)

    def runs(self) -> None:
        """The whole of a *Curve Tangent*: the way the curve runs where it comes nearest to the
        *Place*, as fast as it goes there by its own spans, as Maya's ``tangentConstraint`` weighs
        it; where that is a corner of a polyline, the way on from there (measured in Maya 2025).
        And that nearest place."""
        given = self.given
        drawn, count, closed, steps, lined, _curved = self._drawn("ORIGINAL")
        drawn = self.node("GeometryNodeSetPosition", drawn, None, self.node("FunctionNodeTransformPoint", self.node("GeometryNodeInputPosition"), given["World"]))
        spot = self.node("FunctionNodeTransformPoint", (0.0, 0.0, 0.0), given["Place"])
        _at, place, slope, way = self._closest(drawn, count, closed, steps, lined, spot)
        self.point(self.pick(lined, self.each("SCALE", slope, float(self.STEPS)), way, "VECTOR"), place)

    def spot(self) -> None:
        """The whole of a *Curve Point*: a point that holds the curve's place at a *Parameter*, or
        at that share of all it counts (*Turn On Percentage*), its x axis the way it runs there and
        its y axis its normal; the scene's own place past an end, as in Maya (``ptk.MaEval``). And,
        as a place along x, how long the curve is up to there (:attr:`LONG`)."""
        given, math_ = self.given, self.one
        drawn, count, closed, steps, lined, _curved = self._drawn("RELATIVE")
        share = math_("DIVIDE", math_("SUBTRACT", given["Parameter"], given["First"]), math_("SUBTRACT", given["Last"], given["First"]))
        share = self.pick(given["Turn On Percentage"], share, given["Parameter"])
        held = self.node("ShaderNodeClamp", share, 0.0, 1.0)
        at = math_("MULTIPLY", held, steps)
        place, slope, bend = self._told(drawn, count, closed, steps, lined, at)
        # how long it is up to there: its steps, each by what it is over their mean, for a sum of
        # them as they are loses its last digits step by step (1.5e-5 of a hose of 20 spans)
        low = self.node("ShaderNodeClamp", math_("FLOOR", at), 0.0, math_("SUBTRACT", steps, 1.0))
        after = math_("FLOORED_MODULO", math_("ADD", self.node("GeometryNodeInputIndex"), 1.0), count)
        after = self.node("GeometryNodeFieldAtIndex", self.node("GeometryNodeInputPosition"), after, data_type="FLOAT_VECTOR", domain="POINT")
        mean = math_("DIVIDE", self.node("GeometryNodeCurveLength", drawn), steps)
        over = math_("SUBTRACT", self.each("LENGTH", self.each("SUBTRACT", after, self.node("GeometryNodeInputPosition"))), mean)
        over = self.node("GeometryNodeSampleIndex", drawn, self.node("GeometryNodeAccumulateField", over, out=1, data_type="FLOAT", domain="POINT"), low, data_type="FLOAT", domain="POINT")
        run = math_("ADD", math_("MULTIPLY", mean, low), over)
        long = math_("ADD", run, self.each("LENGTH", self.each("SUBTRACT", place, self._point(drawn, count, low))))
        off = math_("GREATER_THAN", math_("ABSOLUTE", math_("SUBTRACT", share, held)), self.PAST)
        turn = self.node("FunctionNodeAxesToRotation", slope, bend, primary_axis="X", secondary_axis="Y")
        self.stand(self.node("FunctionNodeCombineTransform", self.pick(off, place, (0.0, 0.0, 0.0), "VECTOR"), turn), self.MADE, **{self.LONG: self.node("FunctionNodeCombineTransform", self.three(long, 0.0, 0.0))})

    def closest(self) -> None:
        """The whole of a *Nearest Curve Point*: a point that holds where the curve comes nearest to
        the *Place*, and, as a place along x, how far along its spans that is (:attr:`COUNTED`)."""
        given, math_ = self.given, self.one
        drawn, count, closed, steps, lined, _curved = self._drawn("RELATIVE")
        stands = self.node("GeometryNodeObjectInfo", given["Place"], out=1, transform_space="RELATIVE")
        at, place, _slope, _way = self._closest(drawn, count, closed, steps, lined, stands)
        share = math_("DIVIDE", self.pick(closed, at, math_("FLOORED_MODULO", at, steps)), steps)
        counted = math_("ADD", given["First"], math_("MULTIPLY", share, math_("SUBTRACT", given["Last"], given["First"])))
        self.stand(self.node("FunctionNodeCombineTransform", place), self.MADE, **{self.COUNTED: self.node("FunctionNodeCombineTransform", self.three(counted, 0.0, 0.0))})

    def _closest(self, drawn: Any, count: Any, closed: Any, steps: Any, lined: Any, spot: Any) -> Tuple[Any, Any, Any, Any]:
        """``(how many steps along the curve comes nearest to *spot*, where that is, its slope there,
        the way of the straight step there)``: on a polyline, the place on that step."""
        math_, at = self.one, self.node("GeometryNodeInputPosition")
        # the first of the straight steps that comes nearest, and how far along that
        index = self.node("GeometryNodeInputIndex")
        after = self.node("GeometryNodeFieldAtIndex", at, math_("FLOORED_MODULO", math_("ADD", index, 1.0), count), data_type="FLOAT_VECTOR", domain="POINT")
        way, there = self.each("SUBTRACT", after, at), self.each("SUBTRACT", spot, at)
        share = self.node("ShaderNodeClamp", math_("DIVIDE", self.dot(there, way), self.dot(way, way)), 0.0, 1.0)
        off = self.each("SUBTRACT", there, self.each("SCALE", way, share))
        gap, real = self.dot(off, off), self.node("FunctionNodeCompare", index, steps, data_type="FLOAT", operation="LESS_THAN")
        least = self.node("GeometryNodeAttributeStatistic", drawn, real, gap, out=3, data_type="FLOAT", domain="POINT")
        nearest = self.node("FunctionNodeBooleanMath", real, self.node("FunctionNodeCompare", gap, least, data_type="FLOAT", operation="LESS_EQUAL"), operation="AND")
        first = self.node("GeometryNodeAttributeStatistic", drawn, nearest, index, out=3, data_type="FLOAT", domain="POINT")
        found = math_("ADD", first, self.node("GeometryNodeSampleIndex", drawn, share, first, data_type="FLOAT", domain="POINT"))
        return self._settled(drawn, count, closed, steps, lined, spot, found)

    def _settled(self, drawn: Any, count: Any, closed: Any, steps: Any, lined: Any, spot: Any, found: Any) -> Tuple[Any, Any, Any, Any]:
        """:meth:`_closest`, from the place of the straight steps that comes nearest (*found*, so
        many along) to where the way to *spot* stands square to the curve itself."""
        math_ = self.one
        run = found
        for _ in range(self.CLOSER):
            place, slope, bend = self._between(drawn, count, closed, steps, run)
            back = self.each("SUBTRACT", place, spot)
            turns = math_("ADD", self.dot(slope, slope), self.dot(back, bend))
            run = math_("SUBTRACT", run, self.pick(math_("GREATER_THAN", turns, 0.0), 0.0, math_("DIVIDE", self.dot(back, slope), turns)))
            run = self.pick(closed, self.node("ShaderNodeClamp", run, 0.0, steps), run)
        place, slope, _bend = self._between(drawn, count, closed, steps, run)
        low = self.pick(closed, self.node("ShaderNodeClamp", math_("FLOOR", found), 0.0, math_("SUBTRACT", steps, 1.0)), math_("FLOOR", found))
        one, way = self._line(drawn, count, low)
        line = self.each("ADD", one, self.each("SCALE", way, math_("SUBTRACT", found, low)))
        return self.pick(lined, run, found), self.pick(lined, place, line, "VECTOR"), slope, way

    def _point(self, drawn: Any, count: Any, index: Any) -> Any:
        """Where point *index* of the curve stands, counted round where it is closed."""
        round_ = self.one("FLOORED_MODULO", index, count)
        return self.node("GeometryNodeSampleIndex", drawn, self.node("GeometryNodeInputPosition"), round_, data_type="FLOAT_VECTOR", domain="POINT")

    def _bend(self, drawn: Any, count: Any, index: Any) -> Any:
        """How the slope changes over a step at point *index* (:attr:`REACH`)."""
        reach = float(self.REACH)
        before, behind = (self._point(drawn, count, self.one(way, index, reach)) for way in ("SUBTRACT", "ADD"))
        apart = self.each("SUBTRACT", self.each("ADD", before, behind), self.each("SCALE", self._point(drawn, count, index), 2.0))
        return self.each("SCALE", apart, 1.0 / (reach * reach))

    def _turn(self, place: Any, slope: Any, bend: Any) -> Any:
        """How what follows the curve is turned there: its front down the curve, its up as its
        world up says, banked about its front by how the curve bends to its side, then turned
        by its twists about its own side, up and front (``ptk.MaEval``'s motion path)."""
        given, vector = self.given, self.each
        front = vector("NORMALIZE", slope)
        pace = vector("LENGTH", slope)
        square = vector("SUBTRACT", bend, vector("SCALE", front, self.dot(bend, front)))
        curved = vector("SCALE", square, self.one("DIVIDE", 1.0, self.one("MULTIPLY", pace, pace)))
        # its own normal: toward the inside of its bend; where it runs straight, to its side
        off = self.one("DIVIDE", vector("LENGTH", square), pace)
        aside = vector("CROSS_PRODUCT", front, given["World Up Vector"])
        upright = self.one("LESS_THAN", vector("LENGTH", aside), ptk.MaCurveShape.UPRIGHT)
        aside = self.pick(upright, aside, vector("CROSS_PRODUCT", front, (1.0, 0.0, 0.0)), "VECTOR")
        normal = self.pick(self.one("LESS_THAN", off, self.STRAIGHT), curved, aside, "VECTOR")
        above = self.node("GeometryNodeObjectInfo", given["World Up Object"], transform_space="RELATIVE")
        stands = self.node("GeometryNodeObjectInfo", given["World Up Object"], out=1, transform_space="RELATIVE")
        toward = vector("SUBTRACT", stands, place)
        carried = self.node("FunctionNodeTransformDirection", given["World Up Vector"], above)
        up = given["World Up Vector"]
        for number, other in ((1, toward), (2, carried), (3, normal)):
            up = self.pick(self.one("COMPARE", given["World Up Type"], float(number), 0.1), up, other, "VECTOR")
        own = self.node("FunctionNodeInvertRotation", self.facing(given["Front Axis"], given["Up Axis"]))
        turn = self.turned(self.facing(front, up), own)
        side = vector("CROSS_PRODUCT", given["Front Axis"], given["Up Axis"])
        lean = self.one("MULTIPLY", self.dot(curved, self.node("FunctionNodeRotateVector", side, turn)), given["Bank Scale"])
        lean = self.one("MULTIPLY", self.node("ShaderNodeClamp", lean, -1.0, 1.0), given["Bank Limit"])
        turn = self.turned(turn, self.about(given["Front Axis"], lean))
        for axis, name in ((side, "Side Twist"), (given["Up Axis"], "Up Twist"), (given["Front Axis"], "Front Twist")):
            turn = self.turned(turn, self.about(vector("ABSOLUTE", axis), given[name]))
        return turn

    def dot(self, a: Any, b: Any) -> Any:
        return self.each("DOT_PRODUCT", a, b)

    def about(self, axis: Any, angle: Any) -> Any:
        return self.node("FunctionNodeAxisAngleToRotation", axis, angle)


class _MotionPath(PlacingGroup):
    """The *Motion Path* node group, its inputs named as Maya names them."""

    WIRING, STANDS = _PathWiring, _PathWiring.MADE
    #: ``World Up Type``, by its number.
    UPS = ("axis", "object", "object_axis", "normal")
    _TURN = {"subtype": "ANGLE"}
    INPUTS = (
        ("Curve", "NodeSocketObject", None),
        ("U Value", "NodeSocketFloat", 0.0),
        ("Parametric Length", "NodeSocketBool", False),
        ("First", "NodeSocketFloat", 0.0),
        ("Last", "NodeSocketFloat", 1.0),
        ("Front Axis", "NodeSocketVector", (1.0, 0.0, 0.0)),
        ("Up Axis", "NodeSocketVector", (0.0, 1.0, 0.0)),
        ("World Up Type", "NodeSocketInt", 0),
        ("World Up Vector", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("World Up Object", "NodeSocketObject", None),
        ("Bank Scale", "NodeSocketFloat", 0.0),
        ("Bank Limit", "NodeSocketFloat", math.pi / 2.0, _TURN),
        ("Front Twist", "NodeSocketFloat", 0.0, _TURN),
        ("Up Twist", "NodeSocketFloat", 0.0, _TURN),
        ("Side Twist", "NodeSocketFloat", 0.0, _TURN),
    )

    def __init__(self) -> None:
        super().__init__("Motion Path", self.INPUTS, _PathWiring.path, mesh=False)


MOTION_PATH = _MotionPath()


class _CurvePlace(PlacingGroup):
    """A node group that gives a place of a curve, its inputs named as Maya names them.

    Parameters:
        name: What a new one is called.
        wire: What wires its formula.
        more: Its inputs besides the curve and the count of its spans."""

    WIRING, STANDS = _PathWiring, _PathWiring.MADE

    def __init__(self, name: str, wire: Any, *more: Tuple) -> None:
        inputs = (("Curve", "NodeSocketObject", None), *more, ("First", "NodeSocketFloat", 0.0), ("Last", "NodeSocketFloat", 1.0))
        super().__init__(name, inputs, wire, mesh=False)


#: A place of a curve at a number of its spans, and the one nearest to an object: what Maya's
#: ``pointOnCurveInfo`` and ``nearestPointOnCurve`` give.
CURVE_POINT = _CurvePlace("Curve Point", _PathWiring.spot, ("Parameter", "NodeSocketFloat", 0.0), ("Turn On Percentage", "NodeSocketBool", False))
NEAREST_POINT = _CurvePlace("Nearest Curve Point", _PathWiring.closest, ("Place", "NodeSocketObject", None))

#: The way a curve points an aim that goes by it (``_AimSpace``), after the ways of those before.
CURVE_TANGENT = WayGroup("Curve Tangent", _PathWiring, _PathWiring.runs, "Curve", gives=(("Nearest", "NodeSocketVector"),))


class _RigGraphPathsInternal(_RigGraphNetworksInternal):
    """The builder's half of a ``transform/path`` record."""

    def _build_path(self, record: Any, params: Dict[str, Any]) -> None:
        """``motionPath``: a Follow Path where that says all of it (:meth:`_follow_path`), else
        the *Motion Path* node group (:meth:`_solve_path`). A derived node on a path
        (``#name``) is an empty that follows it, where a record that reads the node is more than
        a node of its own channels over it, which follows it by itself (:meth:`_ride_over`), or
        Blender's own constraints, one of them the Follow Path (:meth:`_follow_again`)."""
        if "blend" in params or params.get("skip"):
            self._ride_in_part(record, self._build_path)
            return
        curve = next((s for s in record.sources if s.get("role") == "curve"), None)
        curve_obj = self._object(curve["id"]) if curve else None
        if curve_obj is None or getattr(curve_obj, "type", "") != "CURVE":
            raise ptk.RigRefusal("path needs an imported target and its curve")
        follow = bool(params.get("follow", True))
        front, up = self._sign(params.get("front_axis") or (1, 0, 0)), self._sign(params.get("up_axis"))
        if follow and (sum(map(abs, front)) != 1 or sum(map(abs, up)) != 1 or any(a and b for a, b in zip(front, up))):
            raise ptk.RigRefusal(f"front axis {front} and up axis {up} must be two different axes")
        if record.target.get("channels") == ["world"]:
            stands = record.target["id"]
            self._ways[stands] = record
            if all(reader.op == "stack" or self._over_path(reader) for reader in self._rig.records if stands in reader.source_ids()):
                return
            self._derived[stands] = self._path_stand(record)
        if params.get("kind", ptk.RigGraph.PLACED[0]) != ptk.RigGraph.PLACED[0]:
            self._solve_place(record, params, curve_obj, follow)
            return
        twisted = follow and params.get("twist")
        if twisted and ("along" in twisted or "roll" in twisted):
            twisted = not self._rolls_so(params, curve_obj)
            if twisted:
                raise ptk.RigRefusal("it is twisted as it runs, as its curve turns nothing itself")
        # Of a curve that leans its own length is no share of the one it has there; and no Follow Path is told in what a node hangs in.
        leans = not {"laps", "beyond"} & {*params} and (params.get("own") or not all(map(self._sized_evenly, (curve["id"], *self._hung_in(curve["id"])))))
        loose = not self._path_words(params) and self._ends_loose(curve_obj)
        only = leans or params.get("parametric") or twisted or follow and (loose or params.get("bank") or (params.get("up_ref") or {}).get("kind") == "normal")
        (self._solve_path if only else self._follow_path)(record, params, curve_obj, follow, front, up)

    @staticmethod
    def _ends_loose(curve_obj: Any) -> bool:
        """Whether *curve_obj* is an open NURBS curve that starts and ends apart from its end points: at
        either end Blender turns what follows it down the line of the two points there, not down the
        curve (measured on 5.1)."""
        line = curve_obj.data.splines[0]
        return line.type == "NURBS" and not (line.use_cyclic_u or line.use_endpoint_u or line.use_bezier_u)

    def _path_stand(self, record: Any) -> Any:
        """The empty of the derived node *record* moves: its world is the node's as a tree
        reads one (``_matrix_carrier``), its own channels the change of worlds."""
        stand = self._helper(self._leaf_of(record), kind=self.RIDER)
        stand.matrix_world = self._g()
        return stand

    def _leaf_of(self, record: Any) -> str:
        """The name of the node the *record* moves, of a chain the first."""
        return self._rig.leaf(str(record.target.get("id") or record.target["chain"][0]))

    def _placed_for(self, record: Any) -> Tuple[Any, Any]:
        """``(what stands where the *record* says, what that is turned by past the source's
        axes)``: its target, by what its own size mirrors (:meth:`_turned_by_size`), or what stands
        for it (:attr:`_derived`), of no such turn, or what stands in its stead (:attr:`_steads`)."""
        node_id = record.target["id"]
        if node_id in self._steads:
            return self._steads[node_id]
        return (self._derived[node_id], None) if node_id in self._derived else (node_id, self._turned_by_size(node_id))

    def _turned_by_size(self, node_id: str) -> Any:
        """What the mirror in the own size of the node *node_id* has its axes lie by past those of
        what turns it: Blender takes any for all three axes turned over, so half a turn is left of
        another (``_turn_mirrored``). ``None`` for nothing."""
        from mathutils import Matrix

        signs = self._turn_mirrored(node_id)
        return None if signs is None or self._none(self._handed(signs, Matrix.Identity(4))) else signs

    def _placing_helper(self, record: Any, turns: bool, within: Any = None) -> Any:
        """The helper that stands for the record's target where the record says, its axes the
        source's: the target copies its place, and its turn where it *turns*, off an empty that rides
        it where the target lies another way (:meth:`_placed_for`). *within*: what the helper hangs
        in, and is copied in, where the record tells its place there: no uneven size of that bends
        the turn then."""
        from mathutils import Matrix

        placed, turn = self._placed_for(record)
        rider = self._helper(f"{self._leaf_of(record)}.{record.op}", parent=within)
        copies = [self._constrain_to(placed, "COPY_LOCATION", rider, **({"name": record.name} if record.name else {}))]
        if turns:
            lies = None if turn is None else self._handed(turn, self._hangs_in(record.target["id"]) if within is None else Matrix.Identity(4))
            copies.append(self._constrain_to(placed, "COPY_ROTATION", rider if lies is None else self._riding(rider, None, lies)))
        for con in copies if within is not None else ():
            self._work_in(con, within, "")
        return rider

    def _ride_group(self, record: Any, group: PlacingGroup, turns: bool, given: Dict[str, Any], numbers: Dict[str, Tuple[Any, float]], beside: Any = None, own: bool = False, within: bool = False, hung: Any = None, more: Sequence[Tuple[Dict[str, Any], Dict[str, Tuple[Any, float]]]] = ()) -> Any:
        """Have the record's target stand where *group* puts it: the group on a modifier of an
        object of its own, each input as *given*, and each of *numbers*, ``{input: (its value,
        times what)}``, keyed and driven as the source's is; then one for each of *more*, given
        those two of its own, that goes on from the one before. *beside*: an object the group's hangs
        as, in the frame its place is told in: the target copies a helper that stands there
        (:meth:`_placing_helper`) then, for Blender would turn it as that object is turned
        (measured on 5.1). *own*: where it stands is told in what the target hangs in, as its
        source has that; *within*: it is worked out in there too, so the group's object hangs in
        it, in the root at the top. *hung*: what the group's object hangs in, whose space its place
        is told in as if that were the world's. What stands there: that helper, or the target's id."""
        from mathutils import Matrix

        tree, node_id, leaf = self._shared_group(group), record.target["id"], f"{self._leaf_of(record)}.{record.op}_solve"
        host = self._hosts[record.id] = self._host(leaf)
        above, space = ptk.RigGraph.parent_of(node_id) if own or within else None, None
        if above:
            stands, frame = self._landed(above), self._frame_of(above) or Matrix.Identity(4)
            space = self._riding(stands.id_data, None if stands == stands.id_data else stands.name, frame @ self._g().inverted())
        elif within:
            space = self._root()
        placed, turn = self._placed_for(record)
        rider = self._placing_helper(record, turns, space) if group.WITHIN or turns and turn is not None else placed
        if beside is not None:
            self._hang_as(host, beside)
        elif within or hung is not None:
            host.parent = space if within else hung
        else:  # it tells the world's, so it hangs in nothing: a node's own channels count the root over its curve too, as a group over both does in Maya
            host["rig_graph"] = self.PLACE
        for given, numbers in ((given, numbers), *more):
            modifier = host.modifiers.new(record.name or group.name, "NODES")
            modifier.node_group = tree
            inputs = NodeInputs(modifier)
            for what, value in given.items():
                inputs[what] = value
            for what, (value, by) in numbers.items():
                if not self._put_number(host, inputs.path(what), value, by):
                    inputs[what] = float(value) * by
        host.update_tag()
        mixed = {} if group.WITHIN else {"mix_rot": turns, "mix_scl": False, **({"name": record.name} if record.name else {})}
        con = self._constrain_to(rider, "GEOMETRY_ATTRIBUTE", host, **group.held(), **mixed)
        if space is not None:
            con.owner_space, con.space_object = "CUSTOM", host if within else space
        return rider

    def _put_number(self, holder: Any, path: str, value: Any, by: float = 1.0, index: Optional[int] = None, plus: float = 0.0, held: bool = False) -> bool:
        """Key or drive the number at the data *path* of *holder* (of a vector, the one at
        *index*) as *value* is, *by* times it and *plus*, *held* from none to one of it; whether
        it was either: a number is the caller's to set."""
        same = (by, plus) == (1.0, 0.0)
        if ptk.RigGraph.is_keyed(value):
            self._key(holder, path, value if same else {"keys": ptk.KeyCurve.from_dict(value["keys"]).with_values_mapped(by, plus).to_dict()}, index)
            if held and _RigGraphPathReading.leaves(value):
                made = next(fc for fc in CoreUtils.bag_of(holder).fcurves if fc.data_path == path and fc.array_index == (index or 0))
                Fcurves.hold_between(made, *sorted((plus, by + plus)))
        elif isinstance(value, dict):
            u = "clamp(u, 0.0, 1.0)" if held else "u"
            self._scalar_driver(holder, path, index, u if same else f"{u} * {by!r}" if not plus else f"{u} * {by!r} + {plus!r}", [{"plug": value["plug"], "role": "u"}])
        else:
            return False
        return True

    # -- by a Follow Path -------------------------------------------------------------

    def _follow_path(self, record: Any, params: Dict[str, Any], curve_obj: Any, follow: bool, front: Tuple[int, ...], up: Tuple[int, ...]) -> None:
        """A Follow Path at a share of the curve's length, on Maya's terms (measured): the
        front axis lies down the curve, then a Locked Track turns the node about it until the
        up axis points at the up object, or at a helper so far out (:attr:`FAR`) that the way
        there is a direction.

        Blender turns and moves what its owner already is by the path. So the owner holds the
        constraint itself where it rests on the world's own axes and place, at no place and
        turn of its own, or keeps its own turn (``follow`` off) down a curve that stands
        unturned; any other, or a bone, copies a helper that runs the path. The up of the
        curve itself (:meth:`_curves_up`) needs no Locked Track."""
        rider, facing, above = self._rides(record.target["id"], front, up, curve_obj, follow)
        if rider is None:
            rider, facing, above = self._placing_helper(record, follow), front, up
        name = {"name": record.name} if record.name else {}
        self._hold_way(curve_obj.data)
        con = self._track("constraint", rider, RigUtils._constraint(rider, "FOLLOW_PATH", curve_obj, use_curve_follow=follow, use_fixed_location=True, **name))
        self._run_path(con, params)
        if follow:
            con.forward_axis = self._TRACK_AXIS[facing].replace("TRACK_", "FORWARD_") if sum(facing) > 0 else self._TRACK_AXIS[facing]
            con.up_axis = "UP_Y" if facing[2] else "UP_Z"  # any but the front: Blender lets one be both, and then moves nothing
            if (params.get("up_ref") or {}).get("kind") is not None and self._curves_up(record, curve_obj, above):
                con.up_axis = self._TRACK_AXIS[above].replace("TRACK_", "UP_")
            elif (params.get("up_ref") or {}).get("kind") is not None:
                turn = RigUtils._constraint(rider, "LOCKED_TRACK", None, lock_axis="LOCK_" + "XYZ"[next(i for i, v in enumerate(front) if v)], track_axis=self._TRACK_AXIS[up])
                self._track("constraint", rider, turn)  # before its target is looked for, which may be nowhere
                turn.target, bone = self._path_up(record, params["up_ref"])
                if bone:
                    turn.subtarget = bone
                curve_obj.data.twist_mode = self._path_words(params).get("twist_mode", "Z_UP")  # which the Locked Track turns past

    @staticmethod
    def _path_words(params: Mapping[str, Any]) -> Mapping[str, Any]:
        """Blender's own words of the Follow Path, or the Spline IK, *params* are of (``constraints``)."""
        return (params.get("constraints") or [{}])[0]

    def _rolls_so(self, params: Mapping[str, Any], curve_obj: Any) -> bool:
        """Whether *curve_obj*, twisted as Blender's own words of the path *params* name it, turns
        what follows it about the way it runs as they say (``twist.along``, or, where its points
        move, ``twist.roll``, which is what that came to), and no more."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        twist, mode = params.get("twist") or {}, self._path_words(params).get("twist_mode", "Z_UP")
        if self._path_words(params).get("rolls") and "roll" in twist:
            return set(twist) == {"roll"}
        if set(twist) - {"along"}:
            return False
        told, key = twist.get("along") or [[0.0, 0.0]], (curve_obj.name_full, repr((mode, twist)))
        if key not in self._rolls_told:
            way, line = curve_obj.data, lambda keys: ptk.KeyCurve([ptk.CurveKey(place, turn, interpolation="linear") for place, turn in keys])
            held, way.twist_mode = (way.use_path, way.twist_mode), mode
            way.use_path = True
            rolls = RigGraphExtractor.roll_along(curve_obj) or [[0.0, 0.0]]
            way.use_path, way.twist_mode = held
            here, there = line(rolls), line(told)
            self._rolls_told[key] = all(abs(here.evaluate(place) - there.evaluate(place)) < RigGraphExtractor.ROLL_OFF * 5.0 for place, _turn in (*rolls, *told))
        return self._rolls_told[key]

    def _hold_way(self, way: Any) -> None:
        """Tell how the curve data *way* was, before a constraint follows it: Blender makes it a
        path as one is given it."""
        self._track("attrs", way, {"use_path": way.use_path, "resolution_u": way.resolution_u, "twist_mode": way.twist_mode})

    def _drawn_as(self, way: Any, words: Mapping[str, Any]) -> None:
        """Draw the Curve data *way* fine enough to be another app's own: for good, or, where
        *words*, Blender's own of what follows it, say in how many steps it was drawn, until the
        rig is measured (``_drawn_in``)."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        way.resolution_u = RigGraphExtractor.fine_steps(way)
        if words.get("steps"):
            self._drawn_in[way] = int(words["steps"])

    def _run_path(self, con: Any, params: Dict[str, Any]) -> None:
        """Have the Follow Path *con* run its curve as far as *params* say, the curve drawn
        fine enough to be Maya's (as it was in Blender once the rig is measured:
        ``_drawn_in``), its own up the Z of its object but where it was twisted in Blender,
        and turns as it did (:meth:`_rolls_so`): at a share of its length, or by the clock it
        was run by in Blender (:meth:`_run_by`)."""
        way = con.target.data
        words, closed = self._path_words(params), way.splines[0].use_cyclic_u
        if params.get("beyond" if closed else "laps"):
            raise ptk.RigRefusal(f"it goes on past its ends as no {'closed' if closed else 'open'} curve has it")
        held = not (params.get("laps") or params.get("beyond"))  # Blender's own goes on
        way.use_path = True
        self._drawn_as(way, words)
        way.twist_mode = words.get("twist_mode", "Z_UP") if not params.get("follow", True) or self._rolls_so(params, con.target) else "Z_UP"
        u, clock = params.get("u", 0.0), words.get("clock")
        con.use_fixed_location = clock is None or not self._run_by(con, u, clock, held)
        if not con.use_fixed_location:
            return
        if not self._put_number(con.id_data, con.path_from_id("offset_factor"), u, held=held):
            con.offset_factor = min(max(float(u), 0.0), 1.0) if held else float(u)

    def _run_by(self, con: Any, u: Any, clock: Mapping[str, Any], held: bool) -> bool:
        """Have the Follow Path *con* stand at the share *u* of its curve by Blender's *clock*
        (``_RigGraphPathReading._clock``), *held* at its ends or not, where whatever else runs
        by that curve's is there with it; whether it does."""
        way, lap, at = con.target.data, float(clock["duration"]), float(clock["at"])
        if clock.get("moves") == "offset":
            (runs, attr, by), (rests, still) = (con, "offset", -lap), (way, "eval_time")
            time: Any = round(at, 3)
        else:  # what follows by one clock, each at its own offset, runs it alike
            (runs, attr, by), (rests, still) = (way, "eval_time", lap), (con, "offset")
            time = (u["plug"], at) if isinstance(u, dict) and not ptk.RigGraph.is_keyed(u) else round(float(u) * lap + at, 3) if not isinstance(u, dict) else [
                [round(v, 3) for v in ptk.KeyCurve.from_dict(u["keys"]).with_values_mapped(lap, at).to_dict()[name]] for name in ("times", "values")
            ]
        if not self._set_since(0, way, "path_duration"):  # none has one, or none that did is left
            self._clocks[way.name_full] = (lap, time), []
        clock, moved = self._clocks[way.name_full]
        if clock != (lap, time):
            return False
        self._track("attrs", way, {"path_duration": way.path_duration, "eval_time": way.eval_time})  # each that runs by it holds it
        way.path_duration = int(lap)
        setattr(rests, still, at)
        told = len(self._created[self._current])
        if runs is way and self._again(moved) is not None:
            return True
        if not self._put_number(runs.id_data, runs.path_from_id(attr) if runs is con else attr, u, by, plus=at, held=held):
            setattr(runs, attr, float(u) * by + at)
        elif runs is way:
            moved += [edit[:3] for edit in self._created[self._current][told:]]
        return True

    def _follow_again(self, con: Any, path: Any) -> None:
        """Have the Follow Path *con*, one of Blender's own made again by its settings, run
        the curve of the *path* record of the node that stood on it."""
        curve_obj = self._own_object(self._role_source(path, "curve")["id"])
        self._hold_way(curve_obj.data)
        con.target = curve_obj
        self._run_path(con, path.params)

    def _curves_up(self, record: Any, curve_obj: Any, up: Tuple[int, ...]) -> bool:
        """Whether the path *record* turns *up*, an axis of the world, as the curve's own up
        does, the Z of its object: said as that axis of the curve's, or as where it always points."""
        from mathutils import Vector

        ref = record.params.get("up_ref") or {}
        if sum(up) < 0 or ref.get("kind") not in ("axis", "object_axis") or self._world(curve_obj).determinant() < 0.0:  # one mirrored mirrors what it turns
            return False
        if ref["kind"] == "object_axis":
            source = self._role_source(record, ref.get("role") or "up")["id"]
            return self._own_object(source) == curve_obj and self._frame_of(source) is None and tuple(self._sign(ref.get("axis"))) == (0, 0, 1)
        way = self._scene_vector(ref.get("vector") or self._scene_up())
        return self._stands_still(self._role_source(record, "curve")["id"]) and (self._world(curve_obj).to_3x3().col[2].normalized() - Vector(way)).length < 1e-5

    def _stands_still(self, node_id: str) -> bool:
        """Whether nothing moves the object *node_id* is, nor what it hangs under: no key, no
        driver, no constraint, and no record still to be built. What moves its points does not."""
        obj, moved = self._own_object(node_id), {part for record in self._rig.records if record.shape != "points" for part in record.driven_parts()}
        if obj is None or any(node_id == target or node_id.startswith(f"{target}/") for target in moved):
            return False
        return not obj.constraints and not RigUtils.moves_itself(obj) and not RigUtils.moved_above(obj)

    # -- over its own channels ---------------------------------------------------------

    def _over_path(self, record: Any) -> Optional[Tuple[Any, Any, Tuple[int, ...], Tuple[int, ...]]]:
        """``(the path's record, its curve, the world's axes down it and up)`` where the matrix
        *record* moves a node, its own channels beneath, by a path and nothing else, as a
        Follow Path on the node does (measured to 5e-7): ``P @`` what the node is without it, its
        parent's part too, so ``parent * P * inverse(parent)`` on its offset parent matrix, or
        ``P`` where it hangs under none or under what is the world. One that turns nothing
        (``follow`` off) turns its owner as its curve stands. ``None`` for any other."""
        if record.key != "transform/matrix" or (record.target.get("channels") or ["offset_parent"]) != ["offset_parent"]:
            return None
        target_id = record.target.get("id")
        terms, above = self._matrix_terms(record.params["expr"], record), ptk.RigGraph.parent_of(target_id)
        if above and len(terms) > 2 and (terms[0], terms[-1]) == (("world", above), ("inv", above)):
            terms = terms[1:-1]
        elif above and not self._is_world(above):
            return None
        *turn, (word, stands) = terms if terms and len(terms[-1]) == 2 else [("", None)]
        path = self._ways.get(stands) if word == "world" else None
        if path is None or len(turn) > 1 or turn and turn[0][0] != "const":
            return None
        params, curve = path.params, self._role_source(path, "curve")["id"]
        curve_obj = self._own_object(curve)
        if params.get("parametric") or params.get("bank") or params.get("twist") and not self._rolls_so(params, curve_obj):
            return None
        front, up = (self._sign(self._scene_vector(params.get(name) or unsaid)) for name, unsaid in (("front_axis", (1, 0, 0)), ("up_axis", (0, 1, 0))))
        if params.get("follow", True):
            return (path, curve_obj, front, up) if not turn and self._curves_up(path, curve_obj, up) else None
        g, held = self._g_turn().to_3x3(), turn[0][1].transposed().to_3x3() if turn else None
        turned = self._world(curve_obj).to_3x3().normalized()
        held = g @ held @ g.transposed() if turn else g @ g.transposed()
        same = all(abs(a - b) < 1e-5 for rows in zip(turned, held) for a, b in zip(*rows))
        return (path, curve_obj, front, up) if same and self._stands_still(curve) else None

    def _is_world(self, node_id: str) -> bool:
        """Whether the node *node_id* stands where the source's world does, and nothing moves it."""
        obj, g = self._own_object(node_id), self._g()
        if obj is None or not self._stands_still(node_id):
            return False
        return all(abs(a - b) < 1e-6 for rows in zip(self._world_matrix(node_id), g) for a, b in zip(*rows))

    def _ride_over(self, record: Any) -> bool:
        """Have the node the matrix *record* places follow a path by itself, over its own
        channels, where that is all the record does (:meth:`_over_path`); whether it was."""
        way = self._over_path(record)
        if way is None:
            return False
        path, curve_obj, front, up = way
        follow = bool(path.params.get("follow", True))
        self._hold_way(curve_obj.data)
        con = self._constrain_to(record.target["id"], "FOLLOW_PATH", curve_obj, use_curve_follow=follow, use_fixed_location=True, **({"name": path.name} if path.name else {}))
        if follow:
            con.forward_axis = self._TRACK_AXIS[front].replace("TRACK_", "FORWARD_") if sum(front) > 0 else self._TRACK_AXIS[front]
            con.up_axis = self._TRACK_AXIS[up].replace("TRACK_", "UP_")
        self._run_path(con, path.params)
        self._path_names[self._current or ""] = path.name or ""
        return True

    # -- its owner's own, or a helper's --------------------------------------------------

    #: How far out, in meters, a helper stands that gives a direction: past any scene, so
    #: where in the scene it is seen from turns nothing.
    FAR = 1e6

    def _rides(self, node_id: str, front: Tuple[int, ...], up: Tuple[int, ...], curve_obj: Any, follow: bool) -> Tuple[Any, Any, Any]:
        """``(object, front, up)``: the object *node_id* is, left at no place and, where it is to
        *follow*, turn of its own to run down *curve_obj* itself, and its *front* and its *up* axis
        as the world's (what turns it there is its Delta Rotation, the up axis); Nones where it
        rests off the world's axes or place, or is to keep a turn the curve would add to."""
        from mathutils import Matrix, Vector

        stand, turn = self._steads.get(node_id) or (self._derived.get(node_id), None)
        turn = self._turned_by_size(node_id) if stand is None and follow else turn
        owner = self._own_object(node_id) if stand is None else stand
        if owner is None or turn is not None:
            return None, None, None
        stood = None if stand is None else self._world(stand)
        rest = self._rest_frame(node_id) if stood is None else stood.to_3x3().normalized()
        axes = [rest @ Vector(axis) for axis in (front, up)]
        facing = [self._sign(axis) for axis in axes]
        place = ((self._world(owner) if stood is None else stood) @ owner.matrix_basis.inverted_safe()).translation if owner.parent else owner.delta_location
        turned = max(max(map(abs, row)) for row in self._world(curve_obj).to_3x3().normalized() - Matrix.Identity(3)) > 1e-5 or curve_obj.constraints
        if place.length > 1e-6 or (any((axis - Vector(way)).length > 1e-5 for axis, way in zip(axes, facing)) if follow else turned or RigUtils.moves_itself(curve_obj) or RigUtils.moved_above(curve_obj)):
            return None, None, None
        if stand is None:
            if follow:
                self._turn_none(node_id)
            self._track("attrs", owner, {"location": tuple(owner.location)})
            owner.location = (0.0, 0.0, 0.0)
        return owner, facing[0], facing[1]

    def _path_up(self, record: Any, ref: Dict[str, Any]) -> Tuple[Any, Optional[str]]:
        """``(target, bone)`` the up axis of what follows a path is turned toward: the up
        object where it stands, or a helper :attr:`FAR` along a direction, the scene's or
        one an object turns."""
        from mathutils import Matrix, Vector

        if ref["kind"] in ("object", "point"):
            return self._up_at(record, ref)
        armature, name = self._far_bone(f"{self._leaf_of(record)}.path_up")
        helper = armature.pose.bones[name]
        if ref["kind"] == "axis":
            helper.location = self._scene_vector(ref.get("vector") or self._scene_up()) * self.FAR
            return armature, name
        above, bone = self._anchor(self._role_source(record, ref.get("role") or "up")["id"])
        helper.location = Vector([float(v) for v in ref.get("axis") or (0.0, 1.0, 0.0)]).normalized() * self.FAR
        turn = helper.constraints.new("CHILD_OF")
        turn.owner_space = "POSE"  # as its own channels place it, wherever its armature is put
        turn.target = above  # its own place adds nothing that far out; its size would bring it near
        turn.use_scale_x = turn.use_scale_y = turn.use_scale_z = False
        if bone:
            turn.subtarget = bone
        turn.inverse_matrix = Matrix.Identity(4)
        turn.set_inverse_pending = False  # as it stands, never as it stood when first shown
        return armature, name

    # -- by the Motion Path group -----------------------------------------------------

    def _solve_path(self, record: Any, params: Dict[str, Any], curve_obj: Any, follow: bool, front: Tuple[int, ...], up: Tuple[int, ...]) -> None:
        """The record's target rides a *Motion Path* group (:data:`MOTION_PATH`), each value
        of the record an input there (:meth:`_ride_group`)."""
        radian = math.radians(1.0)
        first, last, u = self._path_range(params.get("parametric"), params.get("u", 0.0))
        given: Dict[str, Any] = {
            "Curve": curve_obj, "Parametric Length": bool(params.get("parametric")), "First": first, "Last": last,
            "Front Axis": tuple(map(float, front)), "Up Axis": tuple(map(float, up)), **(self._solved_up(record, params.get("up_ref") or {}) if follow else {}),
        }  # fmt: skip
        bank, twist = params.get("bank") or {}, params.get("twist") or {}
        numbers = {"U Value": (u, 1.0)}
        if bank:  # a bend is one over a length
            numbers.update({"Bank Scale": (bank.get("scale", 1.0), self._g_scale()), "Bank Limit": (bank.get("limit", 90.0), radian)})
        numbers.update({f"{way.capitalize()} Twist": (twist[way], radian) for way in ("front", "up", "side") if way in twist})
        self._ride_group(record, MOTION_PATH, follow, given, numbers, own=bool(params.get("own")))

    def _solve_place(self, record: Any, params: Dict[str, Any], curve_obj: Any, follow: bool) -> None:
        """The record's target stands where a *Curve Point* (:data:`CURVE_POINT`) or a *Nearest Curve
        Point* (:data:`NEAREST_POINT`) says, each value of the record an input there. One of a curve as
        it lies in its own space (``local``) is told on that curve's own axes: its group's object
        hangs there."""
        from mathutils import Matrix

        given: Dict[str, Any] = {"Curve": curve_obj}
        numbers: Dict[str, Tuple[Any, float]] = {}
        curve = self._role_source(record, "curve")["id"]
        beside = self._riding(curve_obj, None, (self._frame_of(curve) or Matrix.Identity(4)) @ self._g().inverted()) if params.get("local") else None
        if params["kind"] == "nearest":
            given["First"], given["Last"], _u = self._path_range(params.get("parametric"), 0.0)
            given["Place"] = self._place_near(record)
            if any(source.get("measure") == "parameter" and source.get("id") == record.target["id"] for held in self._rig.records for source in held.sources):
                self._path_range(params.get("parametric"), {})  # one that moves is told evenly alone
        else:
            u, knots, percent = params.get("u", 0.0), params.get("parametric") or [0.0, 1.0], bool(params.get("percent"))
            if percent and not isinstance(u, dict):
                u = knots[0] + u * (knots[-1] - knots[0])
            first, last, u = self._path_range(knots, u)
            if percent and not isinstance(u, dict):
                u = (u - first) / (last - first)
            given.update({"First": first, "Last": last, "Turn On Percentage": percent})
            numbers["Parameter"] = (u, 1.0)
        group = NEAREST_POINT if params["kind"] == "nearest" else CURVE_POINT
        self._ride_group(record, group, follow, given, numbers, own=bool(params.get("own")), hung=beside)

    def _place_near(self, record: Any) -> Any:
        """The object the nearest place of *record* is nearest to: what stands there, or, of a bone,
        a helper that does."""
        above, bone = self._anchor(self._role_source(record, "near")["id"], position=True)
        if not bone:
            return above
        stand = self._helper(f"{self._leaf_of(record)}.near")
        copy = stand.constraints.new("COPY_LOCATION")
        copy.target, copy.subtarget = above, bone
        return stand

    def _along_of(self, source: Mapping[str, Any]) -> Any:
        """The empty whose place along x is what *source* measures along a curve: where on it, by its
        spans, the nearest place ``id`` is, or how long the curve ``id`` is, whole or up to the place
        ``to``, in the world or in the node ``space``. One for every record that reads the same."""
        from mathutils import Matrix

        long, space = source["measure"] == _PathWiring.LONG, source.get("space")
        group, stands = (CURVE_POINT, source.get("to")) if long else (NEAREST_POINT, source["id"])
        key = (source["measure"], source["id"], stands, space)
        held = self._again(self._place_stands.get(key))
        if held is not None:
            return held
        if stands:
            con = next((con for con in getattr(self._derived.get(stands), "constraints", ()) if group.modifier(con)), None)
            if con is None or space:
                raise ptk.RigRefusal(f"{stands} is no place of a curve of the world's that it could be measured to")
            host, name = con.target, self._derived[stands].name
        else:
            curve, name = self._object(source["id"]), self._rig.leaf(source["id"])
            if getattr(curve, "type", "") != "CURVE":
                raise ptk.RigRefusal(f"{source['id']!r} is no curve")
            host = self._host(f"{name}.{_PathWiring.LONG}_solve")
            if space:
                holder, bone = self._ref(("world", space))
                host.parent = self._riding(holder, bone or None, Matrix.Identity(4))
            else:
                host["rig_graph"] = self.PLACE
            modifier = host.modifiers.new(group.name, "NODES")
            modifier.node_group = self._shared_group(group)
            inputs = NodeInputs(modifier)
            inputs["Curve"], inputs["Parameter"] = curve, 1.0  # its end
            host.update_tag()
        held = self._helper(f"{name}.{source['measure']}")
        self._constrain_to(held, "GEOMETRY_ATTRIBUTE", host, **{**group.held(), "attribute_name": source["measure"], "mix_rot": False, "mix_scl": False})
        self._place_stands[key] = [("object", None, held), *(() if stands else (("object", None, host),))]
        return held

    @staticmethod
    def _path_range(knots: Any, u: Any) -> Tuple[float, float, Any]:
        """``(first, last, u)`` a place counted by the curve's *knots* is held by here, where
        each of its spans counts as much: *u* as it is wherever they are even."""
        if not knots:
            return 0.0, 1.0, u
        first, last, spans = float(knots[0]), float(knots[-1]), len(knots) - 1
        pace = (last - first) / spans
        if all(abs(knot - first - index * pace) <= 1e-6 * abs(last - first) for index, knot in enumerate(knots)):
            return first, last, u
        if isinstance(u, dict):
            raise ptk.RigRefusal("its place moves over a curve whose spans count unevenly")
        span = next((index for index in range(spans) if u <= knots[index + 1]), spans - 1)
        return first, last, first + pace * (span + (u - knots[span]) / (knots[span + 1] - knots[span]))

    def _solved_up(self, record: Any, ref: Dict[str, Any]) -> Dict[str, Any]:
        """The group's world up, as the record's ``up_ref`` says it. The group reads an object,
        not a bone of one: a helper stands where that does."""
        kind = ref.get("kind") or "axis"
        out: Dict[str, Any] = {"World Up Type": MOTION_PATH.UPS.index("object" if kind == "point" else kind)}
        if kind == "normal":  # what a straight run is squared with
            out["World Up Vector"] = tuple(self._scene_vector((0.0, 1.0, 0.0)))
        elif kind == "axis":
            out["World Up Vector"] = tuple(self._scene_vector(ref.get("vector") or self._scene_up()))
        else:
            above, bone = self._anchor(self._role_source(record, ref.get("role") or "up")["id"]) if kind == "object_axis" else self._up_at(record, ref)
            if bone:
                stand = self._helper(f"{self._leaf_of(record)}.path_up")
                copy = stand.constraints.new("COPY_TRANSFORMS")
                copy.target, copy.subtarget = above, bone
                above = stand
            out["World Up Object"] = above
            if kind == "object_axis":
                out["World Up Vector"] = tuple(float(v) for v in ref.get("axis") or (0.0, 1.0, 0.0))
        return out


class _RigGraphPathReading:
    """The reader's half: what follows a curve, as one ``transform/path``."""

    #: How many centimeters off a curve what runs along it is seen to be (:meth:`_stepped`).
    SEEN = 1.0
    #: The groups that may place a builder's helper.
    PLACING: Tuple[PlacingGroup, ...] = (MOTION_PATH, CURVE_POINT, NEAREST_POINT)

    @classmethod
    def _runs(cls, con: Any) -> Optional[Any]:
        """The constraint that puts what *con* moves on a path, or where a group says: itself, or
        that of the builder's helper it copies (``RigGraphBuilder._placing_helper``), or whose turn it
        copies off what rides that; None for any other."""
        target = con.target if con.type in ("COPY_LOCATION", "COPY_ROTATION") else None
        if target is not None and target.get("rig_graph") == _RigGraphNetworksInternal.FRAME:
            target = target.parent
        if target is None or target.get("rig_graph") != _RigGraphNetworksInternal.HELPER:
            return con if cls._placed_by(con) else None
        return next((con for con in target.constraints if con.type == "FOLLOW_PATH" and not con.mute or cls._placed_by(con)), None)

    @classmethod
    def _placed_by(cls, con: Any) -> Optional[Tuple[PlacingGroup, Any]]:
        """``(the group, its modifier)`` that places what the constraint *con* moves."""
        return next(((group, held) for group in cls.PLACING if (held := group.modifier(con)) is not None), None)

    @classmethod
    def _ridden_helpers(cls, con: Any) -> List[Any]:
        """The helpers a builder made for what the constraint *con* holds or copies: what
        stands for it, what solves that, and what the solve reads (a way up)."""
        run = cls._runs(con)
        found = [con.target] if run is not None else []
        placed = cls._placed_by(run) if run is not None else None
        if placed is not None:
            group, solved = placed
            found += [run.target, *NodeInputs(solved).values()]
        elif con.type == "LOCKED_TRACK":
            found.append(con.target)
        return [held for held in found if hasattr(held, "constraints") and held.get("rig_graph") == _RigGraphNetworksInternal.HELPER]

    @classmethod
    def _steers(cls, path: Any, turn: Any) -> bool:
        """Whether the Locked Track *turn* points the up axis of what the Follow Path *path*
        turns down its curve: about its front axis, as strongly."""
        if path.type != "FOLLOW_PATH" or turn.type != "LOCKED_TRACK" or turn.target is None or not path.use_curve_follow:
            return False
        front = cls._faced(path, str(path.forward_axis))
        return abs(turn.influence - path.influence) < 1e-9 and bool(abs(front["XYZ".index(str(turn.lock_axis)[-1])]) > 0.5)

    @classmethod
    def _faced(cls, path: Any, axis: str) -> List[float]:
        """The world's *axis* (a Follow Path's word for one) in the axes of what holds
        *path*: Blender turns it, as it already stands, with the curve. As it is, of none."""
        from mathutils import Vector

        way = Vector(cls._AXIS[axis.replace("FORWARD_", "").replace("TRACK_", "").replace("UP_", "")])
        if path is None or not path.path_from_id().startswith("constraints"):  # a bone's: as it is said
            return list(way)
        owner = path.id_data
        stands = (owner.parent.matrix_world @ owner.matrix_parent_inverse @ owner.matrix_basis) if owner.parent else owner.matrix_basis
        return cls._rounded(stands.to_3x3().normalized().inverted() @ way)

    def _read_path(self, owner_id: str, con: Any, turn: Any, provenance: List[str], named: str, follow: bool, stood: Any = None, own: bool = False, mixed: Mapping[str, Any] = MappingProxyType({})) -> None:
        """One ``transform/path``: what the constraint *con* does for the node *owner_id*. A
        Follow Path's up axis is as the Locked Track *turn* points it, else as the curve's own
        up does; a *Motion Path* group says its own. For a derived node, whose world the record
        says, how what holds *con* has *stood* (3x3): its axes are the world's then. *own*: that
        is told in what the node hangs in (``RigGraphBuilder._ride_group``). *mixed*: how the node
        takes it over what it holds of its own (``RigGraph.MIXING``)."""
        try:
            self._tell_path(owner_id, con, turn, provenance, named, follow, stood, own, mixed)
        except ptk.RigRefusal as error:
            self._lose_path(owner_id, con, provenance, error)

    def _lose_path(self, owner_id: str, con: Any, provenance: Sequence[str], error: ptk.RigRefusal) -> None:
        self.notices.append(f"The path of {self._label(con.id_data)} is none Maya can be given ({error}): what it moves is keyed.")
        self._opaque(con.type, f"{self._label(con.id_data)}.{con.name}", [owner_id], provenance[1:])

    def _tell_path(self, owner_id: str, con: Any, turn: Any, provenance: List[str], named: str, follow: bool, stood: Any = None, within: bool = False, mixed: Mapping[str, Any] = MappingProxyType({})) -> None:
        """:meth:`_read_path`.

        Raises:
            RigRefusal: No path of the graph's says it; the reason."""
        own, solved = f"{owner_id}/{self._spelled(named or con.name)}", MOTION_PATH.modifier(con)
        placed = self._placed_by(con)
        half_seen = placed[0].half_seen(placed[1]) if placed is not None else ""
        if half_seen:
            raise ptk.RigRefusal(f"its {placed[0].name} {half_seen}")
        if placed is not None and placed[0] in (CURVE_POINT, NEAREST_POINT):
            self._tell_place(owner_id, *placed, own, provenance, named, follow, stood is not None, within, mixed)
            return
        curve, params, up = self._solved_path(solved, own, follow, stood) if solved is not None else self._followed_path(con, turn, own, provenance, stood)
        sources = [{"id": self._anchor_id(curve, ""), "role": "curve"}]
        if up is not None:
            sources.append({"id": self._anchor_id(*up), "role": "up"})
        params.update(follow=follow, **({"own": True} if within else {}), **mixed)
        channels = ["world"] if stood is not None else ["translate", "rotate"] if follow else ["translate"]
        made = self._emit("transform", "path", {"id": owner_id, "channels": channels}, sources, params, provenance)
        if named:
            made["name"] = named

    def _tell_place(self, owner_id: str, group: PlacingGroup, modifier: Any, own: str, provenance: List[str], named: str, follow: bool, stands: bool, within: bool, mixed: Mapping[str, Any]) -> None:
        """One ``transform/path`` of a place of a curve: what the *group* on *modifier* says of it, for
        the node *owner_id* or, where it *stands* for one, a derived node's world.

        Raises:
            RigRefusal: Its curve, or what it is nearest to, is gone."""
        host, inputs = modifier.id_data, NodeInputs(modifier)
        sources, near = [{"id": self._anchor_id(inputs["Curve"], ""), "role": "curve"}], group is NEAREST_POINT
        params: Dict[str, Any] = {"kind": "nearest" if near else "point", "parametric": [float(inputs["First"]), float(inputs["Last"])]}
        if near:
            sources.append({"id": self._anchor_id(*self._stood_at(inputs["Place"])), "role": "near"})
        gone = next((source["role"] for source in sources if source["id"] is None), None)
        if gone:
            raise ptk.RigRefusal("it is a place of no curve" if gone == "curve" else "it is nearest to nothing")
        if not near:
            params["u"] = self._number_at(host, inputs.path("Parameter"), inputs["Parameter"], f"{own}.parameter")
            if inputs["Turn On Percentage"]:
                params["percent"] = True
        if host.parent is not None:  # it hangs in its curve's own space
            params["local"] = True
        params.update(follow=follow, **({"own": True} if within else {}), **mixed)
        channels = ["world"] if stands else ["translate", "rotate"] if follow else ["translate"]
        made = self._emit("transform", "path", {"id": owner_id, "channels": channels}, sources, params, provenance)
        if named:
            made["name"] = named

    # -- over what its owner holds of its own ------------------------------------------

    @classmethod
    def _path_said(cls, owner: Any, con: Any) -> str:
        """What the graph has for all the Follow Path *con* does to *owner*: a path that gives it
        its place, and its turn (``"own"``), one ``"over"`` its own channels, or nothing."""
        held = [other for other in RigUtils.rig_constraints(owner) if not cls._is_idle(owner, other)]
        if cls._in_part(con):
            return ""
        # The turn it gives is nothing's under a whole Track To, which starts from none.
        past = held[held.index(con) + 1 :]
        if not cls._keeps_own(owner, con, con.use_curve_follow and not any(on.type == "TRACK_TO" and not cls._in_part(on) for on in past)):
            return "own"
        return "over" if cls._said_over(owner, con) and not (past and cls._steers(con, past[0])) else ""

    @classmethod
    def _keeps_own(cls, owner: Any, con: Any, follow: bool) -> bool:
        """Whether *owner* is something without the Follow Path *con*, which takes it as it is to
        where the path is: a place, or where it is to *follow* a turn off the world's axes, its
        own or of what it hangs under, or one that moves; a turn the curve adds where *con* gives
        none of the path's. A path that gives a node its place and its turn says none of it."""
        frame = RigUtils.own_frame(owner) if getattr(owner, "bone", None) is None else None
        if frame is None or cls._passes(con) == "beyond":
            return True
        stands = frame @ owner.matrix_basis
        if RigUtils.moved_above(owner) or RigUtils.moves_itself(owner, ("translate", "rotate") if follow else ("translate",)) or stands.translation.length > 1e-6:
            return True
        if follow:
            return not cls._along_world(stands)
        return not con.use_curve_follow and (cls._curve_moves(con) or not cls._along_world(con.target.matrix_world, True))

    @staticmethod
    def _along_world(matrix: Any, alone: bool = False) -> bool:
        """Whether *matrix* turns each axis onto one of the world's; *alone*, onto itself."""
        rows = matrix.to_3x3().normalized()
        return all(abs(v - (float(at == row) if alone else round(v))) < 1e-5 for row in range(3) for at, v in enumerate(rows[row]))

    @staticmethod
    def _curve_moves(con: Any) -> bool:
        """Whether anything moves the curve the Follow Path *con* runs down."""
        curve = con.target
        return bool(curve.constraints) or RigUtils.moves_itself(curve) or RigUtils.moved_above(curve)

    @classmethod
    def _said_over(cls, owner: Any, con: Any) -> bool:
        """Whether a path over *owner*'s own channels is all the Follow Path *con* does: one that
        rides over them (:meth:`_rides_path`), the first that moves its owner."""
        first = next(held for held in owner.constraints if not cls._is_idle(owner, held) and not cls._holds_own(owner, held))
        return first == con and cls._rides_path(owner, con)

    @classmethod
    def _rides_path(cls, owner: Any, con: Any) -> bool:
        """Whether *con* is a Follow Path that takes *owner* past what it holds of its own by a
        matrix over it: whole, down a curve of its own size, which passes no size on and, where
        *con* gives no turn of the path's, stands still."""
        curve = getattr(con, "target", None)
        if con.type != "FOLLOW_PATH" or cls._is_idle(owner, con) or not cls._keeps_own(owner, con, con.use_curve_follow):
            return False
        sized = max(abs(v - 1.0) for v in curve.matrix_world.to_scale()) > 1e-5
        return not cls._in_part(con) and not sized and not cls._sized_along(con) and (con.use_curve_follow or not cls._curve_moves(con))

    @staticmethod
    def _sized_along(con: Any) -> bool:
        """Whether the Follow Path *con* sizes its owner by the radius of its curve."""
        points = (point for spline in con.target.data.splines for point in (*spline.points, *spline.bezier_points))
        return con.use_curve_radius and any(abs(point.radius - 1.0) > 1e-6 for point in points)

    def _read_over(self, owner: Any, owner_id: str, con: Any, provenance: List[str], named: str) -> None:
        """The Follow Path *con* over what *owner* holds of its own, as two records: a derived
        node (``#<owner>_path``) that stands on the path, on the world's axes, and *owner*'s
        offset parent matrix that takes it there, ``P @`` what it is without *con* (measured to
        5e-7): ``parent * P * inverse(parent)``, or ``P`` where it hangs under none or under
        what is the world. One that gives no turn of the path's gives its curve's, a constant."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_graph_matrices import _MatrixTree

        try:
            stands = self._stand_on(owner_id, con, provenance, named)
        except ptk.RigRefusal as error:
            self._lose_path(owner_id, con, provenance, error)
            return
        above, world = self._above_id(owner), Matrix(self.world.matrix)
        sources, expr = [{"id": stands, "role": "a"}], "a"
        turned = None if con.use_curve_follow else self._constant(self._world_turn(con.target.matrix_world))
        if turned:
            expr = f"k0 * {expr}"
        if above and (RigUtils.moved_above(owner) or getattr(owner, "bone", None) is not None or not _MatrixTree.near(owner.parent.matrix_world, world)):
            sources.append({"id": above, "role": "b"})
            expr = f"b * {expr} * inverse(b)"
        self._emit("transform", "matrix", {"id": owner_id, "channels": ["offset_parent"]}, sources, {"expr": expr, **({"constants": [turned]} if turned else {})}, list(provenance))

    def _stand_on(self, owner_id: str, con: Any, provenance: Sequence[str], named: str) -> str:
        """The id of the derived node (``#<owner>_path``) that stands on the path of the Follow
        Path *con* of the node *owner_id*, on the world's axes.

        Raises:
            RigRefusal: No path of the graph's says it; the reason."""
        from mathutils import Matrix

        stands = self._derived_id(f"{owner_id.rsplit('/', 1)[-1]}_path")
        self._tell_path(stands, con, None, list(provenance), named, con.use_curve_follow, stood=Matrix.Identity(3))
        self._nodes[stands] = {"id": stands, "kind": "derived"}
        return stands

    def _world_turn(self, matrix: Any) -> Any:
        """The turn of *matrix*, one of Blender's world, as the file's world has it."""
        from mathutils import Matrix

        turn = Matrix(self.world.turn).to_3x3()
        return (turn.inverted() @ matrix.to_3x3().normalized() @ turn).to_4x4()

    def _fold_stands(self, objects: Sequence[Any]) -> None:
        """Each derived node on a path (``RigGraphBuilder._path_stand``), read as the node (``#``
        and its name) and the ``transform/path`` of its world: what a tree that reads it names.
        An empty that holds how far along a curve a place is (``RigGraphBuilder._along_of``) is that
        measure."""
        stands = [obj for obj in objects if obj.get("rig_graph") == _RigGraphNetworksInternal.RIDER]
        for obj in stands:
            self._derived_ids[obj.name_full] = self._derived_id(self._spelled(CoreUtils.strip_dup_suffix(obj.name)))
        hosts = {con.target: self._derived_ids[obj.name_full] for obj in stands for con in obj.constraints if self._placed_by(con)}
        for obj in objects:
            for con in obj.constraints:
                if con.type == "GEOMETRY_ATTRIBUTE" and con.target is not None and con.attribute_name in (_PathWiring.COUNTED, _PathWiring.LONG):
                    said = self._told_along(con, hosts.get(con.target))
                    if said is not None:
                        self._counted[obj.name_full] = said
                        self._unseen.add(obj.name_full)

        def fold(obj: Any) -> None:
            node_id, held = self._derived_ids[obj.name_full], list(obj.constraints)
            run = next((con for con in held if con.type == "FOLLOW_PATH"), None) or next(filter(None, map(self._runs, held)), None)
            if run is None:  # taken off its path by hand: an empty like any other
                lose(obj)
                return
            follow = run in held and getattr(run, "use_curve_follow", getattr(run, "mix_rot", False)) or any(con.type == "COPY_ROTATION" for con in held)
            turn = next((turn for turn in run.id_data.constraints if self._steers(run, turn)), None)
            self._nodes[node_id] = {"id": node_id, "path": CoreUtils.strip_dup_suffix(obj.name), "kind": "derived"}
            for con in held:
                self._count(con.type)
            provenance = [f"{con.type}:{obj.name}.{con.name}" for con in held if con != turn]
            self._read_path(node_id, run, turn, provenance, self._said(held[0]), follow, stood=obj.matrix_basis.to_3x3().normalized())
            self._unseen.add(obj.name_full)

        def lose(obj: Any) -> None:
            lost = self._derived_ids.pop(obj.name_full, None)
            self._counted = {name: said for name, said in self._counted.items() if lost not in (said["id"], said.get("to"))}

        self._one_by_one(stands, "the point on a path", fold, lose)

    def _told_along(self, con: Any, stands: Optional[str]) -> Optional[Dict[str, str]]:
        """What the constraint *con* of a builder's empty has it measure along a curve
        (``RigGraphBuilder._along_of``): of the derived node *stands*, which the same group places,
        or of the whole curve. None for no such measure."""
        long = con.attribute_name == _PathWiring.LONG
        held = next((held for held in con.target.modifiers if (CURVE_POINT if long else NEAREST_POINT).worn(held)), None)
        if held is None or not (stands or long):
            return None
        if not long:
            return {"measure": _PathWiring.COUNTED, "id": stands}
        above, curve = con.target.parent if stands is None else None, self._anchor_id(NodeInputs(held)["Curve"], "")
        ends = {"to": stands} if stands else {"space": self._stands_for(above, "")[0]} if above is not None else {}
        return {"measure": _PathWiring.LONG, "id": curve, **ends} if curve is not None else None

    def _number_at(self, holder: Any, path: str, value: float, plug: str, times: float = 1.0, plus: float = 0.0, index: Optional[int] = None) -> Any:
        """The number at the data *path* of *holder* (of a vector, the one at *index*), *value*
        now, as the graph states one (:meth:`_told`), *times* it and *plus*; one a driver reads is the
        number that reads too (:meth:`_read_as`). How one is held at the ends of a path goes unsaid:
        Maya holds it there itself."""
        said: Dict[str, Dict[str, Any]] = {}
        read = self._read_as(holder, path, said) if index is None else None
        keyed = None if read else self._keyed(holder, path, index)
        if keyed is not None:
            return keyed if (times, plus) == (1.0, 0.0) else {"keys": ptk.KeyCurve.from_dict(keyed["keys"]).with_values_mapped(times, plus).to_dict()}
        share, label = read or self._driven(holder, path, repr(float(value)), said, index)
        share = share if (times, plus) == (1.0, 0.0) else f"({share}) * {times!r} + {plus!r}"
        told = self._told(ptk.RigExpr.unheld(share) if plug.endswith(".uValue") else share, said, plug, [label])
        return told if isinstance(told, dict) else float(f"{told:.7g}")  # all the digits Blender holds of one

    def _followed_path(self, con: Any, turn: Any, own: str, provenance: List[str], stood: Any = None) -> Tuple[Any, Dict[str, Any], Optional[Tuple[Any, str]]]:
        """``(curve, params, its up object)`` of the Follow Path *con*, *turn* its Locked Track, on
        the axes of what holds it, or by how that has *stood* on the world's, as *con* names them.
        One that runs by Blender's clock (its curve's *Evaluation Time* less its own *Offset*, in
        a *Path Animation*'s frames) says so by its own words (``constraints``): how long that is,
        which of the two ``moves``, and where the other is ``at``; one whose curve is drawn in
        fewer ``steps`` than the curve itself takes (:meth:`fine_steps`), in how many; one whose
        curve is twisted any way but Z-Up, so (``twist_mode``), and how far that and the tilt of
        its points turn what follows it by where on it that is (``twist.along``,
        :meth:`roll_along`)."""
        from mathutils import Matrix, Vector

        if con.target is None:
            raise ptk.RigRefusal("it runs along no curve")
        words: Dict[str, Any] = {}

        faced = self._faced if stood is None else lambda _con, axis: self._faced(None, axis)
        along, past = con.target.data, self._passes(con)
        with self._unheld(con):
            if con.use_fixed_location:
                params: Dict[str, Any] = {"u": self._number_at(con.id_data, con.path_from_id("offset_factor"), con.offset_factor, f"{own}.uValue")}
            else:  # the curve's own clock moves whatever follows it
                lap, moves = 1.0 / along.path_duration, "eval_time"
                params = {"u": self._number_at(along, "eval_time", along.eval_time, f"{own}.uValue", lap, -float(con.offset) * lap)}
                ahead = self._number_at(con.id_data, con.path_from_id("offset"), con.offset, f"{own}.uValue", -lap, float(along.eval_time) * lap)
                if isinstance(ahead, dict):  # its own offset moves it instead
                    if isinstance(params["u"], dict):
                        raise ptk.RigRefusal("both the curve's time and its own offset move it")
                    params["u"], moves = ahead, "offset"
                words["clock"] = {"duration": along.path_duration, "moves": moves, "at": round(float(con.offset if moves == "eval_time" else along.eval_time), 6)}
        if past == "laps":
            params["laps"] = True
        elif past:
            params["beyond"] = self._beyond(con)
        words.update(self._stepped(con.target))
        if along.twist_mode != "Z_UP":
            words["twist_mode"] = along.twist_mode
        if words:
            params["constraints"] = [{"type": con.type, **words}]
        up = None
        if con.use_curve_follow:
            params["front_axis"] = faced(con, str(con.forward_axis))
            if turn is not None:
                provenance.append(f"{turn.type}:{turn.id_data.name}.{turn.name}")
                params["up_axis"] = self._rounded((stood or Matrix.Identity(3)) @ Vector(self._AXIS[str(turn.track_axis).replace("TRACK_", "")]))
                params["up_ref"], up = self._path_way(turn)
            else:
                roll = self._roll_played(con)
                if roll is not None:
                    params["twist"], words["rolls"] = {"roll": roll}, True
                    params["constraints"] = [{"type": con.type, **words}]
                elif con.target.name_full not in self._rolls:
                    self._rolls[con.target.name_full] = self.roll_along(con.target)
                if roll is None and self._rolls[con.target.name_full]:
                    params["twist"] = {"along": self._rolls[con.target.name_full]}
                params["up_axis"] = faced(con, str(con.up_axis))
                if self._curve_moves(con):
                    params["up_ref"], up = {"kind": "object_axis", "role": "up", "axis": [0.0, 0.0, 1.0]}, (con.target, "")
                else:
                    params["up_ref"] = {"kind": "axis", "vector": self._rounded(con.target.matrix_world.to_3x3().col[2].normalized())}
        return con.target, params, up

    @staticmethod
    def leaves(value: Any, frames: Sequence[int] = ()) -> bool:
        """Whether a share of a curve, as the graph states a number, is ever past an end of it:
        one a plug sets may be, one keyed is where its keys are, or at one of *frames*."""
        if isinstance(value, dict) and not ptk.RigGraph.is_keyed(value):
            return True
        if isinstance(value, dict):
            keys = ptk.KeyCurve.from_dict(value["keys"])
            first, last = (round(end) for end in (keys.times()[0], keys.times()[-1]))
            seen = keys.values_at([float(frame) for frame in range(min([first, *frames]), max([last, *frames]) + 1)])
        else:
            seen = [float(value)]
        return min(seen) < -1e-6 or max(seen) > 1.0 + 1e-6

    @classmethod
    def _passes(cls, con: Any) -> str:
        """How the Follow Path *con* goes on past an end of its curve: ``laps``, round a closed
        one again, ``beyond`` an open one, straight on, or nothing: it never gets there while
        the scene plays, or is held at the ends (``_put_number``)."""
        import bpy

        moving, times, plus = cls._share_run(con)
        if cls._limit_of(con):
            return ""
        for holder, path in moving:
            fc = cls._driver_at(holder, path)
            if fc is not None:
                text, variables, points, _past = cls._curved(fc)
                said = ptk.RigExpr.from_python(text, [*(var.name for var in variables), _RigGraphNetworksInternal.NOW]) if text and not points else None
                share = f"({said}) * {times!r} + {plus!r}"
                if said and ptk.RigExpr.unheld(share) != share:
                    return ""
                continue
            keys = {"keys": ptk.KeyCurve.from_dict(cls._keyed(holder, path)["keys"]).with_values_mapped(times, plus).to_dict()}
            if not cls.leaves(keys, RigUtils._read_of(bpy.context.scene, CoreUtils.played_range)):
                return ""
        if not moving and not cls.leaves(plus):
            return ""
        return "laps" if con.target.data.splines[0].use_cyclic_u else "beyond"

    @classmethod
    def _share_run(cls, con: Any) -> Tuple[List[Tuple[Any, str]], float, float]:
        """``([(what holds it, its data path)], times, plus)`` of what is keyed or driven of where
        on its curve the Follow Path *con* is: *times* that and *plus* is a share of it."""
        way = con.target.data
        if con.use_fixed_location:
            runs = [(con.id_data, con.path_from_id("offset_factor"), con.offset_factor, 1.0)]
        else:
            lap = 1.0 / way.path_duration
            runs = [(way, "eval_time", way.eval_time, lap), (con.id_data, con.path_from_id("offset"), con.offset, -lap)]
        moving = [run for run in runs if cls._keyed(*run[:2]) or cls._driver_at(*run[:2]) is not None]
        plus = sum(run[2] * run[3] for run in runs if run not in moving)
        return [run[:2] for run in moving], moving[0][3] if moving else 1.0, plus

    @classmethod
    def _limit_of(cls, con: Any) -> Optional[Tuple[Any, Any]]:
        """``(F-curve, modifier)`` that holds the keys the Follow Path *con* runs by at the ends of
        its curve, as Maya's holds itself (``_put_number``); None where none does."""
        moving, times, plus = cls._share_run(con)
        for holder, path in moving:
            curve = cls._curve_at(holder, path)
            held, *ends = (Fcurves.held_between(curve) if curve else None) or (None, None, None)
            if None in ends:
                continue
            least, most = sorted(end * times + plus for end in ends)
            if abs(least) < 1e-5 and abs(most - 1.0) < 1e-5:
                return curve, held
        return None

    @classmethod
    @contextlib.contextmanager
    def _unheld(cls, con: Any) -> Iterator[None]:
        """The keys the Follow Path *con* runs by without what holds them at the ends of its curve,
        for the block: they are what a person made."""
        _curve, held = cls._limit_of(con) or (None, None)
        try:
            if held is not None:
                held.mute = True
            yield
        finally:
            if held is not None:
                held.mute = False

    @classmethod
    def held_ways(cls, objects: Sequence[Any]) -> List[Any]:
        """The F-curves that run what follows a curve among *objects*, and their bones, held at its
        ends: Maya plays them by their own keys."""
        return [found[0] for found in map(cls._limit_of, cls._followers(objects)) if found]

    @staticmethod
    def _driver_at(holder: Any, path: str) -> Any:
        """The driver of the data *path* of *holder*, None where none drives it."""
        anim = getattr(holder, "animation_data", None)
        return next((fc for fc in (anim.drivers if anim else ()) if fc.data_path == path and not fc.mute), None)

    @staticmethod
    def _curve_at(holder: Any, path: str) -> Any:
        """The F-curve that keys the data *path* of *holder*, None where none does."""
        return next((fc for fc in CoreUtils.animating_fcurves(holder) if fc.data_path == path and not fc.mute), None)

    def _beyond(self, con: Any) -> List[List[float]]:
        """How what is on the open curve of the Follow Path *con* goes on past its start, and past
        its end, for a whole length of it each: along the axes it stands turned by there, or
        the world's where it follows none. Read off what does: Blender goes on along the last
        step it drew, in the curve's own steps, and turned as the curve itself ends."""
        return [self._rounded(way) for way in self._ways_on(con, con.target.data.resolution_u)]

    @classmethod
    def _ways_on(cls, con: Any, steps: int) -> List[Any]:
        """The two ways of :meth:`_beyond`, of the curve drawn in *steps*."""
        import bpy

        data = con.target.data
        with cls._stands_at(con, (0.0, -1.0, 1.0, 2.0)) as stands, cls.drawn_fine([data]):
            bpy.context.view_layer.update()
            axes = [stands[at].matrix_world.to_3x3().normalized().inverted() for at in (0, 2)]
            fine, data.resolution_u = data.resolution_u, steps
            if steps != fine:
                bpy.context.view_layer.update()
            ways = [stands[at + 1].matrix_world.translation - stands[at].matrix_world.translation for at in (0, 2)]
        return [turn @ way if con.use_curve_follow else way for turn, way in zip(axes, ways)]

    @staticmethod
    @contextlib.contextmanager
    def _stands_at(con: Any, shares: Sequence[float]) -> Iterator[List[Any]]:
        """An Empty at each of *shares* of the curve of the Follow Path *con*, for the block,
        turned by it as *con* turns."""
        import bpy

        stands: List[Any] = []
        try:
            for at in shares:
                stands.append(bpy.data.objects.new("beyond", None))
                bpy.context.scene.collection.objects.link(stands[-1])
                made = stands[-1].constraints.new("FOLLOW_PATH")
                made.use_fixed_location, made.use_curve_follow = True, con.use_curve_follow
                made.target, made.offset_factor, made.forward_axis, made.up_axis = con.target, at, con.forward_axis, con.up_axis
            yield stands
        finally:
            for stand in stands:
                bpy.data.objects.remove(stand)

    @classmethod
    @contextlib.contextmanager
    def gone_on(cls, objects: Sequence[Any], drawn: Mapping[Any, int]) -> Iterator[Any]:
        """What follows an open curve of *drawn* (``{Curve data: its own steps}``), drawn fine
        now, goes on past an end of it for the block as by those steps, which is where Blender
        has it, and all that hangs on it with it. Yields what stands *objects* so once the scene
        is at a frame."""
        runs, layer = [], CoreUtils.active_view_layer()
        with RigUtils.read_once():
            coarse = [(bone, con) for bone, con in cls._holders_of(objects) if drawn.get(con.target.data, con.target.data.resolution_u) < con.target.data.resolution_u]
            past = [(bone, con) for bone, con in coarse if cls._passes(con) == "beyond"]
        with contextlib.ExitStack() as held:
            for bone, con in past:
                data = con.target.data
                off = [own - fine for own, fine in zip(cls._ways_on(con, drawn[data]), cls._ways_on(con, data.resolution_u))]
                ends = held.enter_context(cls._stands_at(con, (0.0, 1.0))) if con.use_curve_follow else None
                runs.append((con.id_data, bone, con.name, off, ends, held.enter_context(cls._shifted(con, bone))))

            def stand() -> None:
                moved = False
                for owner, bone, name, off, ends, by in runs:
                    con = (owner.pose.bones[bone] if bone else owner).constraints.get(name)
                    share, way = cls._share_now(con) if con is not None else 0.0, by.location * 0.0
                    if not 0.0 <= share <= 1.0:
                        end = int(share > 1.0)
                        way = off[end] * abs(share - end) * con.influence
                        way = ends[end].matrix_world.to_3x3().normalized() @ way if ends else way
                    if way != by.location:
                        by.location, moved = way, True
                if moved:
                    layer.update()

            yield stand

    @staticmethod
    def _share_now(con: Any) -> float:
        """Where on its curve, as a share of it, the Follow Path *con* is at this frame."""
        way = con.target.data
        return con.offset_factor if con.use_fixed_location else (way.eval_time - con.offset) / way.path_duration

    @staticmethod
    @contextlib.contextmanager
    def _shifted(con: Any, bone: str) -> Iterator[Any]:
        """An Empty that moves what the constraint *con* places, an object or its *bone*, by its
        own place, for the block."""
        import bpy

        owner, by = con.id_data, bpy.data.objects.new("beyond", None)
        bpy.context.scene.collection.objects.link(by)
        stack = owner.pose.bones[bone].constraints if bone else owner.constraints
        active, name = stack.active, con.name
        moves = stack.new("COPY_LOCATION")
        moves.target, moves.use_offset, moves.name = by, True, "beyond"
        own = moves.name
        stack.move(len(stack) - 1, stack.find(name) + 1)
        stack.active = active
        try:
            yield by
        finally:
            stack = owner.pose.bones[bone].constraints if bone else owner.constraints  # what was built since may have moved it
            stack.remove(stack[own])
            bpy.data.objects.remove(by)

    #: At how many places of each span of a curve its roll is read, and how far, in degrees, a
    #: straight run between two places told may be off it.
    ROLL_STEPS, ROLL_OFF = 24, 0.02

    @staticmethod
    def fine_steps(data: Any) -> int:
        """In how many steps a span of the Curve *data* is drawn to be the curve itself, as another
        app plays what runs down it, or in as many as it is."""
        spans = max((max(len(line.points), len(line.bezier_points)) - 1 for line in data.splines), default=1)
        return max(data.resolution_u, _RigGraphNetworksInternal.curve_resolution(spans))

    def _stepped(self, way: Any) -> Dict[str, int]:
        """``{"steps": n}`` of the Curve object *way* Blender draws in fewer steps than are the curve
        itself (:meth:`fine_steps`), which is what runs along it elsewhere: noted where a person sees
        the two part."""
        data = way.data
        if data.resolution_u >= self.fine_steps(data):
            return {}
        off = self.chord_gap(data) * way.matrix_world.median_scale * Units.metres_per("internal") * 100.0
        if off >= self.SEEN:
            self._chords[way.name] = f"{off:.0f} cm"
        return {"steps": data.resolution_u}

    #: In how many parts :meth:`chord_gap` has each step of a curve drawn: the middle of it is one's end.
    PARTS = 4

    @classmethod
    def chord_gap(cls, data: Any) -> float:
        """How far at most the straight steps the Curve *data* is drawn in (*Resolution U*) cut a
        corner off the curve itself, in its own space: off what Blender draws of a copy in finer
        steps (:attr:`PARTS`), whatever its splines' kind, knots and weights."""
        import bpy
        import numpy as np

        copy, most = data.copy(), 0.0
        drawn = bpy.data.objects.new(data.name, copy)  # in no scene: nothing is worked out again for it
        try:
            copy.dimensions, copy.bevel_depth, copy.extrude, copy.bevel_object = "3D", 0.0, 0.0, None
            for line in copy.splines:
                for point in line.bezier_points:  # a span of two vector handles is drawn in one step
                    point.handle_left_type = point.handle_right_type = "FREE"
            steps = cls._runs_drawn(drawn)
            for line in copy.splines:
                line.resolution_u *= cls.PARTS
            for own, fine in zip(steps, cls._runs_drawn(drawn)):
                if len(fine) == len(own):  # straight from point to point
                    continue
                fine = np.concatenate([fine, fine[:1]]) if len(fine) == len(own) * cls.PARTS else fine
                ends = fine[:: cls.PARTS]
                (starts, along), reach = (ends[:-1, None], np.diff(ends, axis=0)[:, None]), fine[:-1].reshape(len(ends) - 1, cls.PARTS, 3)
                at = ((reach - starts) * along).sum(axis=2, keepdims=True) / np.maximum((along**2).sum(axis=2, keepdims=True), 1e-20)
                most = max(most, float(np.linalg.norm(reach - starts - np.clip(at, 0.0, 1.0) * along, axis=2).max(initial=0.0)))
        finally:
            bpy.data.objects.remove(drawn)
            bpy.data.curves.remove(copy)
        return most

    @staticmethod
    def _runs_drawn(obj: Any) -> List[Any]:
        """The points Blender draws each spline of the Curve object *obj* through, a row of each."""
        import bpy
        import numpy as np

        mesh = bpy.data.meshes.new_from_object(obj)
        try:
            points, ends = np.empty(len(mesh.vertices) * 3, "f4"), np.empty(len(mesh.edges) * 2, "i4")
            mesh.vertices.foreach_get("co", points)
            mesh.edges.foreach_get("vertices", ends)
        finally:
            bpy.data.meshes.remove(mesh)
        first, last = np.sort(ends.reshape(-1, 2), axis=1).T
        return np.split(points.reshape(-1, 3).astype("f8"), np.setdiff1d(np.arange(1, len(points) // 3), last[last - first == 1]))

    @staticmethod
    def _followers(objects: Sequence[Any]) -> List[Any]:
        """The Follow Paths of *objects*, and of their bones, that run down a curve."""
        return [con for _bone, con in _RigGraphPathReading._holders_of(objects)]

    @staticmethod
    def _holders_of(objects: Sequence[Any]) -> List[Tuple[str, Any]]:
        """The same, each with the name of the bone it is on, "" of an object's own."""
        held = ((bone, con) for obj in objects for bone, owner in (("", obj), *(obj.pose.bones.items() if obj.pose else ())) for con in owner.constraints if con.type == "FOLLOW_PATH")
        return [(bone, con) for bone, con in held if con.target is not None and con.target.type == "CURVE"]

    @classmethod
    def ways(cls, objects: Sequence[Any]) -> List[Any]:
        """The Curve data the Follow Paths of *objects*, and of their bones, run down, and a
        Spline IK of theirs lies along."""
        laid = [con for obj in objects if obj.pose for bone in obj.pose.bones for con in bone.constraints if con.type == "SPLINE_IK" and con.target is not None]
        return list({con.target.data: None for con in (*cls._followers(objects), *laid) if con.target.type == "CURVE"})

    @classmethod
    @contextlib.contextmanager
    def drawn_fine(cls, curves: Collection[Any]) -> Iterator[Dict[Any, int]]:
        """Each Curve data of *curves* drawn for the block in steps fine enough
        (:meth:`fine_steps`): what follows one plays along the curve itself, not Blender's chords
        of it, twelve to a span as it makes one, a degree off. Yields the steps each has."""
        curves = [data for data in curves if data.is_editable]
        was = [(held, held.resolution_u) for data in curves for held in (data, *data.splines)]  # its own set each spline's
        try:
            for data in curves:
                data.resolution_u = cls.fine_steps(data)
            yield {held: steps for held, steps in was if held in curves}
        finally:
            for held, steps in was:
                held.resolution_u = steps

    @classmethod
    def roll_along(cls, curve: Any) -> List[List[float]]:
        """How far the object *curve* turns what follows it about the way it runs, past where the
        Z of the object is up: ``[[share of its length, degrees], ...]``, as few as say it; none
        of one that does nowhere. Its twist and the tilt of its points do, as only Blender works
        out: read off what follows it there."""
        import bpy

        data = curve.data
        if not cls._twists(data):
            return []
        points = max((max(len(line.bezier_points), len(line.points)) for line in data.splines), default=1)
        count, stands = min(cls.ROLL_STEPS * points, 512), []
        try:
            for at in range(count + 1):
                stands.append(bpy.data.objects.new("roll", None))
                bpy.context.scene.collection.objects.link(stands[-1])
                con = stands[-1].constraints.new("FOLLOW_PATH")
                con.use_fixed_location = con.use_curve_follow = True
                con.target, con.offset_factor, con.forward_axis, con.up_axis = curve, at / count, "FORWARD_Y", "UP_Z"
            with cls.drawn_fine([data]):
                bpy.context.view_layer.update()
                own = curve.matrix_world.to_3x3().normalized().inverted()
                turns = [own @ stand.matrix_world.to_3x3().normalized() for stand in stands]
        finally:
            for stand in stands:
                bpy.data.objects.remove(stand)
        rolls = cls._rolled((at / count, turn) for at, turn in enumerate(turns))
        if max((abs(roll) for _at, roll in rolls), default=0.0) < cls.ROLL_OFF:
            return []
        return [[round(at, 6), round(roll, 4) + 0.0] for at, roll in (rolls[index] for index in ptk.Polyline.simplify([[at * 1e5, roll] for at, roll in rolls], cls.ROLL_OFF))]

    @staticmethod
    def _twists(way: Any) -> bool:
        """Whether the Curve data *way* turns what follows it any way but its own Z up."""
        return way.twist_mode != "Z_UP" or any(abs(point.tilt) > 1e-6 for line in way.splines for point in (*line.bezier_points, *line.points))

    @staticmethod
    def _rolled(turns: Iterable[Tuple[float, Any]]) -> List[List[float]]:
        """``[[at, degrees], ...]``: how far each of *turns* (``(at, a 3 x 3 whose Y runs along the
        way and whose Z is up)``) is turned about its way past where the Z of the world is up, one
        run on from the other; none where the way itself runs along that."""
        from mathutils import Vector

        rolls: List[List[float]] = []
        for at, turn in turns:
            way, up = turn.col[1], turn.col[2]
            flat = Vector((0.0, 0.0, 1.0)) - way * way.z
            if flat.length < 1e-3:
                continue
            roll = math.degrees(math.atan2(way.dot(flat.cross(up)), flat.dot(up)))
            rolls.append([at, roll + 360.0 * round((rolls[-1][1] - roll) / 360.0) if rolls else roll])
        return rolls

    def _roll_played(self, con: Any) -> Optional[Dict[str, Any]]:
        """The keys, one a frame, of how far the curve of the Follow Path *con* turns what is on it
        about the way it runs; ``None`` where that is one turn by where on it that is
        (:meth:`roll_along`): where nothing moves its points, or it turns nothing. How a curve
        twists follows from all its points at once, which no node of another app works out."""
        if self._played_rolls is None:
            self._played_rolls = self._rolls_played()
        return self._played_rolls.get((con.id_data.name_full, con.path_from_id()))

    @classmethod
    def _rolls_played(cls) -> Dict[Tuple[str, str], Dict[str, Any]]:
        """:meth:`_roll_played` of every Follow Path of the scene that has one, read off what
        follows each curve as it does."""
        import bpy

        scene = bpy.context.scene
        found = cls.rolled(scene.objects)
        if not found or not CoreUtils.scene_reads_time():
            return {}
        first, last = CoreUtils.played_range(scene)
        stands, frames = [], range(first, last + 1)
        seen: List[List[Tuple[float, Any]]] = [[] for _ in found]
        try:
            for con in found:
                stands.append(bpy.data.objects.new("roll", None))
                scene.collection.objects.link(stands[-1])
                made = stands[-1].constraints.new("FOLLOW_PATH")
                made.target, made.use_curve_follow, made.use_fixed_location, made.forward_axis, made.up_axis = con.target, True, con.use_fixed_location, "FORWARD_Y", "UP_Z"
                where = "offset_factor" if con.use_fixed_location else "offset"
                driver = RigUtils._driver_add(made, where)
                driver.driver.expression = "at"
                RigUtils.add_prop_var(driver, "at", con.id_data, con.path_from_id(where))
            with cls.drawn_fine([con.target.data for con in found]), CoreUtils.preserved_frame():
                go = CoreUtils.frame_player()
                for frame in frames:
                    go(frame)
                    for con, stand, turns in zip(found, stands, seen):
                        turns.append((float(frame), con.target.matrix_world.to_3x3().normalized().inverted() @ stand.matrix_world.to_3x3().normalized()))
        finally:
            for stand in stands:
                bpy.data.objects.remove(stand)
        out = {}
        for con, turns in zip(found, seen):
            keys = [ptk.CurveKey(at, roll, interpolation="linear") for at, roll in cls._rolled(turns)]
            if keys:
                out[con.id_data.name_full, con.path_from_id()] = {"keys": ptk.KeyCurve(keys).to_dict()}
        return out

    @classmethod
    def rolled(cls, objects: Iterable[Any]) -> List[Any]:
        """The Follow Paths of *objects* that turn them about a way whose points move, by how it
        twists as they do: what :meth:`_roll_played` keys."""
        return [con for con in cls._followers(objects) if con.use_curve_follow and cls._twists(con.target.data) and cls._bends(con.target)]

    @staticmethod
    def _bends(curve: Any) -> bool:
        """Whether something moves the points of the Curve object *curve*: a shape key, a modifier."""
        keys = curve.data.shape_keys
        return bool(keys and len(keys.key_blocks) > 1) or any(not DeformNumbers.idle(modifier) for modifier in curve.modifiers)

    @staticmethod
    def _rounded(vector: Sequence[float]) -> List[float]:
        """A *vector* worked out from Blender's matrices, to the single precision they hold."""
        return [round(float(v), 6) + 0.0 for v in vector]

    @classmethod
    def _still_point(cls, target: Any) -> Optional[Dict[str, Any]]:
        """The ``up_ref`` of the still place the builder's helper *target* stands for
        (``RigGraphBuilder._up_at``); ``None`` for any other object."""
        if target is None or target.get("rig_graph") != _RigGraphNetworksInternal.POINT:
            return None
        return {"kind": "point", "at": cls._rounded(target.matrix_world.translation)}

    def _path_way(self, turn: Any) -> Tuple[Dict[str, Any], Optional[Tuple[Any, str]]]:
        """``(up_ref, its object)``: what the Locked Track *turn* points at, as
        ``RigGraphBuilder._path_up`` makes it: a direction, where a helper stands out along
        one, turned by the object it is held by; else an object."""
        target = turn.target
        still = self._still_point(target)
        if still is not None:
            return still, None
        if target.get("rig_graph") != _RigGraphNetworksInternal.HELPER or target.pose is None:  # or where a network has it
            return {"kind": "object", "role": "up"}, (target, turn.subtarget)
        far = target.pose.bones[turn.subtarget]
        way = far.location.normalized()
        held = next((con for con in far.constraints if con.type == "CHILD_OF"), None)
        if held is None:
            return {"kind": "axis", "vector": self._rounded(way)}, None
        return {"kind": "object_axis", "role": "up", "axis": self._way_of(held.target, held.subtarget, way)}, (held.target, held.subtarget)

    def _solved_path(self, modifier: Any, own: str, follow: bool, stood: Any = None) -> Tuple[Any, Dict[str, Any], Optional[Tuple[Any, str]]]:
        """``(curve, params, its up object)`` as the inputs of the *Motion Path* on *modifier*
        say them: only what is set, as the source would (*stood*: :meth:`_followed_path`)."""
        from mathutils import Matrix, Vector

        host, inputs, degree = modifier.id_data, NodeInputs(modifier), math.degrees(1.0)

        def held(name: str) -> Any:
            return inputs[name]

        def number(name: str, attr: str, times: float = 1.0) -> Any:
            return self._number_at(host, inputs.path(name), held(name), f"{own}.{attr}", times)

        params: Dict[str, Any] = {"u": number("U Value", "uValue")}
        if held("Parametric Length"):
            params["parametric"] = [float(held("First")), float(held("Last"))]
        if not follow:
            return held("Curve"), params, None
        params["front_axis"], params["up_axis"] = (self._rounded((stood or Matrix.Identity(3)) @ Vector(held(name))) for name in ("Front Axis", "Up Axis"))
        kind = MOTION_PATH.UPS[int(held("World Up Type"))]
        params["up_ref"], up = {"kind": kind}, None
        if kind == "axis":
            params["up_ref"]["vector"] = self._rounded(held("World Up Vector"))
        elif kind != "normal":
            params["up_ref"]["role"], above = "up", held("World Up Object")
            still = self._still_point(above)
            if still is not None:
                params["up_ref"] = still
            up = self._stood_at(above) if still is None else None
            if kind == "object_axis":
                params["up_ref"]["axis"] = self._way_of(*up, held("World Up Vector"))
        scale = number("Bank Scale", "bankScale", Units.metres_per("internal") * 100.0)  # one over a bend, in centimeters
        if scale != 0.0:
            params["bank"] = {"scale": scale, "limit": number("Bank Limit", "bankLimit", degree)}
        twist = {way: number(f"{way.capitalize()} Twist", f"{way}Twist", degree) for way in ("front", "up", "side")}
        twist = {way: value for way, value in twist.items() if isinstance(value, dict) or abs(value) > 1e-6}
        if twist:
            params["twist"] = twist
        return held("Curve"), params, up
