# !/usr/bin/python
# coding=utf-8
"""The color Blender tells a control by: a bone's, or an object's (:class:`ControlColors`)."""

import ctypes
import re
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_utils import RigUtils

Shown = Tuple[float, ...]


class ControlColors:
    """Where Blender keeps a control's color, read and set as what a screen shows: three sRGB
    numbers, 0 to 1 (as ``ptk.MaColors`` tells Maya's).

    A control that is a bone has its pose bone's color, over the bone's own: a color of the theme by
    its name, or three of its own, for as it is, selected and active. They are numbers of the screen,
    held in 8 bits, drawn in Pose Mode. One that is an object has its *Viewport Display* color, which is
    light (Rec.709), and is what its wire is drawn in where the viewport's *Wireframe Color* is
    *Object*. (Measured in 5.1, which draws both dimmer than they are set, a bone's by 50 of 255: the color
    a person set is what is told here.)

    Example:
        >>> ControlColors.set(rig, (1.0, 0.0, 0.0), "hand.L")
        >>> ControlColors.of(rig, "hand.L")
        (1.0, 0.0, 0.0)
    """

    #: The colors of the theme by their names, 0 to 255: as it is, selected, active; as Blender makes
    #: them (a person's are a preference of theirs, in no file). The last five are black.
    THEME: Mapping[str, Sequence[Tuple[int, int, int]]] = {
        **{f"THEME{at:02d}": ((0, 0, 0),) * 3 for at in range(16, 21)},
        "THEME01": ((154, 0, 0), (189, 17, 17), (247, 10, 10)),
        "THEME02": ((247, 64, 24), (246, 105, 19), (250, 153, 0)),
        "THEME03": ((30, 145, 9), (89, 183, 11), (131, 239, 29)),
        "THEME04": ((10, 54, 148), (54, 103, 223), (94, 193, 239)),
        "THEME05": ((169, 41, 78), (193, 65, 106), (240, 93, 145)),
        "THEME06": ((67, 12, 120), (84, 58, 163), (135, 100, 213)),
        "THEME07": ((36, 120, 90), (60, 149, 121), (111, 182, 171)),
        "THEME08": ((75, 112, 124), (106, 134, 145), (155, 194, 205)),
        "THEME09": ((244, 201, 12), (238, 194, 54), (243, 255, 0)),
        "THEME10": ((30, 32, 36), (72, 76, 86), (255, 255, 255)),
        "THEME11": ((111, 47, 106), (152, 69, 190), (211, 48, 214)),
        "THEME12": ((108, 142, 34), (127, 176, 34), (187, 239, 91)),
        "THEME13": ((141, 141, 141), (176, 176, 176), (222, 222, 222)),
        "THEME14": ((131, 67, 38), (139, 88, 17), (189, 106, 17)),
        "THEME15": ((8, 49, 14), (28, 67, 11), (52, 98, 43)),
    }
    #: What a bone of no color of its own is drawn in where it is selected, and active: what one given
    #: a color keeps, so that a selected control is told as any is.
    SELECTED, ACTIVE = (80, 200, 255), (140, 255, 255)
    #: Where each holds its color, a bone's from its pose bone.
    OBJECT, BONE = "color", "color.custom.normal"
    #: An object of no color of its own.
    WHITE = (1.0, 1.0, 1.0)

    # ------------------------------------------------------------------ a color a landing gave
    @staticmethod
    def _holds(obj: Any, bone: str) -> Any:
        return obj.pose.bones[bone] if bone else obj

    @classmethod
    def keep(cls, obj: Any, seen: Optional[Sequence[float]], bone: str = "", by: str = "") -> None:
        """Have *obj*, or its *bone*, told from here on to have the color *seen* of a landing
        (``NodeUtils.MAYA_COLOR_PROP``), *by* the name of what is over it that gave it; nothing of ``None``."""
        held = cls._holds(obj, bone)
        if seen is None:
            held.pop(NodeUtils.MAYA_COLOR_PROP, None)
        else:
            held[NodeUtils.MAYA_COLOR_PROP] = {"color": list(seen), **({"by": by} if by else {})}

    @classmethod
    def landed(cls, obj: Any, bone: str = "") -> Tuple[Optional[Shown], str]:
        """``(the color a landing gave *obj*, or its *bone*, what is over it that gave it)`` (:meth:`keep`);
        ``None`` of one it gave none, as of one made here."""
        said = cls._holds(obj, bone).get(NodeUtils.MAYA_COLOR_PROP)
        return (tuple(said["color"]), str(said.get("by", ""))) if hasattr(said, "keys") else (None, "")

    # ------------------------------------------------------------------ a color
    @classmethod
    def of(cls, obj: Any, bone: str = "") -> Optional[Shown]:
        """The color *obj*, or its *bone*, is told by; ``None`` for a bone of none. An object of none is
        white, as one a person made white is (:meth:`shows`)."""
        if not bone:
            return cls._by_light(obj.color[:3])
        for held in (obj.pose.bones[bone].color, obj.data.bones[bone].color):
            if held.palette == "CUSTOM":
                return tuple(held.custom.normal)
            if held.palette != "DEFAULT":
                return cls._numbers(cls.THEME[held.palette][0])
        return None

    @classmethod
    def holds(cls, bone: str = "") -> Callable[[Shown], Shown]:
        """What an object, or a *bone*, tells (:meth:`of`) of a color it was given (:meth:`set`), in the bits
        it has: a function of the color alone, one for all objects and one for all bones."""
        return cls._held_by_bone if bone else cls._held_by_object

    @classmethod
    def _held_by_object(cls, seen: Shown) -> Shown:
        return cls._by_light([ctypes.c_float(v).value for v in ptk.Color.linear_from_srgb(seen)])

    @staticmethod
    def _held_by_bone(seen: Shown) -> Shown:
        step = ctypes.c_float(1.0 / 255.0).value  # as Blender counts it: 204 of them are 0.80000007
        return tuple(ctypes.c_float(int(min(max(v, 0.0), 1.0) * 255.0 + 0.5) * step).value for v in seen)

    @staticmethod
    def _by_light(light: Sequence[float]) -> Shown:
        return tuple(min(v, 1.0) for v in ptk.Color.srgb_from_linear(light))

    @classmethod
    def shows(cls, obj: Any, seen: Optional[Sequence[float]], bone: str = "") -> bool:
        """Whether *obj*, or its *bone*, is told by the color *seen*, as near as an eye tells
        (``ptk.MaColors.same``); of ``None``, by none."""
        return ptk.MaColors.same(cls.of(obj, bone), cls.WHITE if seen is None and not bone else seen)

    @classmethod
    def set(cls, obj: Any, seen: Optional[Sequence[float]], bone: str = "") -> None:
        """Have *obj*, or its *bone*, told by the color *seen*, or by none: of an object's color all but its
        alpha, of a bone's what it is unselected, one that had none of its own selected as any bone is."""
        if not bone:
            obj.color = (*(cls.WHITE if seen is None else ptk.Color.linear_from_srgb(seen)), obj.color[3])
            return
        held = obj.pose.bones[bone].color
        if seen is None:
            held.palette = obj.data.bones[bone].color.palette = "DEFAULT"
            return
        if held.palette != "CUSTOM":
            held.palette = "CUSTOM"
            held.custom.select, held.custom.active = map(cls._numbers, (cls.SELECTED, cls.ACTIVE))
        held.custom.normal = tuple(seen)

    @classmethod
    def as_set(cls, obj: Any, seen: Optional[Sequence[float]], bone: str = "") -> bool:
        """Whether *obj*, or its *bone*, holds what :meth:`set` leaves one that had no color at, and no more."""
        if not bone:
            want = (*(cls.WHITE if seen is None else ptk.Color.linear_from_srgb(seen)), 1.0)
            return all(abs(a - b) <= 1e-4 for a, b in zip(obj.color, want))
        pose, own = obj.pose.bones[bone].color, obj.data.bones[bone].color
        if own.palette != "DEFAULT" or seen is None:
            return own.palette == pose.palette == "DEFAULT"
        want = (seen, *map(cls._numbers, (cls.SELECTED, cls.ACTIVE)))
        held = (pose.custom.normal, pose.custom.select, pose.custom.active)
        return pose.palette == "CUSTOM" and all(ptk.MaColors.same(tuple(a), b) for a, b in zip(held, want))

    @staticmethod
    def _numbers(color: Sequence[int]) -> Shown:
        return tuple(part / 255.0 for part in color)

    # ------------------------------------------------------------------ one that plays
    @classmethod
    def drive(cls, obj: Any, formula: str, reads: Mapping[str, Tuple[Any, str]], colors: Sequence[Optional[Sequence[float]]], bone: str = "") -> None:
        """Have the color of *obj*, or of its *bone*, be the one of *colors* whose number *formula* gives, of
        the names *reads* says the places of (``{name: (the data-block, the path)}``), a number between two
        the nearer, up from half way (``ptk.MaColors.plays``).

        Each of its three numbers has a driver of that formula, and the curve of the driver is the table: a step
        a color. So it plays with no script and no node, and is read back by what it reads (:meth:`drives`)."""
        import bpy

        cls.set(obj, colors[0] or cls.WHITE, bone)
        path = f'pose.bones["{bpy.utils.escape_identifier(bone)}"].{cls.BONE}' if bone else cls.OBJECT
        # A palette is no number to play: a bone of no color for a while is black then, as its lines are.
        rows = [(cls.WHITE if not bone else (0.0,) * 3) if color is None else color if bone else ptk.Color.linear_from_srgb(color) for color in colors]
        for part in range(3):
            curve = RigUtils._driver_add(obj, path, part)
            driver = curve.driver
            for name, (block, at) in reads.items():
                held = driver.variables.new()
                held.name, held.targets[0].id_type = name, block.id_type
                held.targets[0].id, held.targets[0].data_path = block, at
            driver.type, driver.expression = "SCRIPTED", formula
            for modifier in list(curve.modifiers):
                curve.modifiers.remove(modifier)
            curve.keyframe_points.clear()
            curve.keyframe_points.add(len(rows))
            for key, (number, row) in zip(curve.keyframe_points, enumerate(rows)):
                key.co, key.interpolation = (number - 0.5, row[part]), "CONSTANT"
            curve.update()

    #: The path of a property that says something of the color Maya draws a node in, or a display layer its own.
    _SAYS = re.compile(rf'\["(?:{"|".join(ptk.MaColors.CHOICES)}|[^"]+\.(?:{"|".join(ptk.MaColors.LAYER)}))"\]$')

    @classmethod
    def drives(cls, curve: Any) -> bool:
        """Whether *curve* is a driver that plays a color by Maya's own settings (:meth:`drive`): they say it."""
        driver = curve.driver
        if driver is None or curve.data_path != cls.OBJECT and not curve.data_path.endswith(f"].{cls.BONE}"):
            return False
        return bool(driver.variables) and all(var.type == "SINGLE_PROP" and cls._SAYS.search(str(var.targets[0].data_path)) for var in driver.variables)

    @classmethod
    def played(cls, obj: Any) -> Dict[str, bool]:
        """``{a bone's name, or "" for the object: whether what plays its color is Maya's own settings
        (:meth:`drives`)}`` of each of *obj* whose color keys or a driver play."""
        from blendertk.core_utils._core_utils import CoreUtils

        out: Dict[str, bool] = {}
        drivers = obj.animation_data.drivers if obj.animation_data is not None else ()
        for curve in (*drivers, *CoreUtils.animating_fcurves(obj)):
            hit = re.match(r'(?:pose\.bones\["((?:[^"\\]|\\.)*)"\]\.)?color(?:\.custom\.normal)?$', curve.data_path)
            if hit and not curve.mute:
                name = re.sub(r"\\(.)", r"\1", hit[1] or "")
                out[name] = out.get(name, True) and cls.drives(curve)
        return out


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
