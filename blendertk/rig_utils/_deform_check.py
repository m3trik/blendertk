# !/usr/bin/python
# coding=utf-8
"""How skinned meshes deform, read for ``pythontk.DeformCheck``: the reader of
:meth:`blendertk.RigUtils.get_deform_check` and :meth:`~blendertk.RigUtils.compare_deform` (mayatk's module
of the same name). Nothing here is called directly.

A mesh is read as it is drawn, its weights as Blender uses them: those of the bones that deform, made to
add up to 1.
"""

import math
from contextlib import nullcontext
from typing import List, Optional, Sequence

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


class _DeformCheckInternal:
    """``_deform_readings`` and its helpers; see the module docstring."""

    @classmethod
    def _deform_readings(cls, groups: Sequence, poses) -> List["ptk.DeformReading"]:
        """The meshes of each of *groups*, all beneath them included, as they deform in the world, read as one."""
        held = [CoreUtils._with_children(CoreUtils.get_objects(group)) for group in groups]
        every = [obj for obj in dict.fromkeys(obj for objects in held for obj in objects) if obj.type == "MESH"]
        # A mesh in Edit Mode is drawn unposed, and holds no weights.
        edited = any(obj.data.is_editmode for obj in every)
        with CoreUtils._in_object_mode() if edited else nullcontext():
            read = cls._read_meshes(every, poses)
        for group, objects in zip(groups, held):
            if not read.keys() & set(objects):
                raise ValueError(f"None of these is a mesh: {group}")
        return [ptk.DeformReading.joined([read[obj] for obj in objects if obj in read]) for objects in held]

    @classmethod
    def _read_meshes(cls, every: Sequence, poses) -> dict:
        """Each of the meshes *every* that has vertices, as it deforms: ``{object: ptk.DeformReading}``."""
        layer, points, still = CoreUtils.active_view_layer(), {}, {}
        # Blender moves nothing that is hidden, and what is shown now may be hidden at a frame.
        hidden = every if poses else [obj for obj in every if not obj.visible_get(view_layer=layer)]
        player = CoreUtils.frame_player()

        def go(frame: float) -> None:
            whole = math.floor(frame)
            player(whole, float(frame) - whole)

        with CoreUtils.evaluable_override(hidden):
            # The time goes back while they are still worked out, or they keep the last frame's place.
            with CoreUtils.preserved_frame() if isinstance(poses, list) else nullcontext():
                for name in ptk.DeformCheck.through(poses, go):
                    layer.update()
                    for obj in every:
                        spots, triangles, faces = cls._drawn(obj)
                        if not len(spots):
                            continue
                        if obj not in still:  # the first pose, which the two are matched in
                            still[obj] = triangles, cls._deform_skin(obj, spots), faces
                        points.setdefault(obj, {})[name] = spots
        return {
            obj: ptk.DeformReading(triangles, points[obj], skin, faces)
            for obj, (triangles, skin, faces) in still.items()
        }

    @staticmethod
    def _drawn(obj):
        """The mesh of *obj* as it is drawn: ``CoreUtils._world_triangles`` of it."""
        evaluated = obj.evaluated_get(CoreUtils._evaluated_depsgraph())
        return CoreUtils._world_triangles(evaluated.data, np.array(evaluated.matrix_world, dtype=float))

    @staticmethod
    def _deform_skin(obj, spots: np.ndarray) -> Optional["ptk.DeformSkin"]:
        """What the armature that deforms *obj* holds it with, its vertices drawn at *spots*; ``None`` for none."""
        skin = next((m for m in obj.modifiers if m.type == "ARMATURE" and m.object and m.show_viewport), None)
        if skin is None or not skin.use_vertex_groups:
            return None
        depsgraph = CoreUtils._evaluated_depsgraph()
        groups = {group.name: group.index for group in obj.vertex_groups}
        bones = [bone for bone in skin.object.data.bones if bone.use_deform and bone.name in groups]
        place = {groups[bone.name]: i for i, bone in enumerate(bones)}
        rows = [
            (vertex.index, place[held.group], held.weight)
            for vertex in obj.evaluated_get(depsgraph).data.vertices
            for held in vertex.groups
            if held.group in place and held.weight > 0
        ]
        vertices, which, weights = (np.array(row) for row in zip(*rows)) if rows else (np.zeros(0, int),) * 3
        total = np.bincount(vertices, weights, len(spots))
        counts = total[vertices] > 1e-4  # less moves nothing
        vertices, which, weights = vertices[counts], which[counts], (weights / total[vertices])[counts]
        armature = skin.object.evaluated_get(depsgraph)
        world, posed = np.array(armature.matrix_world), armature.pose.bones
        stands = np.array([world @ np.array(posed[bone.name].matrix) for bone in bones]).reshape(-1, 4, 4)
        bound = np.array([world @ np.array(bone.matrix_local) for bone in bones]).reshape(-1, 4, 4)
        carriers = stands @ np.linalg.inv(bound)
        # Where each vertex stood before its bones moved it: what they do together, taken back. A mesh keeps no
        # such place where modifiers make its vertices, or a shape key mixes them.
        together = np.zeros((len(spots), 4, 4))
        np.add.at(together, vertices, weights[:, None, None] * carriers[which])
        off = spots - np.einsum("nij,nj->ni", together[:, :3, :3], spots) - together[:, :3, 3]
        before = spots + np.einsum("nij,nj->ni", np.linalg.pinv(together[:, :3, :3], rcond=1e-3), off)
        names, parents = [bone.name for bone in bones], []
        for bone in bones:
            above = next((parent.name for parent in bone.parent_recursive if parent.name in names), None)
            parents.append(names.index(above) if above else -1)
        return ptk.DeformSkin(
            [f"{skin.object.name}|{name}" for name in names],  # another armature's may have the same names
            vertices,
            which,
            weights,
            stands[:, :3, 3],
            parents,
            ptk.DeformSkin.alone_at(before, carriers, vertices, which),
            float(skin.use_deform_preserve_volume),
        )
