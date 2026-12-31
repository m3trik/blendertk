# !/usr/bin/python
# coding=utf-8
"""Where each number of a Maya deformer lies on the modifier that is it here (:class:`DeformNumbers`)."""

import itertools
import math
from typing import Any, Callable, Collection, Dict, Iterable, List, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.node_utils._node_groups import NodeGroup, NodeInputs


class DeformNumbers:
    """The numbers of an object's modifiers that a rig graph drives (``ptk.MaDeformNumbers``)
    and a scene keys: one table for them all, of whatever kind the modifier is."""

    #: The node groups that are a Maya deformer, by how their names begin: each number of it is
    #: an input, called as Maya calls it.
    GROUPS = ("maya_ffd", "maya_cluster", "maya_softMod", "maya_deltaMush", "maya_wire", "maya_skin_envelope", "maya_deform")
    #: What a Simple Deform is set by, one number that plays several of a ``nonLinear``.
    FACTOR = "factor"
    TURN = math.degrees(1.0)
    #: What shows a modifier, in the view and in a render. The two, of all the modifiers that together
    #: are one deformer (:meth:`steps`), are its node state: it works where either is on.
    FLAGS = ("show_viewport", "show_render")
    #: The kinds of modifier that are a deformer and hold no other number a rig drives.
    PLAIN = ("ARMATURE", "HOOK", "CORRECTIVE_SMOOTH")
    #: The node groups beside an Armature that are a part of its skin, by how their names begin.
    SKINNED = ("maya_skin_held", "maya_own_move", "maya_skin_envelope")

    @classmethod
    def held(cls, modifier: Any) -> Dict[str, Tuple[str, float]]:
        """``{a number, as Maya calls it: (its path on the object, what it is times there)}`` of
        *modifier*; nothing of one that is no Maya deformer."""
        if modifier.type == "LATTICE":
            return {ptk.MaDeformNumbers.ENVELOPE: (modifier.path_from_id("strength"), 1.0)}
        if modifier.type == "SIMPLE_DEFORM":
            turns = modifier.deform_method in ("TWIST", "BEND")
            return {cls.FACTOR: (modifier.path_from_id("angle" if turns else "factor"), cls.TURN if turns else 1.0)}
        if modifier.type != "NODES" or modifier.node_group is None or not modifier.node_group.name.startswith(cls.GROUPS):
            return {}
        inputs = NodeInputs(modifier)
        return {
            name: (inputs.path(name), cls.TURN if name in ptk.MaNonLinear.ANGLES else 1.0)
            for name in NodeGroup.sockets(modifier.node_group)
            if name in ptk.MaDeformNumbers.SETTINGS
        }

    @classmethod
    def reads(cls, modifier: Any) -> Optional[Callable[[], Tuple[float, ...]]]:
        """What reads each number of *modifier* now, in the order of :meth:`held`, a Simple
        Deform's limits after it; ``None`` where it has none."""
        paths = [path for path, _times in cls.held(modifier).values()]
        if not paths:
            return None
        obj, limits = modifier.id_data, modifier.type == "SIMPLE_DEFORM"
        return lambda: (*(float(obj.path_resolve(path)) for path in paths), *(modifier.limits if limits else ()))

    @classmethod
    def plays(cls, modifier: Any, but: Collection[str] = ()) -> bool:
        """Whether a key or a driver sets anything of *modifier* other than its inputs *but*, and what shows
        it (:meth:`showing`)."""
        but = {*(NodeInputs(modifier).path(name) for name in but), *cls.flags([modifier])}
        return any(curve.data_path not in but for curve in cls._playing(modifier))

    @staticmethod
    def _playing(modifier: Any) -> List[Any]:
        """The F-curves and the drivers that set anything of *modifier*."""
        from blendertk.core_utils._core_utils import CoreUtils

        obj, stem = modifier.id_data, modifier.path_from_id()
        anim = obj.animation_data
        held = (*CoreUtils.animating_fcurves(obj), *anim.drivers) if anim is not None else ()
        return [curve for curve in held if curve.data_path.startswith(stem)]

    @classmethod
    def driven(cls, modifier: Any) -> Tuple[Any, ...]:
        """What drives the numbers of *modifier*, equal for two that one thing drives alike: only
        then are they one deformer of two meshes, however alike they play now."""
        paths = {path: name for name, (path, _times) in cls.held(modifier).items()}
        curves = modifier.id_data.animation_data.drivers if paths and modifier.id_data.animation_data else ()
        return tuple(sorted((paths[curve.data_path], cls.told(curve)) for curve in curves if curve.data_path in paths))

    @staticmethod
    def told(curve: Any) -> str:
        """All an F-curve, or a driver, says of the property it sets: equal for two that set theirs alike."""
        points = [(point.co[:], point.interpolation, point.handle_left[:], point.handle_right[:]) for point in curve.keyframe_points]
        ends = lambda var: [(end.id and end.id.as_pointer(), end.data_path, end.bone_target, end.transform_type, end.transform_space, end.rotation_mode) for end in var.targets]  # noqa: E731
        driver = curve.driver
        by = None if driver is None else (driver.type, driver.expression, [(var.name, var.type, ends(var)) for var in driver.variables])
        return repr((points, curve.extrapolation, len(curve.modifiers), by))

    @classmethod
    def tie(cls, modifier: Any, step: Any, nodes: Any, shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Say what each number of the deformer *step*, which *modifier* is, keys: *shapes*, by
        what *nodes*, the file's ``ptk.MaNodes``, names it with (``ptk.MaNodes.weighed``)."""
        for name, (path, times) in cls.held(modifier).items():
            shapes.setdefault(nodes.weighed(step, name), []).append(((modifier.id_data, path), (1.0 / times, 0.0)))

    @classmethod
    def switch(cls, modifiers: Sequence[Any], step: Any, nodes: Any, shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Have *modifiers*, which together are the deformer *step*, work as it does: hidden, in the view
        and in a render, where it is switched off now, and shown again as its node state plays that
        (*shapes*, *nodes*: as :meth:`tie` takes them)."""
        works = not ptk.MaDeforms.off(nodes.values, step)
        for modifier in modifiers:
            for flag in cls.FLAGS:
                setattr(modifier, flag, works)
        if nodes.values.source(step, ptk.MaDeformNumbers.STATE) is not None:
            held = shapes.setdefault(nodes.weighed(step, ptk.MaDeformNumbers.STATE), [])
            held += [((modifiers[0].id_data, path), (1.0, 0.0)) for path in cls.flags(modifiers)]

    @classmethod
    def off(cls, modifier: Any) -> bool:
        """Whether *modifier* is hidden, in the view and in a render: the deformer it is, is switched off."""
        return not any(getattr(modifier, flag) for flag in cls.FLAGS)

    @classmethod
    def showing(cls, modifier: Any) -> Dict[str, List[Any]]:
        """``{one of :attr:`FLAGS` that plays: the F-curve and the driver that set it}`` of *modifier*."""
        flags, out = dict(zip(cls.flags([modifier]), cls.FLAGS)), {}
        for curve in cls._playing(modifier):
            if curve.data_path in flags and not curve.mute:
                out.setdefault(flags[curve.data_path], []).append(curve)
        return out

    @classmethod
    def idle(cls, modifier: Any) -> bool:
        """Whether *modifier* is hidden, in the view and in a render, and nothing shows it as the scene plays."""
        return cls.off(modifier) and not cls.showing(modifier)

    @classmethod
    def flags(cls, modifiers: Iterable[Any]) -> List[str]:
        """The paths of the :attr:`FLAGS` of *modifiers*, each on the object that wears it."""
        return [f"{modifier.path_from_id()}.{flag}" for modifier in modifiers for flag in cls.FLAGS]

    @classmethod
    def _grouped(cls, modifier: Any, names: Tuple[str, ...]) -> bool:
        return modifier.type == "NODES" and modifier.node_group is not None and modifier.node_group.name.startswith(names)

    @classmethod
    def steps(cls, obj: Any) -> List[List[Any]]:
        """The modifiers of *obj* that are deformers, first to first, each with those that are one with
        it: the Armatures of one skin with what stands about them (:attr:`SKINNED`), the hooks of one
        cluster (``Hooks``: one for each share it takes), each named for what it is."""
        from blendertk.core_utils._core_utils import CoreUtils

        modifiers, out = list(getattr(obj, "modifiers", ())), []
        name = lambda modifier: CoreUtils.strip_dup_suffix(modifier.name)  # noqa: E731
        for at, modifier in enumerate(modifiers):
            last = out[-1] if out else ()
            if modifier.type in ("ARMATURE", "HOOK") and last and modifiers[at - 1] is last[-1] and last[0].type == modifier.type and name(last[0]) == name(modifier):
                last.append(modifier)
            elif modifier.type in cls.PLAIN or cls.held(modifier) and not cls._grouped(modifier, cls.SKINNED):
                out.append([modifier])
        for step in out:
            if step[0].type == "ARMATURE":
                at = modifiers.index(step[0]), modifiers.index(step[-1])
                for beside, way in ((modifiers[at[1] + 1 :], 1), (modifiers[: at[0]][::-1], -1)):
                    step += itertools.takewhile(lambda modifier: cls._grouped(modifier, cls.SKINNED), beside)
        return out

    @classmethod
    def lead(cls, step: Sequence[Any]) -> List[Any]:
        """Those of *step* (:meth:`steps`) that are the deformer, less what stands about them."""
        return [modifier for modifier in step if modifier.type == step[0].type] if step[0].type in cls.PLAIN else [*step[:1]]

    @classmethod
    def words(cls, obj: Any) -> Dict[str, Tuple[Any, str]]:
        """``{what a graph calls it: (the modifier, the number of it)}`` of each number of *obj*'s
        modifiers (``ptk.MaDeformNumbers.word``): of a curve's or a lattice's, whether each works alone."""
        return {word: (modifiers[0], name) for word, (modifiers, name) in cls._words(obj).items()}

    @classmethod
    def _words(cls, obj: Any) -> Dict[str, Tuple[List[Any], str]]:
        from blendertk.core_utils._core_utils import CoreUtils

        held = []
        for modifiers in cls.steps(obj):
            numbers = (*cls.held(modifiers[0]), ptk.MaDeformNumbers.STATE)
            held.append((modifiers[0].name, modifiers, numbers if obj.type == "MESH" else numbers[-1:]))
            held += [(eased.name, [eased], tuple(cls.held(eased))) for eased in modifiers[1:] if obj.type == "MESH" and cls.held(eased)]
        named = ptk.MaDeformNumbers.words(CoreUtils.strip_dup_suffix(name) for name, *_held in held)
        return {f"{word}:{number}": (modifiers, number) for word, (_name, modifiers, numbers) in zip(named, held) for number in numbers}

    @classmethod
    def of(cls, obj: Any) -> Dict[str, Tuple[str, float]]:
        """``{the path of a number on *obj*: (its word, what it is times there)}`` of each of its
        modifiers'; a node state lies at several (:attr:`FLAGS`)."""
        return {
            path: (f"{ptk.MaDeformNumbers.DEFORMERS}:{word}", times)
            for word, (modifiers, name) in cls._words(obj).items()
            for path, times in ([(path, 1.0) for path in cls.flags(modifiers)] if name == ptk.MaDeformNumbers.STATE else [cls.held(modifiers[0])[name]])
        }


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
