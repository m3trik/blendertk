# !/usr/bin/python
# coding=utf-8
"""Blender's Auto Instancer: geometrically identical meshes made linked duplicates.

What a run finds, in what order it converts it, what it leaves and what it reports are
pythontk's ``AutoInstancerBase``; :class:`BlenderAutoInstancerHost` is the scene it does
that to. An instance is an object that shares the prototype's mesh datablock.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List

import pythontk as ptk
from pythontk.core_utils.engines.instancing.auto_instancer import AutoInstancerBase

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.auto_instancer.assembly_reconstructor import (
    AssemblyReconstructor,
    BlenderAssemblyReconstructorHost,
)
from blendertk.core_utils.auto_instancer.geometry_matcher import GeometryMatcher


class BlenderAutoInstancerHost(BlenderAssemblyReconstructorHost):
    """pythontk's ``AutoInstancerHost`` over the open Blender file."""

    # ------------------------------------------------------------------ the scene
    def scope(self) -> List[Any]:
        import bpy

        return CoreUtils.selected_objects() or list(bpy.context.scene.objects)

    def editable(self, nodes: Iterable[Any]) -> List[Any]:
        nodes = list(dict.fromkeys(self.live(nodes)))
        CoreUtils._evaluate_given([nodes])  # the matrices read next are the ones set
        return [
            node
            for node in nodes
            if not (node.library or node.override_library)
        ]

    def tree(self, nodes: Iterable[Any]) -> List[Any]:
        return CoreUtils._with_children(self.live(nodes))

    def ancestors(self, node: Any) -> List[Any]:
        found = []
        while node.parent is not None:
            node = node.parent
            found.append(node)
        return found

    def triangle_count(self, node: Any) -> int:
        mesh = GeometryMatcher.HOST.mesh
        nodes = [node] if mesh(node) else node.children_recursive
        return sum(CoreUtils._mesh_face_counts(mesh(n))[0] for n in nodes)

    # ------------------------------------------------------------------ edits
    def share(self, node: Any, prototype: Any, transform: Any) -> None:
        """Have *node* use *prototype*'s datablock, in what *prototype* wears: an object
        can hold materials of its own over its mesh's."""
        own, slots = node.data, [(s.link, s.material) for s in node.material_slots]
        stood = node.matrix_basis.copy()
        beneath = node.children if transform is not None else ()  # it walks the file
        beneath = [(c, c.matrix_parent_inverse.copy()) for c in beneath]
        try:
            if transform is not None:
                place = node.matrix_world @ transform
                sized = abs(transform.to_3x3().determinant() - 1.0) > 1e-4
                if sized and any(m.type in self._SIZED for m in node.modifiers):
                    raise RuntimeError("with a modifier that goes by its size")
                if not self._can_stand(node, place):
                    raise RuntimeError("placed where it would shear")
                node.matrix_world = place
                back = transform.inverted()
                for child, inverse in beneath:
                    child.matrix_parent_inverse = back @ inverse
            node.data = prototype.data
            self._wear(node, [(None, s.material) for s in prototype.material_slots])
        except BaseException:
            node.data, node.matrix_basis = own, stood
            self._wear(node, slots)
            for child, inverse in beneath:
                child.matrix_parent_inverse = inverse
            raise

    @staticmethod
    def _wear(node: Any, slots: List[Any]) -> None:
        """Have each slot of *node* show the material *slots* has for it, by the link it
        has for it (``None``: the object's own only where the mesh has another)."""
        for slot, (link, material) in zip(node.material_slots, slots):
            if link or slot.material != material:
                slot.link = link or "OBJECT"
                slot.material = material

    def unmergeable(self, nodes: List[Any]) -> Dict[Any, str]:
        """An object of an excluded collection can share a mesh, and cannot be selected to
        be joined."""
        editable = set(self.editable(nodes))
        CoreUtils._active_view_layer().update()  # one shown a moment is listed until then
        found = {node: "linked" for node in nodes if node not in editable}
        found.update(self.ties([n for n in nodes if n in editable], parting=True))
        return found

    def combine(
        self, nodes: List[Any], by_material: bool, by_distance: bool, threshold: float
    ) -> List[Any]:
        from blendertk.edit_utils._edit_utils import EditUtils

        combined = EditUtils.combine_objects(
            nodes,
            group_by_material=by_material,
            cluster_by_distance=by_distance,
            threshold=threshold,
        )
        return [node for node in ptk.make_iterable(combined) if node is not None]

    def one_undo(self, name: str, edit: Callable[[], Any]) -> Any:
        """As the protocol says, in Object Mode: what a mesh being edited holds is not in
        its data. The mode it was in is the one it is left in."""
        CoreUtils._undo_ahead(name)  # Sculpt Mode is left before the chunk opens
        with CoreUtils._in_object_mode(), CoreUtils.undo_chunk(name):
            return edit()

    # ------------------------------------------------------------------ the view
    def reveal(self, nodes: List[Any]) -> None:
        """Nothing: an object given the shared mesh is still the one in the local view."""

    def select(self, nodes: List[Any]) -> List[Any]:
        return CoreUtils.select(self.live(nodes))


class AutoInstancer(AutoInstancerBase):
    """Convert matching meshes into linked duplicates: pythontk's ``AutoInstancerBase``
    bound to :class:`BlenderAutoInstancerHost`.

    Example:
        made, summary = AutoInstancer.run_once(return_summary=True, select=True)
        AutoInstancer(separate_combined=True).run([combined])
    """

    HOST = BlenderAutoInstancerHost()
    MATCHER = GeometryMatcher
    RECONSTRUCTOR = AssemblyReconstructor
