# !/usr/bin/python
# coding=utf-8
"""Curves and hair as a ``.ma`` states them, both ways (``ptk.MaCurveShape``).

Every curve crosses exactly, point for point where the other application draws it from the
same points:

- A NURBS curve is the one its knots say, as Blender places them (:meth:`Curves.knots`). One
  whose knots stand where no switch of a Blender spline puts them (``MaCurveShape.plain``) is the
  same curve as joined Bezier pieces (``MaCurveShape.pieces``), and so is one of Blender's whose
  knots stand unevenly. One that comes round on fewer points than Blender's takes
  (``MaCurveShape.rounds``) is an open one of all the points Maya has, which ends where it starts.
- A Bezier curve is Maya's ``bezierCurve``. A closed one crosses from its last point on, for
  that is where Blender starts one (measured), so what runs down it starts where it did.
- A hair strand is a curve that is rendered with a thickness: Arnold's *Render Curve*, its
  width and its shader. A Catmull-Rom one is the NURBS curve that runs where it does, and a
  strand that is the smooth curve through its own points is read as one.
"""

from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.rig_utils._rig_utils import RigUtils


class Line(NamedTuple):
    """One curve as Blender keeps it, a spline of a Curve or a strand of a Hair Curves."""

    kind: str  # POLY, BEZIER, NURBS or CATMULL_ROM
    points: Any  # (n, 3)
    closed: bool = False
    handles: Any = None  # a Bezier's: ((n, 3) before each point, (n, 3) after it)
    order: int = 4  # a NURBS curve's, as the next three
    held: bool = True  # whether it runs from its first point to its last
    stops: bool = False  # whether it is joined Bezier pieces
    weights: Any = None
    given: Dict[str, Any] = {}  # what each point has of its own: ``{name: a number for each}``


