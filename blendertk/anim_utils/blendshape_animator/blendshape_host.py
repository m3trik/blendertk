# !/usr/bin/python
# coding=utf-8
"""Blender's half of the Blendshape Animator: a morph as a shape key on the base
mesh, its value keyed, with a driven corrective key for each tween applied.

What a tween edit is, which weights it may take and in what order edits apply are
pythontk's (``math_utils/blendshape_animator.py``), over :class:`BlenderBlendshapeHost`.
"""

import functools
import re
from contextlib import contextmanager, nullcontext
from typing import Any, Callable, Collection, Dict, List, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.anim_utils.blendshape_animator.correctives import Correctives, Sculpt
from blendertk.anim_utils.blendshape_animator.key_names import KeyNames
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils


class _Held:
    """A field that holds an object, found again by its ``session_uid`` once an undo has
    read it anew and removed the one held; ``None`` when it is gone. One set to a function
    holds what that returns for the setup, once it is asked for."""

    def __set_name__(self, owner: type, name: str) -> None:
        self._field = f"_{name}"

    def __set__(self, setup: Any, obj: Optional[Any]) -> None:
        uid = None if obj is None or callable(obj) else obj.session_uid
        setattr(setup, self._field, (obj, uid))

    def __get__(self, setup: Any, owner: Optional[type] = None) -> Any:
        if setup is None:
            return self
        obj, uid = getattr(setup, self._field)
        if callable(obj):
            obj = obj(setup)
            self.__set__(setup, obj)
        try:
            if obj is not None:
                obj.name  # raises for one that was removed
        except ReferenceError:
            import bpy

            obj = next((o for o in bpy.data.objects if o.session_uid == uid), None)
            if obj is not None:  # else it is looked for again: a redo may bring it back
                self.__set__(setup, obj)
        return obj


class ShapeKeySetup(ptk.BlendshapeSetup):
    """A setup whose morph is a shape key: the *master*, beside its correctives."""

    #: The tag that links a tween to its base, saved in scenes: Blender's own link, which
    #: no other name and no copy beside it changes, and that a copy of the two follows.
    LINK_TAG = KeyNames.LINK_TAG

    base = _Held()
    target = _Held()

    @property
    def key_id(self):
        """The ``Key`` datablock of the base's mesh, which owns every key's animation."""
        return self.base.data.shape_keys

    @property
    def key_block(self):
        """The master shape key, or ``None`` when it is gone."""
        key_id = self.key_id
        return key_id.key_blocks.get(self.morph) if key_id else None

    @property
    def noted(self) -> Collection[str]:
        """The keys of the base that its notes name: morphs, whatever they are called."""
        return KeyNames.notes_of(self.base)

    @property
    def value_path(self) -> str:
        """The path of the master's value on :attr:`key_id`, of one still to make too."""
        import bpy

        return f'key_blocks["{bpy.utils.escape_identifier(self.morph)}"].value'

    @property
    def fcurve(self):
        """The f-curve that keys the master, or ``None``."""
        import blendertk as btk

        path = self.value_path
        curves = btk.get_fcurves([self.key_id])
        return next((fc for fc in curves if fc.data_path == path), None)

    @property
    def driver(self):
        """The driver that moves the master, or ``None``: a muted one moves nothing."""
        animation = self.key_id.animation_data
        driver = animation.drivers.find(self.value_path) if animation else None
        return None if driver is None or driver.mute else driver

    @contextmanager
    def keeping_values(self):
        """Give every key its value back on exit, one a driver owns (a corrective) aside.

        An update of the view layer after a key was inserted applies every f-curve on the
        ``Key`` at the current frame, not only the new one's: a value set by hand and not
        keyed yet, on another morph of the same mesh too, would be lost to it.
        """
        key_id = self.key_id
        animation = key_id.animation_data
        driven = {d.data_path for d in animation.drivers} if animation else set()
        held = {
            block.name: block.value
            for block in key_id.key_blocks
            if block.path_from_id("value") not in driven
        }
        try:
            yield
        finally:
            for block in key_id.key_blocks:
                if block.name in held:
                    block.value = held[block.name]


