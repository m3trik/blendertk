# !/usr/bin/python
# coding=utf-8
"""The awkward scenes of Blender: their conditions, and the parts that make, read and check them."""

from typing import Any, Callable, ContextManager, Dict, List, Mapping, Sequence, Set, Tuple


from blendertk.core_utils._core_utils import CoreUtils
from blendertk.testing._trial_checks import BlenderTrialChecks
from blendertk.testing._trial_reading import BlenderTrialReading
from blendertk.testing._trial_scenes import BlenderTrialScenes


class BlenderTrialHost:
    """``pythontk.TrialHost`` for Blender.

    Every scene holds ``box``, the object a tool is given, and ``bystander``, one it is not. Lengths are
    one real size whatever the scene's unit, and are read in meters. Conditions carry mayatk's names
    wherever Blender has the thing.
    """

    CONDITIONS = {
        "parent": ("none", "group", "uneven group"),
        "own": ("plain", "mirrored", "uneven", "pivot off", "frozen"),
        "data": ("own", "instance"),
        "mesh": ("cube", "ngon and hole", "locked normals", "no uvs", "two uv sets", "degenerate"),
        "shading": ("one", "per face"),
        "history": ("none", "live", "skin", "blend shape"),
        "name": ("unique", "digits"),
        "held": ("free", "locked", "keyed", "turning", "constrained"),
        "shown": ("yes", "hidden", "layer", "hidden in the viewport", "excluded collection"),
        "child": ("none", "mesh", "locator"),
        "unit": ("m", "cm"),
        "time": ("1", "7"),
        "autokey": ("off", "on"),
        "count": ("one", "two"),
    }
    IMPOSSIBLE = ()
    ALONE = {
        "given": ("nothing", "edit mode", "a group", "a camera too", "a name that is gone"),
        "motion": ("NLA", "IK switch"),
        "file": ("linked library",),
        "mesh": ("dense",),
    }
    SLOW = {("file", "linked library"), ("mesh", "dense")}
    MAY_REFUSE = {"given"}
    NEUTRAL = {
        "unit": ("cm",),
        "name": ("digits",),
        "shown": ("hidden", "layer", "hidden in the viewport", "excluded collection"),
        "autokey": ("on",),
        "shading": ("per face",),
        "time": ("7",),
        "history": ("live",),
    }
    AWRY = {"parent": "uneven group", "own": "pivot off", "count": "two"}
    PLACES = {"points", "facing", "pivot"}
    CHECKS = {
        "shape": BlenderTrialChecks.shape,
        "uvs": BlenderTrialChecks.uvs,
        "surface": BlenderTrialChecks.surface,
        "motion": BlenderTrialChecks.motion,
        "deform": BlenderTrialChecks.deform,
    }

    def __init__(self) -> None:
        self._scenes, self._reading = BlenderTrialScenes(), BlenderTrialReading()
        self._calls = self._pushed = 0

    def session(self) -> ContextManager[None]:
        return self._scenes.session()

    def build(self, scene: Mapping[str, str]) -> List[str]:
        return self._scenes.build(scene)

    def read(self) -> Dict[Tuple[str, str], Any]:
        return self._reading.read()

    def owned(self, given: Sequence[str]) -> Set[Tuple[str, str]]:
        return self._reading.owned(given)

    def act(self, tool: Callable[[List[Any]], Any], given: Sequence[str]) -> Any:
        """Call *tool* as a panel does: the step to undo is the tool's own to make."""
        import bpy

        self._calls += 1
        bpy.context.scene[self._reading.CALL] = self._calls
        self._pushed = CoreUtils._undo_pushed
        # By name each time: undo makes every object anew, and a reference from before it is dead.
        return tool([bpy.data.objects.get(name) for name in given])

    def undo(self) -> None:
        """What one Ctrl+Z takes back of the tool called last: its last step. What it did with no step
        stays, where a person's undo would take the step before the tool away with it."""
        import bpy

        if CoreUtils._undo_pushed == self._pushed:  # none of blendertk's own; an operator may have made one
            CoreUtils.undo_push("after the tool")
            bpy.ops.ed.undo()
            if bpy.context.scene.get(self._reading.CALL) != self._calls:
                bpy.ops.ed.redo()
                return
        bpy.ops.ed.undo()
