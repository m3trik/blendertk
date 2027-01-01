# !/usr/bin/python
# coding=utf-8
"""A rig graph's ``transform/rivet`` record in Blender, both ways (schema 15.71): what stands on
a mesh at a place of its UV map, or at the mean of several by weight, and turns with it there, as
Maya's ``follicle`` and its ``pointOnPolyConstraint`` do.

Blender has no constraint that reads a map, so it is one Geometry Nodes group of no Python,
*Rivet* (:data:`RIVET`): the inputs both of Maya's have, by the names Maya gives them, on a
modifier where a person keys them. It reads the mesh as it stands, bent by whatever bends it.
A scene holds the group once, however many rivets it has. Two more, *UV Pin* (:data:`PIN`) and
*Proximity Pin* (:data:`CARRY`), are the ``pin`` and the ``carry`` of a ``transform/matrix``
record's expression, a frame a matrix tree goes on with; and *Surface Normal*
(:data:`SURFACE_NORMAL`) is the way an aim points that goes by a mesh. What rides a NURBS surface has
a group of its own, *Surface Rivet* (:data:`~blendertk.node_utils._nurbs_surface.SURFACE_RIVET`), its
inputs named as a *Rivet*'s are.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Mapping, Tuple

import pythontk as ptk

from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, PlacingGroup
from blendertk.node_utils._nurbs_surface import SURFACE_RIVET, NurbsCage
from blendertk.rig_utils._aim_matrix import WayGroup, WayWiring
from blendertk.rig_utils._rig_graph_paths import _RigGraphPathReading, _RigGraphPathsInternal


class _RivetWiring(WayWiring):
    """The formula of the *Rivet* node group (:data:`RIVET`), which is ``ptk.MaRivet``'s: Maya
    parts each face of four anew as the mesh bends, finds the triangle that holds the place in
    the map, and turns a node by the mesh's own soft normal there and the way U runs."""

    #: The point's attribute that holds where the rivet stands and how it is turned.
    STANDS = "rivet"
    #: Those the next of a row goes on from: the sums so far, by weight, of the places, the ways off
    #: the meshes and the ways along U, and what they weigh, with whether the row has ended and
    #: whether what it holds is let go of so far, 1 or 0: it stands where it rests.
    SUMS = ("rivet_place", "rivet_normal", "rivet_run", "rivet_weight")
    #: Those a mesh whose larger faces are cut has the corner and the face of each it had by.
    CORNER, FACE = "rivet_corner", "rivet_face"
    #: What is told of a corner of a face that is being cut: the least is cut off first.
    TOLD = "rivet_told"
    #: Added to the step of one that waits, twice to that of one that is never cut: past every step.
    LATE = 64.0
    #: How small a share is none: a few steps of the single precision Blender holds a point in.
    BLUR = 1e-6
    #: How far outside a triangle, as a share of it, a place still counts as in it.
    NEAR = ptk.MaRivet.NEAR
    #: How much shorter, as a share, one diagonal of a face must be for it to be parted there
    #: (``ptk.MaSurface.across``).
    SHORTER = ptk.MaSurface.SHORTER

    def rivet(self) -> None:
        """The whole of it, from the group's inputs to the point it gives."""
        each, one, given = self.each, self.one, self.given
        info = self.placed("Mesh")
        space = info.outputs["Transform"]
        shape = self.placed("Mesh")
        shape.transform_space = "ORIGINAL"  # its points in its own space, where Maya reads them
        mesh = shape.outputs["Geometry"]
        at = self.node("GeometryNodeInputPosition")
        uv = self.node("GeometryNodeInputNamedAttribute", given["UV Map"], data_type="FLOAT_VECTOR")
        cut = self._cut(mesh)
        spot = self._spot(cut, uv)
        corners, shares, face, _first, on = self._found(cut, at, uv, given["Constraint"], spot=spot)
        corners, face = self._uncut(cut, corners), self._either(on, self._sampled(cut, self._kept(self.FACE), face, "FACE", "INT"), -1, "INT")
        *own, sharing, held = self.part(CORNERED, mesh, face, given["UV Map"], spot, *corners, *(given[name] for name in ("Vertex Normal Method", "Locked Normals")))
        held = self._either(self._compared("GREATER_THAN", self._sides(mesh, face), 4, "INT"), held, False, "BOOLEAN")  # none of that is worked out for a face of four
        corners = [self._either(held, corner, other, "INT") for corner, other in zip(own, corners)]
        shares = self.parts(self._either(held, sharing, shares, "VECTOR"))
        points, places = ([self._sampled(mesh, field, corner, "CORNER") for corner in corners] for field in (at, uv))
        place, normal = self._mixed(points, shares), each("NORMALIZE", self._mixed(self._normals(mesh, corners), shares))
        place, run = self.node("FunctionNodeTransformPoint", place, space), self._run(points, places)

        # Out into what the group's object hangs in: a way along the face as the mesh is sized
        # there, one off it by the reverse.
        led = lambda way, by: self.node("FunctionNodeTransformDirection", way, by)  # noqa: E731
        reverse = lambda by: self.node("FunctionNodeTransposeMatrix", self.node("FunctionNodeInvertMatrix", by))  # noqa: E731
        along, off = self._scaled(led(self._squared(run, normal), space), -1.0), each("NORMALIZE", led(normal, reverse(space)))
        follicle = self._facing(along, self._scaled(off, self.where(given["Flip Direction"], -1.0, 1.0)))
        # Off the map a follicle is where the mesh is.
        place = self._either(on, place, self.node("FunctionNodeTransformPoint", (0.0, 0.0, 0.0), space), "VECTOR")
        follicle = self._either(on, follicle, given["Rest Rotate"], "ROTATION")

        # A constraint goes out into the world first, and turns by its three ways there as what it
        # hangs in sees each, the last turned round in a mirror: of a row, by the mean of each so
        # far, to the first that is off its map.
        world = shape.outputs["Transform"]
        seen = self.node("FunctionNodeMatrixMultiply", space, self.node("FunctionNodeInvertMatrix", world))
        so_far = [self._sampled(given["Geometry"], self.node("GeometryNodeInputNamedAttribute", name, data_type="FLOAT_VECTOR"), 0, "POINT") for name in self.SUMS]
        weighed, ended, _none = self.parts(so_far[3])
        ended = one("MAXIMUM", ended, self.where(on, 0.0, 1.0))
        weight = self.where(ended, 0.0, given["Weight"])
        ways = (place, *(each("NORMALIZE", led(way, reverse(world))) for way in (normal, run)))
        sums = [each("ADD", held, self._scaled(way, weight)) for held, way in zip(so_far, ways)]
        weighed = one("ADD", weighed, weight)
        off = each("NORMALIZE", sums[1])
        along = self._squared(sums[2], off)
        along, off, across = (led(way, seen) for way in (along, off, each("CROSS_PRODUCT", along, off)))
        mirrored = self._compared("LESS_THAN", each("DOT_PRODUCT", each("CROSS_PRODUCT", along, off), across), 0.0)
        constraint = self._facing(along, self._scaled(across, self.where(mirrored, -1.0, 1.0)))
        place = self._either(given["Constraint"], self._scaled(sums[0], one("DIVIDE", 1.0, weighed)), place, "VECTOR")
        turn = self._either(given["Constraint"], constraint, follicle, "ROTATION")

        turn = self.node("FunctionNodeRotateRotation", turn, given["Offset Rotate"], rotation_space="LOCAL")
        stands = self.node("FunctionNodeCombineTransform", each("ADD", place, given["Offset Translate"]), turn)
        rests = self.node("FunctionNodeCombineTransform", given["Rest Translate"], given["Rest Rotate"])
        let_go = self._both("AND", given["Constraint"], self._compared("LESS_EQUAL", one("ABSOLUTE", weighed), ptk.MaRivet.NONE))
        self.stand(self._either(let_go, rests, stands, "MATRIX"), self.STANDS, **dict(zip(self.SUMS, (*sums, self.three(weighed, ended, self.where(let_go, 1.0, 0.0))))))

    # ------------------------------------------------------------- where the place is
    def _cut(self, mesh: Any) -> Any:
        """*mesh*, its faces of more than four corners cut into triangles, each part by what it had
        been (:attr:`CORNER`) and the faces in the order they were; as it is where it has none.
        Maya cuts them its own way (:meth:`cornered`): any tells the face a place is on, and
        where that is flat and its map lies evenly on it the place too."""
        many = self._compared("GREATER_THAN", self.node("GeometryNodeCornersOfFace", self.node("GeometryNodeInputIndex"), out=1), 4, "INT")
        most = self.node("GeometryNodeAttributeStatistic", mesh, None, self.where(many, 1.0, 0.0), data_type="FLOAT", domain="FACE", out=4)
        cut = mesh
        for name, domain in ((self.CORNER, "CORNER"), (self.FACE, "FACE")):
            cut = self.node("GeometryNodeStoreNamedAttribute", cut, None, name, self.node("GeometryNodeInputIndex"), data_type="INT", domain=domain)
        cut = self.node("GeometryNodeTriangulate", cut, many)
        cut = self.node("GeometryNodeSortElements", cut, None, None, self._kept(self.FACE), domain="FACE")
        return self._either(self._compared("GREATER_THAN", most, 0.5), cut, mesh, "GEOMETRY")

    def cornered(self) -> None:
        """The whole of :data:`CORNERED`: the corners and their shares of the triangle that holds
        the *Place* of a *Face* of more than four corners, as Maya cuts it where it stands
        (``ptk.MaSurface.cut``); none where any triangle gives the same, as the one of *Corner 1*
        to *3* does (:meth:`_shows`). A point stands for each corner that is left, what is told
        of it on it; each turn tells some anew, then cuts one off."""
        each, one, whole = self.each, self.one, self._whole
        mesh, face, uv_map, spot, *any_of = self.given.values()[:7]
        uv = self.node("GeometryNodeInputNamedAttribute", uv_map, data_type="FLOAT_VECTOR")
        index, at = self.node("GeometryNodeInputIndex"), self.node("GeometryNodeInputPosition")
        count = self._sides(mesh, face)
        first = self._sampled(mesh, self.node("GeometryNodeCornersOfFace", index), face, "FACE", "INT")
        corner = whole("ADD", first, index)
        origin = self._sampled(mesh, at, first, "CORNER")
        ring = self.node("GeometryNodePoints", count, each("SUBTRACT", self._sampled(mesh, at, corner, "CORNER"), origin), 0.0)
        after = lambda k, held, size: self._sampled(held, at, whole("MODULO", whole("ADD", k, 1), size), "POINT")  # noqa: E731
        summed = lambda held, field: self.node("GeometryNodeAttributeStatistic", held, None, field, data_type="FLOAT_VECTOR", domain="POINT", out=2)  # noqa: E731
        normal = each("NORMALIZE", summed(ring, each("CROSS_PRODUCT", at, after(index, ring, count))))
        ring = self.node("GeometryNodeSetPosition", ring, None, self._squared(at, normal, sized=False))
        ring = self.node("GeometryNodeStoreNamedAttribute", ring, None, self.CORNER, corner, data_type="INT", domain="POINT")
        shows = self._shows(mesh, uv, ring, any_of)

        # ``tell``: how many are to be told anew, from the place ``from``; ``limit``: the step from
        # which one is blunt; ``sharp``: not all were told anew yet for want of one that is not.
        start, stop = self.repeat(
            self._either(shows, whole("SUBTRACT", count, 1), 0, "INT"), ring=("GEOMETRY", ring), tell=("INT", count), limit=("INT", ptk.MaSurface.BLUNT), sharp=("BOOLEAN", True), shares=("VECTOR", None), held=("BOOLEAN", False),
            **{"from": ("INT", 0)}, **{f"corner {k}": ("INT", 0) for k in range(3)},
        )  # fmt: skip
        ring, tell, begins, limit, sharp, found = (start.outputs[name] for name in ("ring", "tell", "from", "limit", "sharp", "held"))
        size = self.node("GeometryNodeAttributeDomainSize", ring, component="POINTCLOUD")
        own, other = whole("DIVIDE", index, size), whole("MODULO", index, size)
        pairs = self.node("GeometryNodePoints", whole("MULTIPLY", tell, size), None, 0.0)
        own = whole("MODULO", whole("ADD", begins, own), size)
        here = self._sampled(ring, at, own, "POINT")
        way = lambda place: each("SUBTRACT", self._sampled(ring, at, place, "POINT"), here)  # noqa: E731
        ahead, behind, off = way(whole("MODULO", whole("ADD", own, 1), size)), way(whole("MODULO", whole("ADD", own, whole("SUBTRACT", size, 1)), size)), way(other)
        over = lambda a, b: each("DOT_PRODUCT", each("CROSS_PRODUCT", a, b), normal)  # noqa: E731
        area, sides = over(ahead, behind), (over(off, behind), over(ahead, off))
        least = one("MINIMUM", one("MINIMUM", *sides), one("SUBTRACT", area, one("ADD", *sides)))
        reach = one("MULTIPLY", each("LENGTH", ahead), each("LENGTH", behind))
        surface = ptk.MaSurface
        none = one("MULTIPLY", reach, surface.ON)
        lies = [each("DOT_PRODUCT", way, way) for way in (off, each("SUBTRACT", off, ahead), each("SUBTRACT", off, behind))]
        other = self._compared("GREATER_THAN", one("MINIMUM", one("MINIMUM", *lies[:2]), lies[2]), one("MULTIPLY", none, surface.ON))
        holds = self.where(self._both("AND", other, self._compared("GREATER_THAN", one("ADD", least, none), 0.0)), 1.0, 0.0)
        holds = self.node("GeometryNodeAccumulateField", holds, whole("DIVIDE", index, size), data_type="FLOAT", domain="POINT", out=2)
        never = self._both("OR", self._compared("LESS_EQUAL", area, none), self._compared("GREATER_THAN", holds, 0.5))
        step = one("FLOOR", one("MULTIPLY", one("SUBTRACT", 1.0, one("DIVIDE", each("DOT_PRODUCT", ahead, behind), reach)), surface.STEPS))
        anew = self._both("AND", self._both("NOT", sharp, None), self._compared("GREATER_THAN", tell, 2, "INT"))
        left = self.where(anew, 0.0, surface.LEFT)
        total = each("DOT_PRODUCT", summed(ring, each("CROSS_PRODUCT", at, after(index, ring, size))), normal)
        late = self._compared("LESS_THAN", one("SUBTRACT", total, area), one("MULTIPLY", total, left))
        late = self._both("OR", late, self._compared("GREATER_EQUAL", step, self.where(anew, self.LATE, limit)))
        rank = one("ADD", step, self.where(never, 2.0 * self.LATE, self.where(late, self.LATE, 0.0)))

        place = whole("FLOORED_MODULO", whole("SUBTRACT", index, begins), size)
        kept = self.node("GeometryNodeInputNamedAttribute", self.TOLD, data_type="FLOAT")
        rank = self._either(self._compared("LESS_THAN", place, tell, "INT"), self._sampled(pairs, rank, whole("MULTIPLY", place, size), "POINT", "FLOAT"), kept, "FLOAT")
        ring = self.node("GeometryNodeStoreNamedAttribute", ring, None, self.TOLD, rank, data_type="FLOAT", domain="POINT")
        foremost = self.node("GeometryNodeAttributeStatistic", ring, None, one("MULTIPLY_ADD", kept, size, index), data_type="FLOAT", domain="POINT", out=3)
        foremost, cuts = one("FLOOR", one("DIVIDE", foremost, size)), self.node("FunctionNodeFloatToInt", one("FLOORED_MODULO", foremost, size), rounding_mode="ROUND")
        last = self._compared("LESS_THAN", size, 4, "INT")
        blunt = self._both("AND", self._both("AND", sharp, self._compared("GREATER_EQUAL", foremost, self.LATE)), self._both("NOT", last, None))
        stuck = self._both("AND", self._compared("GREATER_EQUAL", foremost, 2.0 * self.LATE), self._both("NOT", last, None))

        three = [self._sampled(ring, self.node("GeometryNodeInputNamedAttribute", self.CORNER, data_type="INT"), whole("MODULO", whole("ADD", cuts, k), size), "POINT", "INT") for k in (0, 1)]
        three.append(self._sampled(ring, self.node("GeometryNodeInputNamedAttribute", self.CORNER, data_type="INT"), whole("FLOORED_MODULO", whole("SUBTRACT", cuts, 1), size), "POINT", "INT"))
        shares, held = self.part(HELD, *(self._sampled(mesh, uv, corner, "CORNER") for corner in three), spot)
        takes = self._both("AND", held, self._both("NOR", self._both("OR", found, blunt), self._both("OR", stuck, self._compared("LESS_THAN", size, 3, "INT"))))
        drop = self._both("OR", self._both("OR", takes, stuck), self._both("AND", self._compared("EQUAL", index, cuts, "INT"), self._both("NOT", blunt, None)))
        self.feed(
            stop, ring=self.node("GeometryNodeDeleteGeometry", ring, drop, domain="POINT"), tell=self._either(blunt, size, 2, "INT"), limit=self._either(anew, self.node("FunctionNodeFloatToInt", one("ADD", foremost, 1.0), rounding_mode="ROUND"), limit, "INT"), sharp=self._both("AND", sharp, self._both("NOT", blunt, None)),
            shares=self._either(takes, shares, start.outputs["shares"], "VECTOR"), held=self._both("OR", found, takes),
            **{"from": self._either(blunt, 0, whole("FLOORED_MODULO", whole("SUBTRACT", cuts, 1), whole("SUBTRACT", size, 1)), "INT")},
            **{f"corner {k}": self._either(takes, corner, start.outputs[f"corner {k}"], "INT") for k, corner in enumerate(three)},
        )  # fmt: skip
        self.give(*(stop.outputs[name] for name in ("corner 0", "corner 1", "corner 2", "shares", "held")))

    def _shows(self, mesh: Any, uv: Any, ring: Any, corners: List[Any]) -> Any:
        """Whether it shows how the face of *mesh* whose corners the points of *ring* are is cut:
        it is not flat, does not face one way, or its map *uv* does not lie evenly on it, as
        the triangle of *corners* says (``ptk.MaRivet``)."""
        each, at, held = self.each, self.node("GeometryNodeInputPosition"), self.node("GeometryNodeInputNamedAttribute", self.CORNER, data_type="INT")
        points, places = ([self._sampled(mesh, field, corner, "CORNER") for corner in (*corners, held)] for field in (at, uv))
        shares = self.part(HELD, *places)[0]
        first, facing = self._normals(mesh, [corners[0], held])
        apart = each("LENGTH", each("SUBTRACT", self._mixed(points[:3], self.parts(shares)), points[3]))
        turned = each("LENGTH", each("SUBTRACT", facing, first))
        near = self.one("MULTIPLY_ADD", each("LENGTH", points[3]), self.BLUR, 0.01 * ptk.MaRivet.APART)
        off = self._both("OR", self._compared("GREATER_THAN", apart, near), self._compared("GREATER_THAN", turned, ptk.MaRivet.APART))
        return self._compared("GREATER_THAN", self.node("GeometryNodeAttributeStatistic", ring, None, self.where(off, 1.0, 0.0), data_type="FLOAT", domain="POINT", out=4), 0.5)

    def _sides(self, mesh: Any, face: Any) -> Any:
        """How many corners the *face* of *mesh* has."""
        return self._sampled(mesh, self.node("GeometryNodeCornersOfFace", self.node("GeometryNodeInputIndex"), out=1), face, "FACE", "INT")

    def _kept(self, name: str) -> Any:
        """What each part of a mesh was before it was cut (:meth:`_cut`), else what it is."""
        kept = self.node("GeometryNodeInputNamedAttribute", name, data_type="INT")
        return self._either(kept.node.outputs["Exists"], kept, self.node("GeometryNodeInputIndex"), "INT")

    def _uncut(self, cut: Any, corners: List[Any]) -> List[Any]:
        """Which corner of the mesh each of *corners* was before that was *cut*."""
        return [self._sampled(cut, self._kept(self.CORNER), corner, "CORNER", "INT") for corner in corners]

    def _spot(self, mesh: Any, uv: Any) -> Any:
        """The place told in the map *uv* of *mesh*; a follicle's that is on none of it held within
        0 to 1 each way."""
        given = self.given
        told = self.three(given["U Value"], given["V Value"], 0.0)
        within = self.each("MINIMUM", self.each("MAXIMUM", told, 0.0), (1.0, 1.0, 0.0))
        past = self._compared("GREATER_THAN", self.each("LENGTH", self.each("SUBTRACT", told, within)), 0.0)
        past = self._both("AND", past, self._both("NOT", given["Constraint"], None))
        holds, *_which = self._holding(uv, told)
        most = self.node("GeometryNodeAttributeStatistic", mesh, None, self.where(holds, 1.0, 0.0), data_type="FLOAT", domain="FACE", out=4)
        return self._either(self._both("AND", past, self._compared("LESS_THAN", self.where(past, most, 1.0), 0.5)), within, told, "VECTOR")

    def _around(self) -> Tuple[Any, List[Any]]:
        """``(how many corners each face has, four of them)``, from the one Maya starts it at:
        a face something is laid on may start a corner on."""
        face = self.node("GeometryNodeInputIndex")
        turned = self.node("GeometryNodeInputNamedAttribute", ptk.MaSurface.SPLIT, data_type="BOOLEAN")
        corner = [self.node("GeometryNodeCornersOfFace", face, None, self._either(turned, (k + 3) % 4, k, "INT")) for k in range(4)]
        return self.node("GeometryNodeCornersOfFace", face, out=1), corner

    def _across(self, at: Any) -> Any:
        """Whether Maya parts a face from its first corner to its third, its points *at*."""
        return self.part(ACROSS, at, self.given["Quad Split"])[0]

    def across(self) -> None:
        """The whole of :data:`ACROSS`: a face of four by the *Quad Split*
        (``ptk.MaSurface.across``), one of three as if it were parted there."""
        count, corner = self._around()
        points = [self._at(self.given["Position"], held, "CORNER") for held in corner]

        def size(a: int, b: int) -> Any:
            way = self.each("SUBTRACT", points[a], points[b])
            return self.each("DOT_PRODUCT", way, way)

        split = self.given["Quad Split"]
        shorter = self._compared("LESS_THAN", size(0, 2), self.one("MULTIPLY", size(1, 3), 1.0 - self.SHORTER))
        said = self._either(self._compared("EQUAL", split, 2, "INT"), shorter, self._compared("EQUAL", split, 1, "INT"), "BOOLEAN")
        self.give(self._either(self._compared("EQUAL", count, 4, "INT"), said, True, "BOOLEAN"))

    def _holding(self, field: Any, spot: Any, part: Any = None) -> Tuple[Any, Tuple[List[Any], List[Any]], Any, Tuple[Any, Any]]:
        """``(whether a face holds *spot*, the corners of its two triangles, whether the first of
        them does, the shares of each's)``, each of its corners where *field* says, by *part*
        (:data:`HELD` where none): of a face of five corners or more, which Maya fills its own way,
        none does."""
        count, corner = self._around()
        places = [self._at(field, held, "CORNER") for held in corner]
        four, across = self._compared("EQUAL", count, 4, "INT"), self._across(self.node("GeometryNodeInputPosition"))
        pick = lambda yes, no: (self._either(across, corner[yes], corner[no], "INT"), self._either(across, places[yes], places[no], "VECTOR"))  # noqa: E731
        halves = [(corner[0], places[0]), (corner[1], places[1]), pick(2, 3)], [pick(0, 1), (corner[2], places[2]), (corner[3], places[3])]
        (first, in_first), (other, in_other) = (self.part(part or HELD, *(place for _corner, place in half), spot) for half in halves)
        holds = self._both("OR", in_first, self._both("AND", in_other, four))
        holds = self._both("AND", holds, self._compared("LESS_THAN", count, 5, "INT"))
        return holds, tuple([held for held, _place in half] for half in halves), in_first, (first, other)

    def _found(self, mesh: Any, at: Any, uv: Any, last: Any = None, near: Any = None, spot: Any = None) -> Tuple[List[Any], Any, Any, Any, Any]:
        """``(the three corners, the share of each, as a vector, the face, whether it is the
        first of a face's two, whether there is any)`` of the triangle of *mesh*, its points *at*,
        that holds the place *spot* in the map *uv* (the one told where none), or the point *near*
        of the mesh itself: on the first face that does, or the last where *last* says so (a
        constraint's), and of a face's two the first (:meth:`_holding`)."""
        given, one = self.given, self.one
        if near is None:
            spot = self.three(given["U Value"], given["V Value"], 0.0) if spot is None else spot
        holds, halves, in_first, (first, other) = self._holding(uv, spot) if near is None else self._holding(at, near, LIES)
        face = self.node("GeometryNodeInputIndex")
        faces = self.node("GeometryNodeAttributeDomainSize", mesh, component="MESH", out=2)
        # Its rank among those that hold it, counted from the end that is taken.
        rank = one("SUBTRACT", faces, face)
        rank = rank if last is None else self.where(last, one("ADD", face, 1.0), rank)
        top = self.node("GeometryNodeAttributeStatistic", mesh, None, self.where(holds, rank, 0.0), data_type="FLOAT", domain="FACE", out=4)
        chosen = one("SUBTRACT", faces, top)
        chosen = chosen if last is None else self.where(last, one("SUBTRACT", top, 1.0), chosen)
        chosen = self.node("FunctionNodeFloatToInt", chosen, rounding_mode="ROUND")
        ids = [self._sampled(mesh, self._either(in_first, a, b, "INT"), chosen, "FACE", "INT") for a, b in zip(*halves)]
        shares = self._sampled(mesh, self._either(in_first, first, other, "VECTOR"), chosen, "FACE")
        return ids, shares, chosen, self._sampled(mesh, in_first, chosen, "FACE", "BOOLEAN"), self._compared("GREATER_THAN", top, 0.5)

    def held(self) -> None:
        """The whole of :data:`HELD`: the share of each corner, and whether the triangle holds it,
        the *Place* of the map is in the triangle whose corners stand there."""
        one, (*places, spot) = self.one, self.given.values()[:4]
        ways = [self.parts(self.each("SUBTRACT", place, spot)) for place in places]
        crossed = lambda a, b: one("SUBTRACT", one("MULTIPLY", a[0], b[1]), one("MULTIPLY", a[1], b[0]))  # noqa: E731
        raw = [crossed(ways[1], ways[2]), crossed(ways[2], ways[0]), crossed(ways[0], ways[1])]
        whole = self.total(*raw)
        shares = [one("DIVIDE", part, whole) for part in raw]
        least = one("MINIMUM", one("MINIMUM", shares[0], shares[1]), shares[2])
        sized = self._compared("GREATER_THAN", one("ABSOLUTE", whole), 1e-12)
        self.give(self.three(*shares), self._both("AND", self._compared("GREATER_EQUAL", least, -self.NEAR), sized))

    # -------------------------------------------------------------- how it faces there
    def _normals(self, mesh: Any, corners: List[Any]) -> List[Any]:
        """The normal at each of *corners*: the mesh's own where one is locked, else as Maya
        weighs the faces about a point no hard edge parts, by the angle or the area of each."""
        given, one = self.given, self.one
        parted = self.node("GeometryNodeSplitEdges", mesh, self.node("FunctionNodeBooleanMath", self.node("GeometryNodeInputEdgeSmooth"), operation="NOT"))
        corner, at = self.node("GeometryNodeInputIndex"), self.node("GeometryNodeInputPosition")
        here = self._at(at, corner, "CORNER")
        before, after = (self.each("SUBTRACT", self._at(at, self.node("GeometryNodeOffsetCornerInFace", corner, k), "CORNER"), here) for k in (-1, 1))
        angle = one("ARCTAN2", self.each("LENGTH", self.each("CROSS_PRODUCT", before, after)), self.each("DOT_PRODUCT", before, after))
        face = self.node("GeometryNodeFaceOfCorner", corner)
        area = self._at(self.node("GeometryNodeInputMeshFaceArea"), face, "FACE", "FLOAT")
        flat = self._at(self.node("GeometryNodeInputNormal", out=1), face, "FACE")
        method = given["Vertex Normal Method"]
        by_angle, by_area = self._compared("EQUAL", one("MODULO", method, 2.0), 1.0), self._compared("GREATER_EQUAL", method, 2, "INT")
        weight = one("MULTIPLY", self.where(by_angle, angle, 1.0), self.where(by_area, area, 1.0))
        whole = self.node("GeometryNodeAccumulateField", self._scaled(flat, weight), self.node("GeometryNodeVertexOfCorner", corner), data_type="FLOAT_VECTOR", domain="CORNER", out=2)
        own = self.node("GeometryNodeInputNormal")
        return [
            self._either(given["Locked Normals"], self._sampled(mesh, own, held, "CORNER"), self.each("NORMALIZE", self._sampled(parted, whole, held, "CORNER")), "VECTOR")
            for held in corners
        ]

    def _run(self, points: List[Any], places: List[Any]) -> Any:
        """The way U runs over the triangle of *points*, at *places* in the map; turned back
        where the map is mirrored: it is not divided by the map's size."""
        (side, over), (far, across) = ([self.each("SUBTRACT", held[i], held[0]) for held in (points, places)] for i in (1, 2))
        return self.each("SUBTRACT", self._scaled(side, self.parts(across)[1]), self._scaled(far, self.parts(over)[1]))

    def _squared(self, way: Any, normal: Any, sized: bool = True) -> Any:
        """The *way*, less what of it runs along *normal*; one long, where it is to be *sized*."""
        way = self.each("SUBTRACT", way, self._scaled(normal, self.each("DOT_PRODUCT", way, normal)))
        return self.each("NORMALIZE", way) if sized else way

    def _facing(self, x: Any, z: Any) -> Any:
        """The turn whose X runs along *x* and whose Z runs along *z*."""
        return self.node("FunctionNodeAxesToRotation", z, x, primary_axis="Z", secondary_axis="X")

    # ------------------------------------------------------------------------- words
    def _mixed(self, rows: List[Any], shares: List[Any]) -> Any:
        """Each of *rows* by its share, added."""
        whole, *others = (self._scaled(row, share) for row, share in zip(rows, shares))
        for other in others:
            whole = self.each("ADD", whole, other)
        return whole

    def _scaled(self, way: Any, by: Any) -> Any:
        return self.each("SCALE", way, by)

    def _either(self, test: Any, yes: Any, no: Any, kind: str) -> Any:
        return self.node("GeometryNodeSwitch", test, no, yes, input_type=kind)

    def _both(self, op: str, a: Any, b: Any) -> Any:
        return self.node("FunctionNodeBooleanMath", a, b, operation=op)

    def _whole(self, op: str, a: Any, b: Any) -> Any:
        """One sum of whole numbers."""
        return self.node("FunctionNodeIntegerMath", a, b, operation=op)

    def _compared(self, op: str, a: Any, b: Any, kind: str = "FLOAT") -> Any:
        return self.node("FunctionNodeCompare", a, b, data_type=kind, operation=op)

    def _at(self, field: Any, index: Any, domain: str, kind: str = "FLOAT_VECTOR") -> Any:
        """The *field* of the part *index* of the mesh it is read on."""
        return self.node("GeometryNodeFieldAtIndex", field, index, domain=domain, data_type=kind)

    def _sampled(self, mesh: Any, field: Any, index: Any, domain: str, kind: str = "FLOAT_VECTOR") -> Any:
        """The *field* of the one part *index* of *mesh*."""
        return self.node("GeometryNodeSampleIndex", mesh, field, index, data_type=kind, domain=domain)


