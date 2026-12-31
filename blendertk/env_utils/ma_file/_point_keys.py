# !/usr/bin/python
# coding=utf-8
"""The keys on a lattice's or a NURBS surface's own points, both ways: Maya's on the shape's
*controlPoints* (``ptk.MaMesh.played``), and Blender's on the points of a Lattice, or on the
vertices of the cage that stands for one (``_lattices``) or for the surface (``_nurbs_surfaces``).

Both say where a point stands along the axis they are on: Maya's come over a point it keeps, which
it writes as 0 there. Blender plays them before what else moves the points, and not at all where
shape keys hold those.
"""

import re
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils


class PointKeys:
    """What plays the points of a Lattice object, or of a cage, one by one."""

    #: ``{an object's type: (its data's points, where one stands)}``.
    WHERE = {"LATTICE": ("points", "co_deform"), "MESH": ("vertices", "co")}

    @classmethod
    def tie(cls, obj: Any, played: Iterable[Tuple[int, int, Any, str]], nodes: Any, shapes: Dict[int, List[Tuple[Any, Any]]], rests: Optional[float] = None) -> None:
        """Say what keys each point of the lattice or the surface *obj* holds the points of: *played*,
        ``(a point's number in obj, its axis, a node of the file, its plug)`` each (*shapes*, by
        :meth:`ptk.MaNodes.weighed`), over where that point *rests* (as it stands where none)."""
        points, place = cls.WHERE[obj.type]
        for at, axis, node, plug in played:
            rest = getattr(getattr(obj.data, points)[at], place)[axis] if rests is None else rests
            shapes.setdefault(nodes.weighed(node, plug), []).append(((obj.data, f"{points}[{at}].{place}", axis), (1.0, rest)))

    @classmethod
    def of(cls, obj: Any) -> Optional[Dict[Tuple[int, int], List[Any]]]:
        """``{(a point, its axis): the curves on it}`` of the points of *obj* that are keyed; ``None``
        where a driver plays one, or something else of what a Lattice bends by."""
        data = obj.data
        anim = data.animation_data
        if anim is None or data.shape_keys:
            return {}
        (points, place), found = cls.WHERE[obj.type], {}
        for curve in (*AnimUtils.get_fcurves([data]), *anim.drivers):
            hit = re.match(rf"{points}\[(\d+)\]\.{place}$", curve.data_path)
            if hit and curve.driver is None:
                found.setdefault((int(hit[1]), curve.array_index), []).append(curve)
            elif hit or obj.type == "LATTICE" and not curve.data_path.startswith("["):
                return None
        return found

    @staticmethod
    def rest(points: Any, played: Any, divisions: Any) -> Any:
        """*points*, a row each of a lattice of *divisions* in its unit cube, as they are apart from
        what is *played*: on such an axis an even one's, for Blender keeps none beside the keys."""
        out, even = np.array(points, "f8"), ptk.MaLattice.even(divisions)
        for at, axis in played:
            out[at, axis] = even[at][axis]
        return out

    @classmethod
    def reach(cls, obj: Any, rest: Any, into: Tuple[Any, Any]) -> Any:
        """How far the keys on each point of *obj* may take it from its *rest*, as :meth:`state` takes
        both: as far as their handles."""
        (times, plus), out = into, np.zeros(np.shape(rest))
        for (at, axis), curves in (cls.of(obj) or {}).items():
            ends = [end[1] for curve in curves for key in curve.keyframe_points for end in (key.handle_left, key.co, key.handle_right)]
            out[at, axis] = max((abs(end * times[axis] + plus[axis] - rest[at, axis]) for end in ends), default=0.0)
        return out

    @classmethod
    def reads(cls, obj: Any) -> Optional[Any]:
        """What reads where the keyed points of *obj* stand now, along the axis each is keyed on;
        ``None`` where none is."""
        played = sorted(cls.of(obj) or ()) if obj.type in cls.WHERE else ()
        if not played:
            return None
        points, place = cls.WHERE[obj.type]
        return lambda: np.array([getattr(getattr(obj.data, points)[at], place)[axis] for at, axis in played], "f4")

    @classmethod
    def state(cls, places: Any, shape: Any, named: str, divisions: Any, points: Any, by: Any = None) -> None:
        """State the *points* of the ``lattice`` *shape* (*named* so where it is drawn), and key
        those that are: *by*, ``(the object that holds them, where they rest, (times, plus))``,
        where the two take one of that object's into the lattice's unit cube."""
        points, keyed = cls.apart(places, points, by)
        places.ma.put(shape, "cc", *divisions, len(points), *points.ravel().tolist(), kind="lattice")
        cls.key(places, shape, named, keyed)

    @classmethod
    def apart(cls, places: Any, points: Any, by: Any) -> Tuple[Any, List[Tuple[int, int, Any, List[Any]]]]:
        """``(*points*, 0 on each axis one is keyed on, [(a point, that axis, where it stands now and at
        each frame, the curves behind that)])``, *by* as :meth:`state` takes it."""
        points, keyed = np.array(points, "f8"), []
        for at, axis, moves, curves in cls._moves(places, *by) if by else ():
            keyed.append((at, axis, points[at, axis] + moves, curves))
            points[at, axis] = 0.0
        return points, keyed

    @staticmethod
    def key(places: Any, shape: Any, named: str, keyed: Iterable[Tuple[int, int, Any, List[Any]]], rests: Any = None) -> None:
        """Key the points of *shape* that are *keyed*, as :meth:`apart` tells them: by one curve
        those that lie on each other where they rest (*rests*, a row a point) and are played alike."""
        made: Dict[Any, Tuple[int, str]] = {}
        for at, axis, values, curves in keyed:
            plug = f"controlPoints[{at}].{'xyz'[axis]}Value"
            alike = None if rests is None else (axis, np.asarray(values).tobytes(), np.asarray(rests[at]).tobytes())
            if alike in made:
                source, out = made[alike]
                places.ma.wire(places.ma.nodes[source], out, shape, plug)
                continue
            places.animate(shape, plug, f"{named}_{plug}", "", values, AnimUtils.get_key_curves(curves))
            if plug not in shape.sources:
                places.ma.put(shape, plug, float(values[0]))
            elif alike is not None:
                made[alike] = shape.sources[plug]

    @classmethod
    def _moves(cls, places: Any, obj: Any, rest: Any, into: Tuple[Any, Any]) -> Iterator[Tuple[int, int, Any, List[Any]]]:
        """``(a point, its axis, how far it goes from its rest now and at each frame, the curves
        behind that)`` of each keyed, as :meth:`state` takes them."""
        played = cls.of(obj)
        if not played:
            return
        values, (times, plus) = np.asarray(places.values["points", obj], "f8").reshape(-1, len(played)), into
        for row, (at, axis) in zip(values.T, sorted(played)):
            yield at, axis, row * times[axis] + plus[axis] - rest[at, axis], played[at, axis]


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
