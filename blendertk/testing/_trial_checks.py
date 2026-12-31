# !/usr/bin/python
# coding=utf-8
"""What a tool can be asked to keep in a scene of Blender."""

from typing import Any, Callable, Dict, List, Sequence, Tuple

import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.edit_utils.components import Components
from blendertk.uv_utils._uv_utils import UvUtils


class BlenderTrialChecks:
    """The ``CHECKS`` of ``BlenderTrialHost``: Blender's half of ``pythontk.TrialChecks``. Each takes the objects given
    and its limits, its own when ``None``."""

    @staticmethod
    def _meshes(given: Sequence[str]) -> List[Any]:
        """The meshes among the objects *given* and all beneath them, those given first: a group is given for
        what it holds."""
        import bpy

        tops = [obj for obj in map(bpy.data.objects.get, given) if obj]
        return [obj for obj in dict.fromkeys([*tops, *CoreUtils._with_children(tops)]) if obj.type == "MESH"]

    @staticmethod
    def _surface(obj: Any) -> Tuple[Any, Any, Any]:
        """The surface of *obj* as it is drawn, in meters, for a ``ptk.ShapeCheck``: points, triangles, their faces."""
        import bpy

        CoreUtils.active_view_layer().update()
        points, triangles, faces = Components.get_world_triangles([obj])
        return points * bpy.context.scene.unit_settings.scale_length, triangles, faces

    @classmethod
    def shape(cls, given: List[str], limits: Any = None) -> Callable[[], List[str]]:
        """The surface each mesh given had, and each linked duplicate of it, where it stood in the world; and
        that of what the tool makes, which stays as made once the time is played."""
        import bpy

        data = {obj.data for obj in cls._meshes(given)}
        meshes = [obj for obj in bpy.data.objects if obj.data in data]
        held = {obj.session_uid: cls._surface(obj) for obj in meshes}
        others = {obj.session_uid for obj in bpy.data.objects} - set(held)

        def read() -> Dict[int, Any]:
            there = {obj.session_uid: obj for obj in bpy.data.objects}
            for uid, obj in there.items():
                if obj.type == "MESH" and uid not in held and uid not in others:
                    held[uid] = cls._surface(obj)
            return {uid: cls._surface(there[uid]) if uid in there else None for uid in held}

        def play() -> None:
            scene = bpy.context.scene
            go = CoreUtils.frame_player(scene)
            for frame in (scene.frame_current + 1, scene.frame_current):
                go(frame)

        return ptk.TrialChecks.shape(held, read, play, limits)

    @staticmethod
    def _uv_sets(objects: Sequence[Any]) -> Dict[str, Any]:
        """Each UV map of the meshes *objects* hold, all of them read as one layout; none of a mesh
        with no faces."""
        meshes = [obj for obj in CoreUtils._with_children(objects) if obj.type == "MESH"]
        names = {layer.name for obj in meshes for layer in obj.data.uv_layers}
        checks = {name: UvUtils.get_uv_check(meshes, name) for name in sorted(names)}
        return {name: check for name, check in checks.items() if check}

    @classmethod
    def uvs(cls, given: List[str], limits: Any = None) -> Callable[[], List[str]]:
        """The UVs each object given had, in every map."""
        import bpy

        nodes = [obj for obj in map(bpy.data.objects.get, given) if obj]
        sets = {obj.session_uid: cls._uv_sets([obj]) for obj in nodes}
        held_by = CoreUtils._with_children(nodes)
        others = {obj.session_uid for obj in bpy.data.objects} - {obj.session_uid for obj in held_by}

        def read(uid: Any) -> Dict[str, Any]:
            return cls._uv_sets(
                [o for o in bpy.data.objects if (o.session_uid == uid if uid else o.session_uid not in others)]
            )

        return ptk.TrialChecks.uvs({uid: before for uid, before in sets.items() if before}, read, "UV map", limits)

    @classmethod
    def surface(cls, given: List[str], limits: Any = None) -> Callable[[], List[str]]:
        """The normals, hard edges, color attributes and materials each object given had, with all beneath it."""
        import bpy

        CoreUtils.active_view_layer().update()
        nodes = [obj for obj in map(bpy.data.objects.get, given) if obj]
        checks = {obj.session_uid: Components.get_surface_check([obj]) for obj in nodes}
        held, whole = {uid: check for uid, check in checks.items() if check}, Components.get_surface_check(nodes)
        others = {obj.session_uid for obj in bpy.data.objects} - {o.session_uid for o in CoreUtils._with_children(nodes)}

        def left(uid: Any) -> List[Any]:
            CoreUtils.active_view_layer().update()
            now = {obj.session_uid: obj for obj in bpy.data.objects if obj.session_uid not in others}
            return [now[key] for key in ([uid] if uid else dict.fromkeys([*checks, *now])) if key in now]

        return ptk.TrialChecks.surface(held, whole, left, Components.compare_surface, limits) if held else list

    @staticmethod
    def motion(given: List[str], limits: Any = None) -> Callable[[], List[str]]:
        """How each object given moves, and all beneath it."""
        return ptk.TrialChecks.motion(AnimUtils, given, limits)

    @classmethod
    def deform(cls, given: List[str], limits: Any = None) -> Callable[[], List[str]]:
        """How the skinned meshes of the objects given deform, by their weights: no scene poses one."""
        import bpy

        meshes = cls._meshes(given)
        if not any(modifier.type == "ARMATURE" for obj in meshes for modifier in obj.modifiers):
            return list
        own = {obj.session_uid for obj in meshes}
        others = {obj.session_uid for obj in bpy.data.objects} - own

        def read(every: bool) -> List[Any]:
            return [o for o in bpy.data.objects if (o.session_uid not in others if every else o.session_uid in own)]

        return ptk.TrialChecks.deform(RigUtils.get_deform_check(meshes), read, RigUtils.compare_deform, limits)