class _PinWiring(_RivetWiring):
    """The formula of the *UV Pin* and the *Proximity Pin* node groups (:data:`PIN`,
    :data:`CARRY`), and of the parts they are made of (:class:`_Part`), which is
    ``ptk.MaRivet``'s: Maya's ``uvPin`` and ``proximityPin`` find their place on the mesh as it
    rests, and carry it by all the corners of its face as they come to stand."""

    #: The attribute Blender keeps a mesh's points in as they are before anything bends them.
    REST = "rest_position"
    #: How near an edge of its face, as a share of it, a place is on that edge.
    EDGE = ptk.MaRivet.EDGE

    def pin(self) -> None:
        """The whole of a *UV Pin*, from the group's inputs to the frame in the mesh's own space."""
        mesh, still, at = self._meshes()
        uv = self._map()
        three, shares, face, *_rest = self._found(still, at, uv)
        around, inside, shares = self._weighed(still, three, shares, face)
        self.give(*self.part(FRAME, mesh, self._run_of(mesh, uv, self._picked(inside, around, three)), *around, *shares))

    def carry(self) -> None:
        """The whole of a *Proximity Pin*: the matrix it is given, by what becomes of the frame
        its mesh has at the place that is nearest to it as the mesh rests."""
        given = self.given
        mesh, still, at = self._meshes()
        spot = self.node("FunctionNodeTransformPoint", (0.0, 0.0, 0.0), given["Matrix"])
        near = self.node("GeometryNodeProximity", self._parted(still, at), None, spot, target_element="FACES")
        three, shares, face, first, _on = self._found(still, at, None, True, near)
        around, inside, shares = self._weighed(still, three, shares, face)
        # The first edge of the face, or of the triangle where that alone has the place, by the
        # corner Maya starts it at (``ptk.MaRivet.STARTS``).
        count, _corner = self._around()
        across = self._sampled(still, self._both("AND", self._across(at), self._compared("EQUAL", count, 4, "INT")), face, "FACE", "BOOLEAN")
        turned = self._both("AND", first, across), self._both("NOR", first, across)  # it starts at its second, at its third
        edge = [self._either(turned[0], three[k + 1], self._either(turned[1], three[(k + 2) % 3], three[k], "INT"), "INT") for k in (0, 1)]
        edge, corners = self._picked(inside, around, edge), self._picked(inside, around, three)
        uv, by_map = self._map(), self._compared("EQUAL", given["Coordinate Mode"], ptk.RigMatrix.ALONG.index("u"), "INT")
        ways = [self._either(by_map, self._run_of(held, uv, corners), self.each("SUBTRACT", *reversed(self._read(held, at, edge))), "VECTOR") for held in (still, mesh)]
        was, now = (self.part(FRAME, held, way, *around, *shares)[0] for held, way in zip((still, mesh), ways))
        carried = self.node("FunctionNodeMatrixMultiply", now, self.node("FunctionNodeInvertMatrix", was))
        self.give(self.node("FunctionNodeMatrixMultiply", carried, given["Matrix"]))

    def faces(self) -> None:
        """The whole of a *Surface Normal*: the way the mesh faces where it comes nearest to the
        *Place*, one long in its own space, as Maya's ``normalConstraint`` weighs it."""
        given = self.given
        shape = self.placed("Mesh")
        shape.transform_space = "ORIGINAL"
        mesh, at = shape.outputs["Geometry"], self.node("GeometryNodeInputPosition")
        back = self.node("FunctionNodeInvertMatrix", given["World"])
        spot = self.node("FunctionNodeTransformPoint", self.node("FunctionNodeTransformPoint", (0.0, 0.0, 0.0), given["Place"]), back)
        cut = self._cut(mesh)
        near = self.node("GeometryNodeProximity", self._parted(cut, at), None, spot, target_element="FACES")
        three, shares, *_rest = self._found(cut, at, None, None, near)
        normal = self.each("NORMALIZE", self._mixed(self._normals(mesh, self._uncut(cut, three)), self.parts(shares)))
        self.point(self.node("FunctionNodeTransformDirection", normal, self.node("FunctionNodeTransposeMatrix", back)))

    # ------------------------------------------------------------- the mesh, at rest and now
    def _meshes(self) -> Tuple[Any, Any, Any]:
        """``(the mesh as it stands, as it rests, its points)``."""
        shape = self.placed("Mesh")
        shape.transform_space = "ORIGINAL"
        mesh, at = shape.outputs["Geometry"], self.node("GeometryNodeInputPosition")
        kept = self.node("GeometryNodeInputNamedAttribute", self.REST, data_type="FLOAT_VECTOR")
        return mesh, self.node("GeometryNodeSetPosition", mesh, None, self._either(kept.node.outputs["Exists"], kept, at, "VECTOR")), at

    def _map(self) -> Any:
        return self.node("GeometryNodeInputNamedAttribute", self.given["UV Map"], data_type="FLOAT_VECTOR")

    def _parted(self, mesh: Any, at: Any) -> Any:
        """*mesh* in triangles, each face of four parted as Maya parts it (:meth:`_across`)."""
        turned = self.node("GeometryNodeInputNamedAttribute", ptk.MaSurface.SPLIT, data_type="BOOLEAN")
        across = self._both("XOR", self._across(at), turned)  # Blender's first corner is Maya's second there
        for way, those in (("Fixed", across), ("Fixed Alternate", None)):
            mesh = self.node("GeometryNodeTriangulate", mesh, those, way)
        return mesh

    def _read(self, mesh: Any, field: Any, corners: List[Any]) -> List[Any]:
        return [self._sampled(mesh, field, corner, "CORNER") for corner in corners]

    # --------------------------------------------------------------- the place, and its frame
    def _weighed(self, still: Any, three: List[Any], shares: Any, face: Any) -> Tuple[List[Any], Any, List[Any]]:
        """``(the four corners of the face, whether they all have the place, the share of each)``
        of the place the *three* have *shares* of, on the mesh as it is *still*."""
        count, around = self._around()
        four = self._sampled(still, self._compared("EQUAL", count, 4, "INT"), face, "FACE", "BOOLEAN")
        around = [self._sampled(still, corner, face, "FACE", "INT") for corner in around]
        flat = [self.total(*(self.where(self._compared("EQUAL", held, corner, "INT"), share, 0.0) for held, share in zip(three, self.parts(shares)))) for corner in around]
        flat[3] = self.where(four, flat[3], 0.0)  # of a face of three, its first corner again
        inside, weights = self._carried(self._read(still, self.node("GeometryNodeInputPosition"), around), flat)
        inside = self._both("AND", inside, four)
        return around, inside, [self.where(inside, weight, share) for weight, share in zip(weights, flat)]

    def _picked(self, inside: Any, around: List[Any], three: List[Any]) -> List[Any]:
        """The first corners of the face, *around* it, or as many of those that alone have the
        place, the *three*."""
        return [self._either(inside, corner, held, "INT") for corner, held in zip(around, three)]

    def _run_of(self, mesh: Any, uv: Any, corners: List[Any]) -> Any:
        """The way U runs in the map *uv* over three *corners* of *mesh*."""
        return self._run(self._read(mesh, self.node("GeometryNodeInputPosition"), corners), self._read(mesh, uv, corners))

    def frame(self) -> None:
        """The whole of :data:`FRAME`: the frame of the mesh at the place its four corners have
        shares of, X off it, Z along the *Way*."""
        mesh, way, *held = self.given.values()[:10]
        normal = self.each("NORMALIZE", self._mixed(self._read(mesh, self._even(), held[:4]), held[4:]))
        place = self._mixed(self._read(mesh, self.node("GeometryNodeInputPosition"), held[:4]), held[4:])
        self.give(self.node("FunctionNodeCombineTransform", place, self._facing(normal, self._squared(way, normal))))

    def lies(self) -> None:
        """The whole of :data:`LIES`: the share of each corner, and whether the triangle holds it,
        the *Place* of the mesh is in the triangle that stands there: by how far it is outside an
        edge and off the plane, by how far off the mesh's origin it is as near as Blender tells two points
        apart there (:attr:`BLUR`),
        however small the face."""
        one, each, (*points, spot) = self.one, self.each, self.given.values()[:4]
        ways = [each("SUBTRACT", points[k - 2], points[k]) for k in range(3)]
        off = each("CROSS_PRODUCT", ways[0], ways[1])
        size = each("LENGTH", off)
        off = self._scaled(off, one("DIVIDE", 1.0, size))
        from_ = [each("SUBTRACT", spot, point) for point in points]
        spans = [each("DOT_PRODUCT", each("CROSS_PRODUCT", ways[k - 2], from_[k - 2]), off) for k in range(3)]
        inside = [one("DIVIDE", span, each("LENGTH", ways[k - 2])) for k, span in enumerate(spans)]
        least = one("MINIMUM", one("MINIMUM", inside[0], inside[1]), inside[2])
        above = one("ABSOLUTE", each("DOT_PRODUCT", from_[0], off))
        blur = one("MULTIPLY", one("ADD", each("LENGTH", spot), each("LENGTH", from_[0])), self.BLUR)
        held = self._both("AND", self._compared("GREATER_EQUAL", least, one("MULTIPLY", blur, -1.0)), self._compared("LESS_EQUAL", above, blur))
        self.give(self.three(*(one("DIVIDE", span, size) for span in spans)), self._both("AND", held, self._compared("GREATER_THAN", size, 0.0)))

    def _carried(self, points: List[Any], flat: List[Any]) -> Tuple[Any, List[Any]]:
        """``(whether the place is inside a face that turns inward at no corner, how much each
        of its four corners at *points* has of it)``, the place being where the *flat* shares
        of them say: by the cotangents at a corner between the place and the corners beside
        it, over how far off it is squared."""
        one, each = self.one, self.each
        place = self._mixed(points, flat)
        off = each("CROSS_PRODUCT", each("SUBTRACT", points[2], points[0]), each("SUBTRACT", points[3], points[1]))
        weights, turns = zip(*(self.part(WEIGHT, place, off, points[at], points[(at + 1) % 4], points[at - 1]) for at in range(4)))
        near = [one("MAXIMUM", flat[at], flat[(at + 1) % 4]) for at in range(4)]
        least = lambda held: one("MINIMUM", one("MINIMUM", held[0], held[1]), one("MINIMUM", held[2], held[3]))  # noqa: E731
        inside = self._both("AND", self._compared("GREATER_EQUAL", least(turns), 0.0), self._compared("GREATER_EQUAL", least(near), self.EDGE))
        whole = self.total(*weights)
        return inside, [one("DIVIDE", weight, whole) for weight in weights]

    def weight(self) -> None:
        """The whole of :data:`WEIGHT`: how much a *Corner* has of the *Place*, and which way it
        turns about *Off*, which stands off the face: inward, below none."""
        one, each, (place, off, point, *beside) = self.one, self.each, self.given.values()[:5]
        way = each("SUBTRACT", place, point)
        edges = [each("SUBTRACT", other, point) for other in beside]
        apart = [one("DIVIDE", each("DOT_PRODUCT", edge, way), each("LENGTH", each("CROSS_PRODUCT", edge, way))) for edge in edges]
        self.give(one("DIVIDE", self.total(*apart), each("DOT_PRODUCT", way, way)), each("DOT_PRODUCT", each("CROSS_PRODUCT", *edges), off))

    def _even(self) -> Any:
        """The normal at each corner: the mean of the faces about its point, hard edge or none,
        each counted once."""
        corner = self.node("GeometryNodeInputIndex")
        flat = self._at(self.node("GeometryNodeInputNormal", out=1), self.node("GeometryNodeFaceOfCorner", corner), "FACE")
        whole = self.node("GeometryNodeAccumulateField", flat, self.node("GeometryNodeVertexOfCorner", corner), data_type="FLOAT_VECTOR", domain="CORNER", out=2)
        return self.each("NORMALIZE", whole)


