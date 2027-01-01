# !/usr/bin/python
# coding=utf-8
"""How much a deformer takes of each point, both ways (:class:`Shares`)."""

from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Sequence

import numpy as np

from blendertk.node_utils._node_groups import NodeInputs
from blendertk.rig_utils._deform_numbers import DeformNumbers


class Shares:
    """What is painted on a deformer: here a vertex group its modifier takes, in the file its
    weights and, where it is given some of the points alone, a component tag that names them.

    Parameters:
        places: What states the scene (``ScenePlaces``, played).
    """

    #: The input of a node group that is each point's share.
    INPUT = ("weight", "NodeSocketFloat", 1.0)

    def __init__(self, places: Any):
        self.places = places
        self._tags: Dict[int, int] = {}  # {a mesh that is deformed: how many of its points' sets it states}

    # ------------------------------------------------------------------ made
    @staticmethod
    def paint(obj: Any, name: str, shares: Any) -> str:
        """The vertex group of *obj* that holds *shares*, one of each point, called *name*; empty
        where each is whole, which needs none."""
        if (shares == 1.0).all():
            return ""
        group = obj.vertex_groups.new(name=name)
        for share in np.unique(shares[shares != 0.0]):
            group.add(np.flatnonzero(shares == share).tolist(), float(share), "REPLACE")
        return group.name

    @classmethod
    def wear(cls, modifier: Any, shares: Any, name: str = INPUT[0]) -> None:
        """Have the input *name* of *modifier*'s group, which is each point's share, take *shares* of its
        mesh, one of each point."""
        named = cls.paint(modifier.id_data, modifier.name if name == cls.INPUT[0] else f"{modifier.name}.{name}", shares)
        if named:
            NodeInputs(modifier).take(name, named)

    # ------------------------------------------------------------------ stated
    @staticmethod
    def of(obj: Any, named: str, invert: bool = False) -> Any:
        """How much the vertex group *named* of *obj* holds of each point: nothing where there is
        no such group."""
        out, group = np.zeros(len(obj.data.vertices)), obj.vertex_groups.get(named)
        for vertex in obj.data.vertices if group is not None else ():
            for held in vertex.groups:
                if held.group == group.index:
                    out[vertex.index] = float(f"{held.weight:.7g}")
        return 1.0 - out if invert else out

    @classmethod
    def read(cls, modifier: Any, name: str = INPUT[0]) -> Optional[Any]:
        """How much *modifier* takes of each point by its input *name* (:meth:`wear`); ``None``: all of
        each."""
        inputs = NodeInputs(modifier)
        named = inputs.attribute(name)
        out = cls.of(modifier.id_data, named) if named else np.full(len(modifier.id_data.data.vertices), float(inputs[name]))
        return None if (out == 1.0).all() else out

    def state(self, held: Any, name: str, node: Any, at: int, shares: Optional[Any], given: Any = None) -> None:
        """Say that the deformer *node*, called *name*, takes *shares* of the mesh *held*, its
        geometry *at*, or all of each. *given*: which points it is given, a flag of each, or
        ``True`` of all; ``None``: where that is all the same, as Maya's own tool has it, which
        paints none and is given some."""
        if shares is None and (given is None or given is True):
            return
        ma, shares = self.places.ma, np.ones(len(given)) if shares is None else shares
        if given is None:
            given = shares != 0.0 if np.isin(shares, (0.0, 1.0)).all() and shares.any() else True
            shares = np.where(given, shares, 1.0)
        given = np.arange(len(shares)) if given is True else np.flatnonzero(given)
        if len(given) < len(shares):
            ma.put(node, f"ip[{at}].gtg", self._tag(held, name, given), kind="string")
        if (shares != 1.0).any():
            ma.run(node, f"wl[{at}].w[]", [ma.word(float(share)) for share in self.places.parts.counted(held, shares)])

    #: ``{a number of a deformer that is no setting of its own kind: (its short name, what it is
    #: unset, the curve that keys it)}``.
    EASES = {"envelope": ("en", 1.0, "animCurveTU"), "falloffRadius": ("fr", 5.0, "animCurveTL")}

    @staticmethod
    def played(places: Any, modifier: Any) -> Dict[str, Any]:
        """``{a number of *modifier* (``DeformNumbers.held``): what it is now, then at each frame
        played}``. *places*: what states the scene."""
        key = "bend", modifier.id_data, modifier.name
        rows = np.asarray(places.values[key] if key in places.values else DeformNumbers.reads(modifier)(), "f4").astype("f8")
        held = DeformNumbers.held(modifier)
        return dict(zip(held, rows.reshape(-1, len(held)).T))

    @classmethod
    def ease(cls, places: Any, node: Any, modifier: Any, times: Mapping[str, float] = MappingProxyType({})) -> None:
        """Say of the deformer *node* the numbers of :attr:`EASES` *modifier* has, as each is set and
        keyed there: how much it takes of all of it, and how far it reaches. *times*: what one is
        more there than here."""
        for name, rows in cls.played(places, modifier).items():
            short, unset, curve = cls.EASES[name]
            rows = rows * times.get(name, 1.0)
            if abs(rows[0] - unset) > 1e-7:
                places.ma.put(node, short, float(f"{rows[0]:.7g}"))
            keys = places.replays.keys(modifier.id_data, DeformNumbers.held(modifier)[name][0]) if places.span else ()
            places.animate(node, short, f"{node.name}_{name}", curve, rows, keys)

    def _tag(self, held: Any, name: str, points: Sequence[int]) -> str:
        """A new component tag of the mesh *held*, called *name* where it is its first: its *points*."""
        ma, at = self.places.ma, self._tags.get(held.id, 0)
        self._tags[held.id] = at + 1
        said = f"{name}_{at}" if at else name
        ma.put(held, f"gtag[{at}].gtagnm", said, kind="string")
        ma.say(held, f'setAttr ".gtag[{at}].gtagcmp" -type "componentList" {self.places.parts.points(held, points)}')
        return said


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
