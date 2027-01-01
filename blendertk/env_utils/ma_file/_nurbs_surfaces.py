# !/usr/bin/python
# coding=utf-8
"""NURBS surfaces as a ``.ma`` states them, both ways (``ptk.MaNurbsSurface``).

One lands as one of two things, which the file alone tells (``ptk.MaNurbsSurface.caged``), and
either goes home as the ``nurbsSurface`` it was:

- One that nothing bends, keys or reads is a Surface object, Blender's own. Two switches a way say
  where its knots stand; how far they run in Maya rides its data (:attr:`Surfaces.RANGE`).
- Any other is a cage: a mesh of its points, which a skin, shape keys and every modifier bend as they
  do any mesh, drawn by the *NURBS Surface* node group (``NurbsCage``). Blender's own has no weights,
  no modifiers that see its points, and no knots but those few.

A surface of Blender's own that something bends goes home as the mesh it draws, as ever.
"""

from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils.deformation import Deformation
from blendertk.env_utils.ma_file._curves import Curves, Line
from blendertk.env_utils.ma_file._point_keys import PointKeys
from blendertk.node_utils._nurbs_surface import KNOTS, WEIGHT, NurbsCage
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._rig_utils import RigUtils


class Surfaces:
    """The NURBS surfaces of one scene: made of a file's, and told as a file's."""

    #: What the data of a Surface object holds of each of its patches: where Maya's parameters run from
    #: and to along U and along V, where that is not from 0, one a span.
    RANGE = "nurbs_range"
    #: In how many steps a span is drawn: Blender's own for a surface is 4, which shows.
    STEPS = 8

    def __init__(self) -> None:
        self._blanks: Dict[Tuple[Tuple[int, int], ...], Any] = {}  # {the points of each patch: a surface's data that has them}

    # ------------------------------------------------------------------ made: Blender's own
    def make(self, name: str, surfaces: Sequence[Tuple[ptk.MaNurbsSurface, int]], materials: Sequence[Any] = ()) -> Any:
        """The data of a Surface object called *name* that draws *surfaces*, each of them told by
        switches (``ptk.MaNurbsSurface.ways``) and in the slot beside it of *materials*."""
        nets = [surface.patch for surface, _slot in surfaces]
        data = self._blank(tuple(net.shape[:2] for net in nets)).copy()
        data.name, ranges = name, []
        data.resolution_u = data.resolution_v = self.STEPS
        for material in materials:  # first: a patch takes no slot there is none of
            data.materials.append(material)
        for patch, net, (surface, slot) in zip(data.splines, nets, surfaces):
            patch.points.foreach_set("co", net.swapaxes(0, 1).astype("f4").ravel())  # Blender counts along U first
            for letter, degree, (closed, held, stops) in zip("uv", surface.degrees, surface.ways):
                for switch, value in (("order", degree + 1), ("use_cyclic", closed), ("use_endpoint", held), ("use_bezier", stops)):
                    setattr(patch, f"{switch}_{letter}", value)
            patch.use_smooth, patch.material_index = True, slot
            ranges.append([surface.domain(way) for way in range(2)])
        told = [surface.domain(way) for surface in self.patches(data) for way in range(2)]
        if not ptk.MathUtils.is_near(np.ravel(ranges), np.ravel(told), 1e-6):
            data[self.RANGE] = np.ravel(ranges).tolist()
        return data

    def _blank(self, sizes: Tuple[Tuple[int, int], ...]) -> Any:
        """A surface's data with a patch of so many points along U and along V for each of *sizes*.
        No call makes one: each is a row of points, drawn out as a person does it."""
        import bpy

        if sizes not in self._blanks:
            data = self._blanks[sizes] = bpy.data.curves.new(".patches", "SURFACE")
            obj = bpy.data.objects.new(".patches", data)
            bpy.context.collection.objects.link(obj)
            try:
                for across, _down in sizes:
                    row = data.splines.new("NURBS")
                    row.points.add(across - 1)
                    row.points.foreach_set("select", [True] * across)
                with RigUtils._active_mode(obj, "EDIT"):
                    for turn in range(1, max(down for _across, down in sizes)):
                        for patch, (_across, down) in zip(obj.data.splines, sizes):
                            if turn == down:
                                patch.points.foreach_set("select", [False] * len(patch.points))
                        bpy.ops.curve.extrude(mode="TRANSLATION")
            finally:
                bpy.data.objects.remove(obj)
        return self._blanks[sizes]

    def clear(self) -> None:
        """Leave nothing that was made to make others of."""
        import bpy

        for data in self._blanks.values():
            bpy.data.curves.remove(data)
        self._blanks = {}

    # ------------------------------------------------------------------ made: a cage
    @staticmethod
    def tie(objects: Dict[int, Any], nodes: Any, shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Say what keys each point of each cage among *objects* (*shapes*, by ``PointKeys.tie``), by the
        number it has once it is dressed (:meth:`dress`)."""
        for uid, obj in objects.items():
            held = nodes.mesh(uid) if uid in nodes.nodes and nodes.nodes[uid].caged and uid not in nodes.shows else None
            if held is None or not held.played or obj.data.shape_keys:
                continue  # shape keys hold the points here, and no key on one is heard (``MaUnread.surfaces``)
            goes = np.arange(len(held.surface.points)) if held.goes is None else held.goes
            played = [(number, *row) for number, own in enumerate(goes[held.surface.own].tolist()) for at, *row in held.played if at == own]
            PointKeys.tie(obj, played, nodes, shapes, 0.0)

    @staticmethod
    def dress(obj: Any, surface: ptk.MaNurbsSurface) -> None:
        """Have *obj*, whose vertices are the points of *surface*, draw it, once all that bends it is
        on it. Those of a way that comes round, which the file has twice, are here once from now on,
        where that says all of them (``ptk.MaNurbsSurface.folds``)."""
        import bmesh

        mesh = obj.data
        if len(mesh.vertices) == len(surface.points) > len(surface.own):
            net = bmesh.new()
            try:
                net.from_mesh(mesh)
                net.verts.ensure_lookup_table()
                bmesh.ops.delete(net, geom=[net.verts[at] for at in np.setdiff1d(np.arange(len(surface.points)), surface.own).tolist()], context="VERTS")
                net.to_mesh(mesh)
            finally:
                net.free()
        NurbsCage.dress(obj, surface)

    # ------------------------------------------------------------------ told
    @staticmethod
    def bare(obj: Any) -> bool:
        """Whether *obj* is a Surface object nothing bends or keys the points of."""
        return obj.type == "SURFACE" and not obj.data.shape_keys and not any(modifier.show_viewport for modifier in obj.modifiers)

    @classmethod
    def patches(cls, data: Any) -> Optional[List[ptk.MaNurbsSurface]]:
        """The surfaces the data of a Surface object holds; ``None`` where one is none Maya has: a
        row of points alone, or one of too few for its switches."""
        out, ranges = [], data.get(cls.RANGE)
        ranges = None if ranges is None or len(ranges) != 4 * len(data.splines) else np.reshape(list(ranges), (-1, 2, 2))
        for at, patch in enumerate(data.splines):
            across, down = patch.point_count_u, patch.point_count_v
            if patch.type != "NURBS" or min(across, down) < 2:
                return None
            rows = np.empty(4 * across * down, "f4")
            patch.points.foreach_get("co", rows)
            rows = rows.reshape(down, across, 4).swapaxes(0, 1).reshape(-1, 4).astype("f8")
            degrees, cyclic, ways = [], [], []
            for way, (count, letter) in enumerate(((across, "u"), (down, "v"))):
                closed, held, stops = (getattr(patch, f"use_{switch}_{letter}") for switch in ("cyclic", "endpoint", "bezier"))
                order = getattr(patch, f"order_{letter}")
                knots = Curves.knots(Line("NURBS", np.zeros((count, 3)), closed, None, order, held, stops))
                if knots is None:
                    return None
                knots = np.array(knots[1:-1])
                low, high = knots[order - 2], knots[len(knots) - order + 1]
                start, end = (0.0, high - low) if ranges is None else ranges[at][way]
                ways.append(((knots - low) * ((end - start) / (high - low)) + start).tolist())
                degrees.append(order - 1)
                cyclic.append(closed)
            made = cls._closed(degrees, cyclic, (across, down), ways, rows[:, :3], rows[:, 3])
            out.append(made.along(0, Curves.known).along(1, Curves.known))
        return out

    @classmethod
    def caged(cls, obj: Any) -> Optional[ptk.MaNurbsSurface]:
        """The surface the vertices of *obj* are the points of (``NurbsCage``), each where it is
        before anything bends it; ``None`` where they are none's."""
        shape = None if NurbsCage.of(obj) is None else NurbsCage.shape(obj)
        if shape is None:
            return None
        degrees, cyclic, counts, knots, weights = shape
        points = np.empty(3 * len(obj.data.vertices), "f4")
        obj.data.vertices.foreach_get("co", points)
        return cls._closed(degrees, cyclic, counts, knots, points.reshape(-1, 3).astype("f8"), weights)

    @classmethod
    def _closed(cls, degrees: Sequence[int], cyclic: Sequence[bool], counts: Sequence[int], knots: Sequence[Sequence[float]], points: Any, weights: Any) -> ptk.MaNurbsSurface:
        """The surface of *points*, *counts* of them along each way, each once, as Maya has it: the first
        of a way that comes round there again at its end, one held at both ends that end where it
        starts closed."""
        rows = np.column_stack([points, np.ones(len(points)) if weights is None else weights]).reshape(*counts, 4)
        forms = []
        for way, (degree, round_) in enumerate(zip(degrees, cyclic)):
            if round_:
                rows = rows.take(np.arange(counts[way] + degree) % counts[way], axis=way)
            held = degree == 1 or knots[way][0] == knots[way][degree - 1]
            forms.append(2 if round_ else int(held and np.allclose(rows.take(0, axis=way), rows.take(-1, axis=way), rtol=0.0, atol=1e-6)))
        rows = rows.reshape(-1, 4)
        return ptk.MaNurbsSurface(degrees, forms, knots, rows[:, :3], rows[:, 3])


class SurfaceStating:
    """What of the scene a ``.ma`` is stated of (*places*, a ``ScenePlaces``) is a NURBS surface: each
    patch of a Surface object nothing bends, and each cage, with what bends it."""

    def __init__(self, places: Any):
        self.places = places

    def drawer(self, obj: Any) -> Optional[Any]:
        """The modifier that draws the surface *obj* is the cage of; ``None`` where none does, its
        vertices are the points of none, or something shapes further what it draws."""
        found = NurbsCage.of(obj)
        if found is None or not self.places.states.whole(found) or NurbsCage.shape(obj) is None:
            return None
        after = list(obj.modifiers)[obj.modifiers.find(found.name) + 1 :]
        return None if any((m.show_viewport or m.show_render) and not self._moves_all(m) for m in after) else found

    def _moves_all(self, modifier: Any) -> bool:
        return Carried.is_effect(modifier) or self.places.moves_own(modifier)

    def stated(self, modifier: Any) -> bool:
        """Whether the file says what *modifier* draws as a surface: of a cage, each other
        modifier of which it states too."""
        obj = modifier.id_data
        if modifier.type != "NODES" or modifier != self.drawer(obj) or Deformation.absolute(obj) or PointKeys.of(obj) is None:
            return False
        return all(held == modifier or not self.places.states.on(held) or self.places.stated(held) for held in obj.modifiers)

    def own(self, obj: Any) -> Set[str]:
        """The attributes of *obj*'s mesh its surface goes by: of a cage a person has given or taken
        points, the knots it came with may be none of them."""
        if self.drawer(obj) is None:
            return set()
        degrees, cyclic, counts, *_rest = NurbsCage.shape(obj)
        return {WEIGHT, *(name for name, *way in zip(KNOTS, degrees, counts, cyclic) if NurbsCage.said(obj.data, name, *way) is not None)}

    def look(self, obj: Any) -> Tuple[Any, ...]:
        """What of the surface *obj* is the cage of its mesh does not hold: two objects of one mesh
        draw one surface where this is one too. Empty of any other."""
        return () if self.drawer(obj) is None else NurbsCage.look(obj)

    def draw(self, node: Any, made: Any) -> bool:
        """State the surfaces *node*'s object draws, if they are Maya's, as shapes of *made*."""
        places = self.places
        obj = places._shows(node) or node.obj
        if obj.type == "SURFACE":
            shapes = self._patches(obj, made)
            worn = [patch.material_index for patch in obj.data.splines]
        elif self.drawer(obj) is None or places.meshes.shaped(obj) or places._drawn_whole(node):
            return False
        else:
            shapes, worn = [self._cage(node, obj, made)], [0]
        slots = [slot.material for slot in node.obj.material_slots] if places.materials else []
        for shape, slot in zip(shapes or (), worn):
            places._wear(made, shape, slots, np.array([min(slot, max(len(slots) - 1, 0))]))
        return shapes is not None

    def _patches(self, obj: Any, made: Any) -> Optional[List[Any]]:
        """The shapes of *made* that are the patches of the Surface object *obj*; ``None`` where
        something bends it, or Maya has one of them not."""
        places, data = self.places, obj.data
        if not Surfaces.bare(obj):
            return None
        if not places._drawn_already(data, made):
            surfaces = Surfaces.patches(data)
            if not surfaces:
                return None
            shapes = places._shapes[data] = [places._shape("nurbsSurface", made, obj) for _surface in surfaces]
            for shape, surface in zip(shapes, surfaces):
                places.parts.surface(self._centered(data, surface), shape)
            places._own(shapes[0], data, {"resolution_u": Surfaces.STEPS, "resolution_v": Surfaces.STEPS}, (Surfaces.RANGE,))
        return places._shapes[data]

    def _centered(self, data: Any, surface: ptk.MaNurbsSurface) -> ptk.MaNurbsSurface:
        surface.points = self.places.centered(data, surface.points)
        return surface

    def _cage(self, node: Any, obj: Any, made: Any) -> Any:
        """The shape of *made* that is the surface *obj* is the cage of, with what bends that."""
        places, ma, mesh = self.places, self.places.ma, obj.data
        key = places._drawn_key(obj)
        places._draws.setdefault(obj, key)
        shape = places._shapes.get(key)
        if shape is not None:
            ma.hang(shape, made)
            return shape
        arms, bends = places._arms(node), {} if node.shown or obj is not node.obj else places.bends.of(obj)
        shape = held = places._shapes[key] = places._shape("nurbsSurface", made, obj)
        if arms or bends or mesh.shape_keys and len(mesh.shape_keys.key_blocks) > 1:  # what its deformers read, and no one sees
            held = ma.make("nurbsSurface", f"{shape.name}Orig", made, 'setAttr -k off ".v"', 'setAttr ".io" yes')
        surface, center = self._centered(mesh, Surfaces.caged(obj)), places._center_of(mesh)
        rests = points = surface.points[surface.own]
        points, keyed = PointKeys.apart(places, points, (obj, points, (np.ones(3), np.zeros(3) if center is None else center)))
        surface.points = points[surface.folded]
        places.parts.surface(surface, held, shape)
        # a point of the cage by its own number: one Maya has again further round goes with it there
        PointKeys.key(places, held, held.name, [(int(surface.own[at]), *row) for at, *row in keyed], dict(zip(surface.own.tolist(), rests)))
        places._count_lost(obj)
        places._own(shape, mesh)
        if held is not shape:
            binding = [m for m in obj.modifiers if m.type == "ARMATURE" and places.states.on(m)]
            last = places._contain("What bends the points", node, places.moved_by, made, shape, held, (held, "ws"), obj, mesh, bends, arms, binding, instead=lambda *_given: (held, "ws"))
            ma.wire(*(last if last[0] is not held else (held, "l")), shape, "cr")
        return shape


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