class _Part(NodeGroup):
    """A part of the node groups here, out of sight as Blender hides what a point leads."""

    WIRING = _PinWiring

    def __init__(self, name: str, takes: Dict[str, str], wire: Callable[[Any], None], gives: Dict[str, str]) -> None:
        inputs, outputs = ([(name, f"NodeSocket{kind}") for name, kind in held.items()] for held in (takes, gives))
        super().__init__(f".{name}", [(*row, None) for row in inputs], wire, mesh=False, gives=outputs)


_TRIANGLE = {"Corner 1": "Vector", "Corner 2": "Vector", "Corner 3": "Vector", "Place": "Vector"}
ACROSS = _Part("Split Across", {"Position": "Vector", "Quad Split": "Int"}, _RivetWiring.across, {"Across": "Bool"})
HELD = _Part("Held in Map", _TRIANGLE, _RivetWiring.held, {"Shares": "Vector", "Held": "Bool"})
CORNERED = _Part(
    "Face Corners",
    {"Mesh": "Geometry", "Face": "Int", "UV Map": "String", "Place": "Vector", **{f"Corner {k}": "Int" for k in range(1, 4)}, "Vertex Normal Method": "Int", "Locked Normals": "Bool"},
    _RivetWiring.cornered,
    {**{f"Corner {k}": "Int" for k in range(1, 4)}, "Shares": "Vector", "Held": "Bool"},
)
LIES = _Part("Held on Mesh", _TRIANGLE, _PinWiring.lies, {"Shares": "Vector", "Held": "Bool"})
WEIGHT = _Part("Corner Weight", {"Place": "Vector", "Off": "Vector", "Corner": "Vector", "Next": "Vector", "Last": "Vector"}, _PinWiring.weight, {"Weight": "Float", "Turn": "Float"})
FRAME = _Part(
    "Pin Frame",
    {"Mesh": "Geometry", "Way": "Vector", **{f"Corner {k}": "Int" for k in range(1, 5)}, **{f"Share {k}": "Float" for k in range(1, 5)}},
    _PinWiring.frame,
    {"Matrix": "Matrix"},
)


