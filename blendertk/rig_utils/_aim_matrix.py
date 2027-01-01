# !/usr/bin/python
# coding=utf-8
"""The *Aim Matrix* node group (:class:`_AimMatrix`): a matrix expression's ``aim``
(``ptk.RigMatrix``) in Geometry Nodes, one socket a word. The *Aim Space* (:class:`_AimSpace`) is
no word of one: a constraint's own aim, as the frame its node hangs in sees it. Both are
stated as data (:class:`~blendertk.node_utils._node_groups.NodeTable`). What a shape gives such an
aim to point along is a :class:`WayGroup`.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

from blendertk.node_utils._node_groups import NodeGroup, NodeTable, Wiring


class _AimMatrix(NodeTable):
    """The group, and a node of it as an aim's words."""

    NAME = "Aim Matrix"

    SOCKETS = (
        ("Matrix", "NodeSocketMatrix", None, None),
        ("On", "NodeSocketBool", "on", True),
        ("Weight", "NodeSocketFloat", "weight", 1.0),
        ("Axis", "NodeSocketVector", "axis", (1.0, 0.0, 0.0)),
        ("Mode", "NodeSocketMenu", "mode", "Aim"),
        ("Vector", "NodeSocketVector", "vector", (0.0, 0.0, 0.0)),
        ("Target", "NodeSocketMatrix", "to", None),
        ("Up Axis", "NodeSocketVector", "up_axis", (0.0, 1.0, 0.0)),
        ("Up Mode", "NodeSocketMenu", "up_mode", "None"),
        ("Up Vector", "NodeSocketVector", "up_vector", (0.0, 0.0, 0.0)),
        ("Up Target", "NodeSocketMatrix", "up", None),
        ("Pre Space", "NodeSocketMatrix", "pre", None),
        ("Post Space", "NodeSocketMatrix", "post", None),
    )

    #: Each menu's item for a word's choice.
    ITEMS = {"lock": "Lock Axis", "aim": "Aim", "align": "Align", "none": "None"}

    _MATH, _VECTOR = "ShaderNodeMath", "ShaderNodeVectorMath"
    _POINT, _WAY = "FunctionNodeTransformPoint", "FunctionNodeTransformDirection"
    _TURN, _TIMES = "FunctionNodeAxisAngleToRotation", "FunctionNodeMatrixMultiply"

    #: All of it is worked out in the matrix's own space, which keeps its size and shear out
    #: of the turn: the way there is Maya's own, carried back through the matrix.
    NODES: Tuple[Tuple[str, str, Dict[str, Any], Tuple[Any, ...]], ...] = (
        ("Back", "FunctionNodeInvertMatrix", {}, (">Matrix",)),
        # the primary way
        ("Target Point", _POINT, {}, (">Vector", ">Target")),
        ("Seen Point", _POINT, {}, ("Target Point", "Back")),
        ("Target Way", _WAY, {}, (">Vector", ">Target")),
        ("Seen Way", _WAY, {}, ("Target Way", "Back")),
        ("Way", "GeometryNodeMenuSwitch", {"data_type": "VECTOR", "items": ("Lock Axis", "Aim", "Align")}, (">Mode", ">Axis", "Seen Point", "Seen Way")),
        # the least turn onto it
        ("Unit Axis", _VECTOR, {"operation": "NORMALIZE"}, (">Axis",)),
        ("Unit Way", _VECTOR, {"operation": "NORMALIZE"}, ("Way",)),
        ("Across", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Unit Axis", "Unit Way")),
        ("Sine", _VECTOR, {"operation": "LENGTH"}, ("Across",)),
        ("Cosine", _VECTOR, {"operation": "DOT_PRODUCT"}, ("Unit Axis", "Unit Way")),
        ("Whole Angle", _MATH, {"operation": "ARCTAN2"}, ("Sine.Value", "Cosine.Value")),
        ("Angle", _MATH, {"operation": "MINIMUM"}, ("Whole Angle", 3.14159)),  # short of a half turn: a share of one goes its own way round
        # straight behind it, about the direction across the axis Maya takes
        ("Sizes", _VECTOR, {"operation": "ABSOLUTE"}, ("Unit Axis",)),
        ("Size", "ShaderNodeSeparateXYZ", {}, ("Sizes",)),
        ("X Or Y", _MATH, {"operation": "MAXIMUM"}, ("Size.X", "Size.Y")),
        ("Most Z", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "GREATER_EQUAL"}, ("Size.Z", "X Or Y")),
        ("Most Y", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "GREATER_EQUAL"}, ("Size.Y", "Size.X")),
        ("Before X Or Y", "GeometryNodeSwitch", {"input_type": "VECTOR"}, ("Most Y", (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))),
        ("Before", "GeometryNodeSwitch", {"input_type": "VECTOR"}, ("Most Z", "Before X Or Y", (0.0, 1.0, 0.0))),
        ("Aside", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Before", "Unit Axis")),
        ("Straight", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "LESS_THAN"}, ("Sine.Value", 1e-5)),
        ("About", "GeometryNodeSwitch", {"input_type": "VECTOR"}, ("Straight", "Across", "Aside")),
        ("Arc", _TURN, {}, ("About", "Angle")),
        # then about it, toward the secondary way
        ("Aimed Axis", "FunctionNodeRotateVector", {}, ("Unit Axis", "Arc")),
        ("Lifted", "FunctionNodeRotateVector", {}, (">Up Axis", "Arc")),
        ("Up Point", _POINT, {}, (">Up Vector", ">Up Target")),
        ("Seen Up Point", _POINT, {}, ("Up Point", "Back")),
        ("Up Way", _WAY, {}, (">Up Vector", ">Up Target")),
        ("Seen Up Way", _WAY, {}, ("Up Way", "Back")),
        ("Up Kind", "GeometryNodeMenuSwitch", {"data_type": "FLOAT", "items": ("None", "Aim", "Align")}, (">Up Mode", 0.0, 1.0, 2.0)),  # a menu feeds one node
        ("Up Is Way", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "GREATER_THAN"}, ("Up Kind", 1.5)),
        ("Up", "GeometryNodeSwitch", {"input_type": "VECTOR"}, ("Up Is Way", "Seen Up Point", "Seen Up Way")),
        ("Up Across", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Lifted", "Up")),
        ("Up Sine", _VECTOR, {"operation": "DOT_PRODUCT"}, ("Aimed Axis", "Up Across")),
        ("Up Whole", _VECTOR, {"operation": "DOT_PRODUCT"}, ("Lifted", "Up")),
        ("Lifted Along", _VECTOR, {"operation": "DOT_PRODUCT"}, ("Lifted", "Aimed Axis")),
        ("Up Along", _VECTOR, {"operation": "DOT_PRODUCT"}, ("Up", "Aimed Axis")),
        ("Along", _MATH, {"operation": "MULTIPLY"}, ("Lifted Along.Value", "Up Along.Value")),
        ("Up Cosine", _MATH, {"operation": "SUBTRACT"}, ("Up Whole.Value", "Along")),
        ("Up Angle", _MATH, {"operation": "ARCTAN2"}, ("Up Sine.Value", "Up Cosine")),
        ("Roll", _TURN, {}, ("Aimed Axis", "Up Angle")),
        ("Arc And Roll", "FunctionNodeRotateRotation", {"rotation_space": "GLOBAL"}, ("Arc", "Roll")),
        ("Up Length", _VECTOR, {"operation": "LENGTH"}, ("Up",)),
        ("Up There Is", _MATH, {"operation": "MULTIPLY"}, ("Up Kind", "Up Length.Value")),
        ("Has Up", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "GREATER_THAN"}, ("Up There Is", 1e-5)),
        ("Turn", "GeometryNodeSwitch", {"input_type": "ROTATION"}, ("Has Up", "Arc", "Arc And Roll")),
        # none at all where the primary way has no length; the share of it that is taken
        ("Length", _VECTOR, {"operation": "LENGTH"}, ("Way",)),
        ("Nowhere", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "LESS_THAN"}, ("Length.Value", 1e-5)),
        ("Turned", "GeometryNodeSwitch", {"input_type": "ROTATION"}, ("Nowhere", "Turn", None)),
        ("Share", _MATH, {"operation": "MULTIPLY"}, (">On", ">Weight")),
        ("Taken", "ShaderNodeMix", {"data_type": "ROTATION"}, ("Share", None, "Turned")),
        ("Whole", "FunctionNodeCombineTransform", {}, (None, "Taken", None)),
        ("Aimed", _TIMES, {}, (">Matrix", "Whole")),
        ("In Pre Space", _TIMES, {}, (">Pre Space", "Aimed")),
        ("In Post Space", _TIMES, {}, (">Post Space", "In Pre Space")),
    )

    GIVES = (("Matrix", "NodeSocketMatrix", "In Post Space"),)


