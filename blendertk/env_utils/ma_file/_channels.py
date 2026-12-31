# !/usr/bin/python
# coding=utf-8
"""Which channel of the file's a curve of the scene plays (:class:`Channels`)."""

import re
from typing import Any, Dict, Optional, Tuple

import pythontk as ptk

from blendertk.env_utils.ma_file._places import Stated
from blendertk.node_utils.properties import Properties
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor


class Channels:
    """The curves that move the nodes a file was made with (``MaStating``), each by its data
    path, as the channels of the file's they play. :class:`~._parked.Parked` and
    :class:`~._layers.Layers` state theirs by it."""

    #: What a curve plays: a bone's or the object's own, a property or a setting.
    PATH = re.compile(r'^(?:pose\.bones\["(?P<bone>(?:[^"\\]|\\.)*)"\]\.?)?(?:\["(?P<own>(?:[^"\\]|\\.)*)"\]|(?P<setting>\w+))$')
    #: The settings that place a node, each with the first of the file's nine channels it is of
    #: (translate, rotate, scale) and the first of its numbers' places in that family's curves.
    PLACES = {"location": (0, 0), "rotation_euler": (3, 0), "rotation_quaternion": (3, 3), "rotation_axis_angle": (3, 3), "scale": (6, 0)}

    def __init__(self, stating: Any):
        self.stating = stating
        self.left: Dict[str, None] = {}  #: What stays behind, each by its object and its path.
        self._words = {place: channel for channel, place in stating.PATHS.items()}

    def node(self, obj: Any, path: str) -> Optional[Stated]:
        """The node a curve of the object *obj* on *path* moves."""
        said = self.PATH.match(path)
        if said is None:
            if obj is not None and obj in self.stating.nodes:
                self.left[f"{obj.name}: {path}"] = None
            return None
        return self.stating.nodes.get(obj if said["bone"] is None else (obj, self._plain(said["bone"])))

    @staticmethod
    def _plain(quoted: str) -> str:
        return quoted.replace('\\"', '"').replace("\\\\", "\\")

    def placed(self, made: Any, path: str, index: int) -> Optional[Tuple[str, float, float]]:
        """``(attribute, scale, offset)`` of the one channel of *made* that the setting *path*,
        with no bone's name before it, plays (``MaStating.held``); ``None`` where it is several."""
        return self.stating.held(made, self._words[path, index]) if (path, index) in self._words else None

    def of_its_own(self, node: Stated, made: Any, path: str, index: int) -> Optional[Tuple[str, float, float]]:
        """``(attribute, scale, offset)`` of what shows the node or is a property of its own;
        ``None`` where the file holds no such thing."""
        _block, switches, hides = NodeSwitches.slot(node.obj, node.bone.name if node.bone else "")
        if path in switches or path in NodeSwitches.FLAGS:
            return (ptk.MaNodes.SHOWN, 1.0, 0.0) if path in switches and not hides else (ptk.MaNodes.SHOWN, -1.0, 1.0)
        name = self._plain(self.PATH.match(path)["own"] or "")
        holder = node.owner if node.owner is not None else node.obj
        if name not in holder.keys() or name in RigGraphExtractor.weighs(holder):
            return None
        at = f"[{index}]" if hasattr(holder[name], "__len__") else ""
        plug = self.stating.ma.part_of(made, Properties.attr(holder, name) + at)
        return (plug, 1.0, 0.0) if plug else None


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