#: How Maya reads the faces of a mesh, by a record's word for each: the input a group here takes
#: it by, that one's kind, and what it is where the record has none.
FACES = {
    "split": ("Quad Split", "NodeSocketInt", ptk.RigGraph.RIVET_MESH["split"]),
    "normals": ("Vertex Normal Method", "NodeSocketInt", ptk.RigGraph.RIVET_MESH["normals"]),
    "locked": ("Locked Normals", "NodeSocketBool", False),
}


#: The numbers that play of each place a rivet has, by a record's word for each: the input of a
#: *Rivet* that takes it, what it is where the record has none, and what a plug of its own is called.
DIALS = {"u": ("U Value", 0.0, "parameterU"), "v": ("V Value", 0.0, "parameterV"), "weight": ("Weight", 1.0, "weight")}


class _Pin(NodeGroup):
    """The *UV Pin* node group: the frame its mesh carries at a place of its map, X off it and
    Z the way U runs, in the mesh's own space."""

    WIRING = _PinWiring
    INPUTS = (
        ("Mesh", "NodeSocketObject", None),
        ("U Value", "NodeSocketFloat", 0.5),
        ("V Value", "NodeSocketFloat", 0.5),
        ("UV Map", "NodeSocketString", "map1"),
        FACES["split"],
    )

    def __init__(self) -> None:
        super().__init__("UV Pin", self.INPUTS, _PinWiring.pin, mesh=False, gives=(("Matrix", "NodeSocketMatrix"),))


