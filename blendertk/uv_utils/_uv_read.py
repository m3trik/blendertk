# !/usr/bin/python
# coding=utf-8
"""How this package reads a mesh's UV layout as triangles: one reading, for every part that needs it."""

from contextlib import contextmanager

import numpy as np
import pythontk as ptk


class _UvReadInternal:
    """Reads the UVs of one mesh off its data, modifiers not counted."""

    @staticmethod
    @contextmanager
    def layer(obj, uv_set=None):
        """``(mesh data, UV layer)`` of *obj*, to read while the block runs. The mesh is ``None`` where
        there is none or it has no face, the layer where the mesh has none named *uv_set* (none
        active, when omitted).

        A mesh in Edit Mode holds no UV data in its layers (measured, Blender 5.1: a layer's data has
        length 0): the edit is written back, and a copy, which is not being edited, is read."""
        mesh = getattr(obj, "data", None)
        layers = getattr(mesh, "uv_layers", None)
        if layers is None:  # no mesh
            yield None, None
            return
        scratch = None
        if getattr(mesh, "is_editmode", False):
            import bpy

            obj.update_from_editmode()
            uv_set = uv_set or (layers.active.name if layers.active else None)  # a copy's may be another
            mesh = scratch = mesh.copy()
            layers = mesh.uv_layers
        try:
            mesh.calc_loop_triangles()
            layer = layers.get(uv_set) if uv_set else layers.active
            yield (mesh, layer) if len(mesh.loop_triangles) else (None, None)
        finally:
            if scratch is not None:
                bpy.data.meshes.remove(scratch)

    @staticmethod
    def _held(items, name: str, width: int, dtype) -> np.ndarray:
        """One value of each of *items*, *width* numbers wide. *dtype* is the property's own: another
        makes Blender convert each number (measured: 3 to 4 times slower)."""
        values = np.empty(len(items) * width, dtype=dtype)
        items.foreach_get(name, values)
        return values.reshape(-1, width) if width > 1 else values

    @classmethod
    def corners(cls, mesh) -> np.ndarray:
        """The loops of the triangles Blender draws *mesh* with, ``(n, 3)``: by loop and not by vertex,
        so a seam keeps each side's UVs."""
        return cls._held(mesh.loop_triangles, "loops", 3, np.int32)

    @classmethod
    def faces(cls, mesh) -> np.ndarray:
        """The polygon each triangle is of, ``(n,)``."""
        return cls._held(mesh.loop_triangles, "polygon_index", 1, np.int32)

    @classmethod
    def vertices(cls, mesh) -> np.ndarray:
        """The vertex of each loop."""
        return cls._held(mesh.loops, "vertex_index", 1, np.int32)

    @classmethod
    def uvs(cls, layer) -> np.ndarray:
        """The UV of each loop, ``(loops, 2)``."""
        return cls._held(layer.data, "uv", 2, np.float32).astype(float)

    @classmethod
    def points(cls, obj, mesh) -> np.ndarray:
        """The vertices in the world, ``(n, 3)``, by *obj*'s own ``matrix_world``."""
        world = np.array(obj.matrix_world, dtype=float)
        return cls._held(mesh.vertices, "co", 3, np.float32).astype(float) @ world[:3, :3].T + world[:3, 3]

    @classmethod
    def check(cls, objects, uv_set=None):
        """The layouts of *objects* as one ``ptk.UvCheck``, each where its ``matrix_world`` says; its
        faces numbered on from one mesh to the next. ``None`` where none of them has the layer; the
        faces of one that has not are there with no UVs."""
        uvs, points, faces, vertices, count, found = [], [], [], [], 0, False
        for obj in objects:
            with cls.layer(obj, uv_set) as (mesh, layer):
                if mesh is None:
                    continue
                corners = cls.corners(mesh)
                found = found or layer is not None
                uvs.append(np.full((len(corners), 3, 2), np.nan) if layer is None else cls.uvs(layer)[corners])
                vertices.append(cls.vertices(mesh)[corners])
                points.append(cls.points(obj, mesh)[vertices[-1]])
                faces.append(cls.faces(mesh) + count)
                count += len(mesh.polygons)
        return ptk.UvCheck(*(np.concatenate(rows) for rows in (uvs, points, faces, vertices))) if found else None