AIM_MATRIX = _AimMatrix()


class _AimSpace(NodeTable):
    """How a constraint of Maya's turns a node to aim at a *Target*, told in the frame the node
    hangs in (*Within*): what it takes where that leans, by an uneven size, for no turn found in
    the world is the node's own there. The way to the target is told in that frame as a place
    is, and the way up along its axes, at their size, as Maya tells it (``ptk.MaEval``'s aim): at
    the whole of that (*Above*), which a joint sets a size of aside. A *Way* of the world to point
    along, which a shape gives (*Surface Normal*, *Curve Tangent*), is told as the way up is; the
    node then aims at its own *Place*, which adds none."""

    NAME = "Aim Space"

    SOCKETS = (
        ("Within", "NodeSocketMatrix", None, None),
        ("Above", "NodeSocketMatrix", None, None),
        ("Place", "NodeSocketMatrix", None, None),
        ("Target", "NodeSocketMatrix", None, None),
        ("Axis", "NodeSocketVector", "aim_axis", (1.0, 0.0, 0.0)),
        ("Up Axis", "NodeSocketVector", "up_axis", (0.0, 1.0, 0.0)),
        ("Up Mode", "NodeSocketMenu", None, "None"),
        ("Up Vector", "NodeSocketVector", None, (0.0, 1.0, 0.0)),
        ("Up Object", "NodeSocketMatrix", None, None),
        ("Offset", "NodeSocketRotation", None, None),
        ("Way", "NodeSocketVector", None, (0.0, 0.0, 0.0)),
    )

    #: Each menu's item for the kinds of an aim's up reference (``up_ref``): none, the way to a
    #: place, or a direction, of the world or of an object.
    ITEMS = {None: "None", "object": "Toward", "point": "Toward", "axis": "Along", "object_axis": "Along"}

    _VECTOR, _PLACE = "ShaderNodeVectorMath", "FunctionNodeSeparateTransform"
    _POINT, _WAY = "FunctionNodeTransformPoint", "FunctionNodeTransformDirection"
    _TIMES = "FunctionNodeMatrixMultiply"

    NODES = (
        ("Into", "FunctionNodeInvertMatrix", {}, (">Within",)),
        ("Stands", _PLACE, {}, (">Place",)),
        ("Aimed At", _PLACE, {}, (">Target",)),
        ("Seen Place", _POINT, {}, ("Stands.Translation", "Into")),
        ("Seen Target", _POINT, {}, ("Aimed At.Translation", "Into")),
        ("Way There", _VECTOR, {"operation": "SUBTRACT"}, ("Seen Target", "Seen Place")),
        ("Up At", _PLACE, {}, (">Up Object",)),
        ("Up There", _VECTOR, {"operation": "SUBTRACT"}, ("Up At.Translation", "Stands.Translation")),
        ("Up Along", _WAY, {}, (">Up Vector", ">Up Object")),
        ("Up", "GeometryNodeMenuSwitch", {"data_type": "VECTOR", "items": ("None", "Toward", "Along")}, (">Up Mode", (0.0, 0.0, 0.0), "Up There", "Up Along")),
        ("Along Axes", "FunctionNodeTransposeMatrix", {}, (">Above",)),
        ("Seen Up", _WAY, {}, ("Up", "Along Axes")),
        ("Way Along", _WAY, {}, (">Way", "Along Axes")),
        ("Seen Way", _VECTOR, {"operation": "NORMALIZE"}, ("Way Along",)),
        ("Whole Way", _VECTOR, {"operation": "ADD"}, ("Way There", "Seen Way")),
        # an up its way lies along, to a sine of 1e-5, is none (measured in Maya 2025), as one of no length is
        ("Unit Way", _VECTOR, {"operation": "NORMALIZE"}, ("Whole Way",)),
        ("Unit Up", _VECTOR, {"operation": "NORMALIZE"}, ("Seen Up",)),
        ("Across", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Unit Way", "Unit Up")),
        ("Sine", _VECTOR, {"operation": "LENGTH"}, ("Across",)),
        ("Apart", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "GREATER_THAN"}, ("Sine.Value", 1e-5)),
        ("Up Apart", "GeometryNodeSwitch", {"input_type": "VECTOR"}, ("Apart", (0.0, 0.0, 0.0), "Seen Up")),
        ("Aimed", "GeometryNodeGroup", {"table": AIM_MATRIX, "given": {"Mode": "Align", "Up Mode": "Align"}}, (None, None, None, ">Axis", None, "Whole Way", None, ">Up Axis", None, "Up Apart")),
        # put together as matrices: a turn Blender reads off one goes by its angles, which near a quarter
        # turn about its Y are off by degrees (measured in Blender 5.1)
        ("Held Off", "FunctionNodeCombineTransform", {}, (None, ">Offset", None)),
        ("Turned", _TIMES, {}, ("Aimed", "Held Off")),
        ("Placed", "FunctionNodeCombineTransform", {}, ("Seen Place", None, None)),
        ("Whole", _TIMES, {}, ("Placed", "Turned")),
    )

    GIVES = (("Matrix", "NodeSocketMatrix", "Whole"),)