class Curves:
    """Reads and makes what a Curve or a Hair Curves object holds."""

    #: What each point of a spline has beyond its place, and what it has unset.
    GIVEN = {"radius": 1.0, "tilt": 0.0}
    #: What says how each handle of a Bezier is held, by Blender's own numbers, *Free* where
    #: it is unset (``ptk.MaNodes.HANDLES``), and the handle it says it of.
    HELD_BY, FREE = dict(zip(ptk.MaNodes.HANDLES, ("handle_left", "handle_right"))), 0
    #: The kinds of a strand and of its knots, as Blender numbers them.
    KINDS = ("CATMULL_ROM", "POLY", "BEZIER", "NURBS")
    HELD, STOPS = (1, 3), (2, 3)
    #: How thick a strand is that says nothing (Blender's own).
    RADIUS = 0.01
    #: What a Hair Curves' strands grow from: the object, its UV map, and where on that each
    #: strand's root lies.
    SURFACE, SURFACE_MAP, ROOT = "surface", "surface_uv_map", "surface_uv_coordinate"

    # ------------------------------------------------------------------ what is no curve here
    @staticmethod
    def moved(line: Line, frame: Any) -> Line:
        """*line* carried through *frame*, a 4 x 4 (columns)."""
        def carried(rows: Any) -> Any:
            return np.asarray(rows, "f8") @ frame[:3, :3].T + frame[:3, 3]

        return line._replace(points=carried(line.points), handles=line.handles and tuple(map(carried, line.handles)))

    @classmethod
    def runs(cls, ends: Any, points: Any) -> List[Line]:
        """The edges *ends* (each its two points' numbers) of the mesh whose *points* those
        are, as few straight curves as pass over each once, each point of one saying which
        point of the mesh it is (``ptk.MaNodes.VERTEX``)."""
        beside: Dict[int, List[Tuple[int, int]]] = {}
        for edge, (a, b) in enumerate(np.asarray(ends).reshape(-1, 2).tolist()):
            beside.setdefault(a, []).append((edge, b))
            beside.setdefault(b, []).append((edge, a))
        passed, out = set(), []
        for start in sorted(beside, key=lambda at: len(beside[at]) % 2 == 0):  # an end first: from elsewhere a run would stop short
            while True:
                run, at = [start], start
                while True:
                    while beside[at] and beside[at][-1][0] in passed:
                        beside[at].pop()
                    if not beside[at]:
                        break
                    edge, at = beside[at].pop()
                    passed.add(edge)
                    run.append(at)
                if len(run) < 2:
                    break
                closed = len(run) > 3 and run[0] == run[-1]
                run = run[:-1] if closed else run
                out.append(Line("POLY", points[run], closed, given={ptk.MaNodes.VERTEX: run}))
        return out

    @classmethod
    def drawing(cls, obj: Any) -> List[Line]:
        """What a bone is drawn by where *obj* is its shape: the splines of a curve, each edge
        of anything else that draws some."""
        import bpy

        if obj.type == "CURVE" and not (obj.modifiers or obj.data.bevel_depth or obj.data.extrude or obj.data.bevel_object):
            return cls.splines(obj.data)
        try:
            mesh = bpy.data.meshes.new_from_object(obj)
        except RuntimeError:  # it draws no edges: an Empty, a light
            return []
        try:
            points, ends = np.empty(len(mesh.vertices) * 3, "f4"), np.empty(len(mesh.edges) * 2, "i4")
            mesh.vertices.foreach_get("co", points)
            mesh.edges.foreach_get("vertices", ends)
            return [line._replace(given={}) for line in cls.runs(ends, points.reshape(-1, 3).astype("f8"))]
        finally:
            bpy.data.meshes.remove(mesh)

    # ------------------------------------------------------------------ as the file states one
    @classmethod
    def states(cls, line: Line) -> bool:
        """Whether *line* is a curve Maya has."""
        return len(line.points) > 1

    @staticmethod
    def knots(line: Line) -> Optional[List[float]]:
        """Where the knots of the NURBS curve *line* stand, as Blender places them: one step
        apart, each stop of a *Bezier* one said as often as its degree, a held end so that
        the curve reaches it. ``None`` where it has too few points for its switches, or a
        number of them that closes no Bezier: Blender draws it straight from point to point."""
        count, order, degree = len(line.points), line.order, line.order - 1
        if count < order or line.stops and (count <= order and not line.held or line.closed and count % degree):
            return None
        many = degree if line.stops else 1  # how often each is said
        left = order - line.closed if line.held else min(2, many)  # how often the first is yet
        tail = 2 * order - 1 if line.closed else order if line.held else 0
        size = count + (2 * order - 1 if line.closed else order)
        out, at = [], 0.0
        if line.held and line.closed:
            out, at = [0.0], 1.0
        while len(out) < size - tail:
            out.append(at)
            left -= 1
            if not left:
                at, left = at + 1.0, many
        for i in range(tail):
            out.append(at + out[i] - out[0])
        return out

    @classmethod
    def known(cls, curve: ptk.MaCurveShape) -> ptk.MaCurveShape:
        """*curve*, whose knots stand as Blender places them (:meth:`knots`), as one Maya has: one whose
        knots do not stand evenly as joined Bezier pieces, for Blender's may start and end with spans
        of no length. One of the 4th degree is itself: Maya makes none by its menus, and has it exactly
        (measured in Maya 2025: a curve, a path down it, a surface)."""
        return curve if curve.is_even else curve.pieces()

    @classmethod
    def goes(cls, line: Line) -> Optional[Any]:
        """Which of its own points each point of *line* goes with (``MaCurveShape.going``) where that may
        be one of Maya's that comes round on no more points than its degree: an open one whose last
        points are its first again; ``None`` of any other."""
        degree, count = line.order - 1, len(line.points) - line.order + 1
        if line.kind != "NURBS" or line.closed or line.held or line.stops or not 2 <= count <= degree:
            return None
        rows = np.column_stack([line.points, np.ones(len(line.points)) if line.weights is None else line.weights])
        near = ptk.MaCurveShape.NEAR * max(float(np.ptp(rows, axis=0).max()), 1e-6)
        return ptk.MaCurveShape.going(len(rows), degree, 2) if np.abs(rows[count:] - rows[:degree]).max() <= near else None

    @classmethod
    def _nurbs(cls, line: Line, points: List[Any], rounds: bool = False) -> ptk.MaCurveShape:
        """The curve *line* is, a NURBS one, its points at *points*; one that :meth:`goes` round, where
        it is to be told so (*rounds*)."""
        if rounds:
            count = len(points) - line.order + 1
            return ptk.MaCurveShape.even(line.order - 1, points[:count], True, None if line.weights is None else [float(w) for w in line.weights[:count]])
        knots = cls.knots(line)
        if knots is None:
            return ptk.MaCurveShape.even(1, points, line.closed)
        degree = line.order - 1
        weights = None if line.weights is None else [float(w) for w in line.weights]
        first = knots[degree if line.closed else 1]  # what it plays starts at 0
        if line.closed:
            points, weights = [*points, *points[:degree]], weights and [*weights, *weights[:degree]]
        return cls.known(ptk.MaCurveShape(degree, 2 if line.closed else 0, [knot - first for knot in knots[1:-1]], points, weights))

    @classmethod
    def shape(cls, line: Line, center: Optional[Sequence[float]] = None, rounds: bool = False) -> ptk.MaCurveShape:
        """The curve *line* is, its points measured back from *center*; *rounds*: told as one that comes
        round on few points (:meth:`goes`)."""
        points = np.asarray(line.points, "f8")
        rows = [points, *(np.asarray(side, "f8") for side in line.handles or ())]
        points, *handles = [row if center is None else row + center for row in rows]
        if line.kind == "CATMULL_ROM":
            return ptk.MaCurveShape.smooth([tuple(p) for p in points.tolist()], line.closed)
        if line.kind == "BEZIER":
            before, after = handles
            chain = np.stack([before, points, after], axis=1).reshape(-1, 3)
            chain = np.concatenate([chain[1:], chain[:2]]) if line.closed else chain[1:-1]
            made = ptk.MaCurveShape.bezier([tuple(p) for p in chain.tolist()], line.closed)
            made.by_handles = True
            return made
        points = [tuple(p) for p in points.tolist()]
        return cls._nurbs(line, points, rounds) if line.kind == "NURBS" else ptk.MaCurveShape.even(1, points, line.closed)

    @classmethod
    def line(cls, curve: ptk.MaCurveShape, strand: bool = False, given: Optional[Dict[str, Any]] = None) -> Optional[Line]:
        """*curve* as Blender keeps it, a *strand* of hair the smooth curve through its own
        points where it is one; ``None`` where its degree is above Blender's most (``RigUtils.MOST_DEGREE``)."""
        given = given or {}
        if curve.degree > RigUtils.MOST_DEGREE:
            return None
        if curve.degree == 1:
            points = np.array(curve.points, "f8")
            closed = curve.form != 0 and len(points) > 2 and np.allclose(points[0], points[-1])
            return Line("POLY", points[:-1] if closed else points, bool(closed), given=given)
        passes = curve.passes() if strand and not curve.by_handles else None
        if passes is not None:
            return Line("CATMULL_ROM", np.array(passes, "f8"), curve.form != 0, given=given)
        if curve.by_handles and curve.degree == 3 and curve.is_bezier and curve.weights is None:
            rows = np.array(curve.points, "f8")
            closed = curve.form != 0 and len(rows) > 4 and np.allclose(rows[0], rows[-1])
            if closed:
                chain = [rows[-2:-1], rows[:-2]]
            else:  # past an open end its handle runs on as the one inside does
                chain = [2 * rows[:1] - rows[1:2], rows, 2 * rows[-1:] - rows[-2:-1]]
            chain = np.concatenate(chain).reshape(-1, 3, 3)
            return Line("BEZIER", chain[:, 1], bool(closed), (chain[:, 0], chain[:, 2]), given=given)
        if not curve.plain:
            curve = curve.pieces()
        rows = [[*point, weight] for point, weight in zip(curve.points, curve.weights or [1.0] * len(curve.points))]
        if curve.form != 0 and curve.is_bezier and len(rows) > 2 * curve.degree and np.allclose(rows[0], rows[-1]):
            weights = None if curve.weights is None else np.array(curve.weights[:-1], "f8")
            return Line("NURBS", np.array(curve.points[:-1], "f8"), True, None, curve.degree + 1, True, True, weights, given)
        around = curve.rounds
        count = len(curve.points) - (curve.degree if around else 0)
        held = not around and curve.knots[0] == curve.knots[curve.degree - 1]
        weights = None if curve.weights is None else np.array(curve.weights[:count], "f8")
        return Line("NURBS", np.array(curve.points[:count], "f8"), around, None, curve.degree + 1, held, not curve.is_even, weights, given)

    # ------------------------------------------------------------------ a Curve's splines
    @staticmethod
    def _started(line: Line, by: int) -> Line:
        """*line*, counted from as many points on (*by*) where it is a closed Bezier: Blender's
        own starts at its last point, a curve of the file at its first."""
        if line.kind != "BEZIER" or not line.closed:
            return line
        given = {name: list(values[by:]) + list(values[:by]) if len(values) == len(line.points) else values for name, values in line.given.items()}
        points, *handles = (np.roll(np.asarray(rows), -by, axis=0) for rows in (line.points, *line.handles))
        return line._replace(points=points, handles=tuple(handles), given=given)

    @classmethod
    def splines(cls, data: Any) -> List[Line]:
        """The splines of the Curve *data*, each from where it starts (:meth:`_started`)."""
        out = []
        for line in data.splines:
            bezier = line.type == "BEZIER"
            points = line.bezier_points if bezier else line.points
            rows = np.array([point.co[:3] for point in points], "f8").reshape(-1, 3)
            given = {name: [getattr(point, name) for point in points] for name in cls.GIVEN}
            given = {name: values for name, values in given.items() if any(value != cls.GIVEN[name] for value in values)}
            if bezier:
                kinds = {name: [cls._kind(point, name) for point in points] for name in cls.HELD_BY}
                given.update({name: values for name, values in kinds.items() if any(value != cls.FREE for value in values)})
                sides = tuple(np.array([getattr(point, side)[:] for point in points], "f8") for side in ("handle_left", "handle_right"))
                out.append(cls._started(Line("BEZIER", rows, line.use_cyclic_u, sides, given=given), -1))
                continue
            weights = [point.co[3] for point in points] if line.type == "NURBS" else None
            out.append(Line(line.type, rows, line.use_cyclic_u, None, line.order_u, line.use_endpoint_u, line.use_bezier_u, weights, given))
        return out

    # ------------------------------------------------------------------ a spline's points, moved
    @classmethod
    def rows(cls, line: Line) -> Any:
        """Where each point of *line* stands, as Blender counts them: of a Bezier, the handle
        before each, the point, the handle after it."""
        line = cls._started(line, 1)
        return np.stack([line.handles[0], line.points, line.handles[1]], axis=1).reshape(-1, 3) if line.kind == "BEZIER" else np.asarray(line.points, "f8")

    @classmethod
    def placed(cls, data: Any, rows: Any) -> Line:
        """The first spline of the Curve *data*, its points at *rows* (:meth:`rows`)."""
        line, rows = cls._started(cls.splines(data)[0], 1), np.asarray(rows, "f8").reshape(-1, 3)
        bezier = line.kind == "BEZIER"
        return cls._started(line._replace(points=rows[1::3], handles=(rows[::3], rows[2::3])) if bezier else line._replace(points=rows), -1)

    @staticmethod
    def key_rows(key: Any) -> Any:
        """:meth:`rows` of the shape key *key* of a Curve."""
        sides = [name for name in ("handle_left", "co", "handle_right") if hasattr(key.data[0], name)]
        return np.array([getattr(point, side)[:3] for point in key.data for side in sides], "f8")

    @staticmethod
    def set_key(key: Any, rows: Any) -> None:
        """:meth:`key_rows`, given."""
        sides = [name for name in ("handle_left", "co", "handle_right") if hasattr(key.data[0], name)]
        for at, row in enumerate(np.asarray(rows).tolist()):
            setattr(key.data[at // len(sides)], sides[at % len(sides)], row)

    @staticmethod
    def _kind(point: Any, name: str) -> int:
        """How a handle of the Bezier *point* is held, by number (*name*: of :attr:`HELD_BY`)."""
        return int(point.bl_rna.properties[name].enum_items[getattr(point, name)].value)

    @classmethod
    def follow(cls, line: Any) -> Any:
        """Which rows (:meth:`rows`) of the Blender spline *line* are handles that go with the
        points beside them, wherever they are put (*Automatic*, *Vector*)."""
        if line.type != "BEZIER":
            return np.zeros(len(line.points), bool)
        left, right = (np.array([cls._kind(point, name) in ptk.MaNodes.FOLLOWS for point in line.bezier_points], bool) for name in cls.HELD_BY)
        return np.stack([left, np.zeros(len(left), bool), right], axis=1).ravel()

    @classmethod
    def settled(cls, data: Any, rows: Any) -> Any:
        """*rows* (:meth:`rows`) of the first spline of the Curve *data* as Blender stands them:
        the handles that :meth:`follow` by the points beside them."""
        import bpy

        line, rows = data.splines[0], np.array(rows, "f8").reshape(-1, 3)
        follow = cls.follow(line)
        if not follow.any():
            return rows
        held = bpy.data.curves.new("settled", "CURVE")
        try:
            held.dimensions = "3D"
            made = held.splines.new("BEZIER")
            made.bezier_points.add(len(line.bezier_points) - 1)
            made.use_cyclic_u = line.use_cyclic_u
            for point, own, row in zip(made.bezier_points, line.bezier_points, rows[1::3]):
                for name in cls.HELD_BY:
                    setattr(point, name, getattr(own, name))
                point.co = row
            stands = np.array([getattr(point, side)[:] for point in made.bezier_points for side in ("handle_left", "co", "handle_right")], "f8")
            rows[follow] = stands[follow]
        finally:
            bpy.data.curves.remove(held)
        return rows

    @classmethod
    def _hold(cls, points: Any, line: Line) -> None:
        """Hold the handles of the Bezier *points* made of *line* as they were held where it was
        drawn; one that would then stand elsewhere (*line* was changed since) stays free."""
        near = 1e-5 * max(1.0, float(np.abs(line.points).max()))
        for name in cls.HELD_BY:
            kinds = {item.value: item.identifier for item in points[0].bl_rna.properties[name].enum_items}
            for point, kind in zip(points, line.given.get(name, ())):
                setattr(point, name, kinds.get(int(kind), "FREE"))
        for (name, side), rows in zip(cls.HELD_BY.items(), line.handles):
            for point, row in zip(points, rows):
                if np.abs(np.array(getattr(point, side)[:]) - row).max() > near:
                    setattr(point, name, "FREE")
                    setattr(point, side, row)

    @classmethod
    def held_points(cls, curve: ptk.MaCurveShape, points: Any) -> Any:
        """Which points here (:meth:`rows`) those numbered *points* of *curve* are."""
        moved = ptk.MaCurveShape(curve.degree, curve.form, curve.knots, [tuple(point) for point in curve.points], curve.weights)
        moved.by_handles, taken = curve.by_handles, set(np.asarray(points).tolist())
        moved.points = [(point[0] + (at in taken), *point[1:3]) for at, point in enumerate(moved.points)]
        # past an open end a Bezier's own handle runs on as the one inside does: it goes with its point
        return np.flatnonzero((cls.rows(cls.line(moved)) - cls.rows(cls.line(curve)))[:, 0] > 0.5)

    @classmethod
    def make_splines(cls, name: str, lines: Sequence[Line]) -> Any:
        """A new Curve called *name* that holds *lines*."""
        import bpy

        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        for line in (cls._started(line, 1) for line in lines):
            made = data.splines.new(line.kind)
            points = made.bezier_points if line.kind == "BEZIER" else made.points
            points.add(len(line.points) - 1)
            if line.kind == "BEZIER":
                for point, before, at, after in zip(points, line.handles[0], line.points, line.handles[1]):
                    point.handle_left_type = point.handle_right_type = "FREE"
                    point.co, point.handle_left, point.handle_right = at, before, after
            else:
                weights = np.ones(len(line.points)) if line.weights is None else line.weights
                points.foreach_set("co", np.column_stack([line.points, weights]).astype("f4").ravel())
            for key, values in line.given.items():
                if key in cls.GIVEN and len(values) == len(points):
                    points.foreach_set(key, np.asarray(values, "f4"))
            if line.kind == "NURBS":
                made.order_u, made.use_endpoint_u, made.use_bezier_u = line.order, line.held, line.stops
            made.use_cyclic_u = line.closed
            if line.kind == "BEZIER":
                cls._hold(points, line)
        return data

    # ------------------------------------------------------------------ a Hair Curves' strands
    @staticmethod
    def _held(data: Any, name: str, width: int = 1, domain: str = "POINT") -> Optional[Any]:
        """The numbers of the attribute *name* of *data*, a row for each point or strand."""
        held = data.attributes.get(name)
        if held is None or held.domain != domain or not len(held.data):
            return None
        out = np.empty(len(held.data) * width, "f4")
        held.data.foreach_get("value" if width == 1 else "vector", out)
        return out.reshape(-1, width).astype("f8") if width > 1 else out

    @staticmethod
    def grown(obj: Any) -> Any:
        """What the modifiers of the Hair Curves *obj* leave of it now. Its ``curves`` live as
        long as it is held, and are ``None`` where they leave no strands."""
        import bpy

        with CoreUtils.window_context_override():
            return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()

    @classmethod
    def strands(cls, data: Any) -> List[Line]:
        """The strands of the Hair Curves *data*: each with its ``radius``, a number for each
        of its points or one for them all, and with :attr:`ROOT` where its root's is told."""
        points = np.empty(len(data.points) * 3, "f4")
        data.position_data.foreach_get("vector", points)
        points = points.reshape(-1, 3).astype("f8")
        sides = [cls._held(data, name, 3) for name in ("handle_left", "handle_right")]
        weights, radii = cls._held(data, "nurbs_weight"), cls._held(data, "radius")
        roots = cls._held(data, cls.ROOT, 2, "CURVE")
        each = {name: cls._held(data, name, domain="CURVE") for name in ("curve_type", "cyclic", "nurbs_order", "knots_mode")}
        out = []
        for index, strand in enumerate(data.curves):
            run = slice(strand.first_point_index, strand.first_point_index + strand.points_length)
            said = {name: 0 if values is None else int(values[index]) for name, values in each.items()}
            radius = [cls.RADIUS] if radii is None else [float(v) for v in radii[run]]
            given: Dict[str, Any] = {"radius": radius[:1] if len(set(radius)) == 1 else radius}
            if roots is not None:
                given[cls.ROOT] = (*map(float, roots[index]), 0.0)
            kind = cls.KINDS[said["curve_type"]]
            rows = points[run]
            handles = tuple(rows if side is None else side[run] for side in sides) if kind == "BEZIER" else None
            order = 4 if each["nurbs_order"] is None else said["nurbs_order"]
            mode = said["knots_mode"]
            pull = None if weights is None else weights[run]
            out.append(Line(kind, rows, bool(said["cyclic"]), handles, order, mode in cls.HELD, mode in cls.STOPS, pull, given))
        return out

    @classmethod
    def make_strands(cls, name: str, lines: Sequence[Line]) -> Any:
        """A new Hair Curves called *name* that holds *lines*."""
        import bpy

        data = bpy.data.hair_curves.new(name)
        data.add_curves([len(line.points) for line in lines])
        data.position_data.foreach_set("vector", np.concatenate([line.points for line in lines]).astype("f4").ravel())

        def give(attr: str, kind: str, rows: Any, domain: str = "POINT") -> None:
            held = data.attributes.get(attr) or data.attributes.new(attr, kind, domain)
            rows = np.asarray(rows, {"BOOLEAN": bool, "INT8": "i4"}.get(kind, "f4"))
            held.data.foreach_set("vector" if rows.ndim > 1 else "value", rows.ravel())

        for kind in sorted({line.kind for line in lines}):  # by Blender's own word: it counts the strands of each kind
            data.set_types(type=kind, indices=[index for index, line in enumerate(lines) if line.kind == kind])
        if any(line.closed for line in lines):
            give("cyclic", "BOOLEAN", [line.closed for line in lines], "CURVE")
        radii = []
        for line in lines:
            radius, count = line.given.get("radius") or [cls.RADIUS], len(line.points)
            radii += radius if len(radius) == count else [max(radius)] * count  # its points were counted otherwise
        give("radius", "FLOAT", radii)
        if any(cls.ROOT in line.given for line in lines):
            give(cls.ROOT, "FLOAT2", [line.given.get(cls.ROOT, (0.0, 0.0, 0.0))[:2] for line in lines], "CURVE")
        if "BEZIER" in {line.kind for line in lines}:
            for side, attr in enumerate(("handle_left", "handle_right")):
                give(attr, "FLOAT_VECTOR", np.concatenate([line.handles[side] if line.handles else line.points for line in lines]))
        if "NURBS" in {line.kind for line in lines}:
            give("nurbs_order", "INT8", [line.order for line in lines], "CURVE")
            give("knots_mode", "INT8", [int(line.held) + 2 * int(line.stops) for line in lines], "CURVE")
            if any(line.weights is not None for line in lines):
                give("nurbs_weight", "FLOAT", np.concatenate([np.ones(len(line.points)) if line.weights is None else line.weights for line in lines]))
        return data


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
