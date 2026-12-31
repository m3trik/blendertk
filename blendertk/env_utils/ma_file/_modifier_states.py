# !/usr/bin/python
# coding=utf-8
"""What shows each modifier that is a Maya deformer, as the scene is stated: its node state.

A deformer of Maya's is switched off by its *Node State* (``ptk.MaDeforms.OFF``), a modifier by the
two flags that show it, in the view and in a render (``DeformNumbers.FLAGS``): it works where either
is on. Keys and drivers play both (measured, Maya 2025 and Blender 5.1). A file is read off a scene in
which each deformer that is off at times is on, for what it does is stated whichever it is now, and
where the scene is played it plays as it does.
"""

import contextlib
from typing import Any, Collection, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.rig_utils._deform_numbers import DeformNumbers


class _Shown(NamedTuple):
    """How a modifier is shown, as the person left it."""

    modifier: Any
    #: Whether it is in the view, and in a render, now.
    flags: Tuple[bool, ...]
    #: What plays each of those (``DeformNumbers.showing``).
    played: Dict[str, List[Any]]
    #: The keys among that, as they were set.
    keys: Tuple[Any, ...]
    #: The modifier that is the deformer this is a part of.
    leads: Any


class ModifierStates:
    """Whether each modifier of the scene is shown, as it was left and as the scene plays
    (:class:`ScenePlaces`' part).

    Parameters:
        places: What states the scene (``ScenePlaces``).
    """

    #: Those kinds that are nothing in the file unless they are on as it is read, by the type of
    #: object that wears them: any other says by itself what it does, hidden or not.
    READ_ON = {"ARMATURE": ("MESH",), "HOOK": ("CURVE", "LATTICE")}

    def __init__(self, places: Any):
        self.places = places
        self._held: Dict[Tuple[Any, str], _Shown] = {}  # {(an object, a modifier's name): how it was}, of each that is on meanwhile
        self._said: Set[int] = set()  # the nodes whose state is said
        self._apart: List[Tuple[Any, str]] = []  # [(an object, a modifier's name)] of each the view and a render show otherwise

    # ------------------------------------------------------------------ as they were left
    def _of(self, modifier: Any) -> _Shown:
        return self._held.get((modifier.id_data, modifier.name)) or self._read(modifier, modifier)

    @staticmethod
    def _read(modifier: Any, leads: Any) -> _Shown:
        played = DeformNumbers.showing(modifier)
        keys = AnimUtils.get_key_curves([curve for curves in played.values() for curve in curves if curve.driver is None])
        return _Shown(modifier, tuple(getattr(modifier, flag) for flag in DeformNumbers.FLAGS), played, tuple(keys), leads)

    def off(self, modifier: Any) -> bool:
        """Whether *modifier* is hidden for good: the deformer it is, is switched off."""
        held = self._of(modifier)
        return not any(held.flags) and not held.played

    def plays(self, modifier: Any) -> bool:
        """Whether something shows and hides *modifier* as the scene plays."""
        return bool(self._of(modifier).played)

    def on(self, modifier: Any) -> bool:
        """Whether *modifier* is on in the view as the file is read, whatever it is as the scene plays."""
        return (modifier.id_data, modifier.name) in self._held or modifier.show_viewport

    def whole(self, modifier: Any) -> bool:
        """Whether what *modifier* does may be stated as one deformer: it is on in the view and in a
        render, or is off at times that its node state says."""
        return (modifier.id_data, modifier.name) in self._held or modifier.show_viewport and modifier.show_render and not self.plays(modifier)

    def alike(self, modifier: Any) -> Tuple[Any, ...]:
        """How *modifier* is shown, equal for two shown alike, now and as the scene plays."""
        held = self._of(modifier)
        return self._ways(held) if held.played else (any(held.flags),)

    @staticmethod
    def _ways(held: _Shown) -> Tuple[Any, ...]:
        """What shows *held* in the view, and in a render."""
        return tuple(tuple(map(DeformNumbers.told, held.played.get(flag, ()))) or on for flag, on in zip(DeformNumbers.FLAGS, held.flags))

    def apart(self, obj: Any) -> List[str]:
        """The names of the modifiers of *obj* that the view and a render show otherwise, and that the file holds
        as a deformer, which works where either does."""
        return [name for of, name in self._apart if of == obj and self._stated(self._of(obj.modifiers[name]).leads)]

    # ------------------------------------------------------------------ as the file is read
    def read(self, objects: Iterable[Any]) -> None:
        """Note what of *objects* is to be on while the file is read (:meth:`lifted`): each deformer that
        plays, and each hidden one that would say nothing (:attr:`READ_ON`)."""
        self._apart = []
        for obj in objects:
            for step in DeformNumbers.steps(obj):
                one = DeformNumbers.lead(step)
                shown = [self._read(modifier, modifier if modifier in one else step[0]) for modifier in step]
                hidden = obj.type in self.READ_ON.get(step[0].type, ()) and any(map(DeformNumbers.off, one))
                if hidden or any(held.played for held in shown):
                    self._held.update(((obj, held.modifier.name), held) for held in shown)
                self._apart += [(obj, held.modifier.name) for held in shown if held.modifier in one and len(set(self._ways(held))) > 1]

    def holds(self, modifier: Any) -> bool:
        """Whether *modifier* is on because the file is read (:meth:`read`)."""
        return (modifier.id_data, modifier.name) in self._held

    def on_meanwhile(self) -> Set[Tuple[Any, str]]:
        """``{(an object, a modifier's name)}`` of each that is (:meth:`holds`)."""
        return set(self._held)

    @contextlib.contextmanager
    def lifted(self) -> Iterator[None]:
        """Each that is held (:meth:`read`) on meanwhile, what plays it muted, and as it was left after."""
        try:
            for held in self._held.values():
                self._lift(held)
            yield
        finally:
            for held in self._held.values():
                self._leave(held)
            self._held, self._said = {}, set()

    @staticmethod
    def _lift(held: _Shown) -> None:
        for curve in (curve for curves in held.played.values() for curve in curves):
            curve.mute = True
        for flag in DeformNumbers.FLAGS:
            setattr(held.modifier, flag, True)

    @staticmethod
    def _leave(held: _Shown) -> None:
        for flag, on in zip(DeformNumbers.FLAGS, held.flags):
            setattr(held.modifier, flag, on)
        for curve in (curve for curves in held.played.values() for curve in curves):
            curve.mute = False

    def _stand(self) -> None:
        """Have the scene stand at its frame as its modifiers are now."""
        scene = self.places.scene
        CoreUtils.frame_player(scene)(scene.frame_current, scene.frame_subframe)

    @contextlib.contextmanager
    def live(self, but: Collection[Any] = ()) -> Iterator[None]:
        """Each as the person left it meanwhile, but those of *but*, by what plays it: to play the scene."""
        given = [held for held in self._held.values() if held.modifier not in but]
        if not given:
            yield
            return
        try:
            for held in given:
                self._leave(held)
            self._stand()
            yield
        finally:
            for held in given:
                self._lift(held)
            self._stand()

    def settle(self) -> None:
        """Leave as it was each that the file states by no deformer: what it does is read as it plays."""
        given = [at for at, held in self._held.items() if not self._stated(held.leads)]
        for at in given:
            self._leave(self._held.pop(at))
        if given:
            self._stand()

    def _stated(self, modifier: Any) -> bool:
        """Whether the file holds a deformer for *modifier*."""
        places, obj = self.places, modifier.id_data
        node = places.nodes.get(obj)
        if node is None:
            return False
        if obj.type in ("CURVE", "LATTICE"):
            return places.hooks.states(modifier)
        return modifier.object in places._arms(node) if modifier.type == "ARMATURE" else places.bends.stated(modifier)

    def lost(self, obj: Any) -> List[str]:
        """The names of the modifiers of *obj* that are hidden for good and that the file holds nothing of."""
        return [modifier.name for modifier in obj.modifiers if self.off(modifier) and not (self._stated(self._of(modifier).leads) or self._beside(modifier))]

    def _beside(self, modifier: Any) -> bool:
        """Whether *modifier* is a part of what else the file says of its object: how smooth it is shown, its skin."""
        return modifier.type != "ARMATURE" and self.places.stated(modifier)

    # ------------------------------------------------------------------ as it plays, and in the file
    def reads(self, obj: Any) -> Iterator[Tuple[str, Any]]:
        """``(a modifier's name, what reads whether it is shown now)`` of each of *obj* that plays."""
        for (of, name), held in self._held.items():
            if of == obj and held.played:
                yield name, lambda modifier=held.modifier: (self.works(modifier),)

    @staticmethod
    def works(modifier: Any) -> float:
        """1 where *modifier* is shown now, in the view or in a render; 0 where it is not."""
        return float(not DeformNumbers.off(modifier))

    def state(self, node: Any, modifier: Any) -> None:
        """Say of the deformer *node*, which *modifier* is, whether it is off, and what plays that; once, where
        several are one."""
        places, held = self.places, self._of(modifier)
        if node.id in self._said or any(held.flags) and not held.played:
            return
        self._said.add(node.id)
        rows = places.values.get(("state", modifier.id_data, modifier.name))
        works = np.array([float(any(held.flags))]) if rows is None else np.asarray(rows, "f8").ravel()
        self.say(node, 1.0 - works, [curve.with_values_mapped(-1.0, 1.0) for curve in held.keys] if held.played else None)

    def say(self, node: Any, idle: Sequence[float], keys: Optional[Sequence[Any]] = None, off: int = ptk.MaDeforms.OFF[0]) -> None:
        """Say of the deformer *node* that it is switched *off* where *idle* is 1, now and at each frame
        sampled, by the *keys* that play that; ``None``, where nothing does."""
        if idle[0]:
            self.places.ma.put(node, "nds", off)
        if keys is not None:
            self.places.animate(node, "nds", f"{node.name}_nodeState", "animCurveTU", off * np.asarray(idle), [curve.with_values_mapped(off) for curve in keys])


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