PIN = _Pin()


class _Carry(NodeGroup):
    """The *Proximity Pin* node group: a matrix, in the own space of its mesh as that rests, as
    the mesh takes it along."""

    WIRING = _PinWiring
    INPUTS = (
        ("Matrix", "NodeSocketMatrix", None),
        ("Mesh", "NodeSocketObject", None),
        ("Coordinate Mode", "NodeSocketInt", 0),
        ("UV Map", "NodeSocketString", "map1"),
        FACES["split"],
    )

    def __init__(self) -> None:
        super().__init__("Proximity Pin", self.INPUTS, _PinWiring.carry, mesh=False, gives=PIN.gives)


CARRY = _Carry()


#: The way each shape points an aim that goes by it (``_AimSpace``), after the ways of those before.
SURFACE_NORMAL = WayGroup(
    "Surface Normal",
    _PinWiring,
    _PinWiring.faces,
    "Mesh",
    *FACES.values(),
)


class _Rivet(PlacingGroup):
    """The *Rivet* node group, its inputs named as Maya names them. A constraint on several meshes
    is a row of them, each going on from the one before: how it is held off, and where it rests,
    the last says."""

    WIRING, STANDS = _RivetWiring, _RivetWiring.STANDS
    #: The attribute whose last number says whether it rests.
    RESTS = _RivetWiring.SUMS[3]
    INPUTS = (
        ("Mesh", "NodeSocketObject", None),
        ("U Value", "NodeSocketFloat", 0.5),
        ("V Value", "NodeSocketFloat", 0.5),
        ("UV Map", "NodeSocketString", "map1"),
        ("Weight", "NodeSocketFloat", 1.0),
        ("Constraint", "NodeSocketBool", False),
        ("Flip Direction", "NodeSocketBool", False),
        ("Offset Translate", "NodeSocketVector", (0.0, 0.0, 0.0)),
        ("Offset Rotate", "NodeSocketRotation", (0.0, 0.0, 0.0)),
        ("Rest Translate", "NodeSocketVector", (0.0, 0.0, 0.0)),
        ("Rest Rotate", "NodeSocketRotation", (0.0, 0.0, 0.0)),
        *FACES.values(),
    )

    def __init__(self) -> None:
        super().__init__("Rivet", self.INPUTS, _RivetWiring.rivet)


