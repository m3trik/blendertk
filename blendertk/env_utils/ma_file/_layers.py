# !/usr/bin/python
# coding=utf-8
"""The scene's animation layers, as a ``.ma`` holds them (:class:`Layers`)."""

from typing import Any, Dict, List, Mapping, Sequence, Tuple, Union

import numpy as np
import pythontk as ptk

from blendertk.env_utils.ma_file._channels import Channels
from blendertk.rig_utils._node_switches import NodeSwitches


class Layers(Channels):
    """The layers that play the nodes a file was made with (``AnimLayers.together_now``), for
    ``ptk.MaLayers`` to write: one of the file's for the tracks of several objects that are
    called, weigh and stand alike. What no one channel of the file's plays, or what more than its
    layers moved where a rig was left to its keys, stays as the file already plays it, a key a frame.

    Example:
        >>> with AnimLayers.together_now(objects) as played:
        ...     Layers(stating).write(played)
    """

    #: ``{data-block: the file's node of each of its layers}``, ``None`` of one that plays nothing the file has.
    nodes: Mapping[Any, Sequence[Any]] = {}

    def __init__(self, stating: Any):
        super().__init__(stating)
        self.baked: Dict[str, None] = {}  #: The nodes whose keys hold more than their layers give.

    def write(self, played: Mapping[Any, Tuple[Sequence["ptk.AnimationLayer"], Mapping[Tuple[str, int], Any]]]) -> None:
        """Play the file's channels through the layers of *played*."""
        import bpy

        layers: List["ptk.AnimationLayer"] = []
        each: Dict[Any, List[Any]] = {}
        rows: Dict[Tuple[Any, str], Any] = {}
        values = ptk.MaEval(self.stating.ma)
        for data, (held, channels) in played.items():
            if isinstance(data, bpy.types.Object) and data.type != "ARMATURE" and NodeSwitches.is_helper(data):
                continue  # it plays what its node does (an armature's are its bones')
            found: Dict[Tuple[Any, str], Any] = {}
            for (path, index), parts in channels.items():
                if len(parts) < 2:
                    continue  # its own keys, which the file has
                ends = self._ends(data, path, index)
                if not ends:
                    self.left[f"{data.name}: {path}"] = None
                for made, plug, scale, offset in ends:
                    given = self._mapped(parts, plug, scale, offset)
                    if self._alone(values, made, plug, given):
                        found[made, plug] = given
                    else:
                        self.baked[made.name] = None
            used = {id(layer) for parts in found.values() for layer, _given in parts}
            shared = self._shared(layers, [layer for layer in held if id(layer) in used])
            each[data] = [shared.get(id(layer)) for layer in held]
            for channel, parts in found.items():
                rows[channel] = [(shared.get(id(layer)), given) for layer, given in parts]
        if rows:
            made = ptk.MaLayers.write(self.stating.ma, layers, rows)
            self.nodes = {data: [made.get(layer) if layer else None for layer in own] for data, own in each.items()}

    @staticmethod
    def _alone(values: "ptk.MaEval", made: Any, plug: str, parts: Sequence[Tuple[Any, Any]]) -> bool:
        """Whether *parts*, its layers, give the *plug* of the node *made* all that the file's own
        keys of it play, or the number it holds: a constraint left to those is in them, and in no
        layer. What drives it is beneath them, and no key of its own."""
        end = values.mixed(made, plug) or (made, plug)
        source = values.source(*end)
        if source is None:
            times = sorted({time for _layer, given in parts if isinstance(given, ptk.KeyCurve) for time in given.times()}) or [0.0]
            plays = values.number(*end) / values.unit(*end)
        elif source[0].is_time_curve:
            times, plays = zip(*(pair for _at, pair in sorted(values.run(source[0], "keyTimeValue", 2).items())))
        else:
            return True
        gives = ptk.AnimationLayer.together(parts, times, ptk.MaLayers.none(plug) == 1.0)
        return bool(np.allclose(gives, plays, rtol=1e-4, atol=1e-3))

    def _ends(self, data: Any, path: str, index: int) -> List[Tuple[Any, str, float, float]]:
        """``(node, plug, scale, offset)`` of each channel of the file's that *path* of *data*
        plays: a shape's, on every mesh that has it. None of whole numbers, of which each of
        Maya's layers cuts, or chooses, its own."""
        import bpy

        if isinstance(data, bpy.types.Key):
            return [(blend, plugs[path], 1.0, 0.0) for blend, plugs in self.stating.targets.get(data, ()) if path in plugs]
        node = self.node(data, path) if isinstance(data, bpy.types.Object) else None
        made = self.stating.made.get(node)
        if made is None:
            return []
        setting = self.PATH.match(path)["setting"]
        found = self.placed(made, setting, index) if setting in self.PLACES else self.of_its_own(node, made, path, index)
        ma = self.stating.ma
        if found is None or (ma.row(made, ptk.MaText.leaf(found[0])) or ("", ""))[1] in ptk.MaEval.COUNTED:
            return []
        return [(made, *found)]

    @staticmethod
    def _mapped(parts: Sequence[Tuple[Any, Any]], plug: str, scale: float, offset: float) -> List[Tuple[Any, Union["ptk.KeyCurve", float]]]:
        """*parts* as the file's *plug* has them: only what takes the place of what is under it
        is moved by the *offset*, and what multiplies a size is no size."""
        out = []
        for layer, given in parts:
            over = layer is not None and layer.how != layer.REPLACE
            by = 1.0 if over and layer.how == layer.COMBINE and plug[:-1] == "scale" else scale
            plus = 0.0 if over else offset
            out.append((layer, given.with_values_mapped(by, plus) if isinstance(given, ptk.KeyCurve) else given * by + plus))
        return out

    @classmethod
    def _shared(cls, layers: List["ptk.AnimationLayer"], held: Sequence["ptk.AnimationLayer"]) -> Dict[int, "ptk.AnimationLayer"]:
        """The one of *layers* each of *held* is, by the ``id`` of that: the next above the last
        that is like it, else it itself, put there."""
        out, at = {}, 0
        for layer in held:
            like = next((i for i in range(at, len(layers)) if ptk.MaLayers.alike(layers[i], layer) and layers[i].name == layer.name), None)
            if like is None:
                layers.insert(at, layer)
                like = at
            out[id(layer)], at = layers[like], like + 1
        return out


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
