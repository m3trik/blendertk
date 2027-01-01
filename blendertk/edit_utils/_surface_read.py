# !/usr/bin/python
# coding=utf-8
"""How this package reads what a mesh's surface carries: its normals, color attributes and hard edges."""

from typing import Any, Dict, Iterable, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.edit_utils.components import Components


class SurfaceRead:
    """Reads the mesh of each object as it is drawn (``Components._drawn_mesh``)."""

    #: Two faces whose normals differ by no more are in one plane (0.06 degrees).
    ONE_PLANE = 1e-3

    @staticmethod
    def rows(items: Any, name: str, wide: int = 1, kind: Any = np.float32) -> np.ndarray:
        """The value *name* of each of *items*, a row each where it is several numbers *wide*."""
        values = np.empty(len(items) * wide, dtype=kind)
        items.foreach_get(name, values)
        return values.reshape(-1, wide) if wide > 1 else values

    @classmethod
    def meshes(cls, objects: Iterable[Any]) -> "ptk.SurfaceReading":
        """The meshes of *objects* and of all beneath them, each where it stands in the world, as one: a later
        one's vertices and faces are numbered on from the one before."""
        readings, vertices, faces = [], 0, 0
        held = CoreUtils._with_children(CoreUtils.get_objects(objects))
        held = [obj for obj in held if getattr(obj, "type", None) == "MESH"]
        with Components._worked_out(held) as depsgraph:
            for obj in held:
                mesh, matrix = Components._drawn_mesh(obj, depsgraph)
                count = len(mesh.vertices), len(mesh.polygons)
                if count[1]:
                    edited = mesh.is_editmode  # which keeps its colors and marks elsewhere: a copy has them
                    try:
                        reading = cls._own(obj, obj.to_mesh() if edited else mesh).placed(matrix)
                    finally:
                        if edited:
                            obj.to_mesh_clear()
                    lines = {name: rows + vertices for name, rows in reading.lines.items()}
                    numbered = reading._replace(
                        vertices=reading.vertices + vertices, of_face=reading.of_face + faces, lines=lines
                    )
                    readings.append(numbered)
                vertices, faces = vertices + count[0], faces + count[1]
        return ptk.SurfaceReading.joined(readings)

    @classmethod
    def _own(cls, obj: Any, mesh: Any) -> "ptk.SurfaceReading":
        """*mesh*, that of *obj*, in its own space, cut to triangles as Blender draws it, by corner."""
        held, normals = cls.corners(mesh)
        corners = held.triangles
        vertices = held.vertices[corners]
        of_face = cls.rows(mesh.loop_triangles, "polygon_index", kind=np.int32).astype(np.int64)
        return ptk.SurfaceReading(
            points=held.points[vertices],
            vertices=vertices.astype(np.int64),
            of_face=of_face,
            normals=normals[corners],
            values=cls._colors(mesh, vertices, corners),
            lines={"hard": cls._hard(mesh, held)},
            materials=cls._materials(obj, mesh)[of_face],
            locked=cls._custom(mesh, corners),
        )

    @classmethod
    def _custom(cls, mesh: Any, corners: np.ndarray) -> Optional[np.ndarray]:
        """Whether the normal at each of *corners* is one of the mesh's own, not worked out from its faces;
        ``None`` where it has none."""
        held = mesh.attributes.get("custom_normal")
        if held is None:
            return None
        if held.data_type != "INT16_2D":  # given as they are, not as they lean: all of them
            return np.ones(corners.shape, dtype=bool)
        return cls.rows(held.data, "value", 2, np.int32).any(axis=1)[corners]

    @classmethod
    def _materials(cls, obj: Any, mesh: Any) -> np.ndarray:
        """The name of the material each face is drawn with, empty for none: its slot's, the object's own where
        the slot is linked to that. Past the last slot Blender draws the last."""
        worn = list(mesh.materials) or [None]
        for number, slot in enumerate(obj.material_slots[: len(worn)]):
            if slot.link == "OBJECT":
                worn[number] = slot.material
        names = np.array([material.name if material else "" for material in worn])
        return names[np.minimum(cls.rows(mesh.polygons, "material_index", kind=np.int32), len(names) - 1)]

    @classmethod
    def corners(cls, mesh: Any) -> Tuple["ptk.MeshCorners", np.ndarray]:
        """*mesh* in its own space by the corners of its faces, and the normal at each."""
        mesh.calc_loop_triangles()
        held = ptk.MeshCorners(
            points=cls.rows(mesh.vertices, "co", 3).astype(float),
            counts=cls.rows(mesh.polygons, "loop_total", kind=np.int32),
            vertices=cls.rows(mesh.loops, "vertex_index", kind=np.int32),
            triangles=cls.rows(mesh.loop_triangles, "loops", 3, np.int32),
        )
        return held, cls.rows(mesh.corner_normals, "vector", 3).astype(float)

    @classmethod
    def _colors(cls, mesh: Any, vertices: np.ndarray, corners: np.ndarray) -> Dict[str, np.ndarray]:
        """Each color attribute by corner, whether it is held by vertex or by corner, in linear light: what
        Blender blends between corners, so a cut through a ramp reads as the ramp did."""
        return {
            layer.name: cls.rows(layer.data, "color", 4)[vertices if layer.domain == "POINT" else corners]
            for layer in mesh.color_attributes
        }

    @classmethod
    def _hard(cls, mesh: Any, held: "ptk.MeshCorners") -> np.ndarray:
        """The edges drawn hard: those marked sharp, and all of a face shaded flat, but not one across which
        another such face goes on in its plane: it shows nothing, and nobody marked it. A face of no width
        lies in no plane, so it says nothing."""
        ends, edges = cls.rows(mesh.edges, "vertices", 2, np.int32), cls.rows(mesh.loops, "edge_index", kind=np.int32)
        long = np.linalg.norm(held.points[ends[:, 1]] - held.points[ends[:, 0]], axis=1)[edges]
        starts = np.cumsum(held.counts) - held.counts
        near = 2.0**-22 * np.abs(held.points).max()  # as far as two places can read apart and be one
        wide = cls.rows(mesh.polygons, "area") > near * np.maximum.reduceat(long, starts)
        flat = np.repeat(wide & ~cls.rows(mesh.polygons, "use_smooth", kind=bool), held.counts)
        faces = np.repeat(np.arange(len(starts)), held.counts)
        count = np.bincount(edges[flat], minlength=len(mesh.edges))
        order = np.argsort(edges[flat], kind="stable")
        by_edge, ways = edges[flat][order], cls.rows(mesh.polygons, "normal", 3)[faces[flat][order]]
        first = np.flatnonzero((by_edge[1:] == by_edge[:-1]) & (count[by_edge[1:]] == 2))
        plain = np.linalg.norm(ways[first] - ways[first + 1], axis=1) <= cls.ONE_PLANE
        hard = count > 0
        hard[by_edge[first[plain]]] = False
        marked = mesh.attributes.get("sharp_edge")
        if marked:
            hard |= cls.rows(marked.data, "value", kind=bool)
        return ends[hard].astype(np.int64)