RIVET = _Rivet()


class _RigGraphRivetsInternal(_RigGraphPathsInternal):
    """The builder's half of a ``transform/rivet`` record."""

    def _build_rivet(self, record: Any, params: Dict[str, Any]) -> None:
        """The record's target rides a *Rivet* group (:data:`RIVET`), each value of the record
        an input there (:meth:`_ride_group`), worked out in what it hangs in as Maya does: its
        offset counts along that, and an uneven size or a mirror there turns it. One group a mesh; on
        a NURBS surface, a *Surface Rivet*, which has no map and rides one alone."""
        from mathutils import Vector

        if "blend" in params or params.get("skip"):
            self._ride_in_part(record, self._build_rivet)
            return
        offset, rests = params.get("offset") or {}, self._stated_world(self._stated_frame(params.get("rest") or {}))
        said = {
            "Constraint": params.get("kind") == "constraint", "Flip Direction": bool(params.get("flip")),
            "Offset Translate": tuple(self._g().to_3x3() @ Vector(offset.get("translate") or (0.0, 0.0, 0.0))),
            "Offset Rotate": tuple(math.radians(float(v)) for v in offset.get("rotate") or (0.0, 0.0, 0.0)),
            "Rest Translate": tuple(rests.translation), "Rest Rotate": tuple(rests.to_euler()),
        }  # fmt: skip
        rows, own = [], bool(params.get("own"))
        dials = lambda on: {name: (on.get(word, usual), 1.0) for word, (name, usual, _own) in DIALS.items()}  # noqa: E731
        for on in (source for source in record.sources if source.get("role") == "surface"):
            mesh = self._object(on["id"])
            if NurbsCage.of(mesh) is not None:
                kept = {name: value for name, value in said.items() if name in SURFACE_RIVET.taken}
                if len(record.sources) > 1 or said["Constraint"]:
                    raise ptk.RigRefusal("what rides a NURBS surface rides it alone, as a follicle does")
                given = {name: value for name, value in dials(on).items() if name in SURFACE_RIVET.taken}
                self._ride_group(record, SURFACE_RIVET, "rotate" in (record.target.get("channels") or ()), {"Surface": mesh, **kept}, given, own=own, within=not own)
                return
            maps = [layer.name for layer in mesh.data.uv_layers] if mesh is not None and mesh.type == "MESH" else None
            if maps is None:
                raise ptk.RigRefusal("a rivet needs an imported target and its mesh")
            named = on.get("map") or next(iter(maps), "")
            if named not in maps:
                raise ptk.RigRefusal(f"{mesh.name} has no UV map {named!r}")
            faces = {name: type(usual)(on.get(word, usual)) for word, (name, _kind, usual) in FACES.items()}
            rows.append(({"Mesh": mesh, "UV Map": named, **said, **faces}, dials(on)))
        if not rows:
            raise ptk.RigRefusal("a rivet needs a mesh to ride")
        first, *more = rows
        self._ride_group(record, RIVET, "rotate" in (record.target.get("channels") or ()), *first, own=own, within=not own, more=more)
        if "angles" in (params.get("rest") or {}):  # as a person set them, whether or not anything reads its turn
            self._hosts[record.id][self.RESTS] = self._rest_angles(record, self._turn_ends(record.target["id"]))