AIM_SPACE = _AimSpace()


class WayWiring(Wiring):
    """The wiring of a :class:`WayGroup`."""

    def point(self, way: Any, *more: Any) -> None:
        """Give the *way*, by its *Weight*, after those before it; then *more*, as it is."""
        self.give(self.each("ADD", self.given["Way"], self.each("SCALE", way, self.given["Weight"])), *more)


class WayGroup(NodeGroup):
    """A node group that gives the way a shape points an aim that goes by it (:class:`_AimSpace`),
    where it comes nearest to a *Place* of the world.

    Parameters:
        name: What a new one is called.
        wiring: What wires its formula, *wire* of that.
        shape: What its input that takes the shape is called; *more*, its inputs besides.
        gives: Its outputs besides the way."""

    def __init__(self, name: str, wiring: type, wire: Callable[[Any], None], shape: str, *more: Tuple, gives: Tuple[Tuple[str, str], ...] = ()) -> None:
        self.WIRING, self.shape = wiring, shape
        inputs = (
            (shape, "NodeSocketObject", None),
            ("World", "NodeSocketMatrix", None),
            ("Place", "NodeSocketMatrix", None),
            ("Weight", "NodeSocketFloat", 1.0),
            *more,
            ("Way", "NodeSocketVector", (0.0, 0.0, 0.0)),
        )
        super().__init__(name, inputs, wire, mesh=False, gives=(("Way", "NodeSocketVector"), *gives))
