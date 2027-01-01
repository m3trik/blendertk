# !/usr/bin/python
# coding=utf-8
"""Maya's ``wire`` both ways (``ptk.MaWireDeformer``).

A mesh or a curve one bends wears a node group by Maya's formula (:class:`_Wire`), its wires and
their base wires the Curve objects the modifier points at: live with no Python, whatever moves the
points of those curves. Blender's Curve modifier is no wire: it lays a mesh along a curve, where a
wire takes along what is near it.
"""

from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.env_utils.ma_file._own_moves import PlaceInputs
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._rig_graph_paths import _PathWiring


class _WireWiring(_PathWiring):
    """The formula of a ``wire``, all of it told in the world."""

    #: The square of a way, in centimeters, that is none here: what Blender's numbers lose of a
    #: place two meters out, where Maya's count to a tenth of that (``ptk.MaWireDeformer.NONE``).
    STILL = 1e-8
    #: How little of a step is none, for a place brought nearer along a polyline to be at rest; and
    #: what of the square of how far a point is off is told from none: what Blender's numbers lose.
    RESTS, AS_NEAR = 1e-3, 1e-6

    def way(self) -> None:
        """How far one wire takes each *Place*, and how much of it reaches there."""
        given, math_, vector, spot = self.given, self.one, self.each, self.given["Place"]
        (base, *rest), (wire, count, closed, steps, lined, _curved) = (self._worldly(name) for name in _Wire.CURVES[::-1])
        run, stands, slope, way = self._nearest(base, *rest[:4], spot)
        goes, runs, _bend = self._between(wire, count, closed, steps, run)
        line, along = self._on_line(wire, count, steps, run)
        goes, runs, slope = (self.pick(lined, a, b, "VECTOR") for a, b in ((goes, line), (runs, along), (slope, way)))
        off = vector("SUBTRACT", spot, stands)
        reach = math_("MULTIPLY", math_("MAXIMUM", given["dropoffDistance"], 1e-12), given[_Wire.UNIT[0]])
        far = math_("DIVIDE", vector("LENGTH", off), reach)
        share = math_("MAXIMUM", math_("SUBTRACT", 1.0, math_("MULTIPLY", far, far)), 0.0)
        out = vector("SCALE", off, math_("ADD", 1.0, math_("MULTIPLY", math_("SUBTRACT", given["scale"], 1.0), share)))
        axis = vector("CROSS_PRODUCT", slope, runs)
        angle = math_("ARCTAN2", vector("LENGTH", axis), self.dot(slope, runs))
        angle = math_("MULTIPLY", angle, math_("GREATER_THAN", angle, self.STRAIGHT))
        out = self.node("FunctionNodeRotateVector", out, self.about(axis, self.times(angle, share, given["rotation"])))
        moved = vector("ADD", vector("SUBTRACT", out, off), vector("SCALE", vector("SUBTRACT", goes, stands), share))
        self.give(vector("SCALE", moved, math_("GREATER_THAN", share, 0.0)), share)

    def _worldly(self, named: str) -> Tuple[Any, ...]:
        """:meth:`_drawn` of the curve given as *named*, where it stands in the world."""
        drawn, *how = self._drawn("ORIGINAL", named)
        world = self.node("GeometryNodeObjectInfo", self.given[named], transform_space="ORIGINAL")
        return (self.node("GeometryNodeSetPosition", drawn, None, self.node("FunctionNodeTransformPoint", self.node("GeometryNodeInputPosition"), world)), *how)

    def _on_line(self, drawn: Any, count: Any, steps: Any, run: Any) -> Tuple[Any, Any]:
        """``(where the polyline *drawn* is so many steps along, the way of its piece there)``: past its
        end, on along the line of the last."""
        piece = self.node("ShaderNodeClamp", self.one("FLOOR", run), 0.0, self.one("SUBTRACT", steps, 1.0))
        one, way = self._line(drawn, count, piece)
        return self.each("ADD", one, self.each("SCALE", way, self.one("SUBTRACT", run, piece))), way

    def _nearest(self, drawn: Any, count: Any, closed: Any, steps: Any, lined: Any, spot: Any) -> Tuple[Any, Any, Any, Any]:
        """:meth:`_closest` to a *spot* of each point's own; on a polyline, the place a ``wire`` finds."""
        edge = self.node("GeometryNodeSampleNearest", self.node("GeometryNodeCurveToMesh", drawn), spot, domain="EDGE")
        one, way = self._line(drawn, count, edge)
        share = self.one("DIVIDE", self.dot(self.each("SUBTRACT", spot, one), way), self.dot(way, way))
        nearest = self.one("ADD", edge, self.node("ShaderNodeClamp", share, 0.0, 1.0))
        run, place, slope, _way = self._settled(drawn, count, closed, steps, lined, spot, nearest)
        run = self.pick(lined, run, self._found(drawn, count, closed, steps, lined, spot))
        line, way = self._on_line(drawn, count, steps, run)
        return run, self.pick(lined, place, line, "VECTOR"), slope, way

    def _apart(self, one: Any, other: Any) -> Any:
        """1 where two places are not one (:attr:`STILL`), else 0."""
        way, unit = self.each("SUBTRACT", one, other), self.given[_Wire.UNIT[0]]
        return self.one("GREATER_THAN", self.one("DIVIDE", self.dot(way, way), self.one("MULTIPLY", unit, unit)), self.STILL)

    def _found(self, drawn: Any, count: Any, closed: Any, steps: Any, lined: Any, spot: Any) -> Any:
        """How many steps along the polyline *drawn* a ``wire`` finds the place nearest to *spot*, by the
        words of ``ptk.MaWireDeformer.nearest``."""
        math_, vector, law = self.one, self.each, ptk.MaWireDeformer

        def truth(op: str, *feeds: Any) -> Any:
            return self.node("FunctionNodeBooleanMath", *feeds, operation=op)

        def compare(op: str, *feeds: Any) -> Any:
            return self.node("FunctionNodeCompare", *feeds, data_type="FLOAT", operation=op)

        begins, ends = self._point(drawn, count, 0.0), self._point(drawn, count, math_("SUBTRACT", count, 1.0))
        meets = truth("OR", closed, compare("LESS_THAN", self._apart(begins, ends), 0.5))
        # the nearest of ten places a step, the first of those in a row at one spot: a curve may stay there
        parted = self.node("GeometryNodeSubdivideCurve", drawn, law.PARTS - 1)
        parted = self.node("GeometryNodeSwitch", lined, None, self.node("GeometryNodeCurveToMesh", parted), input_type="GEOMETRY")
        index, at = self.node("GeometryNodeInputIndex"), self.node("GeometryNodeInputPosition")
        before = self.node("GeometryNodeFieldAtIndex", at, math_("SUBTRACT", index, 1.0), data_type="FLOAT_VECTOR", domain="POINT")
        other = self.pick(compare("LESS_THAN", index, 0.5), self._apart(at, before), 1.0)
        first = self.node("GeometryNodeFieldMinAndMax", index, self.node("GeometryNodeAccumulateField", other, data_type="FLOAT", domain="POINT"), data_type="INT", domain="POINT")
        stop = self.node("GeometryNodeSampleIndex", parted, first, self.node("GeometryNodeSampleNearest", parted, spot, domain="POINT"), data_type="INT", domain="POINT")
        stop = math_("DIVIDE", stop, float(law.PARTS))
        ended = compare("GREATER_THAN", stop, math_("SUBTRACT", steps, 0.5 / law.PARTS))
        # of two ends that meet the nearer, by the hair that may lie between them (a circle's do not close to the last digit)
        behind = truth("AND", truth("NOT", closed), compare("GREATER_THAN", self.dot(vector("SUBTRACT", ends, begins), vector("SUBTRACT", spot, begins)), 0.0))
        seam = truth("OR", ended, compare("LESS_THAN", stop, 0.5 / law.PARTS))
        start = self.pick(truth("AND", meets, seam), stop, self.pick(behind, 0.0, steps))
        # from there to where the line of the piece it is at comes nearest, and so again
        turn, last = self.repeat(self.node("GeometryNodeSwitch", lined, 0, law.TURNS, input_type="INT"), run=("FLOAT", start), gone=("FLOAT", 0.0))
        run = turn.outputs["run"]
        place, way = self._on_line(drawn, count, steps, run)
        on = math_("ADD", run, math_("DIVIDE", self.dot(vector("SUBTRACT", spot, place), way), self.dot(way, way)))
        round_ = math_("ADD", on, math_("MULTIPLY", steps, math_("SUBTRACT", math_("LESS_THAN", on, 0.0), math_("GREATER_THAN", on, steps))))
        round_ = self.pick(compare("LESS_THAN", round_, 0.0), round_, start)
        on = self.pick(meets, self.node("ShaderNodeClamp", on, 0.0, steps), round_)
        self.feed(last, run=on, gone=math_("SUBTRACT", on, run))
        run, gone = last.outputs["run"], last.outputs["gone"]
        # where it came to rest, somewhere else and no farther off; an open one's end it does not leave
        place, stood = (self._on_line(drawn, count, steps, one)[0] for one in (run, start))
        far, was = (self.dot(way, way) for way in (vector("SUBTRACT", spot, place), vector("SUBTRACT", spot, stood)))
        rests, nearer = compare("LESS_THAN", math_("ABSOLUTE", gone), self.RESTS), compare("LESS_THAN", far, math_("MULTIPLY", was, 1.0 + self.AS_NEAR))
        leaves = truth("OR", meets, truth("NOT", ended))
        return self.pick(truth("AND", truth("AND", rests, nearer), truth("AND", leaves, self._apart(place, stood))), start, run)

    def bent(self) -> None:
        """The shape, each point moved by its wires: the mean of their ways, each weighed by its
        length or its share, by what is painted, and as much of their sum."""
        given, math_, vector = self.given, self.one, self.each
        world, position = _Wire.STOOD.wired(self), self.node("GeometryNodeInputPosition")
        spot, both = self.node("FunctionNodeTransformPoint", position, world), []
        for index in range(sum(name.startswith(_Wire.CURVES[0]) for name in given.keys())):
            both.append(self.part(_WAY, *(given[f"{name}[{index}]"] for name in (*_Wire.CURVES, *_Wire.EACH)), given["rotation"], given[_Wire.UNIT[0]], spot)[:2])
        weighed = []
        for way, share in both:
            long = math_("POWER", math_("DIVIDE", vector("LENGTH", way), given[_Wire.UNIT[0]]), math_("MULTIPLY", given["tension"], 2.0))
            weight = math_("ADD", self.times(math_("SUBTRACT", 1.0, given["localInfluence"]), long), self.times(given["localInfluence"], share, share))
            goes = math_("GREATER_THAN", math_("DIVIDE", self.dot(way, way), self.times(given[_Wire.UNIT[0]], given[_Wire.UNIT[0]])), self.STILL)
            weighed.append(self.times(weight, math_("GREATER_THAN", share, 0.0), goes))
        total, still = self.total(*weighed), (0.0, 0.0, 0.0)
        mean = every = still
        for (way, _share), weight in zip(both, weighed):
            mean, every = vector("ADD", mean, vector("SCALE", way, math_("DIVIDE", weight, total))), vector("ADD", every, way)
        mean = self.pick(math_("GREATER_THAN", total, ptk.MaWireDeformer.NONE), still, mean, "VECTOR")
        mean = vector("SCALE", mean, self.times(math_("SUBTRACT", 1.0, given["crossingEffect"]), given[Shares.INPUT[0]]))
        move = vector("SCALE", vector("ADD", mean, vector("SCALE", every, given["crossingEffect"])), given["envelope"])
        self.put(self.node("FunctionNodeTransformDirection", move, self.node("FunctionNodeInvertMatrix", world)), "Offset")


