# !/usr/bin/python
# coding=utf-8
"""A mesh's, or a curve's, shape keys as the weights a rig graph names, and the in-betweens they play."""

from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._rig_utils import RigUtils


class ShapeSet(NamedTuple):
    """Shape keys that are one blend shape of Maya's (``ShapeWeights.sets``)."""

    names: List[str]  # in their order
    called: str  # empty: nothing says
    off: int  # the node state it is switched off in for good; 0: none
    hidden: List[str]  # the keys that move nothing by themselves
    groups: List[Dict[str, Any]] = []  # what those were sorted into (``ptk.MaBlendShape.groups``)


class ShapeWeights:
    """A ``Key``'s shape keys, each a weight a graph calls by its word
    (``ptk.MaShapeWeights.words``), but one that is an in-between of another.

    Maya's target has any number of shapes along its one weight; a shape key has one. So an
    in-between is a key beside its target's: what it adds to that where it is whole
    (``ptk.MaShapeWeights.apart``), played by the target's own value through a driver
    (:meth:`play`). The target's value is the weight as it is, for a person to key and for a
    rig to drive. Any such set is read back so (:meth:`steps`), whoever made its drivers:
    ``Correctives``' own are.
    """

    #: How far a slider's ends may stand from nothing: Blender takes no more, and Maya's own.
    MOST = 10.0

    @staticmethod
    def of(obj: Any) -> Any:
        """The ``Key`` of the mesh, the curve or the lattice *obj* draws; ``None`` for one with none, and for anything else."""
        return getattr(obj.data, "shape_keys", None) if getattr(obj, "type", "") in ("MESH", "CURVE", "LATTICE") else None

    @classmethod
    def words(cls, keys: Any) -> Dict[str, str]:
        """``{a shape key's name: the word a graph calls its weight by}``, in order: of each but
        the first, which the others are told from, and an in-between, which has none of its own."""
        beside = {name for _last, steps in cls.steps(keys).values() for name in steps}
        names = [block.name for block in keys.key_blocks[1:] if block.name not in beside]
        return dict(zip(names, ptk.MaShapeWeights.words(names)))

    @classmethod
    def stated(cls, keys: Any) -> Dict[str, Tuple[str, float]]:
        """``{the path of a number on *keys*: (its word, what it is times there)}`` of the value of each
        (:meth:`words`), and of the mute of each and of its in-betweens: the node state of the blend
        shape it is of, which switches them all."""
        words, beside, out = cls.words(keys), cls.steps(keys), {}
        for name, word in words.items():
            out[keys.key_blocks[name].path_from_id("value")] = f"{ptk.MaShapeWeights.WEIGHTS}:{word}", 1.0
            state = f"{ptk.MaShapeWeights.WEIGHTS}:{word}:{ptk.MaDeformNumbers.STATE}"
            out.update((keys.key_blocks[of].path_from_id("mute"), (state, 1.0)) for of in (name, *beside.get(name, (0.0, ()))[1]))
        return out

    @classmethod
    def slides(cls, holder: Any, path: str) -> Optional[Tuple[float, float]]:
        """What the slider of the value *path* of the ``Key`` *holder* holds it between, as it does
        whatever plays it; ``None`` for an open one (:meth:`free`), and for any other property."""
        if getattr(holder, "id_type", "") != "KEY" or not path.endswith("].value"):
            return None
        block = holder.path_resolve(path.rpartition(".")[0])
        return None if cls.free(block) else (block.slider_min, block.slider_max)

    # ------------------------------------------------------------------ in-betweens
    @classmethod
    def played(cls, keys: Any) -> Set[str]:
        """The paths of the value and of the mute of each of *keys* that is an in-between
        (:meth:`steps`): what its target's own say."""
        return {keys.key_blocks[name].path_from_id(what) for _last, steps in cls.steps(keys).values() for name in steps for what in ("value", "mute")}

    @classmethod
    def play(cls, block: Any, by: Any, fulls: Iterable[float], full: float) -> None:
        """Have the shape key *block* play the in-between whole at *full* of the target whose own
        key is *by*, whole at each of *fulls*: the target's value, through what of the in-between
        it shows (``ptk.MaShapeWeights.hat``), as straight on past both ends as Maya goes."""
        rows = ptk.MaShapeWeights.hat(fulls, full)
        near, times = min(b[0] - a[0] for a, b in zip(rows, rows[1:])), 1.0
        while near * times < 2.0 * RigUtils.KEYS_APART:  # two keys that near are one to Blender
            times *= 10.0
        fc = RigUtils._driver_add(block, "value")
        fc.driver.type = "SCRIPTED"
        RigUtils.add_prop_var(fc, "w", by.id_data, by.path_from_id("value"), id_type="KEY")
        fc.driver.expression = "w" if times == 1.0 else f"w * {times!r}"
        fc.keyframe_points.add(len(rows))
        for key, (weight, much) in zip(fc.keyframe_points, rows):
            key.co = weight * times, much
            key.interpolation = "LINEAR"
        fc.extrapolation = "LINEAR"
        fc.update()
        block.slider_min, block.slider_max = -cls.MOST, cls.MOST

    @classmethod
    def steps(cls, keys: Any) -> Dict[str, Tuple[float, Dict[str, float]]]:
        """``{a shape key: (the place its own shape is told from, {the name of an in-between of
        it: where that is whole})}`` of each of *keys* that has any: other keys its value alone
        plays, muted and masked as it is, that together show at each value what a target's do."""
        blocks, found = keys.key_blocks, {}
        drivers = [fc for fc in keys.animation_data.drivers if not fc.mute] if keys.animation_data else []
        named = {block.path_from_id("value"): block.name for block in blocks[1:]} if drivers else {}
        for fc in drivers:
            name, read = named.get(fc.data_path), fc.driver.variables[0] if len(fc.driver.variables) == 1 else None
            if name is None or read is None or read.type != "SINGLE_PROP" or read.targets[0].id != keys:
                continue
            by = named.get(read.targets[0].data_path)
            if by not in (None, name):
                found.setdefault(by, {})[name] = fc
        out = {}
        for by, plays in found.items():
            main = blocks[by]
            held = {name: cls._shows(fc, blocks[name], main) for name, fc in plays.items() if (cls.hidden(blocks[name]), blocks[name].vertex_group) == (cls.hidden(main), main.vertex_group)}
            if any(by in others for others in found.values()) or len(held) != len(plays) or None in held.values():
                continue
            steps = ptk.MaShapeWeights.steps_of(held, (main.slider_min, main.slider_max))
            if steps is not None:
                out[by] = steps
        return out

    @classmethod
    def _shows(cls, fc: Any, block: Any, by: Any) -> Optional[Tuple[Any, Tuple[float, ...]]]:
        """``(how much of *block* a value of *by* shows, the values that turns at)`` as the driver
        *fc* computes it from the one it reads; ``None`` where the graph has no words for that."""
        name = fc.driver.variables[0].name
        text = fc.driver.expression if fc.driver.type == "SCRIPTED" else name
        expr = ptk.RigExpr.from_python(text, [name])
        if expr is None:
            return None
        fit, curved = ptk.RigExpr.affine(expr), len(fc.keyframe_points) or len(fc.modifiers)
        if fit is not None and not curved:
            return None  # one straight line: a weight that goes with another, no shape on its way

        def shown(value: float) -> float:
            try:
                much = ptk.RigExpr.value(expr, {name: value})
            except (ArithmeticError, ValueError):
                return float("nan")
            much = fc.evaluate(much) if curved else much
            return much if cls.free(block) else min(max(much, block.slider_min), block.slider_max)

        if len(fc.keyframe_points) and fit is not None and fit[0] and fit[1] and not len(fc.modifiers):
            return shown, tuple((key.co[0] - fit[2]) / fit[1] for key in fc.keyframe_points)
        # In words, or through a curve's modifiers: where it stops going straight, by the thousandth.
        first, last = (ptk.MaShapeWeights.item(end) for end in (by.slider_min, by.slider_max))
        rows = [shown((item - 5000) / 1000.0) for item in range(first, last + 1)]
        turns = [first + at for at in range(1, len(rows) - 1) if not abs(rows[at + 1] - 2.0 * rows[at] + rows[at - 1]) <= 1e-6]
        return shown, tuple((item - 5000) / 1000.0 for item in (first, *turns, last))

    #: What a value that shows as much as a shape key does is played by (:meth:`lead`).
    LED = "w * (1 - m)"

    @classmethod
    def lead(cls, obj: Any, path: str, block: Any) -> None:
        """Have the value *path* of *obj* be how much the shape key *block* shows: its value, and
        nothing while it is muted."""
        fc = RigUtils._driver_add(obj, path)
        fc.driver.type, fc.driver.expression = "SCRIPTED", cls.LED
        for name, of in (("w", "value"), ("m", "mute")):
            RigUtils.add_prop_var(fc, name, block.id_data, block.path_from_id(of), id_type="KEY")

    @classmethod
    def leads(cls, fc: Any) -> str:
        """The name of the shape key the driver *fc* has a value of an object that wears it show
        as much as (:meth:`lead`); empty for any other driver."""
        keys, reads = cls.of(fc.id_data), {var.name: var.targets[0] for var in fc.driver.variables if var.type == "SINGLE_PROP"}
        if fc.mute or keys is None or fc.driver.expression != cls.LED or set(reads) != {"w", "m"} or len(fc.keyframe_points) or len(fc.modifiers):
            return ""
        named = {block.path_from_id("value"): block for block in keys.key_blocks[1:]}
        block = named.get(reads["w"].data_path)
        alike = block is not None and reads["m"].data_path == block.path_from_id("mute") and all(target.id == keys for target in reads.values())
        return block.name if alike else ""

    # ------------------------------------------------------------------ what a value is held in
    @staticmethod
    def hidden(block: Any) -> Any:
        """What mutes the shape key *block* as the scene plays, equal for two muted alike
        (``DeformNumbers.told``); else whether it is muted for good."""
        plays = NodeSwitches.plays(block.id_data, block.path_from_id("mute"))
        return block.mute if plays is None else DeformNumbers.told(plays)

    @classmethod
    def sets(cls, keys: Any, names: Iterable[str]) -> List[ShapeSet]:
        """The *names* of shape keys of *keys* as the blend shapes of Maya's they are: apart by the one each
        was of (``NodeUtils.MAYA_BLENDS_PROP``), then by what mutes them (:meth:`hidden`), which is its node
        state. One muted for good is hidden in the first of its lot, by itself or with another that is not;
        those of one that was switched off for good are muted by that, until a person shows one."""
        blocks, wanted, out = keys.key_blocks, {*names}, []
        told, left = keys.get(NodeUtils.MAYA_BLENDS_PROP) or (), [block.name for block in blocks if block.name in wanted]
        for at, was in enumerate((*told, {})):
            of, lots = [name for name in left if name in was.get("targets", left)], {}
            left = [name for name in left if name not in of]
            for name in of:
                lots.setdefault(cls.hidden(blocks[name]), []).append(name)
            still = lots.pop(True, [])
            shown = lots or any(cls.hidden(blocks[name]) is not True for name in was.get("targets", ()) if name in blocks)
            off, sets = 0 if shown else was.get("state", 0), list(lots.values()) or [[]]
            sets[0] += still
            called = keys.name if at == 0 else was.get("name", "")
            muted = [name for name in still if name in was.get("hidden", ())] if off else still
            groups = [{**group, "targets": [*group["targets"]]} for group in was.get("groups", ())]
            out += [ShapeSet(sorted(lot, key=blocks.find), *(("", off, muted) if index else (called, off, muted, groups))) for index, lot in enumerate(sets) if lot]
        return sorted(out, key=lambda one: blocks.find(one.names[0]))

    @classmethod
    def free(cls, block: Any) -> bool:
        """Whether the slider of *block* holds its value to nothing Maya's own would not."""
        return block.slider_min <= -cls.MOST and block.slider_max >= cls.MOST

    @classmethod
    def overshot(cls, block: Any, low: float, high: float) -> Dict[str, str]:
        """``{the shape key *block*, named: how far a weight that goes from *low* to *high* takes
        it}``, where that is past what Blender lets one be (:attr:`MOST`), which holds it there."""
        far = max(low, high, key=abs)
        return {f"{block.id_data.name}.{block.name}": f"to {far:.4g}"} if abs(far) > cls.MOST * (1.0 + 1e-6) else {}

    @classmethod
    def opened(cls, low: float, high: float, ends: Tuple[float, float] = (0.0, 1.0)) -> Tuple[float, float]:
        """The ends of a slider for a weight that goes from *low* to *high*: *ends*, Blender's own
        where a person set none, moved only as far as that needs."""
        return max(-cls.MOST, min(ends[0], low)), min(cls.MOST, max(ends[1], high))

    @classmethod
    def slide(cls, block: Any, low: float, high: float) -> None:
        """Have the slider of the shape key *block* go from *low* to *high*."""
        block.slider_min, block.slider_max = -cls.MOST, cls.MOST  # neither end passes the other
        block.slider_min, block.slider_max = low, high

    # ------------------------------------------------------------------ what each is told from
    @staticmethod
    def relate(keys: Any, told: Dict[str, str]) -> None:
        """Have each shape key of *keys* that *told* names stand on the one it says (its
        *Relative To*), adding to that what it added to the first."""
        blocks, told = keys.key_blocks, {name: to for name, to in told.items() if to in keys.key_blocks}
        for name in list(told):  # a circle of them stands on nothing: one of it is told from the first still
            above, to = {name}, told[name]
            while to in told and to not in above:
                above.add(to)
                to = told[to]
            if to in above:
                del told[name]

        def points(name: str) -> Any:
            held = np.empty(len(blocks[name].data) * 3, "f4")
            blocks[name].data.foreach_get("co", held)
            return held

        first = points(blocks[0].name)
        own = {name: points(name) for name in {*told, *told.values()}}

        def stands(name: str) -> Any:
            return own[name] + (stands(told[name]) - first if name in told else 0.0)

        for name, to in told.items():
            blocks[name].data.foreach_set("co", stands(name))
            blocks[name].relative_key = blocks[to]


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
