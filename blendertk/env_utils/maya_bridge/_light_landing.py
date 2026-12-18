# !/usr/bin/python
# coding=utf-8
"""The sender's lights and world, built here: a document's ``lights`` and ``world`` sections.

One part of what :class:`~blendertk.env_utils.maya_bridge._scene_import.MayaSceneImport` lands; its two
public names and their docstrings are that class's (``build_lights``, ``apply_world``).
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.env_utils.maya_bridge._landed_names import _LandedNames


class _LightLanding:
    """Builds each stated light on the node that arrived for it, and lights the world."""

    @classmethod
    def build(
        cls, manifest: Any, objects: Sequence[Any], nodes: Optional[Mapping[str, str]] = None
    ) -> Tuple[List[Any], List[str]]:
        """What :meth:`MayaSceneImport.build_lights` does; its docstring is there."""
        import bpy

        from blendertk.light_utils.light_statements import LightStatements

        transfer = ptk.LightTransfer
        entries, notices = transfer.read(ptk.HandoffManifest.of(manifest))
        live = []
        for obj in objects:
            try:
                obj.name
            except ReferenceError:
                continue
            live.append(obj)
        names = _LandedNames.as_named(live) if nodes is None else _LandedNames.of_paths(nodes)
        # Keyed by name, unique in a file, so a notice names the object.
        arrived = {obj.name: names.steps(obj) for obj in live if names.path(obj)}
        lights = [obj.name for obj in live if obj.type == "LIGHT"]
        if not entries and not lights:
            return [], notices
        match = transfer.match(entries, arrived, lights)
        notices += match.notices
        # One switched on for a bake may stand on a hidden node, whose place nothing works out.
        shown = [bpy.data.objects[name] for name, entry in match.pairs if not entry.get(transfer.HIDDEN)]
        if any(node.hide_viewport for node in shown):
            for node in shown:
                node.hide_viewport = node.hide_render = False
            bpy.context.view_layer.update()
        built = []
        for name, entry in match.pairs:
            node = bpy.data.objects[name]
            cls._unscale(node)
            light, said = LightStatements.build(node, entry[transfer.LIGHT])
            notices += said
            if light.type != "LIGHT":
                continue  # not built: the build said why
            if entry.get(transfer.HIDDEN):
                light.hide_viewport = light.hide_render = True
            built.append(light)
        return built, notices

    @staticmethod
    def _unscale(node) -> None:
        """Bring *node* to a world scale of one, its scale keys with it, its children kept
        where they stand: Blender scales an area light by its object, and a statement's size
        is the world's."""
        from mathutils import Matrix

        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.xform_utils.matrices import Matrices

        size = [axis.length for axis in Matrices.authored_world(node).to_3x3().col]
        if not all(size) or max(abs(v - 1.0) for v in size) <= 1e-6:
            return
        node.scale = [v / s for v, s in zip(node.scale, size)]
        for curve in AnimUtils.get_fcurves(node):
            if curve.data_path == "scale":
                for point in curve.keyframe_points:
                    for held in (point.co, point.handle_left, point.handle_right):
                        held[1] /= size[curve.array_index]
                curve.update()
        for child in node.children:
            if child.parent_type == "OBJECT":
                child.matrix_parent_inverse = Matrix.Diagonal((*size, 1.0)) @ child.matrix_parent_inverse

    @staticmethod
    def world(manifest: Any, hdri: str = "", strength: float = 1.0) -> Dict[str, str]:
        """What :meth:`MayaSceneImport.apply_world` does; its docstring is there."""
        import math

        from blendertk.light_utils._light_utils import LightUtils

        if hdri:
            return {
                "description": LightUtils.set_world_environment(
                    hdri=hdri, strength=strength
                ),
                "hdri": os.path.basename(hdri),
                "sky_dome": "",
            }
        world = ptk.HandoffManifest.of(manifest).get(ptk.HandoffManifest.WORLD)
        if not world:
            return {
                "description": LightUtils.set_world_environment(strength=strength),
                "hdri": "",
                "sky_dome": "",
            }
        x, y, z = world.get("center") or (1.0, 0.0, 0.0)
        if str(world.get("axis_up", "Z")).upper() == "Y":
            y = -z  # Y-up (x, y, z) -> Z-up (x, -z, y)
        image = world.get("hdri") or None
        description = LightUtils.set_world_environment(
            hdri=image,
            strength=float(world.get("strength", 1.0)),
            color=world.get("color"),
            rotation=-math.degrees(math.atan2(y, x)),
        )
        name = world.get("name") or "sky dome"
        return {
            "description": description,
            "hdri": "",
            "sky_dome": f"{name} ({os.path.basename(image)})" if image else name,
        }
