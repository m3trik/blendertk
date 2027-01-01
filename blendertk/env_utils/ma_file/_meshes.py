# !/usr/bin/python
# coding=utf-8
"""The mesh each object draws, as a file of Maya's holds one.

Maya keeps a skin and a blend shape live on a mesh; what any other modifier makes of it is
applied. :class:`Meshes` gives that mesh: with what its nodes place made part of it, and with
its shape keys each carried through what shapes it, so they stay keys.
"""

from __future__ import annotations

import contextlib
from typing import Any, Callable, Dict, Iterable, Iterator, List, Sequence, Set, Tuple

import numpy as np

from blendertk.anim_utils.deformation import Deformation
from blendertk.core_utils._core_utils import CoreUtils


class Meshes:
    """The meshes of a scene being written.

    Parameters:
        stated: Whether a modifier is one the file states as itself, so the mesh is read
            without it (``ScenePlaces.stated``); given a truth more, whether also a mesh read
            whole is, one stated with what deforms it (:meth:`mesh`).
    """

    #: How far the sum of a mesh's keys, each through its modifiers, may stand from what the
    #: modifiers make of them together, of the mesh's size.
    NEAR = 1e-4

    #: The attribute that says which point each was, of a mesh that is measured.
    WAS = ".was"

    def __init__(self, stated: Callable[..., bool]):
        self._stated = stated
        self._live: Dict[Any, bool] = {}  # whether each object's keys go through what shapes it
        self._made_whole: List[Tuple[Any, Any]] = []  # (an object, the modifier that makes what its nodes place part of it)
        self._whole: Any = None  # the node group they all are
        self._builds: List[Any] = []  # the Build modifiers off until :meth:`release`
        self._met: Dict[Any, List[Tuple[Any, Any, Any]]] = {}  # {a mesh: [(an object that shapes it, a copy of what of, what is said of it)]}

    def shaped(self, obj: Any, whole: bool = False) -> bool:
        """Whether *obj*'s modifiers, shape keys no blend shape is
        (``Deformation.absolute``), or its type make its mesh its own: a modifier the file
        states as itself does not, but where it is wanted *whole* (:meth:`mesh`). One is on
        where Blender's viewport shows it: while a scene is stated each that renders is
        (``MaStating._evaluated``)."""
        return obj.type != "MESH" or Deformation.absolute(obj) or any(m.show_viewport and not self._stated(m, whole) for m in obj.modifiers)

    # ------------------------------------------------------------------ what it draws
    @contextlib.contextmanager
    def mesh(self, obj: Any, whole: bool = False) -> Iterator[Tuple[Any, List[Any]]]:
        """The mesh *obj* draws and the material of each of its slots, as it stands
        undeformed: its shape keys on it, each through what shapes it (:meth:`live`).
        *whole*: as it stands now, with all that deforms it."""
        import bpy

        slots = [slot.material for slot in obj.material_slots]
        if not self.shaped(obj, whole):
            yield obj.data, slots
            return
        with contextlib.ExitStack() as after:
            keyed = not whole and self.live(obj)
            held = after.enter_context(self._twin(obj)) if keyed else obj
            off = [m for m in obj.modifiers if m.show_viewport and self._stated(m, whole)] if held is obj else []  # a twin's are
            after.callback(self._switch, off, True)
            self._switch(off, False)
            with CoreUtils.window_context_override():
                graph = bpy.context.evaluated_depsgraph_get()
            graph.update()
            seen = held.evaluated_get(graph)
            made = bpy.data.meshes.new_from_object(seen, preserve_all_data_layers=True, depsgraph=graph)
            after.callback(bpy.data.meshes.remove, made)
            slots = [slot.material and slot.material.original for slot in seen.material_slots]
            if keyed:
                after.callback(bpy.data.objects.remove, self._carry(obj, held, made))
            yield made, slots

    @staticmethod
    def _switch(modifiers: Iterable[Any], shown: bool) -> None:
        for modifier in modifiers:
            modifier.show_viewport = shown

    # ------------------------------------------------------------------ what its nodes place
    def realize(self, objects: Iterable[Any]) -> None:
        """Make what the nodes of each of *objects* place part of its mesh until
        :meth:`release`, as Blender draws it: Geometry Nodes keep it apart, as instances
        no mesh read of the object holds. One that is built up as the scene plays is whole
        until then too: a Maya mesh keeps the points it has."""
        import bpy

        for obj in objects:
            builds = [m for m in getattr(obj, "modifiers", ()) if m.type == "BUILD" and m.show_viewport]
            self._switch(builds, False)
            self._builds += builds
            if not any(m.type == "NODES" and m.show_viewport for m in getattr(obj, "modifiers", ())):
                continue
            geometry = obj.evaluated_get(CoreUtils._evaluated_depsgraph()).evaluated_geometry()
            if not len(geometry.instance_references()):
                continue
            if self._whole is None:
                self._whole = tree = bpy.data.node_groups.new(".realized", "GeometryNodeTree")
                for way in ("INPUT", "OUTPUT"):
                    tree.interface.new_socket("Geometry", in_out=way, socket_type="NodeSocketGeometry")
                start, real, end = (tree.nodes.new(kind) for kind in ("NodeGroupInput", "GeometryNodeRealizeInstances", "NodeGroupOutput"))
                tree.links.new(start.outputs[0], real.inputs[0])
                tree.links.new(real.outputs[0], end.inputs[0])
            modifier = obj.modifiers.new(self._whole.name, "NODES")
            modifier.node_group = self._whole
            self._made_whole.append((obj, modifier))

    def release(self) -> None:
        """Leave each object as :meth:`realize` found it."""
        import bpy

        self._switch(self._builds, True)
        for obj, modifier in self._made_whole:
            obj.modifiers.remove(modifier)
        if self._whole is not None:
            bpy.data.node_groups.remove(self._whole)
        for _obj, made, _said in (held for met in self._met.values() for held in met):
            bpy.data.meshes.remove(made)
        self._made_whole, self._whole, self._builds, self._met = [], None, [], {}

    def shapers(self, obj: Any, whole: bool = False) -> List[str]:
        """The names of *obj*'s modifiers that are applied, a person's own."""
        made = {modifier.name for held, modifier in self._made_whole if held is obj}
        return [m.name for m in obj.modifiers if m.show_viewport and m.name not in made and not self._stated(m, whole)]

    def carries(self, obj: Any, after: Sequence[Any]) -> bool:
        """Whether the modifiers *after* of *obj* leave each point where what comes to them has
        it, however that moves (a Triangulate, a Weighted Normal, an Edge Split): a skin before
        them then bends what they make as it bends the mesh. Measured, at rest and shaken."""
        import bpy

        twin, data = obj.copy(), obj.data.copy()
        try:
            twin.data, twin.hide_viewport = data, False
            if data.shape_keys:
                twin.shape_key_clear()
            for modifier in list(twin.modifiers):
                if modifier.name not in {held.name for held in after}:
                    twin.modifiers.remove(modifier)
            bpy.context.scene.collection.objects.link(twin)
            count = len(data.vertices)
            rest = np.empty(count * 3, "f4")
            data.vertices.foreach_get("co", rest)
            rest = rest.reshape(-1, 3)
            shaken = self.NEAR * float(np.linalg.norm(np.ptp(rest, axis=0))) if count else 0.0
            data.attributes.new(self.WAS, "INT", "POINT").data.foreach_set("value", np.arange(count, dtype="i4"))
            made = []
            for by in (0.0, shaken):
                points = rest + by * np.random.default_rng(1).uniform(-1.0, 1.0, rest.shape).astype("f4")
                data.vertices.foreach_set("co", points.ravel())
                data.update()
                bpy.context.view_layer.update()
                seen = twin.evaluated_get(CoreUtils._evaluated_depsgraph()).data
                was, now = seen.attributes.get(self.WAS), np.empty(len(seen.vertices) * 3, "f4")
                if was is None:
                    return False
                which = np.empty(len(seen.vertices), "i4")
                was.data.foreach_get("value", which)
                seen.vertices.foreach_get("co", now)
                if which.size and (which.min() < 0 or which.max() >= count or np.abs(now.reshape(-1, 3) - points[which]).max() > 0.01 * shaken):
                    return False
                made.append(which)
            return np.array_equal(*made)
        finally:
            bpy.data.objects.remove(twin)
            bpy.data.meshes.remove(data)

    def first_alike(self, obj: Any, *said: Any) -> Any:
        """The first object asked of that shows the mesh *obj* does with modifiers that make the
        same of it (Shade Auto Smooth on what many objects share), by Blender's own comparison
        of the two; each worn and *said* of alike."""
        with self.mesh(obj) as (mesh, slots):
            met = self._met.setdefault(obj.data, [])
            for first, made, held in met:
                if held == (slots, said) and mesh.unit_test_compare(mesh=made) == "Same":
                    return first
            met.append((obj, mesh.copy(), (slots, said)))
            return obj

    # ------------------------------------------------------------------ its shape keys
    def live(self, obj: Any) -> bool:
        """Whether *obj*'s shape keys stay keys though modifiers shape it further: what these
        make of all of them together is the sum of what they make of each (a Mirror, an
        Array: not a Solidify, whose thickness turns with them). Measured,
        whole and by half. ``False`` for one no modifier shapes: its keys are its mesh's own."""
        if obj not in self._live:
            keys = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
            asked = keys is not None and len(keys.key_blocks) > 1 and not Deformation.absolute(obj)
            self._live[obj] = asked and self.shaped(obj) and self._adds_up(obj)
        return self._live[obj]

    def _adds_up(self, obj: Any) -> bool:
        with self._twin(obj) as twin:
            keys = twin.data.shape_keys.key_blocks[1:]
            rest = self._points(twin)
            within = self.NEAR * (float(np.linalg.norm(np.ptp(rest, axis=0))) if len(rest) else 0.0)
            total = np.zeros(rest.shape, "f8")
            for key in keys:
                moved = self._points(twin, {key: 1.0})
                if moved.shape != rest.shape:
                    return False
                total += moved - rest
            for share in (1.0, 0.5):
                moved = self._points(twin, dict.fromkeys(keys, share))
                if moved.shape != rest.shape or np.abs(moved - rest - share * total).max(initial=0.0) > within:
                    return False
        return True

    @contextlib.contextmanager
    def _twin(self, obj: Any) -> Iterator[Any]:
        """A copy of *obj* whose shape keys nothing plays, each at 0 and free to be set."""
        import bpy

        twin = obj.copy()
        data = twin.data = obj.data.copy()
        try:
            data.shape_keys.animation_data_clear()
            twin.show_only_shape_key = False
            self._switch([twin.modifiers[m.name] for m in obj.modifiers if self._stated(m)], False)
            for key in data.shape_keys.key_blocks:
                key.mute, key.slider_min, key.slider_max, key.value = False, 0.0, 1.0, 0.0
            bpy.context.scene.collection.objects.link(twin)
            yield twin
        finally:
            bpy.data.objects.remove(twin)
            bpy.data.meshes.remove(data)

    @staticmethod
    def _points(twin: Any, played: Any = None) -> Any:
        """The points *twin* draws with each key of *played* at its value, and no other."""
        import bpy

        for key in twin.data.shape_keys.key_blocks:
            key.value = (played or {}).get(key, 0.0)
        bpy.context.view_layer.update()
        return Deformation._mesh(twin)[0]

    def _carry(self, obj: Any, twin: Any, made: Any) -> Any:
        """Give *made*, what *twin* draws at rest, each shape key of *obj* through what shapes
        it, by its own name. The object that holds it for that is returned."""
        import bpy

        keys = twin.data.shape_keys.key_blocks
        rest = self._points(twin)
        holder = bpy.data.objects.new(obj.name, made)
        for key in keys:
            points = rest if key == keys[0] else self._points(twin, {key: 1.0})
            holder.shape_key_add(name=key.name, from_mix=False).points.foreach_set("co", points.ravel())
        return holder

    @contextlib.contextmanager
    def at_rest(self, objects: Sequence[Any]) -> Iterator[None]:
        """The shape keys of each of *objects* off for the block, played by nothing: what
        then moves its mesh is something else."""
        undo: List[Tuple[Any, ...]] = []
        seen: Set[Any] = set()
        try:
            for obj in objects:
                undo.append((obj, "show_only_shape_key", obj.show_only_shape_key))
                undo.append((obj, "active_shape_key_index", obj.active_shape_key_index))
                obj.show_only_shape_key, obj.active_shape_key_index = True, 0
                played = obj.data.shape_keys.animation_data
                if played is None or obj.data.shape_keys in seen:
                    continue
                seen.add(obj.data.shape_keys)
                undo.append((played, "use_nla", played.use_nla))
                undo += [(driver, "mute", driver.mute) for driver in played.drivers]
                if played.action is not None:
                    undo.append((played, "action_slot", played.action_slot))  # after its action, being undone backward
                    undo.append((played, "action", played.action))
                    played.action = None
                played.use_nla = False
                for driver in played.drivers:
                    driver.mute = True
            yield
        finally:
            for held, name, was in reversed(undo):
                if was is not None:
                    setattr(held, name, was)
