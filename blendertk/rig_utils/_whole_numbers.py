# !/usr/bin/python
# coding=utf-8
"""What drives a property that holds only whole numbers, or on and off, said as each app takes it."""

import ast
import math
from typing import Any, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._node_switches import NodeSwitches


class WholeNumbers:
    """A driver's number on a property that holds no fractions, there and back.

    The two apps take a fraction there two ways (measured, Maya 2025 and Blender 5.1):

    * Maya rounds what drives a whole number, a half away from zero, and reads a switch as on
      from a half on, either side of zero.
    * Blender cuts it toward zero, and reads a switch as on from 1 up.

    So a driver says Maya's way in words (:meth:`driven`: ``round(e)``, ``abs(e) >= 0.5``), and
    nothing where what it computes holds no fraction either; and a driver made in Blender is
    stated as what its cut computes (:meth:`stated`: ``trunc(e)``, ``e >= 1``). Each undoes
    the other as written, so a driver comes home in the words it left in. A hide flag is a
    switch that says the opposite, and so is what shows a modifier: a deformer is off in some of its
    node states (``ptk.MaDeformNumbers.IDLE``), and a modifier is shown where it works, a shape key
    muted where its blend shape does not. A driver whose curve remaps its value says it in its keys
    (:meth:`driven_keys`, :meth:`stated_keys`).
    """

    WHOLE, TRUTH = ptk.RigExpr.WHOLE, ptk.RigExpr.TRUTH
    #: A switch that hides where it is on, and the properties that are one.
    HIDES = "hides"
    FLAGS = (*NodeSwitches.FLAGS, "hide")
    #: A switch that shows a modifier (``DeformNumbers.FLAGS``), and one that mutes a shape key: on
    #: and off by a node state.
    WORKS, IDLE = "works", "idle"
    #: Where a node state goes from one that works to one that does not, and to one that does again.
    ENDS = min(ptk.MaDeforms.OFF) - 0.5, max(ptk.MaDeforms.OFF) + 0.5
    #: What Maya reads of a number, in a driver's words: a hide flag's is ``NodeSwitches.HIDDEN``.
    ROUNDED, ON = "round({})", "abs({}) >= 0.5"
    #: How far a key stands from where Blender's cut takes the next number, for Maya to round
    #: to the one Blender cuts to: under a half, so that a key at 0 rounds to 0, and a ramp
    #: shows its object at the half itself.
    CUT = 0.4999
    #: ``(by, way)``: the node state ``by + way * v`` is what a curve's value *v* stands for, on from 1
    #: up, where it is cut at the second of :attr:`ENDS`: a modifier shows from there on, a mute goes.
    _PAST = {WORKS: (ENDS[1] - 1.0, 1.0), IDLE: (ENDS[1] + 1.0 - (0.5 - CUT), -1.0)}

    @classmethod
    def kind(cls, owner: Any, path: str, index: Optional[int] = None) -> str:
        """What ``owner.<path>[index]`` holds: :attr:`WHOLE` numbers (a menu's entries are),
        :attr:`TRUTH`, :attr:`HIDES`, :attr:`WORKS`, :attr:`IDLE`; ``""`` for any number, or for a path
        that leads nowhere."""
        try:
            value = owner.path_resolve(path)
        except (AttributeError, ValueError):
            return ""
        if isinstance(value, (bool, int, str)):
            kind = cls.TRUTH if isinstance(value, bool) else cls.WHOLE
            if path.startswith("modifiers[") and path.rpartition(".")[2] in DeformNumbers.FLAGS:
                return cls.WORKS
            if path.startswith("key_blocks[") and path.endswith("].mute"):
                return cls.IDLE
            return cls.HIDES if kind == cls.TRUTH and path.rpartition(".")[2] in cls.FLAGS else kind
        try:
            held = value[index or 0]
        except (IndexError, KeyError, TypeError):
            return ""
        return cls.TRUTH if isinstance(held, bool) else cls.WHOLE if isinstance(held, int) else ""

    @classmethod
    def read(cls, var: Any) -> str:
        """What the driver variable *var* reads holds: :attr:`WHOLE`, :attr:`TRUTH` or ``""``."""
        target = var.targets[0] if var.type == "SINGLE_PROP" else None
        if target is None or target.id is None:
            return ""
        kind = cls.kind(target.id, str(target.data_path))
        return cls.TRUTH if kind in (cls.HIDES, cls.WORKS, cls.IDLE) else kind

    # -------------------------------------------------------------- in words
    @classmethod
    def driven(cls, kind: str, expr: str, held: Optional[Mapping[str, str]] = None) -> str:
        """The driver's words that put on a property of *kind* what Maya puts there for the
        graph's *expr*; *held*: what each variable holds (``ptk.RigExpr.counts``)."""
        if not kind:
            return expr
        counts, body = ptk.RigExpr.counts(expr, held), ast.parse(ptk.RigExpr.reduce(expr), mode="eval").body
        if kind == cls.WHOLE:
            cut = cls._called(body, "trunc")
            return ast.unparse(cut) if cut is not None else expr if counts else cls.ROUNDED.format(expr)
        up = cls._against(body, ast.GtE if kind in (cls.TRUTH, cls.IDLE) else ast.Lt, 1.0)
        if up is not None:
            return ast.unparse(up)
        if kind in (cls.TRUTH, cls.IDLE):
            return expr if counts == cls.TRUTH else (cls.ON if kind == cls.TRUTH else ptk.MaDeformNumbers.IDLE).format(expr)
        if isinstance(body, ast.BinOp) and isinstance(body.op, ast.Sub) and getattr(body.left, "value", None) == 1.0:
            hides = ast.unparse(body.right)
            if ptk.RigExpr.counts(hides, held) == cls.TRUTH:
                return hides
        return (NodeSwitches.HIDDEN if kind == cls.HIDES else ptk.MaDeformNumbers.ON).format(expr)

    @classmethod
    def stated(cls, kind: str, expr: str, held: Optional[Mapping[str, str]] = None) -> str:
        """The graph's words for what a driver that computes *expr* (in the graph's grammar)
        puts on a property of *kind*: :meth:`driven`, the other way."""
        if not kind:
            return expr
        counts, body = ptk.RigExpr.counts(expr, held), ast.parse(expr, mode="eval").body
        if kind == cls.WHOLE:
            rounded = cls._called(body, "round")
            return ast.unparse(rounded) if rounded is not None else expr if counts else f"trunc({expr})"
        over = cls._against(body, ast.Lt if kind == cls.HIDES else ast.GtE, 0.5)
        told = cls._called(over, "abs") if over is not None else None
        if kind in (cls.WORKS, cls.IDLE):
            within, said = getattr(body, "operand", None) if kind == cls.WORKS else body, ptk.MaDeformNumbers.ON if kind == cls.WORKS else ptk.MaDeformNumbers.IDLE
            stands = isinstance(within, ast.Compare) and ast.unparse(body) == ast.unparse(ast.parse(said.format(ast.unparse(within.comparators[0])), mode="eval"))
            told = within.comparators[0] if stands else None
        if told is not None:
            return ast.unparse(told)
        if counts == cls.TRUTH:
            return expr if kind in (cls.TRUTH, cls.IDLE) else ptk.RigExpr.reduce(f"1 - ({expr})")
        return f"({expr}) >= 1.0" if kind in (cls.TRUTH, cls.IDLE) else f"({expr}) < 1.0"

    @staticmethod
    def _called(node: ast.AST, word: str) -> Optional[ast.AST]:
        """What *node* calls *word* on; ``None`` where it does not."""
        called = isinstance(node, ast.Call) and getattr(node.func, "id", "") == word and len(node.args) == 1
        return node.args[0] if called else None

    @staticmethod
    def _against(node: ast.AST, op: type, value: float) -> Optional[ast.AST]:
        """What *node* holds against *value* by the comparison *op*; ``None`` where it does not."""
        held = isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], op)
        return node.left if held and getattr(node.comparators[0], "value", None) == value else None

    # --------------------------------------------------------------- in keys
    @classmethod
    def driven_keys(cls, kind: str, values: Sequence[float], reach: Tuple[float, float]) -> Optional[Tuple[List[float], float]]:
        """``(the values the keys of a driver's curve hold on a property of *kind*, which way its
        slopes go: 1, or -1 for upside down)``, for the graph's curve through *values*, which gives
        from the one to the other of *reach*: a half on, which Blender's cut makes Maya's rounding.
        A node state's is cut where it switches the deformer (:attr:`ENDS`); ``None`` for one that
        does so at both, on, off and on again, as no one cut says."""
        if not kind:
            return list(values), 1.0
        if kind in (cls.WORKS, cls.IDLE) and reach[1] >= cls.ENDS[1]:
            by, way = cls._PAST[kind]
            return None if reach[0] < cls.ENDS[0] else ([(v - by) / way for v in values], way)
        falls = kind in (cls.HIDES, cls.WORKS)
        cut = [1.0 + cls.CUT - v if falls else v + cls.CUT if v > -0.5 else v - cls.CUT for v in values]
        if cls._whole(cut):  # made in Blender: as they were
            cut = [float(round(v)) for v in cut]
        elif not falls:
            cut = [v + math.copysign(0.5, v) for v in values]
        return cut, -1.0 if falls else 1.0

    @classmethod
    def stated_keys(cls, kind: str, values: Sequence[float], reach: Tuple[float, float]) -> Optional[Tuple[List[float], float]]:
        """The graph's values for the keys of a driver's curve on a property of *kind*, and which way
        its slopes go: :meth:`driven_keys`, the other way. ``None`` where the node state that would
        say so goes on to one that switches the deformer again."""
        if not kind:
            return list(values), 1.0
        if kind in cls._PAST:
            by, way = cls._PAST[kind]
            back = [by + way * v for v in values]
            if cls._whole(back) and min(by + way * v for v in reach) >= cls.ENDS[0]:  # cut at the second end, as whole numbers are
                return [float(round(v)) for v in back], way
        falls = kind in (cls.HIDES, cls.WORKS)
        half = 0.5 if all(abs(abs(v) % 1.0 - 0.5) < 1e-6 for v in values) else cls.CUT
        if kind in cls._PAST and max(1.0 + cls.CUT - v if falls else v - half for v in reach) >= cls.ENDS[1]:
            return None
        return [1.0 + cls.CUT - v if falls else v - math.copysign(half, v) for v in values], -1.0 if falls else 1.0

    @staticmethod
    def _whole(values: Sequence[float]) -> bool:
        """Whether each of *values* is a whole number."""
        return all(abs(v - round(v)) < 1e-6 for v in values)
