# !/usr/bin/python
# coding=utf-8
"""Meshes that deform over time by something no FBX states, sampled as points.

An FBX holds a skin and shape keys. What any other modifier does to a mesh over time
(a wave, a hook, a lattice, a simulation), and what its shape keys do once a modifier
is applied over them, is left out of it: the write keeps the one pose the scene stood
in. :class:`Deformation` finds those meshes and samples them;
``ptk.FbxMedia.state_deformation`` states the samples in the file
(:meth:`~blendertk.FbxUtils.state_deformation` runs both, as every animated write
ends). Mirror of mayatk's.
"""

import contextlib
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils


class Deformation:
    """The meshes of the scene an FBX would freeze, and their points over time."""

    class Moving(NamedTuple):
        """One mesh that deforms by more than an armature or its own shape keys."""

        #: The modifiers that deform it so, each ``name (type)``.
        by: List[str]
        #: Why no FBX can be given it, in words; empty where one can.
        why: str
        #: Whether an armature deforms it too: its points are sampled without.
        skinned: bool

    #: What the FBX exporter writes a mesh for.
    TYPES: Set[str] = {"MESH", "CURVE", "SURFACE", "FONT", "META"}

    #: The most coordinates one :meth:`sample` holds in memory (4 bytes each).
    MOST_VALUES = 300_000_000

    @classmethod
    def over(
        cls, start: int, end: int, objects: Optional[Iterable[Any]] = None
    ) -> Tuple[Dict[str, Tuple[List[str], str]], Callable[[List[str]], Tuple[Dict[str, Any], Dict[str, str]]]]:
        """What ``ptk.FbxMedia.play_deformation`` asks of a host, over the frames
        *start* to *end*: the meshes (:meth:`moving`) and what samples them."""
        found = cls.moving(objects)
        return (
            {name: (mesh.by, mesh.why) for name, mesh in found.items()},
            lambda names: cls.sample({name: found[name] for name in names}, start, end),
        )

    @classmethod
    def moving(cls, objects: Optional[Iterable[Any]] = None) -> Dict[str, "Deformation.Moving"]:
        """``{object name: Moving}`` of each object whose mesh changes shape with the
        frame by something other than an armature, or than shape keys the exporter
        writes as they are (it writes none of a mesh that has another modifier).

        Blender's dependency graph is asked, not guessed at: what it evaluates anew
        when only the frame moves, with the armatures set aside.

        Parameters:
            objects: The objects to look at; the scene's by default.
        """
        import bpy

        held = {}
        for obj in bpy.context.scene.objects if objects is None else objects:
            if obj.type in cls.TYPES:
                others = [m for m in obj.modifiers if cls._active(m) and m.type != "ARMATURE"]
                if others or obj.type != "MESH":
                    held[obj.name] = (obj, others)
        if not held:
            return {}
        skins = {name: cls._armatures(obj) for name, (obj, _others) in held.items()}
        with cls._set_aside(m for found in skins.values() for m in found):
            changed = cls._changed_by_a_frame()
        late: Dict[str, Tuple[Any, Set[str]]] = {}
        for name in changed & {n for n, found in skins.items() if found}:
            obj, others = held[name]
            first = min(obj.modifiers.find(m.name) for m in skins[name])
            after = {m.name for m in others if obj.modifiers.find(m.name) > first}
            if after:
                late[name] = (obj, after)
        after_skin = cls._changed_by(late) if late else set()
        return {
            name: cls.Moving(
                by=[f"{m.name} ({m.type})" for m in others] or [f"{obj.data.name} ({obj.type})"],
                why="it deforms after its armature, which is all the file holds of it"
                if name in after_skin
                else "",
                skinned=bool(skins[name]),
            )
            for name, (obj, others) in held.items()
            if name in changed
        }

    @classmethod
    def sample(
        cls, moving: Dict[str, "Deformation.Moving"], start: int, end: int
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
        """The points of each of *moving* on every frame of *start* to *end*, as
        ``ptk.FbxMedia.state_deformation`` reads them; and ``{name: why}`` of the
        ones that cannot be sampled. One with no face (a curve with no surface, a
        rig's guide) draws nothing in any application, and is in neither.

        The scene is played, and put back at its frame after. Each frame is a
        checkpoint (``ptk.CancelScope``).
        """
        import bpy

        scene = bpy.context.scene
        now, part = scene.frame_current, scene.frame_subframe
        rate = scene.render.fps_base / scene.render.fps
        frames = range(int(start), int(end) + 1)
        objects = {name: bpy.data.objects[name] for name in moving}
        samples: Dict[str, Dict[str, Any]] = {}
        refused: Dict[str, str] = {}
        room = cls.MOST_VALUES
        with cls._set_aside([m for obj in objects.values() for m in cls._armatures(obj)]):
            try:
                cls._show(objects.values())
                for name, obj in list(objects.items()):
                    rest, faces = cls._mesh(obj)
                    if len(rest) and not faces:
                        del objects[name]
                        continue
                    needs = len(frames) * rest.size
                    if needs > room:
                        refused[name] = f"{len(rest)} points over {len(frames)} frames are more than is sampled at once"
                        del objects[name]
                        continue
                    room -= needs
                    samples[name] = {
                        "times": [frame * rate for frame in frames],
                        "points": np.empty((len(frames), len(rest), 3), dtype=np.float32),
                        "rest": rest,
                        "skinned": moving[name].skinned,
                    }
                for index, frame in enumerate(frames if objects else ()):
                    ptk.CancelScope.check()  # Esc on a panel's armed scope
                    scene.frame_set(frame)
                    cls._show(objects.values())
                    for name, obj in list(objects.items()):
                        points, _faces = cls._mesh(obj)
                        count = samples[name]["points"].shape[1]
                        if len(points) == count:
                            samples[name]["points"][index] = points
                            continue
                        refused[name] = f"its points change in number ({count}, {len(points)} at frame {frame})"
                        del objects[name], samples[name]
            finally:
                scene.frame_set(now, subframe=part)
        return samples, refused

    # --------------------------------------------------------------- internals
    @staticmethod
    def _active(modifier: Any) -> bool:
        """Whether the FBX exporter applies *modifier*: shown in either."""
        return modifier.show_viewport or modifier.show_render

    @classmethod
    def _armatures(cls, obj: Any) -> List[Any]:
        return [m for m in obj.modifiers if m.type == "ARMATURE" and m.object and cls._active(m)]

    @staticmethod
    @contextlib.contextmanager
    def _set_aside(modifiers: Iterable[Any]):
        """Within the block *modifiers* deform nothing, as the FBX exporter itself
        sets an armature aside while it reads a skinned mesh."""
        import bpy

        shown = [(m, m.show_viewport) for m in modifiers]
        try:
            for modifier, _was in shown:
                modifier.show_viewport = False
            yield
        finally:
            for modifier, was in shown:
                modifier.show_viewport = was
            if shown:
                bpy.context.view_layer.update()

    @staticmethod
    def _show(objects: Iterable[Any]) -> None:
        """Show each of *objects* until the next frame is set: one keyed hidden here
        stands as it did when it was last shown."""
        import bpy

        hidden = [obj for obj in objects if obj.hide_viewport]
        for obj in hidden:
            obj.hide_viewport = False
        if hidden:
            bpy.context.view_layer.update()

    @classmethod
    def _changed_by(cls, given: Dict[str, Tuple[Any, Set[str]]]) -> Set[str]:
        """Of *given* (``{name: (object, modifier names)}``), the names of the
        objects those modifiers alone reshape with the frame.

        A copy of each is asked, holding nothing else that deforms it, and removed:
        a modifier only switched off still counts as changing while it is keyed.
        """
        import bpy

        copies: Dict[str, Any] = {}
        try:
            for name, (obj, kept) in given.items():
                copy = copies[name] = obj.copy()
                copy.data = obj.data.copy()
                if getattr(copy.data, "shape_keys", None):
                    copy.shape_key_clear()
                for modifier in [m for m in copy.modifiers if m.name not in kept]:
                    copy.modifiers.remove(modifier)
                bpy.context.scene.collection.objects.link(copy)
            changed = cls._changed_by_a_frame()
            return {name for name, copy in copies.items() if copy.name in changed}
        finally:
            for copy in copies.values():
                data = copy.data
                bpy.data.objects.remove(copy)
                if not data.users:
                    bpy.data.batch_remove([data])

    @staticmethod
    def _changed_by_a_frame() -> Set[str]:
        """The names of the objects Blender gives a new shape when only the frame
        moves. It steps one frame, and back (``CoreUtils.frame_step``)."""
        import bpy

        changed: Set[str] = set()

        def note(graph: Any) -> None:
            for update in graph.updates if graph is not None else ():
                if update.is_updated_geometry and isinstance(update.id, bpy.types.Object):
                    changed.add(update.id.name)

        CoreUtils.frame_step(note)
        return changed

    @staticmethod
    def _mesh(obj: Any) -> Tuple[Any, int]:
        """*obj*'s mesh as the scene evaluates it now: its points, in its own space,
        and how many faces it has."""
        evaluated = obj.evaluated_get(CoreUtils._evaluated_depsgraph())
        mesh = evaluated.to_mesh()
        try:
            points = np.empty(3 * len(mesh.vertices) if mesh else 0, dtype=np.float32)
            if mesh:
                mesh.vertices.foreach_get("co", points)
            return points.reshape(-1, 3), len(mesh.polygons) if mesh else 0
        finally:
            evaluated.to_mesh_clear()
