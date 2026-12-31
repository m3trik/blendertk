# !/usr/bin/python
# coding=utf-8
"""The auto-instancer's geometry matching over Blender meshes.

What makes two meshes, or two hierarchies of them, one is pythontk's
``GeometryMatcherBase``; :class:`BlenderGeometryMatcherHost` is what it reads of the
scene. A node is an object, a mesh its datablock.

A matrix is a ``mathutils.Matrix``, for column vectors, where the model's rows are for
row vectors: the transform that lays one mesh on another places an instance as
``matrix_world @ transform``.
"""

from __future__ import annotations

from typing import Any, Dict, Hashable, List, Optional, Sequence, Set, Tuple

import numpy as np

from pythontk.core_utils.engines.instancing.geometry_matcher import (
    GeometryMatcherBase,
)



class BlenderGeometryMatcherHost:
    """pythontk's ``GeometryMatcherHost`` over Blender's objects and mesh datablocks."""

    KEPT_APART = ("attribute", "edges", "loose", "vertex")

    @staticmethod
    def _read(items: Any, attribute: str, width: int) -> np.ndarray:
        """*attribute* of every one of *items*, ``(n, width)``, in one call."""
        values = np.empty(len(items) * width, dtype=np.float32)
        items.foreach_get(attribute, values)
        return values.astype(np.float64).reshape(-1, width)

    def kind(self, node: Any) -> Optional[Hashable]:
        """*node*'s type; an empty is a group, whatever it shows."""
        return None if node.type == "EMPTY" else node.type

    def mesh(self, node: Any) -> Any:
        mesh = node.data if getattr(node, "type", None) == "MESH" else None
        return mesh if mesh and len(mesh.vertices) else None

    def counts(self, mesh: Any) -> Tuple[int, int, int]:
        return len(mesh.vertices), len(mesh.edges), len(mesh.polygons)

    def points(self, mesh: Any) -> np.ndarray:
        return self._read(mesh.vertices, "co", 3)

    def world_points(self, node: Any, mesh: Any) -> np.ndarray:
        rows = self.rows(node.matrix_world)
        return self.points(mesh) @ rows[:3, :3] + rows[3, :3]

    def corner_normals(self, mesh: Any) -> Optional[np.ndarray]:
        """``corner_normals`` has the normals drawn: custom ones and sharp edges."""
        if not len(mesh.loops):
            return None
        return self._read(mesh.corner_normals, "vector", 3)

    def uv_sets(self, mesh: Any) -> List[str]:
        """The one that is rendered first, wherever it stands."""
        layers = sorted(mesh.uv_layers, key=lambda layer: not layer.active_render)
        return [layer.name for layer in layers]

    def uvs(self, mesh: Any, name: str) -> np.ndarray:
        return self._read(mesh.uv_layers[name].uv, "vector", 2)

    def materials(self, node: Any, mesh: Any) -> Set[str]:
        """The materials of *node*'s slots, which an object may hold over its mesh's."""
        return {slot.material.name for slot in node.material_slots if slot.material}

    def faces(self, mesh: Any) -> Tuple[np.ndarray, np.ndarray]:
        corners = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("loop_total", corners)
        vertices = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", vertices)
        return corners, vertices

    def face_materials(self, node: Any, mesh: Any) -> np.ndarray:
        """A face whose slot is past the last wears the last one's, as Blender draws it."""
        names = [s.material.name if s.material else "" for s in node.material_slots]
        slots = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("material_index", slots)
        return np.array(names or [""])[slots.clip(0, max(len(names) - 1, 0))]

    #: The attributes the points, faces, normals and materials are read from.
    _READ = frozenset(
        ("position", "material_index", "custom_normal", "sharp_edge", "sharp_face")
    )
    #: The modifiers that go by the numbers of the mesh they were bound or set up on.
    _BOUND = frozenset(
        ("CLOTH", "CORRECTIVE_SMOOTH", "HOOK", "LAPLACIANDEFORM", "MESH_DEFORM")
        + ("MULTIRES", "PARTICLE_SYSTEM", "SOFT_BODY", "SURFACE_DEFORM")
    )

    def carried(self, node: Any, mesh: Any) -> Dict[str, Any]:
        """A keyed mesh is no other's twin, nor is one its object's modifiers or children
        go by the numbers of."""
        held: Dict[str, Any] = {}
        shapes = mesh.shape_keys
        if mesh.animation_data or (shapes and shapes.animation_data):
            held["keys or drivers"] = mesh
        if any(modifier.type in self._BOUND for modifier in node.modifiers):
            held["bound modifiers"] = mesh
        if node in self.vertex_parents():
            held["followers"] = mesh

        if shapes:
            held["shape keys"] = (shapes.use_relative,) + tuple(
                (k.name, k.relative_key.name, k.value, k.mute, k.vertex_group)
                for k in shapes.key_blocks
            )
            for key in shapes.key_blocks:
                held[f"shape keys {key.name}"] = self._read(key.points, "co", 3)
        held.update(self._weights(node, mesh))

        used = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("edge_index", used)
        loose = np.bincount(used, minlength=len(mesh.edges)) == 0
        if loose.any():
            held["loose edges"] = self._read(mesh.edges, "vertices", 2)[loose]
        layers = set(mesh.uv_layers.keys())
        for attribute in mesh.attributes:
            name = attribute.name
            if name in self._READ or name in layers or name.startswith("."):
                continue
            values = self._values(attribute)
            if isinstance(values, tuple) or values.any():
                held[f"attribute {name}"] = values
                if attribute.domain == "EDGE":
                    held["edges"] = self._read(mesh.edges, "vertices", 2)
        if mesh.keys():
            held["custom properties"] = {
                name: getattr(value, "to_dict", getattr(value, "to_list", lambda: value))()
                for name, value in mesh.items()
            }
        return held

    @staticmethod
    def vertex_parents() -> Set[Any]:
        """The objects a child is parented to a vertex of. ``Object.children`` walks the
        whole file a call; this reads it in one, and most files have none."""
        import bpy

        types = np.empty(len(bpy.data.objects), dtype=np.int32)
        bpy.data.objects.foreach_get("parent_type", types)
        kinds = bpy.types.Object.bl_rna.properties["parent_type"].enum_items
        if not any((types == kinds[name].value).any() for name in ("VERTEX", "VERTEX_3")):
            return set()
        return {o.parent for o in bpy.data.objects if "VERTEX" in o.parent_type}

    @staticmethod
    def _weights(node: Any, mesh: Any) -> Dict[str, Any]:
        """What each vertex weighs in each of *node*'s groups that has any, and which
        those are: the mesh holds a group's number, the object its name."""
        found: Dict[int, np.ndarray] = {}
        for vertex in mesh.vertices if node.vertex_groups else ():
            for entry in vertex.groups:
                if entry.group not in found:
                    found[entry.group] = np.zeros(len(mesh.vertices))
                found[entry.group][vertex.index] = entry.weight
        if not found:
            return {}
        names = [group.name for group in node.vertex_groups]
        used = sorted(at for at in found if at < len(names))
        return {
            "vertex groups": tuple((at, names[at]) for at in used),
            "vertex weights": np.array([found[at] for at in used]),
        }

    @classmethod
    def _values(cls, attribute: Any) -> Any:
        """All that *attribute* holds: an array, or a tuple of text."""
        if not len(attribute.data):
            return ()
        rules = attribute.data[0].bl_rna.properties
        field = next(name for name in ("vector", "color", "value") if name in rules)
        if rules[field].type == "STRING":
            return tuple(item.value for item in attribute.data)
        return cls._read(attribute.data, field, max(rules[field].array_length, 1))

    def signature_points(
        self, node: Any, points: np.ndarray, any_size: bool
    ) -> Optional[np.ndarray]:
        """*points*, or none where any size may match: at a step of the signature's
        rounding a resized copy can sign apart from its twin, so there the counts alone
        sign and more pairs are compared."""
        return None if any_size else points

    def children(self, node: Any) -> Sequence[Any]:
        return node.children

    def offset(self, node: Any) -> Tuple[float, float, float]:
        return tuple(node.matrix_local.translation)

    def local_rows(self, node: Any) -> np.ndarray:
        return self.rows(node.matrix_local)

    def matrix(self, rows: Sequence[float]) -> Any:
        from mathutils import Matrix

        return Matrix(np.asarray(rows, dtype=float).reshape(4, 4).T.tolist())

    def rows(self, matrix: Any) -> np.ndarray:
        return np.array(matrix, dtype=float).T


class GeometryMatcher(GeometryMatcherBase):
    """pythontk's ``GeometryMatcherBase`` bound to :class:`BlenderGeometryMatcherHost`.

    An edit in place keeps a mesh's datablock, so what was read of it is stale: whoever
    joins, separates or transforms one calls :meth:`invalidate`.
    """

    HOST = BlenderGeometryMatcherHost()