class _Wire(NodeGroup):
    """The node group that moves the points of a shape as a ``wire`` of *count* curves does."""

    WIRING = _WireWiring
    #: What each curve of it is given by, by Maya's names, and what the whole is.
    CURVES, EACH = ("deformedWire", "baseWire"), ("dropoffDistance", "scale")
    SETTINGS = {"rotation": 1.0, "crossingEffect": 0.0, "localInfluence": 0.0, "tension": 1.0}
    #: What it counts the distance and each way by.
    UNIT = PlaceInputs.CENTIMETER
    #: Where the shape stands in the world.
    STOOD = PlaceInputs("mesh", "meshIn")
    _OF: Dict[int, "_Wire"] = {}

    def __init__(self, count: int):
        self.count = count
        inputs = [
            *(row for at in range(count) for row in (*((f"{name}[{at}]", "NodeSocketObject", None) for name in self.CURVES), *((f"{name}[{at}]", "NodeSocketFloat", 1.0) for name in self.EACH))),
            *((name, "NodeSocketFloat", unset) for name, unset in self.SETTINGS.items()),
            Shares.INPUT,
            ("envelope", "NodeSocketFloat", 1.0),
            self.UNIT,
            *self.STOOD.inputs(),
        ]
        super().__init__("maya_wire" if count == 1 else f"maya_wire_{count}", inputs, lambda wiring: wiring.bent())

    @classmethod
    def of(cls, count: int) -> "_Wire":
        """The one of *count* curves."""
        if count not in cls._OF:
            cls._OF[count] = cls(count)
        return cls._OF[count]

    @classmethod
    def worn_by(cls, modifier: Any) -> Optional["_Wire"]:
        """The one *modifier* is one of; ``None`` of any other modifier."""
        if modifier.type != "NODES" or modifier.node_group is None:
            return None
        count = sum(name.startswith(cls.CURVES[0]) for name in cls.sockets(modifier.node_group))
        return cls.of(count) if count and cls.of(count).worn(modifier) else None