class _RigGraphRivetReading(_RigGraphPathReading):
    """The reader's half: what rides a mesh at a place of its map, or a NURBS surface at one of its
    own, as one ``transform/rivet``."""

    PLACING = (*_RigGraphPathReading.PLACING, RIVET, SURFACE_RIVET)

    @staticmethod
    def rivets(con: Any) -> List[Any]:
        """The modifiers whose groups have what the constraint *con* moves ride something, in the
        order each goes on from the one before; none where none does."""
        return RIVET.row(con) or SURFACE_RIVET.row(con)[-1:]

    @staticmethod
    def _ridden_by(held: Mapping[str, Any]) -> Any:
        """What the group whose inputs are *held* rides: a mesh with the map it names, or the cage of
        a NURBS surface; ``None`` where it is on neither."""
        if "Surface" in held:
            return held["Surface"] if NurbsCage.of(held["Surface"]) is not None else None
        mesh = held["Mesh"]
        return mesh if mesh is not None and mesh.type == "MESH" and held["UV Map"] in mesh.data.uv_layers else None

    @staticmethod
    def pinned(mesh: Any) -> bool:
        """Whether a pin of the scene finds its place on the object *mesh*, which keeps its
        points as they rest for that (``_RigGraphMatricesInternal._ridden``): the pin's to say,
        no setting a person gave."""
        import bpy

        nodes = (node for tree in bpy.data.node_groups if tree.bl_idname == "GeometryNodeTree" for node in tree.nodes)
        return any(pin.is_node(node) and node.inputs["Mesh"].default_value == mesh for node in nodes for pin in (PIN, CARRY))

    def _read_rivet(self, owner_id: str, con: Any, provenance: List[str], named: str, turns: bool, mixed: Mapping[str, Any]) -> None:
        """One ``transform/rivet``: what the groups (:meth:`rivets`) by which the constraint *con* holds
        a helper do for the node *owner_id*, as its inputs say it: only what is set, and how it is
        *mixed* with what the node holds of its own (``RigGraph.MIXING``)."""
        from mathutils import Euler, Matrix, Vector

        works, host = self.rivets(con), con.target
        rows, off = [NodeInputs(modifier) for modifier in works], [NodeInputs(modifier) for modifier in host.modifiers if RIVET.worn(modifier) and modifier not in works]
        said = rows[-1]
        follicle = not said.get("Constraint")
        rows, off = (rows[-1:], []) if follicle else (rows, [held for held in off if self._ridden_by(held) is not None])  # it is on the one mesh, whatever goes before
        why = "is on no UV map of a mesh and no NURBS surface" if None in map(self._ridden_by, rows) else ""
        why = why or next(filter(None, map(RIVET.half_seen, works)), "")
        if why:
            self.notices.append(f"The rivet of {self._label(con.id_data)} {why}: what it moves is keyed.")
            self._opaque(con.type, f"{self._label(con.id_data)}.{con.name}", [owner_id], provenance[1:])
            return
        own, sources = f"{owner_id}/{self._spelled(named or con.name)}", []
        unsaid = {"weight": 1.0, "map": "", **{word: usual for word, (_name, _kind, usual) in FACES.items()}}
        # One switched off is a target of no weight, past the others: off its map it would end the row.
        for at, held in enumerate([*rows, *off]):
            shape = self._ridden_by(held)
            source = {"id": self._anchor_id(shape, ""), "role": "surface"}
            source.update({word: self._number_at(host, held.path(name), held[name], f"{own}.{dial}{at or ''}") for word, (name, _usual, dial) in DIALS.items() if word != "weight" or not follicle})
            if at >= len(rows):
                if isinstance(source["weight"], dict):
                    self.notices.append(f"The rivet of {self._label(con.id_data)} on {shape.name} is hidden in the view and in a render: it is a target of no weight in Maya, and what plays its Weight stays behind.")
                source["weight"] = 0.0
            if "UV Map" in held:
                source["map"] = held["UV Map"] if held["UV Map"] != shape.data.uv_layers[0].name else ""
                source.update({word: type(usual)(held[name]) for word, (name, _kind, usual) in FACES.items()})
            sources.append({word: value for word, value in source.items() if word not in unsaid or value != unsaid[word]})
        gives_own = con.owner_space == "CUSTOM" and con.space_object not in (None, host)
        frame = self._stands_in(con.space_object if gives_own else host)  # what it is worked out in, in what the node hangs in
        offset = {"translate": self._rounded(frame.to_3x3() @ Vector(said["Offset Translate"])), "rotate": self._rounded(map(math.degrees, said["Offset Rotate"]))}
        rest = {} if follicle else {**self._stated(frame @ Matrix.LocRotScale(Vector(said["Rest Translate"]), Euler(said["Rest Rotate"]), None)), **self._rest_spelled(host)}
        params: Dict[str, Any] = {"kind": ptk.RigGraph.RIVETS[not follicle], **mixed}
        more = {
            "flip": bool(said["Flip Direction"]), "own": gives_own,
            "offset": {what: numbers for what, numbers in offset.items() if any(numbers)},
            "rest": {what: numbers for what, numbers in rest.items() if turns or what == "translate"},
        }  # fmt: skip
        params.update({name: value for name, value in more.items() if value})
        target = {"id": owner_id, "channels": ["translate", "rotate"] if turns else ["translate"]}
        made = self._emit("transform", "rivet", target, sources, params, provenance)
        if named:
            made["name"] = named
