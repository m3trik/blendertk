# !/usr/bin/python
# coding=utf-8
"""What a join does to objects by their modifiers, of which it keeps the first object's alone."""
import numpy as np
import pythontk as ptk

from blendertk.node_utils._node_groups import NodeInputs


class JoinedModifiers:
    """Read before a join, asked after it: what the objects lost, and whether the whole has another shape.

    What an object has and the first has not is lost, told by the settings. Where nothing is, a modifier they
    share may still give the joined mesh another shape: a Mirror goes by the place of its object, an Array by
    the whole mesh, a node group by whatever it reads. No list of types can say so (two mirrors in one plane
    change nothing), so the shape is looked at.

    Parameters:
        objects: The mesh objects, the one that stays first.
    """

    #: How many points of a shape are looked for in another.
    POINTS = 1000

    def __init__(self, objects):
        kept, others = objects[0], objects[1:]
        stay = [self._settings(m) for m in kept.modifiers]
        rigs = [m.object for m in kept.modifiers if m.type == "ARMATURE"]
        self.lost, shared = [], False
        for other in others:
            worn = [(m, self._settings(m) in stay) for m in other.modifiers if m.type != "ARMATURE" or m.object]
            went = [self._called(m, rigs) for m, stays in worn if not stays]
            if went:
                self.lost.append(f"{other.name} lost {', '.join(went)}")
            shared = shared or any(stays and m.type != "ARMATURE" for m, stays in worn)
        self._shape = self._points(objects) if shared and not self.lost else None

    def said(self, joined) -> str:
        """What there is to say of *joined*, the mesh they became, or ``""``: ``"box lost the skin on Rig,
        Solidify"``, ``"the whole has another shape under Mirror"``."""
        if self._shape is None or self._same(self._shape, self._points([joined])):
            return "; ".join(self.lost)
        return f"the whole has another shape under {', '.join(m.name for m in joined.modifiers)}"

    @classmethod
    def _same(cls, was, now) -> bool:
        """Whether two shapes, ``(n, 3)`` points each, are one: every point of either is in the other."""
        if not len(was) or not len(now):
            return len(was) == len(now)
        within = 1e-4 * np.abs(was).max()
        return all(
            ptk.PointCloud.nn_query(there, here[:: len(here) // cls.POINTS + 1])[0].max() <= within
            for here, there in ((was, now), (now, was))
        )

    @staticmethod
    def _settings(modifier):
        """The type of *modifier* and what is set on it, less what only shows it another way in the interface."""
        told = ("name", "is_active", "use_pin_to_last", "use_apply_on_spline")
        held = {}
        for name in (p.identifier for p in modifier.bl_rna.properties if not p.is_readonly):
            if name in ("show_viewport", "show_render") or not (name in told or name.startswith(("show_", "open_"))):
                held[name] = getattr(modifier, name)
        if modifier.type == "NODES":
            inputs = NodeInputs(modifier)  # what its node group is given
            held.update(inputs, taken=[inputs.attribute(key) for key in inputs])
        return modifier.type, {k: list(v) if "array" in type(v).__name__.lower() else v for k, v in held.items()}

    @staticmethod
    def _called(modifier, rigs):
        """What the loss of *modifier* is called, where the object that stays is on *rigs*."""
        if modifier.type != "ARMATURE":
            return modifier.name
        return f"{'its settings for ' if modifier.object in rigs else ''}the skin on {modifier.object.name}"

    @staticmethod
    def _points(objects):
        """The points of *objects* in the world, as their modifiers show them: ``(n, 3)``."""
        from blendertk.edit_utils.components import Components  # it is made of EditUtils, which asks this

        return Components.get_world_triangles(objects)[0]
