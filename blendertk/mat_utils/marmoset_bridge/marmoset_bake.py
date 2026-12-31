# !/usr/bin/python
# coding=utf-8
"""Blender's half of the Marmoset bake: :class:`MarmosetBake`, the tool the bake script names
(``# Tool: bake`` in ``templates/bake.py``, by its name in ``MarmosetBridge.TOOLS``).

What a bake sends and what becomes of its maps is ``MapBakeTool``'s (pythontk), shared with
mayatk; :class:`BlenderMapBakeHost` answers for the open file. ``import bpy`` is deferred.
"""

from __future__ import annotations

from typing import Any, ClassVar, Dict, List, Optional, Tuple

from pythontk.core_utils.engines.textures.map_bake import MapBakeHost, MapBakeTool

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.handoff_export import BlenderExportMixin
from blendertk.mat_utils.bake_sets import BakeSourceSet


class BlenderMapBakeHost(object):
    """What a map bake asks of the open .blend (``MapBakeHost``); an object is an ``Object``."""

    SOURCES = "mesh(es)"
    KEEP = "copy them beside the .blend and re-point the image nodes"
    REMAP = "blendertk TextureTransfer"

    #: The folder of the project's texture folder the maps go to, mayatk's
    #: ``sourceimages/baked``: one for both apps. Never the texture folder itself: a bake's
    #: map for material ``M`` has the name of the source map it was baked from.
    TEXTURE_SUBDIR = "baked"

    source_path = staticmethod(BakeSourceSet.companion_path)

    def split(self, objects, params, log) -> Tuple[List[Any], List[Any]]:
        """The sources are the meshes of the file's :class:`BakeSourceSet`, selected or not,
        and the targets the rest of what is sent.

        What is sent is the scope's closure, as the bridge sends it: a group holding the set
        gives its other meshes as targets. An ancestor of a source stays with them, unlike
        Maya's: an export here writes just the objects it is handed, so the parent brings no
        source along, and without it the targets under it would lose their place.
        """
        objects = BlenderExportMixin.scope_closure(objects, params)
        members = BakeSourceSet.members()
        if not members:
            return list(objects), []
        claimed = {node.name for member in members for node in [member, *member.children_recursive]}
        targets = [obj for obj in objects if obj.name not in claimed]
        sources = BakeSourceSet.meshes()
        if not sources:
            log.warning(
                "The Bake Source set holds no mesh; pairing falls back to the Source/Target Suffix convention."
            )
        elif not self._meshes(targets):  # parents alone are nothing to bake onto
            targets = []
        return targets, sources

    def exporting(self, sources):
        """A source is mostly hidden while its target is worked on, and an export drops what
        it cannot select."""
        return CoreUtils.visible_override(sources)

    def meshes(self, objects) -> List[Tuple[Any, List[str]]]:
        """Those among *objects*, which the export writes as they are given: a hidden child it
        leaves out is not walked to."""
        return [(mesh, [mesh.name, *self._parents(mesh)]) for mesh in self._meshes(objects)]

    def worn(self, objects) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for mesh in self._meshes(objects):
            for name in dict.fromkeys(slot.material.name for slot in mesh.material_slots if slot.material):
                out.setdefault(name, []).append(mesh.name)
        return out

    def standoffs(self, sources, targets) -> Tuple[Dict[str, float], Optional[float]]:
        # Through the root at call time: Components (edit_utils) ranks above mat_utils.
        import blendertk as btk

        targets = self._meshes(targets)
        return dict(btk.Components.get_standoff_distances(sources, targets)), self._diagonal(targets)

    def texture_dir(self) -> str:
        """``<file project>/sourceimages/baked``: the maps are textures the .blend's materials
        read, and no part of the hand-off."""
        from blendertk.node_utils.data_nodes import DataNodes

        return DataNodes.scene_source_images_dir(self.TEXTURE_SUBDIR).replace("\\", "/")

    def wearers(self, names) -> List[Any]:
        import bpy

        return [bpy.data.objects[name] for name in names if name in bpy.data.objects]

    def dress(self, material, name, maps, wearers, packing, log) -> Optional[str]:
        """A Principled network, in each slot that held *material*, so a mesh of several
        materials gets each set back on the faces it came from; a mesh with no such slot left
        wears it whole. The earlier bake's goes once nothing wears it: a bake of some of the
        meshes leaves it on the others."""
        import bpy

        from blendertk.mat_utils._mat_utils import MatUtils
        from blendertk.mat_utils.game_shader import GameShader

        previous = bpy.data.materials.get(name)
        if previous is not None and previous.library is not None:
            previous = None  # a linked material is its library's
        log.info(f"Building '{name}' from {len(maps)} baked map(s) ...")
        builder = GameShader()
        builder.logger.setLevel("WARNING")  # keep the panel log tight
        made = builder.create_network(maps, name=name, normal_type="OpenGL", ambient_occlusion=True, **packing)
        if isinstance(made, (list, tuple)):  # a batch answers with a list
            made = made[0] if made else None
        if made is None:
            log.error(f"Material build failed for '{material}'.")
            return None

        swapped = 0
        for mesh in wearers:
            slots = [slot for slot in mesh.material_slots if slot.material and slot.material.name == material]
            for slot in slots:
                slot.material = made
            if not slots:
                MatUtils.assign_mat([mesh], made)
            swapped += len(slots) or 1

        if previous is not None and previous != made:
            if previous.users:
                log.warning(
                    f"The previous bake's '{previous.name}' is still worn by "
                    f"{previous.users} other user(s), so it stays; the "
                    f"rebuild is '{made.name}'."
                )
            else:
                bpy.data.materials.remove(previous)
                made.name = name  # the freed name, reclaimed
                log.info(f"Replaced the previous bake's '{name}' (re-bakes overwrite rather than accumulate).")
        log.info(f"Assigned '{made.name}' to {len(wearers)} mesh(es), {swapped} slot(s) (was '{material}').")
        return made.name

    @staticmethod
    def _meshes(objects) -> List[Any]:
        return [obj for obj in objects if obj.type == "MESH"]

    @staticmethod
    def _parents(obj) -> List[str]:
        """The names of *obj*'s parents, up to the root."""
        names: List[str] = []
        while obj.parent is not None:
            obj = obj.parent
            names.append(obj.name)
        return names

    @staticmethod
    def _diagonal(objects) -> Optional[float]:
        """The diagonal of the world box around *objects*, ``None`` where they have none.

        Of the evaluated meshes, as the distances are: the other app measures the target the
        file carried, modifiers and all, and a box of the base mesh would put the two out of
        scale.
        """
        from mathutils import Vector

        # the window layer's depsgraph: windowless, the context's is the scene default
        # layer's, which never evaluates a collection excluded there
        depsgraph = CoreUtils._evaluated_depsgraph()
        corners = []
        for obj in objects:
            obj = obj.evaluated_get(depsgraph)
            corners.extend(obj.matrix_world @ Vector(corner) for corner in getattr(obj, "bound_box", ()) or ())
        if not corners:
            return None
        return sum((max(axis) - min(axis)) ** 2 for axis in zip(*corners)) ** 0.5


class MarmosetBake(MapBakeTool):
    """The Marmoset bake on Blender's side, a :class:`pythontk.ScriptTool`."""

    HOST: ClassVar[MapBakeHost] = BlenderMapBakeHost()
    APP = "Toolbag"