class _Way(NodeGroup):
    """The part of :class:`_Wire` that is one curve of it."""

    WIRING = _WireWiring

    def __init__(self) -> None:
        inputs = [
            *((name, "NodeSocketObject", None) for name in _Wire.CURVES),
            *((name, "NodeSocketFloat", 1.0) for name in (*_Wire.EACH, "rotation")),
            _Wire.UNIT,
            ("Place", "NodeSocketVector", None),
        ]
        super().__init__("maya_wire_way", inputs, lambda wiring: wiring.way(), mesh=False, gives=(("Way", "NodeSocketVector"), ("Share", "NodeSocketFloat")))


_WAY = _Way()


class Wires:
    """The wires of one file as they are made here (:class:`MaMaking`'s part)."""

    def __init__(self, nodes: Any, late: Any):
        """*nodes*: the scene's ``ptk.MaNodes``; *late*: what knows where a mesh stands by a step
        of it (``LateShapes``)."""
        self.nodes, self.late = nodes, late
        self._worn: List[Tuple[Any, Any, int, List[Tuple[Any, Any]], bool]] = []  # [(a modifier made, its wire node, the node bent, its curves, whether the object is what places the points by then)]

    def wear(self, obj: Any, step: Any, uid: int) -> None:
        """Give *obj*, a mesh, the modifier that bends it as the ``wire`` *step* of what the node *uid*
        draws does, in its place among what deforms it."""
        found = ptk.MaDeforms(self.nodes.values, self.nodes.nodes[uid].shape, self.nodes.mesh(uid)).wires(step)
        if found is not None and self.late.can(obj, uid, step):
            held, shares, ends = found
            Shares.wear(self._made(obj, step, uid, held, ends), shares)

    def bend(self, obj: Any, step: Any, uid: int, found: Any) -> None:
        """As :meth:`wear`, for the curve *obj*: *found* is what the wire *step* does to it
        (``ptk.MaDeforms.worked``)."""
        held, _shares, ends = found
        self._made(obj, step, uid, held, ends)

    def _made(self, obj: Any, step: Any, uid: int, held: Any, ends: List[Tuple[Any, Any]]) -> Any:
        said = {"rotation": held.rotation, "crossingEffect": held.crossing, "localInfluence": held.local, "tension": held.tension, "envelope": held.envelope}
        for at, wire in enumerate(held.wires):
            said.update({f"dropoffDistance[{at}]": wire.reach, f"scale[{at}]": wire.scale})
        modifier = _Wire.of(len(held.wires)).wear(obj, step.name, said)
        self._worn.append((modifier, step, uid, ends, obj.type == "CURVE" or not self.nodes.posed(uid) or self.late.posed(uid, step)))
        return modifier

    def tie(self, objects: Dict[int, Any], shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Point each modifier at its curves, once every object is made (*objects*, by node), and
        say what its envelope keys (*shapes*, by ``ptk.MaNodes.weighed``)."""
        for modifier, step, _uid, ends, _own in self._worn:
            inputs = NodeInputs(modifier)
            for at, both in enumerate(ends):
                for name, shape in zip(_Wire.CURVES, both):
                    inputs[f"{name}[{at}]"] = objects.get(self.nodes.of_node.get(shape.parents[0]))
            if modifier.id_data.type == "MESH":
                DeformNumbers.tie(modifier, step, self.nodes, shapes)

    def stand(self, landing: Any) -> None:
        """Say where the shape each bends stands, once everything stands as *landing* stood it."""
        for modifier, _step, uid, _ends, own in self._worn:
            NodeInputs(modifier)[_Wire.UNIT[0]] = float(np.cbrt(np.linalg.det(landing.upright[:3, :3])))
            if own:
                _Wire.STOOD.give(modifier, modifier.id_data, np.eye(4))
            else:  # its object hangs on the skeleton, and is not there yet
                _Wire.STOOD.give(modifier, None, landing.upright @ self.nodes.world(uid) @ landing.right_of(uid))


class Strung(NamedTuple):
    """One modifier the file states as a ``wire``."""

    modifier: Any
    ends: List[Tuple[Any, Any]]  # the object of each of its curves, and of what that is bent from
    settings: Mapping[str, float]  # what is set, by Maya's names
    shares: Optional[Any] = None  # how much it takes of each point; ``None``: all of each

    caged = True  # beside a lattice's (``_lattices._Bend``): stated whatever it bends


class WireStating:
    """The modifiers of the scene that are stated as ``wire`` deformers (``Bends``'s part): the
    node groups :class:`_Wire`, each curve of them one the file holds as a shape."""

    #: How near two places are one, of how far they reach: what single precision leaves.
    NEAR = 2e-6

    def __init__(self, places: Any, shares: Shares):
        """*places*: what states the scene (``ScenePlaces``, played); *shares*: what is painted."""
        self.places, self.shares = places, shares
        #: Whether an object is a curve as it was drawn (``MaStating._drawn``), or one a skin
        #: moves.
        self.drawn: Any = None
        self._owed: List[Tuple[Any, str, Any]] = []  # [(a wire made, its plug, the curve that goes there)]

    def read(self, modifier: Any, skinned: bool) -> Optional[Strung]:
        """*modifier* as a ``wire``; ``None`` where it is none, or the file cannot hold it.
        *skinned*: a skin moves the mesh before it."""
        group = _Wire.worn_by(modifier)
        if group is None:
            return None
        inputs, obj, places = NodeInputs(modifier), modifier.id_data, self.places
        ends = [tuple(inputs[f"{name}[{at}]"] for name in _Wire.CURVES) for at in range(group.count)]
        if not all(self._is_curve(end) for both in ends for end in both) or DeformNumbers.plays(modifier, ("envelope",) if obj.type == "MESH" else ()) or not self._stands(modifier, skinned):
            return None
        # a centimeter it counts by that is none of the file's: its distances are as many more
        unit = float(inputs[_Wire.UNIT[0]]) * float(np.cbrt(np.linalg.det(places.upright[:3, :3])))
        if abs(unit - 1.0) > 1e-5 and group.count > 1 and inputs["localInfluence"] != 0.0:
            return None  # weighs a length against a share, so by how long a centimeter is
        unit = unit if abs(unit - 1.0) > 1e-5 else 1.0
        said = {f"{name}[{at}]": inputs[f"{name}[{at}]"] * (unit if name == _Wire.EACH[0] else 1.0) for at in range(group.count) for name in _Wire.EACH}
        said = {name: float(f"{value:.7g}") for name, value in {**said, **{name: inputs[name] for name in _Wire.SETTINGS}}.items()}
        return Strung(modifier, ends, said, Shares.read(modifier) if obj.type == "MESH" else None)

    def _is_curve(self, obj: Any) -> bool:
        """Whether the file holds *obj* as the one curve of a node of its own."""
        node = self.places.nodes.get(obj) if obj is not None and obj.type == "CURVE" else None
        return node is not None and not node.bone and len(obj.data.splines) == 1 and obj.data.users == 1 and self.drawn is not None and self.drawn(obj)

    def _stands(self, modifier: Any, skinned: bool) -> bool:
        """Whether the shape stands for *modifier* where it does for a ``wire`` in the file: where its
        node is."""
        obj, places, (stood_in, stood) = modifier.id_data, self.places, _Wire.STOOD.read(modifier)
        if stood_in is not None:
            return stood_in == obj and self._same(np.eye(4), stood) and (skinned or not any(held.type == "ARMATURE" for held in obj.modifiers))
        node = places.nodes[obj]
        return not skinned and len(node.world) == 1 and self._same(node.world[0], places.upright @ stood @ np.linalg.inv(places.right_of(node)))

    @classmethod
    def _same(cls, a: Any, b: Any) -> bool:
        return bool(np.abs(a - b).max() <= cls.NEAR * max(1.0, float(np.abs(a).max())))

    def state(self, obj: Any, bend: Strung, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """As ``Bends.state``."""
        ma, places, modifier = self.places.ma, self.places, bend.modifier
        node = ma.make("wire", ma.free_name(ptk.MaText.spelled(modifier.name), "wire"))
        ma.wire(*last, node, "ip[0].ig")
        ma.wire(held, places.parts.OWN[held.type][0], node, "orggeom[0]")
        for name, value in bend.settings.items():
            if value != _Wire.SETTINGS.get(name, 1.0):
                ma.put(node, name, value)
        self.shares.ease(places, node, modifier)
        for at, both in enumerate(bend.ends):
            self._owed += [(node, f"{name}[{at}]", end) for name, end in zip(_Wire.CURVES, both)]
        self.shares.state(held, node.name, node, 0, bend.shares, True if bend.settings["crossingEffect"] else None)
        return node, "og[0]"

    def wire(self, shape_of: Any) -> None:
        """Wire each curve to the wires it bends by, once all are drawn: *shape_of* gives an
        object's shape."""
        for node, plug, obj in self._owed:
            self.places.faults.step(("wired", obj, node.name, plug), f"The curve {obj.name} could not be wired: what it bends does not follow it", self._follow, shape_of, obj, node, plug)
        self._owed = []

    def _follow(self, shape_of: Any, obj: Any, node: Any, plug: str) -> None:
        self.places.ma.wire(shape_of(obj), "ws[0]", node, plug)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