class BlenderBlendshapeHost(ptk.LoggingMixin):
    """What the Blendshape Animator asks of Blender (:class:`pythontk.BlendshapeHost`).

    A mesh is held by its object. A shape key takes no custom properties, so a tween's
    tags are on its object, and what the base's key was made from is on the base's.
    """

    MORPH_TAG = "keyBlockName"
    #: A corrective is added to the mix, so it can stand on the base's own shape and
    #: on the target's.
    TWEENS_AT_ENDS = True
    #: Blender keeps no order of a selection, and its own *Join as Shapes* gives the
    #: active one the key.
    PAIR = "the contributing shape, then the receiving mesh last (active)"

    #: The Empty tweens go under unless one is named: Blender has no group node.
    TWEEN_GROUP = "_morphInbetweens"
    #: What the name of a kept shape ends in (:meth:`_keep`), after its corrective's.
    KEPT = "_before"

    displaced: Sequence[str] = ()
    remarks: Sequence[str] = ()

    #: The undo chunk of the edit that runs (:meth:`one_undo`), and how often it wrote to
    #: the scene (:meth:`_writes`).
    _step = None
    _written = 0

    # ------------------------------------------------------------------ meshes
    def find(self, ref: Any) -> Optional[Any]:
        if isinstance(ref, str):
            import bpy

            ref = bpy.data.objects.get(ref)
        return ref if self.name(ref) else None

    def name(self, obj: Any) -> Optional[str]:
        """One in no scene is deleted: it stays in the file, with its name, while a tween
        is linked to it."""
        try:
            # one in view is in a scene, which every object of each is read to tell
            there = obj is not None and (obj.visible_get() or obj.users_scene)
            return obj.name if there else None
        except ReferenceError:  # removed from the file
            return None

    def counts(self, obj: Any) -> Optional[Tuple[int, int]]:
        import bpy

        if obj.type != "MESH":
            return None
        # what is done in Edit Mode, or in Sculpt Mode with Dyntopo, is not in the mesh yet
        if obj.data.is_editmode:
            obj.update_from_editmode()
        elif obj.mode == "SCULPT" and obj.use_dynamic_topology_sculpting:
            with CoreUtils.window_context_override():
                bpy.ops.ed.flush_edits()
        return len(obj.data.vertices), len(obj.data.polygons)

    def base_counts(self, base: Any) -> Optional[Tuple[int, int]]:
        """The mesh's own: a shape key moves those, before any modifier."""
        return self.counts(base)

    def selected(self) -> List[Any]:
        """The active one first; none outside Blender, for a panel loads without it."""
        try:
            active = CoreUtils.active_object()
            meshes = [o for o in CoreUtils.selected_objects() if o.type == "MESH"]
        except ImportError:
            return []
        return sorted(meshes, key=lambda obj: obj != active)

    def active(self) -> Optional[Any]:
        """The active one is worked on, in Sculpt Mode too, with nothing selected."""
        try:
            active = CoreUtils.active_object()
        except ImportError:
            return None
        return active if active is not None and active.type == "MESH" else None

    # ------------------------------------------------------------------ setup
    def _key_of(self, base: Any, target: Any, name: str) -> Optional[str]:
        """The key of *base* that is *target*'s, or ``None``: one called *name*, or numbered
        after it, before another (it was renamed since). One whose own target nothing in the
        scene says is, if it is called so and has the shape."""
        called = re.compile(re.escape(name) + r"(\.\d{3,})?")
        names = KeyNames(self, base)
        keys = [key for key in names.masters if called.fullmatch(key)]
        made_from = {key: self.find(m) for key, m in names.made_from.items() if m}
        for key in keys + names.masters:
            if made_from.get(key) == target:
                return key
        for key in keys:
            if made_from.get(key) is None and self._has_shape(base, key, target):
                return key
        return None

    def _has_shape(self, base: Any, key: str, target: Any) -> bool:
        """Whether the key called *key* of *base* is the shape *target* has now."""
        import numpy as np

        held = Correctives.points(base.data.shape_keys.key_blocks[key])
        try:
            shape = self._points(target)
        except RuntimeError:
            return False
        return held.shape == shape.shape and np.allclose(held, shape, atol=1e-5)

    @staticmethod
    def _out_of_edit_mode(base: Any) -> None:
        """Raise ``RuntimeError`` while *base* is in Edit Mode, where Blender draws one key
        alone and, on the way out, writes back over each key the shape it had going in."""
        if base.data.is_editmode:
            raise RuntimeError(f"{base.name} is in Edit Mode: leave it first")

    @staticmethod
    def _takes_keys(base: Any) -> None:
        """Raise ``RuntimeError`` where a library holds the mesh of *base*, as it does an
        override's: what is written to its shape keys is not kept. Those of a mesh that is
        an override itself say they can be edited, yet lose it at the next open."""
        mesh = base.data
        if not mesh.is_editable or mesh.override_library:
            raise RuntimeError(
                f"a library holds the mesh of {base.name}: make the mesh local first"
            )

    @staticmethod
    def _own_keys_only(setup: ShapeKeySetup) -> None:
        """Raise ``RuntimeError`` where a driver or an NLA strip moves the key: keys set there
        would do nothing under the one and stand over the other, and either is a person's
        work. One still to make has what was left of another that had its name."""
        if setup.key_id is None:
            return
        key, animation = f"{setup.base.name}'s key '{setup.morph}'", setup.key_id.animation_data
        if setup.driver:
            raise RuntimeError(f"{key} is driven: mute or delete its driver first")
        for strip, curve in CoreUtils._nla_fcurves(setup.key_id):
            # the one being tweaked plays the action keyed here
            if curve.data_path == setup.value_path and strip.action != animation.action:
                raise RuntimeError(
                    f"{key} is keyed on the NLA strip '{strip.name}': mute the strip first"
                )

    def bind(self, base: Any, target: Any, name: str) -> ShapeKeySetup:
        """A key is one target's: another that asks for the same name gets a key of its
        own, numbered. The key is taken as it is, for it may have been sculpted itself."""
        self._out_of_edit_mode(base)
        self._takes_keys(base)
        key = self._key_of(base, target, name)
        setup = ShapeKeySetup(base, target, key or self._free_name(base, target, name))
        self._own_keys_only(setup)
        if key is None:
            key = setup.morph = self._join_as_shape(base, target, setup.morph)
            self._inherit(base, key)
            self.logger.info(f"Created shape key: {key}")
        else:
            self._writes()
            self._rename_what_says(base)
            self.logger.info(f"Found existing shape key: {key}")
            if not self._has_shape(base, key, target):
                other = self.holder(setup, target)
                who = f"'{other}' has it" if other else "no morph has it: the mesh is the only copy"
                self.logger.warning(
                    f"Shape key '{key}' stays as it is, without the shape {target.name} has now "
                    f"({who}). A setup with a copy of {target.name} makes that a key of its own"
                )

        block = setup.key_block
        block.slider_min, block.slider_max = 0.0, 1.0
        why = Correctives.held_back(setup)
        if why:
            self.logger.warning(f"The morph does not play: {why}")
        self._warn_of_sibling_masters(setup)
        names = KeyNames(self, base)
        names.write({**names.made_from, key: target.name}, key)
        return setup

    def _free_name(self, base: Any, target: Any, name: str) -> str:
        """*name*, or the first number after it that no key of *base* has: nor had, where its
        tweens are left and it was made from another mesh than *target*. They are not the new
        key's."""
        key_id, names = base.data.shape_keys, KeyNames(self, base)
        taken = {block.name for block in key_id.key_blocks} if key_id else set()
        for tween in self.tagged():
            said = self.tag(tween, self.MORPH_TAG) if self._of_base(tween, base) else None
            if said in names.notes and self.find(names.notes[said]) != target:
                if names.key_called(said) is None:
                    taken.add(said)
        stem, number, free = CoreUtils.strip_dup_suffix(name), 0, name
        while free in taken:
            number += 1
            free = f"{stem}.{number:03d}"
        return free

    def _inherit(self, base: Any, key: str) -> None:
        """Give *base* the tweens at *key* of the one it is made again in place of. That one
        was deleted, but keeps its name while they are linked to it: *base* got a number."""
        name = ptk.BlendshapeTween.BASE
        for tween in self.tagged():
            said = self.tag(tween, name)
            if (
                self.tag(tween, self.MORPH_TAG) == key
                and self.find(self.tag(tween, ShapeKeySetup.LINK_TAG)) is None
                and re.fullmatch(re.escape(str(said)) + r"\.\d{3,}", base.name)
            ):
                self.set_tags(tween, {name: base.name})

    def _join_as_shape(self, base: Any, target: Any, name: str) -> str:
        """Add *target*'s shape to *base* as its last key: the name it got, numbered on a
        clash. A target that a library holds is only read.

        Blender takes the shape without any modifier where one adds vertices (a Subdivision
        to look at it by); the key is given the one that is drawn.

        Raises:
            RuntimeError: One of the two cannot be selected, or a library holds *base*,
                which is as it was.
        """
        import bpy

        self._begins()
        shape = target
        if not target.is_editable:  # Blender takes no shape from a library's object
            shape = target.copy()
            bpy.context.scene.collection.objects.link(shape)
        try:
            # into the active one, the first
            with CoreUtils._operating_on(
                [base, shape], "blendshape_animator", read=[shape]
            ) as taken:
                if len(taken) < 2:
                    raise RuntimeError(
                        f"{base.name} takes no shape of {target.name}: one of them "
                        "cannot be selected or edited"
                    )
                self._writes()
                self._rename_what_says(base)  # before another has the old name of a key
                # only a mesh with no keys needs a reference key: one that has keys has its own
                if not base.data.shape_keys:
                    base.shape_key_add(name="Basis", from_mix=False)
                bpy.ops.object.join_shapes()
        finally:
            if shape != target:
                bpy.data.objects.remove(shape)
        block = base.data.shape_keys.key_blocks[-1]
        block.name = name
        try:
            block.data.foreach_set("co", self._points(target).ravel())
        except RuntimeError as e:
            self.logger.warning(f"Shape key '{block.name}' lacks part of {target.name}: {e}")
        return block.name

    def _warn_of_sibling_masters(self, setup: ShapeKeySetup) -> None:
        """Say so when the mesh has another animated master key (a rig of several morphs):
        Blender can then draw one of them wrong (:mod:`~.correctives`)."""
        import blendertk as btk

        keyed = {fc.data_path for fc in btk.get_fcurves([setup.key_id])}
        blocks = setup.key_id.key_blocks
        others = [
            name
            for name in KeyNames(self, setup.base).masters
            if name != setup.morph and blocks[name].path_from_id("value") in keyed
        ]
        if others:
            self.logger.warning(
                f"Base mesh already has another animated master key {others}: once either "
                "has a tween applied, Blender 5.1 can stop drawing one key's part of the "
                "mix. Check the mesh for each key after applying tweens."
            )

    def setups(self, base: Any) -> List[ShapeKeySetup]:
        """Every master key: the one made last first, then those that have tweens."""
        names = KeyNames(self, base)
        keys = list(names.masters)
        if len(keys) > 1:
            tweens = [tween for tween in self.tagged() if self._of_base(tween, base)]
            named = {names.key_of_tween(tween) for tween in tweens}
            keys.sort(key=lambda key: (key != names.last, key not in named))
        target = functools.partial(self._target_of, names)
        return [ShapeKeySetup(base, target, key) for key in keys]

    def _target_of(self, names: KeyNames, setup: ShapeKeySetup) -> Optional[Any]:
        """What *setup*'s key was made from: looked for once it is asked for, as a person loads
        one of a face's hundreds of keys. Asked for all of them, they share *names*."""
        if not names.reads(setup.base):
            names = KeyNames(self, setup.base)
        return self.find(names.target(setup.morph))

    def adopt(self, setup: ShapeKeySetup) -> None:
        """Link the base's tweens to it: one from before the link is told by the base's name,
        and only for as long as that stays. One whose key is a guess is tagged so, any other
        with the mark of its key's shape, and one that the morph has the shape of with that
        one's (:attr:`~.key_names.KeyNames.GUESS_TAG`, ``KEY_TAG``, ``MADE_TAG``). And see
        :meth:`_rename_what_says`. Where all of that is written, it is read, once, and nothing
        is changed. A shape that does not play is told of."""
        self._rename_what_says(setup.base, setup.morph)
        undriven = Correctives.undriven(setup)
        lost = [one.block.name for one in Correctives.lost(setup)] if undriven else []
        left = [one for one in undriven if one.block.name not in lost]
        self.remarks = [self._left(setup, one.block.name, one.weight) for one in left]
        if lost:
            self.remarks += [
                f"No in-between of '{setup.morph}' has a driver, as in a file that came through "
                f"FBX, glTF or USD: {', '.join(map(repr, lost))} do not play till the next apply, "
                "which drives them. Rename one that is your own first"
            ]
        keyed = Correctives.keyed(setup)
        if keyed:
            self.remarks += [
                f"Named as in-betweens of '{setup.morph}', but with keys of their own, as in a "
                f"file that came through glTF with its animation: {', '.join(map(repr, keyed))}. "
                f"Each plays by those, on top of any tween of '{setup.morph}'. To have "
                f"'{setup.morph}' play them, clear those keys, then apply"
            ]

    @staticmethod
    def _left(setup: ShapeKeySetup, name: str, weight: float, advice: bool = True) -> str:
        """That the key *name* does not play, and what to do about it with *advice*."""
        return (
            f"'{name}' is left as it is: it has the name of the shape of '{setup.morph}' at "
            f"{weight:g}, but no driver, so nothing says it is a tween's"
        ) + (f". If it is, drive its value by that of '{setup.morph}', then apply" if advice else "")

    def _rename_what_says(self, base: Any, loaded: Optional[str] = None) -> None:
        """Where a key of *base* was renamed, give what says its old name the new one: tweens
        (linked to *base* too), correctives and the base's notes. All or none: where a library
        holds the mesh, its correctives keep the old name, which tells the rest. The notes are
        gone through whole but where the key called *loaded* is all that is asked for, and
        its own is :meth:`~.key_names.KeyNames.settled`."""
        try:
            self._takes_keys(base)
            renames = True
        except RuntimeError:
            renames = False
        names = KeyNames(self, base)
        for tween in [t for t in self.tagged() if self._of_base(t, base)]:
            said, now = self.tag(tween, self.MORPH_TAG), names.key_of_tween(tween)
            if not renames and now != names.key_called(said):
                continue  # linked, it would be told by the name it cannot be given another for
            called = now if renames else said
            linked = self.tag(tween, ShapeKeySetup.LINK_TAG) == base
            if not now or not tween.is_editable:
                continue
            tags = {}
            if not (linked and called == said):
                tags = {ptk.BlendshapeTween.BASE: base.name, self.MORPH_TAG: called}
                tags[ShapeKeySetup.LINK_TAG] = base
                own, _others = names.there(tween)
                if own:
                    tags[names.MADE_TAG] = Correctives.mark(own[0])
            if not names.is_guess(tween):
                if self.tag(tween, names.KEY_TAG) != names.mark(now):
                    tags[names.KEY_TAG] = names.mark(now)
            elif self.tag(tween, names.GUESS_TAG) is None:
                tags[names.GUESS_TAG] = said
            if tags:
                self.set_tags(tween, tags)
            if names.GUESS_TAG in tags:
                tween.pop(names.KEY_TAG, None)  # what it was made of is not the key it has now
        if not renames:
            return
        if loaded and names.settled(loaded):
            Correctives.rename(names.key_id, names.correctives, self._writes)
            return
        last, made_from = names.last, names.made_from
        noted = names.are_noted(made_from)
        Correctives.rename(names.key_id, names.correctives, self._writes)
        if base.is_editable and not noted:
            self._writes()
            names.write(made_from, last)

    def lost(self, setup: ShapeKeySetup) -> Optional[str]:
        """A key renamed since is found again."""
        if self.find(setup.base) is None:
            return "Base mesh"
        if setup.key_block is None:
            setup.morph = KeyNames(self, setup.base).key_called(setup.morph) or setup.morph
        return None if setup.key_block else f"Shape key '{setup.morph}'"

    # ------------------------------------------------------------------ keys
    def keys(self, setup: ShapeKeySetup) -> List[float]:
        curve = setup.fcurve
        return [point.co.x for point in curve.keyframe_points] if curve else []

    def set_keys(self, setup: ShapeKeySetup, start: int, end: int) -> None:
        import bpy

        self._takes_keys(setup.base)  # Blender only warns that it set none
        self._own_keys_only(setup)
        self._writes()
        curve = setup.fcurve
        if curve is not None:
            # at once: the points left dangle when one is removed from under them
            curve.keyframe_points.clear()
            curve.update()
        block = setup.key_block
        for frame, value in ((start, 0.0), (end, 1.0)):
            block.value = value
            block.keyframe_insert(data_path="value", frame=frame)
        curve = setup.fcurve
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
        curve.update()
        # an inserted key leaves the value it was inserted with
        block.value = curve.evaluate(bpy.context.scene.frame_current)

    def try_weight(self, setup: ShapeKeySetup, weight: float) -> None:
        import bpy

        with setup.keeping_values():
            setup.key_block.value = weight
            bpy.context.view_layer.update()

    # ------------------------------------------------------------------ tweens
    @staticmethod
    @contextmanager
    def _suppressed_modifiers(obj):
        """Switch ``obj``'s whole modifier stack off in the viewport for the duration.

        A tween exists only to be read back as a corrective SHAPE KEY, and a shape key is
        a per-vertex delta against the basis — it is defined only when the tween carries
        exactly the base mesh's vertex count and order. Any *generative* modifier (subsurf,
        mirror, array, solidify, …) changes that count, so a tween taken from the evaluated
        stack would be a topology mismatch for good, no matter what the artist sculpts onto
        it. *Deforming* modifiers (armature, lattice, …) are suppressed for
        the mirror-image reason: shape-key deltas live in the base mesh's own rest space,
        so baking the current pose into a tween would store a pose-dependent delta that
        then fires at every pose. Maya needs no equivalent: ``duplicate`` +
        ``delete -ch`` there yields the base shape's own topology, which is exactly this.

        Blender applies shape keys *before* the modifier stack, so the suppressed
        evaluation still yields exactly what the tween wants — the shape-key mix at the
        current key values — computed by Blender's own evaluator (relative keys, per-key
        vertex groups, mutes, slider ranges).

        Each modifier's previous flag is restored exactly, so one that was already disabled
        stays disabled and the visible stack is unchanged on exit.
        """
        previous = [(modifier, modifier.show_viewport) for modifier in obj.modifiers]
        for modifier, _shown in previous:
            modifier.show_viewport = False
        try:
            yield
        finally:
            for modifier, shown in previous:
                modifier.show_viewport = shown

    @staticmethod
    @contextmanager
    def _alone(setup: ShapeKeySetup):
        """Draw the mix of this morph's keys: those of the base's others muted, which leaves
        what keys or drives them, and none pinned (*Solo Active Shape Key*). What drives this
        one is muted, for it to take a value, and it is not, nor its range cut. All is put
        back."""
        base, key_id = setup.base, setup.key_id
        own = {key_id.reference_key.name, setup.morph}
        own.update(c.block.name for c in Correctives.of(setup) if c.weight is not None)
        others = [(b, b.mute) for b in key_id.key_blocks if b.name not in own]
        pinned = base.show_only_shape_key
        base.show_only_shape_key = False
        for block, _muted in others:
            block.mute = True
        driver, master = setup.driver, setup.key_block
        if driver:
            driver.mute = True
        held = master.mute, master.slider_min, master.slider_max
        master.mute, master.slider_min, master.slider_max = False, 0.0, 1.0
        try:
            yield
        finally:
            master.mute, master.slider_min, master.slider_max = held
            if driver:
                driver.mute = False
            for block, muted in others:
                block.mute = muted
            base.show_only_shape_key = pinned

    @classmethod
    def _evaluated(cls, obj: Any) -> Any:
        """The points of *obj* as the scene evaluates it now (numpy, ``(n, 3)``, in its own
        space)."""
        depsgraph = CoreUtils._evaluated_depsgraph()  # the window layer's
        depsgraph.update()
        evaluated = obj.evaluated_get(depsgraph)
        try:
            return cls._vertices(evaluated.to_mesh())
        finally:
            evaluated.to_mesh_clear()

    def _shape_at(
        self, setup: ShapeKeySetup, weight: float, frame: Optional[int]
    ) -> Any:
        """The points of the base with this morph alone at *weight*, and at *frame* if one is
        given; the keys' values and the frame are put back, and all a person set and did not key.

        Raises:
            RuntimeError: The base is in Edit Mode.
        """
        import bpy

        base, scene = setup.base, bpy.context.scene
        self._out_of_edit_mode(base)
        now, subframe = scene.frame_current, scene.frame_subframe
        kept = nullcontext() if frame is None else CoreUtils.preserved_unkeyed()
        with kept, setup.keeping_values(), self._alone(setup), self._suppressed_modifiers(base):
            # asked for, it evaluates: keys set since the last time are read in that, and
            # not over the value set below
            depsgraph = CoreUtils._evaluated_depsgraph()
            hidden = [] if base.evaluated_get(depsgraph).is_evaluated else [base]
            try:
                if frame is not None:
                    CoreUtils.frame_player(scene)(frame)
                setup.key_block.value = weight
                with CoreUtils.visible_override(hidden):  # one hidden has its keys unmixed
                    return self._evaluated(base)
            finally:
                if frame is not None:
                    scene.frame_set(now, subframe=subframe)

    @staticmethod
    def _vertices(mesh: Any) -> Any:
        """The points of *mesh* itself (numpy, ``(n, 3)``)."""
        import numpy as np

        points = np.empty(3 * len(mesh.vertices), dtype=np.float32)
        position = mesh.attributes.get("position")
        if position is not None and len(position.data) == len(mesh.vertices):
            position.data.foreach_get("vector", points)  # the same, 30 times faster
        else:  # in Edit Mode
            mesh.vertices.foreach_get("co", points)
        return points.reshape(-1, 3)

    def _points(self, obj: Any) -> Any:
        """The points of the sculpted mesh *obj* as it is drawn (numpy, ``(n, 3)``, in its own
        space): with the edits of Edit Mode, its own shape keys and the modifiers that move
        its vertices. One that adds some (a Subdivision to look at it by) is left out.

        Raises:
            RuntimeError: It has a Multires sculpt, which is on vertices the mesh has not.
        """
        import bpy

        count = self.counts(obj)[0]
        modifiers = [m for m in obj.modifiers if m.show_viewport]
        if any(m.type == "MULTIRES" and m.total_levels for m in obj.modifiers):
            raise RuntimeError(
                "its Multires sculpt is finer than its vertices: apply the base (Apply "
                "Base) and delete the modifier"
            )
        if not modifiers and not obj.data.shape_keys:
            return self._vertices(obj.data)

        # a copy, for it is drawn whatever hides *obj*, and out of Edit Mode
        copy, mesh = obj.copy(), obj.data.copy()
        copy.data = mesh
        copy.hide_viewport = False
        try:
            bpy.context.scene.collection.objects.link(copy)
            for modifier in copy.modifiers:
                modifier.show_viewport = False
            for modifier in modifiers:
                modifier = copy.modifiers[modifier.name]
                modifier.show_viewport = True
                if len(self._evaluated(copy)) != count:
                    modifier.show_viewport = False
            return self._evaluated(copy)
        finally:
            bpy.data.objects.remove(copy)
            bpy.data.meshes.remove(mesh)

    def make_tween(
        self,
        setup: ShapeKeySetup,
        name: str,
        weight: float,
        group: str,
        frame: Optional[int] = None,
    ) -> Any:
        """The mesh is the person's alone until it is applied: a shape key has no
        in-between to connect it to, as a blendShape has."""
        import bpy

        # The values are back BEFORE the new mesh and object are linked. On a base with
        # another master key, Blender's depsgraph can evaluate this key wrong for good once a
        # driver is rebuilt, if datablocks were linked while its value was a passing one.
        points = self._shape_at(setup, weight, frame)
        self._writes()
        self._rename_what_says(setup.base)  # it gets the name its key has now
        obj = bpy.data.objects.new(name, self._mesh(setup.base, name, points))
        obj.matrix_world = setup.base.matrix_world.copy()
        # it is sculpted from the shape the morph has there, which is so its own from before
        there = [one.block for one in Correctives.of(setup) if one.weight == weight]
        shape = points - weight * Correctives.part(setup.base, setup.key_block)
        for block in there:
            if Correctives.alike(Correctives.points(block), shape):
                obj[KeyNames.MADE_TAG] = Correctives.mark(block)
        obj[KeyNames.KEY_TAG] = Correctives.mark(setup.key_block)

        link = bpy.context.scene.collection.objects.link
        link(obj)
        parent = bpy.data.objects.get(group) or bpy.data.objects.new(group, None)
        if not self.name(parent):  # new, or deleted and still in the file
            link(parent)
        obj.parent = parent
        return obj

    @staticmethod
    def _mesh(base: Any, name: str, points: Any) -> Any:
        """A new mesh with *points* and the faces of *base*."""
        import bpy

        mesh = bpy.data.meshes.new(name)
        polygons = [list(polygon.vertices) for polygon in base.data.polygons]
        mesh.from_pydata(points.tolist(), [], polygons)
        mesh.update()
        return mesh

    def _keep(self, setup: ShapeKeySetup, corrective: Any, points: Any) -> None:
        """Keep *points*, the shape the morph has in *corrective* and is about to lose, as a
        mesh that no object uses, unless a mesh there is has it.

        A muted key would stand beside its corrective, but ship: FBX, USD and a ``.ma`` take
        every key of a mesh as a morph, and only glTF leaves a muted one out. An object, though
        hidden, goes out with a whole scene. A mesh that no object uses goes out in a ``.blend``
        alone, which is the whole file, and Blender saves it for its fake user.
        """
        import bpy

        kept = [m for m in bpy.data.meshes if self.KEPT in m.name and m.use_fake_user]
        if any(Correctives.alike(self._vertices(mesh), points) for mesh in kept):
            return
        for tween in [obj for obj in self.tagged() if self._of_base(obj, setup.base)]:
            try:
                if Correctives.alike(self._points(tween), points):
                    return
            except RuntimeError:  # it cannot be read, so it is not known to have it
                continue
        name = corrective.name.encode()[: 63 - len(self.KEPT)].decode(errors="ignore")
        mesh = self._mesh(setup.base, f"{name}{self.KEPT}", points)
        mesh.use_fake_user = True
        self.displaced = [*self.displaced, mesh.name]
        self.logger.warning(
            f"The shape '{corrective.name}' had is kept as the mesh '{mesh.name}', on no object, "
            "so no export has it but one to .blend: another plays in its place, and the mesh may "
            "be the only copy"
        )

    def flaw(self, setup: ShapeKeySetup) -> Optional[str]:
        """A corrective that nothing says the weight of (:meth:`~.Correctives.cut_off`)."""
        cut = Correctives.cut_off(setup)
        if not cut:
            return None
        return (
            f"'{setup.morph}' plays wrong, and no tween of it is applied: an older version of "
            f"this tool gave its shapes names that Blender cut short, so nothing says what "
            f"weight {', '.join(map(repr, cut))} is for. Where the tween of one is gone, the "
            f"key holds the only copy of its shape: keep a copy of {setup.base.name}, delete "
            "those shape keys, then apply the tweens again. If one of these is your own, "
            "rename it instead"
        )

    def apply(
        self, setup: ShapeKeySetup, tweens: Sequence[ptk.BlendshapeTween]
    ) -> List[ptk.TweenStatus]:
        """A shape goes in where a person muted a key it plays through, too: that is theirs
        to take off, and the tween stays till then. No other's shape is lost to it, whichever
        morph the tween was matched with (:meth:`Correctives.write`). An in-between that lost
        its driver, or has another, gets the tool's (:meth:`Correctives.amiss`): one that is a
        person's own only as a shape is applied, whose neighbors it would play over."""
        statuses, sculpts = [ptk.TweenStatus.ERROR for _tween in tweens], {}
        self.displaced, self.remarks = [], []
        try:
            self._out_of_edit_mode(setup.base)
            if not tweens:
                self._takes_keys(setup.base)
        except RuntimeError as e:  # refused whole, before anything is written
            if tweens:
                self.logger.error(f"No tween is applied: {e}")
            return statuses
        self._rename_what_says(setup.base)  # the new correctives say the names of now
        names = KeyNames(self, setup.base)
        for i, tween in enumerate(tweens):
            try:
                self._takes_keys(setup.base)
                points, made = self._points(tween.obj), self.tag(tween.obj, names.MADE_TAG)
                guessed = names.is_guess(tween.obj)
                sculpts[i] = Sculpt(tween.weight, points, made, guessed)
            except (ReferenceError, RuntimeError) as e:
                self.logger.error(f"Error applying {tween.mesh}: {e}")
        amiss = Correctives.amiss(setup) if sculpts or not tweens else {}
        theirs = [one.block.name for one in Correctives.of(setup) if one.theirs]
        theirs = [name for name in theirs if name in amiss]
        if sculpts or amiss.keys() - theirs:
            self._begins()
            keep = functools.partial(self._keep, setup)
            undriven = {one.block.name: one.weight for one in Correctives.undriven(setup)}
            written = Correctives.write(setup, list(sculpts.values()), keep)
            if any(block is not None for block in written):
                theirs = []
            if amiss.keys() - theirs or any(block is not None for block in written):
                self._writes()
                Correctives.rebuild(setup, theirs)
            for i, block in zip(sculpts, written):
                if block is not None:
                    statuses[i] = ptk.TweenStatus.APPLIED
                    self._note(tweens[i].obj, block)
                    continue
                self.logger.error(
                    f"{tweens[i].mesh} is not applied: '{setup.morph}' has another shape at "
                    f"{tweens[i].weight:g}, and that it is a tween of '{setup.morph}' is a "
                    f"guess. If that is right, delete its property '{names.GUESS_TAG}': the "
                    "shape there is kept as a mesh then"
                )
            driven = [one.block.name for one in Correctives.of(setup)]
            sculpted = [sculpt.weight for sculpt in sculpts.values()]
            left = {name: at for name, at in undriven.items() if name not in driven}
            self.remarks += [
                self._left(setup, name, at, at not in sculpted) for name, at in left.items()
            ]
            put_right = [name for name in amiss if name not in theirs and name not in left]
            if put_right:
                self.remarks += [
                    f"In-betweens of '{setup.morph}' put right: "
                    f"{', '.join(f'{name!r} ({amiss[name]})' for name in put_right)}. "
                    "If one was meant as it was, undo"
                ]
        if theirs:
            self.remarks += [
                f"In-betweens of '{setup.morph}' left to a driver of your own: "
                f"{', '.join(f'{name!r} ({amiss[name]})' for name in theirs)}. The next tween "
                "applied gives them the tool's"
            ]
        for i, tween in enumerate(tweens):
            why = Correctives.held_back(setup, tween.weight)
            if why and statuses[i] is ptk.TweenStatus.APPLIED:
                self.logger.error(f"{tween.mesh} does not play: {why}")
                statuses[i] = ptk.TweenStatus.ERROR
        return statuses

    def _note(self, tween: Any, corrective: Any) -> None:
        """Say on *tween* that the shape *corrective* has is its own (``KeyNames.MADE_TAG``)."""
        mark = Correctives.mark(corrective)
        if tween.is_editable and self.tag(tween, KeyNames.MADE_TAG) != mark:
            self.set_tags(tween, {KeyNames.MADE_TAG: mark})

    def holds_target(self, setup: ShapeKeySetup) -> bool:
        """By its points: a key is a copy of the shape its target had."""
        whole = Correctives.held_back(setup) is None
        return whole and self._has_shape(setup.base, setup.morph, setup.target)

    def holder(self, setup: ShapeKeySetup, obj: Any) -> Optional[str]:
        """By its points, as :meth:`holds_target`."""
        try:
            shape = self._points(obj)
        except RuntimeError:
            return None
        keys = sorted(KeyNames(self, setup.base).masters, key=lambda key: key != setup.morph)
        blocks = setup.key_id.key_blocks
        alike = (key for key in keys if Correctives.alike(Correctives.points(blocks[key]), shape))
        return next(alike, None)

    def loose(self, setup: ShapeKeySetup) -> List[Any]:
        """One is left where a person gave the name of its key to another, and that key has
        another shape by now (:attr:`~.key_names.KeyNames.made_from`)."""
        return KeyNames(self, setup.base).loose()

    def holds(
        self, setup: ShapeKeySetup, tweens: Sequence[ptk.BlendshapeTween]
    ) -> List[bool]:
        """By its points: a corrective is a copy of what the tween's sculpt adds."""
        shapes = {}
        for i, tween in enumerate(tweens):
            try:
                shapes[i] = tween.weight, self._points(tween.obj)
            except RuntimeError:
                pass
        held = dict(zip(shapes, Correctives.holds(setup, list(shapes.values()))))
        return [held.get(i, False) for i in range(len(tweens))]

    def tagged(self) -> List[Any]:
        import bpy

        tweens = ptk.BlendshapeTween.TWEEN
        return [obj for obj in bpy.data.objects if tweens in obj.keys() and self.name(obj)]

    def owners(
        self, objs: Sequence[Any], setups: Sequence[ShapeKeySetup]
    ) -> List[Optional[ShapeKeySetup]]:
        if not setups:
            return [None for _obj in objs]
        base, by_key = setups[0].base, {setup.morph: setup for setup in setups}
        names = KeyNames(self, base)
        return [
            by_key.get(names.key_of_tween(obj)) if self._of_base(obj, base) else None
            for obj in objs
        ]

    def strays(self, setup: ShapeKeySetup) -> List[Tuple[Any, Optional[str]]]:
        """One of a file an older version saved is one too, where a key was renamed or deleted
        there and the name it has cannot be that of the key it is of."""
        names, found = KeyNames(self, setup.base), []
        for obj in [obj for obj in self.tagged() if self._of_base(obj, setup.base)]:
            if names.key_of_tween(obj):
                continue
            why, said = None, self.tag(obj, self.MORPH_TAG)
            if self.tag(obj, names.LINK_TAG) is None:
                moves = "moves what is at rest in it" if said in names.masters else "is gone"
                may_be = " or ".join(map(repr, names.may_be(obj)))
                shape = f"It may be of {may_be}" if may_be else "By its shape it is of no key there"
                why = (
                    f"says it is a tween of '{said}', which {moves}. {shape}: write the name of "
                    f"its key in its custom property '{self.MORPH_TAG}', and add "
                    f"one called '{names.LINK_TAG}' (a data-block: {setup.base.name})"
                )
            found.append((obj, why))
        return found

    def guesses(self, setup: ShapeKeySetup) -> List[Tuple[Any, str]]:
        """Of a file that an older version saved, whose tweens say a name alone, or where a
        person gave the name one says to another key."""
        names, found = KeyNames(self, setup.base), []
        for obj in [obj for obj in self.tagged() if self._of_base(obj, setup.base)]:
            key = names.key_of_tween(obj)
            if not key or not names.is_guess(obj):
                continue
            said = self.tag(obj, names.GUESS_TAG) or self.tag(obj, self.MORPH_TAG)
            by = "by its name alone" if said == key else f"though it says '{said}'"
            by += "" if names.may_be(obj, [key]) else ", yet that moves what is at rest in it"
            why = f"is taken for a tween of '{key}' {by}: a guess"
            others = ", ".join(repr(name) for name in names.masters if name != key)
            applied, taken = names.there(obj)
            if others:
                why += (
                    f". {setup.base.name} also has {others}: if it is of one of those, write "
                    f"that name in its custom property '{self.MORPH_TAG}'"
                )
                why += f" and delete the shape key '{applied[0].name}'" if applied else ""
            till = f"till you delete its property '{names.GUESS_TAG}'"
            if taken:
                why += f". '{taken[0].name}' has another shape: it is not applied, {till}"
            else:
                why += f". Finalize hides the mesh, {till}"
            found.append((obj, why))
        return found

    def _of_base(self, obj: Any, base: Any) -> bool:
        """Whether the tween *obj* is of *base*: by the base it is linked to, or by the base's
        name where it is linked to none (it is from before the link) or to one since deleted.

        An override's own tags are not saved: opened again, it is linked to what its library
        links it to, which the base overrides.
        """
        linked, override = self.tag(obj, ShapeKeySetup.LINK_TAG), base.override_library
        if linked is not None and linked in (base, override and override.reference):
            return True
        named = self.tag(obj, ptk.BlendshapeTween.BASE) == base.name
        return named and self.find(linked) is None

    def newest(self, objs: Sequence[Any]) -> Any:
        """By the number Blender gives each as it is made; in a file opened again, as it is
        read: a copy after its original."""
        return max(objs, key=lambda obj: obj.session_uid)

    def tag(self, obj: Any, name: str) -> Any:
        """A link that came through glTF is a group of names, through FBX a text: none."""
        import bpy

        value = obj.get(name)
        links = name == ShapeKeySetup.LINK_TAG
        return None if links and not isinstance(value, bpy.types.Object) else value

    def setup_tags(self, setup: ShapeKeySetup) -> Dict[str, Any]:
        return {setup.LINK_TAG: setup.base}

    def set_tags(self, obj: Any, tags: Dict[str, Any]) -> None:
        self._writes()
        for name, value in tags.items():
            obj[name] = value

    # ------------------------------------------------------------------ scene
    def show(self, obj: Any, shown: bool) -> None:
        with CoreUtils.window_context_override():  # the eye is the window layer's
            closed = shown and obj.hide_get()
            if closed or not obj.hide_viewport == obj.hide_render == (not shown):
                self._writes()
                obj.hide_viewport = obj.hide_render = not shown
            if closed:
                obj.hide_set(False)

    def delete(self, objs: Sequence[Any]) -> List[str]:
        """What stands under one is moved to the nearest above that stays, where it stands: it
        is another's. Under nothing its own transform has to say where that is, so one that a
        child would jump out from under, whose transform keys or a driver move, stays."""
        import bpy

        going = self._deletable(objs)
        if going:
            self._writes()
        for obj in going:
            under = [child for child in obj.children if child not in going]
            above = self._above(obj, going)
            for child in under:
                if above:
                    NodeUtils._hang_under(child, above)
                else:
                    place = NodeUtils._parent_space(child) @ child.matrix_basis
                    child.parent = None
                    child.matrix_basis = place
            if under:
                moved = ", ".join(child.name for child in under)
                self.logger.info(f"Moved out from under {obj.name}: {moved}")
        names = [obj.name for obj in going]
        for obj in going:  # once none has anything under it but another of them
            bpy.data.objects.remove(obj, do_unlink=True)
        group = bpy.data.objects.get(self.TWEEN_GROUP)
        if group is not None and not group.children:
            self._writes()
            bpy.data.objects.remove(group, do_unlink=True)
        return names

    def _deletable(self, objs: Sequence[Any]) -> List[Any]:
        """Those of *objs* that nothing would jump out from under (the rest logged). One that
        stays is under those above it, so they are asked again."""
        going, asked = list(dict.fromkeys(objs)), None
        while going != asked:
            asked = list(going)
            for obj in asked:
                under = [child for child in obj.children if child not in going]
                if self._above(obj, going) or not any(map(self._would_jump, under)):
                    continue
                jumps = ", ".join(child.name for child in under if self._would_jump(child))
                self.logger.warning(
                    f"Could not delete {obj.name}: under it, {jumps} is keyed, driven or "
                    "constrained: it would jump"
                )
                going.remove(obj)
        return going

    @staticmethod
    def _above(obj: Any, going: Sequence[Any]) -> Optional[Any]:
        """The nearest object above *obj* that is none of *going*."""
        above = obj.parent
        while above in going:
            above = above.parent
        return above

    @staticmethod
    def _would_jump(child: Any) -> bool:
        """Whether *child*, under nothing, would leave its place: that is in its own transform
        then, which something moves."""
        space = NodeUtils._parent_space(child)
        still = all(abs(space[r][c] - (r == c)) < 1e-6 for r in range(4) for c in range(4))
        return not still and NodeUtils._transforms_driven(child)

    def select(self, objs: Sequence[Any]) -> list:
        return CoreUtils.select(objs)

    def clean_history(self, setup: ShapeKeySetup) -> None:
        """Nothing: a shape key is data on its mesh, with no history to bake away."""

    def one_undo(self, name: str, edit: Callable[[], Any]) -> Any:
        """An edit that wrote nothing (it was refused) takes no step: Blender, unlike Maya,
        would keep an empty one. In Sculpt Mode one that wrote takes a second, before it
        (:meth:`CoreUtils.undo_chunk`)."""
        before, outer = self._written, self._step
        with CoreUtils.undo_chunk(name, may_cancel=True) as self._step:
            try:
                return edit()
            finally:
                if self._written == before:
                    self._step.cancel()
                self._step = outer

    def _begins(self) -> None:
        """The scene is about to be changed, if only for a while."""
        if self._step is not None:
            self._step.begin()

    def _writes(self) -> None:
        """The scene is changed from here on: called once what may be refused was."""
        self._begins()
        self._written += 1
