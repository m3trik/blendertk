# !/usr/bin/python
# coding=utf-8
"""What mixes matrices in Geometry Nodes, one socket a word of a matrix expression
(``ptk.RigMatrix``): the *Blend Matrix* node group is its ``blend`` (:class:`_BlendMatrix`), by
the *Decompose Matrix* that parts its two sides (:class:`_DecomposeMatrix`), and the *Add Matrix* its
``sum`` (:class:`_AddMatrix`). The *Mix Space* is no word of one: a constraint's own mix of the
spaces it holds its node in (:class:`_MixSpace`), each as that node's own frame sees it where the
two are not turned alike (:class:`_SeenSpace`), and of their sizes there (:class:`_MixSize`).

Stated as data (:class:`~blendertk.node_utils._node_groups.NodeTable`).
"""

from __future__ import annotations

import math

from blendertk.node_utils._node_groups import NodeTable

_MATH, _VECTOR, _THREE = "ShaderNodeMath", "ShaderNodeVectorMath", "ShaderNodeCombineXYZ"
_WAY, _TIMES, _MIX = "FunctionNodeTransformDirection", "FunctionNodeMatrixMultiply", "ShaderNodeMix"
_WHERE, _ONTO = "GeometryNodeSwitch", "FunctionNodeAlignRotationToVector"


class _SplitPlace(NodeTable):
    """The place, turn, size and shear of a node that stands by a matrix (``ptk.MaMatrix.parts_each``): the
    x axis keeps its way and the y axis its side of it, what is left between the axes is the
    shear, and a mirrored one has every size negative. An axis of no size goes across the other
    two; of two such there is no telling, and the one left turns the least way to where it is.
    Blender's own Separate Transform gives no shear, and of a sheared matrix another turn."""

    NAME = "Split Place"

    SOCKETS = (("Matrix", "NodeSocketMatrix", None, None),)

    NODES = (
        ("Place", "FunctionNodeSeparateTransform", {}, (">Matrix",)),
        ("Determinant", "FunctionNodeMatrixDeterminant", {}, (">Matrix",)),
        ("Mirrored", _MATH, {"operation": "LESS_THAN"}, ("Determinant", 0.0)),
        ("Sign", _MATH, {"operation": "MULTIPLY_ADD"}, ("Mirrored", -2.0, 1.0)),
        ("Along X", _THREE, {}, ("Sign", 0.0, 0.0)),
        ("Along Y", _THREE, {}, (0.0, "Sign", 0.0)),
        ("Along Z", _THREE, {}, (0.0, 0.0, "Sign")),
        ("Own X", _WAY, {}, ("Along X", ">Matrix")),
        ("Own Y", _WAY, {}, ("Along Y", ">Matrix")),
        ("Own Z", _WAY, {}, ("Along Z", ">Matrix")),
        ("Has X", _VECTOR, {"operation": "LENGTH"}, ("Own X",)),
        ("Has Y", _VECTOR, {"operation": "LENGTH"}, ("Own Y",)),
        ("Across X", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Own Y", "Own Z")),
        ("Way X", _WHERE, {"input_type": "VECTOR"}, ("Has X.Value", "Across X", "Own X")),
        ("Across Y", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Own Z", "Way X")),
        ("Way Y", _WHERE, {"input_type": "VECTOR"}, ("Has Y.Value", "Across Y", "Own Y")),
        ("By Two", "FunctionNodeAxesToRotation", {"primary_axis": "X", "secondary_axis": "Y"}, ("Way X", "Way Y")),
        # one alone: the others, of no length, turn nothing
        ("By X", _ONTO, {"axis": "X"}, (None, None, "Own X")),
        ("By Y", _ONTO, {"axis": "Y"}, ("By X", None, "Own Y")),
        ("By One", _ONTO, {"axis": "Z"}, ("By Y", None, "Own Z")),
        ("Across Z", _VECTOR, {"operation": "CROSS_PRODUCT"}, ("Way X", "Way Y")),
        ("Has Two", _VECTOR, {"operation": "LENGTH"}, ("Across Z",)),
        ("Turn", _WHERE, {"input_type": "ROTATION"}, ("Has Two.Value", "By One", "By Two")),
        # what is left of it once turned back: a size down its diagonal, its shear above that
        ("Turned", "FunctionNodeCombineTransform", {}, (None, "Turn", None)),
        ("Back", "FunctionNodeInvertMatrix", {}, ("Turned",)),
        ("Left", _TIMES, {}, ("Back", ">Matrix")),
        ("Cells", "FunctionNodeSeparateMatrix", {}, ("Left",)),
        ("Size", _THREE, {}, ("Cells.Column 1 Row 1", "Cells.Column 2 Row 2", "Cells.Column 3 Row 3")),
        ("Over", _THREE, {}, ("Cells.Column 2 Row 1", "Cells.Column 3 Row 1", "Cells.Column 3 Row 2")),
        ("Sized", _THREE, {}, ("Cells.Column 2 Row 2", "Cells.Column 3 Row 3", "Cells.Column 3 Row 3")),
        ("Shear", _VECTOR, {"operation": "DIVIDE"}, ("Over", "Sized")),
    )

    GIVES = (
        ("Translation", "NodeSocketVector", "Place.Translation"),
        ("Rotation", "NodeSocketRotation", "Turn"),
        ("Scale", "NodeSocketVector", "Size"),
        ("Shear", "NodeSocketVector", "Shear"),
    )


SPLIT_PLACE = _SplitPlace()


class _FlatTurn(NodeTable):
    """The turn Maya's nodes read off a matrix with no size along an axis (``ptk.MaMatrix.parts``): what the
    XYZ angles of its axes make, those of no way read as 0."""

    NAME = "Flat Turn"

    SOCKETS = (("Matrix", "NodeSocketMatrix", None, None),)

    NODES = (
        ("Own X", _WAY, {}, ((1.0, 0.0, 0.0), ">Matrix")),
        ("Own Y", _WAY, {}, ((0.0, 1.0, 0.0), ">Matrix")),
        ("Own Z", _WAY, {}, ((0.0, 0.0, 1.0), ">Matrix")),
        # each axis at right angles to those before it, of length 1 or none
        ("X", _VECTOR, {"operation": "NORMALIZE"}, ("Own X",)),
        ("Y Along X", _VECTOR, {"operation": "PROJECT"}, ("Own Y", "X")),
        ("Y Beside X", _VECTOR, {"operation": "SUBTRACT"}, ("Own Y", "Y Along X")),
        ("Y", _VECTOR, {"operation": "NORMALIZE"}, ("Y Beside X",)),
        ("Z Along X", _VECTOR, {"operation": "PROJECT"}, ("Own Z", "X")),
        ("Z Along Y", _VECTOR, {"operation": "PROJECT"}, ("Own Z", "Y")),
        ("Z Beside X", _VECTOR, {"operation": "SUBTRACT"}, ("Own Z", "Z Along X")),
        ("Z Beside Both", _VECTOR, {"operation": "SUBTRACT"}, ("Z Beside X", "Z Along Y")),
        ("Z", _VECTOR, {"operation": "NORMALIZE"}, ("Z Beside Both",)),
        ("In X", "ShaderNodeSeparateXYZ", {}, ("X",)),
        ("In Y", "ShaderNodeSeparateXYZ", {}, ("Y",)),
        ("In Z", "ShaderNodeSeparateXYZ", {}, ("Z",)),
        ("Level", _VECTOR, {"operation": "MULTIPLY"}, ("X", (1.0, 1.0, 0.0))),
        ("Across", _VECTOR, {"operation": "LENGTH"}, ("Level",)),
        ("Points", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "GREATER_THAN"}, ("Across.Value", 1e-6)),
        ("Below", _MATH, {"operation": "MULTIPLY"}, ("In X.Z", -1.0)),
        ("Behind", _MATH, {"operation": "MULTIPLY"}, ("In Z.Y", -1.0)),
        ("Rolled", _MATH, {"operation": "ARCTAN2"}, ("In Y.Z", "In Z.Z")),
        ("Rolled Upright", _MATH, {"operation": "ARCTAN2"}, ("Behind", "In Y.Y")),
        ("Headed", _MATH, {"operation": "ARCTAN2"}, ("In X.Y", "In X.X")),
        ("Roll", _WHERE, {"input_type": "FLOAT"}, ("Points", "Rolled Upright", "Rolled")),
        ("Pitch", _MATH, {"operation": "ARCTAN2"}, ("Below", "Across.Value")),
        ("Heading", _WHERE, {"input_type": "FLOAT"}, ("Points", 0.0, "Headed")),
        ("Angles", _THREE, {}, ("Roll", "Pitch", "Heading")),
        ("Turn", "FunctionNodeEulerToRotation", {}, ("Angles",)),
    )

    GIVES = (("Rotation", "NodeSocketRotation", "Turn"),)


class _SplitMatrix(NodeTable):
    """A matrix's place, turn, size and shear as Maya's nodes part one (``ptk.MaMatrix.parts``): those of a node
    that stands by it (:class:`_SplitPlace`), but for the turn of one with no size along an axis
    (:class:`_FlatTurn`)."""

    NAME = "Split Matrix"

    SOCKETS = (("Matrix", "NodeSocketMatrix", None, None),)

    NODES = (
        ("Parts", "GeometryNodeGroup", {"table": SPLIT_PLACE}, (">Matrix",)),
        ("Flat", "GeometryNodeGroup", {"table": _FlatTurn()}, (">Matrix",)),
        ("Sizes", _VECTOR, {"operation": "ABSOLUTE"}, ("Parts.Scale",)),
        ("Size", "ShaderNodeSeparateXYZ", {}, ("Sizes",)),
        ("Lesser", _MATH, {"operation": "MINIMUM"}, ("Size.X", "Size.Y")),
        ("Least", _MATH, {"operation": "MINIMUM"}, ("Lesser", "Size.Z")),
        ("Turn", _WHERE, {"input_type": "ROTATION"}, ("Least", "Flat", "Parts.Rotation")),
    )

    GIVES = (
        ("Translation", "NodeSocketVector", "Parts.Translation"),
        ("Rotation", "NodeSocketRotation", "Turn"),
        ("Scale", "NodeSocketVector", "Parts.Scale"),
        ("Shear", "NodeSocketVector", "Parts.Shear"),
    )


SPLIT_MATRIX = _SplitMatrix()


class _AddMatrix(NodeTable):
    """Two matrices added number by number, each times its weight, as Maya's ``wtAddMatrix``
    adds them; a third is added to what two give, whole."""

    NAME = "Add Matrix"

    SOCKETS = (
        ("Matrix", "NodeSocketMatrix", None, None),
        ("Weight", "NodeSocketFloat", None, 1.0),
        ("Other", "NodeSocketMatrix", None, None),
        ("Other Weight", "NodeSocketFloat", None, 1.0),
    )
    #: Each matrix and its weight, as :attr:`SOCKETS` pairs them.
    PAIRS = (("Matrix", "Weight"), ("Other", "Other Weight"))

    #: Where a matrix takes each of its own ways and its origin: its columns.
    _COLUMNS = (("X", _WAY, (1.0, 0.0, 0.0)), ("Y", _WAY, (0.0, 1.0, 0.0)), ("Z", _WAY, (0.0, 0.0, 1.0)), ("Place", "FunctionNodeTransformPoint", (0.0, 0.0, 0.0)))

    NODES = (
        *((f"{name} Of", kind, {}, (way, ">Matrix")) for name, kind, way in _COLUMNS),
        *((f"{name} Of Other", kind, {}, (way, ">Other")) for name, kind, way in _COLUMNS),
        *((f"{name} Weighed", _VECTOR, {"operation": "SCALE"}, (f"{name} Of", ">Weight")) for name, _kind, _way in _COLUMNS),
        *((f"{name} Added", _VECTOR, {"operation": "MULTIPLY_ADD"}, (f"{name} Of Other", ">Other Weight", f"{name} Weighed")) for name, _kind, _way in _COLUMNS),
        *((name, "ShaderNodeSeparateXYZ", {}, (f"{name} Added",)) for name, _kind, _way in _COLUMNS),
        ("Whole", "FunctionNodeCombineMatrix", {}, ("X.X", "X.Y", "X.Z", 0.0, "Y.X", "Y.Y", "Y.Z", 0.0, "Z.X", "Z.Y", "Z.Z", 0.0, "Place.X", "Place.Y", "Place.Z", 1.0)),
    )

    GIVES = (("Matrix", "NodeSocketMatrix", "Whole"),)


class _SpellTurn(NodeTable):
    """The turn of a matrix on the side its XYZ angles give it, Y within a quarter turn, as Maya
    spells the frame a constraint's target hangs in (``MaMatrix.sided``)."""

    NAME = "Spell Turn"

    SOCKETS = (("Matrix", "NodeSocketMatrix", None, None),)

    NODES = (
        ("Parts", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, (">Matrix",)),
        ("Whole", "FunctionNodeCombineTransform", {}, (None, "Parts.Rotation")),
        ("Cells", "FunctionNodeSeparateMatrix", {}, ("Whole",)),
        ("About X", _MATH, {"operation": "ARCTAN2"}, ("Cells.Column 2 Row 3", "Cells.Column 3 Row 3")),
        ("Down", _MATH, {"operation": "MULTIPLY"}, ("Cells.Column 1 Row 3", -1.0)),
        ("About Y", _MATH, {"operation": "ARCSINE"}, ("Down",)),
        ("About Z", _MATH, {"operation": "ARCTAN2"}, ("Cells.Column 1 Row 2", "Cells.Column 1 Row 1")),
        ("Angles", _THREE, {}, ("About X", "About Y", "About Z")),
        ("Spelled", "FunctionNodeEulerToRotation", {}, ("Angles",)),
    )

    GIVES = (("Rotation", "NodeSocketRotation", "Spelled"),)


SPELL_TURN = _SpellTurn()


class _DecomposeMatrix(NodeTable):
    """A matrix's parts as Maya's nodes that take one apart give them (``MaMatrix.upright``,
    ``decomposeMatrix``): as *Split Matrix* parts it, but a mirrored one is told by its z size
    alone, and its turn is on the side its XYZ angles give it."""

    NAME = "Decompose Matrix"

    SOCKETS = (("Matrix", "NodeSocketMatrix", None, None),)

    NODES = (
        ("Determinant", "FunctionNodeMatrixDeterminant", {}, (">Matrix",)),
        ("Mirrored", _MATH, {"operation": "LESS_THAN"}, ("Determinant", 0.0)),
        ("Sign", _MATH, {"operation": "MULTIPLY_ADD"}, ("Mirrored", -2.0, 1.0)),
        ("Sides", _THREE, {}, (1.0, 1.0, "Sign")),
        ("Flip", "FunctionNodeCombineTransform", {}, (None, None, "Sides")),
        ("Upright", _TIMES, {}, (">Matrix", "Flip")),
        ("Parts", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, ("Upright",)),
        ("Size", _VECTOR, {"operation": "MULTIPLY"}, ("Parts.Scale", "Sides")),
        ("Turn", "GeometryNodeGroup", {"table": SPELL_TURN}, ("Upright",)),
    )

    GIVES = (
        ("Translation", "NodeSocketVector", "Parts.Translation"),
        ("Rotation", "NodeSocketRotation", "Turn"),
        ("Scale", "NodeSocketVector", "Size"),
        ("Shear", "NodeSocketVector", "Parts.Shear"),
    )


DECOMPOSE_MATRIX = _DecomposeMatrix()


class _BlendMatrix(NodeTable):
    """The group, and a node of it as a blend's words: from one matrix toward another by a
    weight, each part taking a share of that. A place, a size and a shear go straight, a
    turn by the shortest arc, as Maya's ``blendMatrix`` blends a target."""

    NAME = "Blend Matrix"

    SOCKETS = (
        ("Matrix", "NodeSocketMatrix", None, None),
        ("Toward", "NodeSocketMatrix", None, None),
        ("Weight", "NodeSocketFloat", None, 1.0),
        ("Translate", "NodeSocketFloat", "translate", 1.0),
        ("Rotate", "NodeSocketFloat", "rotate", 1.0),
        ("Scale", "NodeSocketFloat", "scale", 1.0),
        ("Shear", "NodeSocketFloat", "shear", 1.0),
    )

    NODES = (
        ("From", "GeometryNodeGroup", {"table": DECOMPOSE_MATRIX}, (">Matrix",)),
        ("To", "GeometryNodeGroup", {"table": DECOMPOSE_MATRIX}, (">Toward",)),
        ("By Translate", _MATH, {"operation": "MULTIPLY"}, (">Weight", ">Translate")),
        ("By Rotate", _MATH, {"operation": "MULTIPLY"}, (">Weight", ">Rotate")),
        ("By Scale", _MATH, {"operation": "MULTIPLY"}, (">Weight", ">Scale")),
        ("By Shear", _MATH, {"operation": "MULTIPLY"}, (">Weight", ">Shear")),
        ("Place", _MIX, {"data_type": "VECTOR"}, ("By Translate", "From.Translation", "To.Translation")),
        ("Turn", _MIX, {"data_type": "ROTATION"}, ("By Rotate", "From.Rotation", "To.Rotation")),
        ("Size", _MIX, {"data_type": "VECTOR"}, ("By Scale", "From.Scale", "To.Scale")),
        ("Slant", _MIX, {"data_type": "VECTOR"}, ("By Shear", "From.Shear", "To.Shear")),
        # put together again: its size down a matrix's diagonal, its shear above that, turned and placed
        ("Sizes", "ShaderNodeSeparateXYZ", {}, ("Size",)),
        ("Sized", _THREE, {}, ("Sizes.Y", "Sizes.Z", "Sizes.Z")),
        ("Slanted", _VECTOR, {"operation": "MULTIPLY"}, ("Slant", "Sized")),
        ("Over", "ShaderNodeSeparateXYZ", {}, ("Slanted",)),
        ("Shaped", "FunctionNodeCombineMatrix", {}, ("Sizes.X", 0.0, 0.0, 0.0, "Over.X", "Sizes.Y", 0.0, 0.0, "Over.Y", "Over.Z", "Sizes.Z", 0.0)),
        ("Placed", "FunctionNodeCombineTransform", {}, ("Place", "Turn", None)),
        ("Whole", _TIMES, {}, ("Placed", "Shaped")),
    )

    GIVES = (("Matrix", "NodeSocketMatrix", "Whole"),)


class _SeenSpace(NodeTable):
    """Where a space holds a node, told in the frame the node hangs in, as Maya's constraints
    work it out (``MaEval.target_turn``): its turn is the target's own, by that of the frame
    *between* the two, for one read off the whole matrix would lean by an uneven size there; its
    place goes by the target's whole matrix, and by the size a joint sets aside twice, as Maya
    takes it off (``MaEval.target_frame``). *Above* is what the target hangs in, whole, and
    *Under* what its own channels count from there, less that size; *Within* what the node's do;
    *Between* what its turn is seen from; each the world where it is not fed. *Sign*:
    the signs of the target's own size, which are no turn of it."""

    NAME = "Seen Space"

    SOCKETS = (
        ("Space", "NodeSocketMatrix", None, None),
        ("Offset", "NodeSocketMatrix", None, None),
        ("Above", "NodeSocketMatrix", None, None),
        ("Under", "NodeSocketMatrix", None, None),
        ("Within", "NodeSocketMatrix", None, None),
        ("Between", "NodeSocketMatrix", None, None),
        ("Sign", "NodeSocketVector", None, (1.0, 1.0, 1.0)),
    )

    _LOCAL = {"rotation_space": "LOCAL"}

    NODES = (
        ("Stands", "FunctionNodeSeparateTransform", {}, (">Space",)),
        ("Held", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, (">Offset",)),
        ("Off", _WAY, {}, ("Held.Translation", ">Space")),
        # less the size set aside once more: out of what it hangs in, and into what its channels count from
        ("Back", "FunctionNodeInvertMatrix", {}, (">Above",)),
        ("Off There", _WAY, {}, ("Off", "Back")),
        ("Off Less", _WAY, {}, ("Off There", ">Under")),
        ("Point", _VECTOR, {"operation": "ADD"}, ("Stands.Translation", "Off Less")),
        ("Into", "FunctionNodeInvertMatrix", {}, (">Within",)),
        ("Place", "FunctionNodeTransformPoint", {}, ("Point", "Into")),
        ("From", "FunctionNodeInvertMatrix", {}, (">Between",)),
        ("Above Seen", _TIMES, {}, ("From", ">Above")),
        ("Over", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, ("Above Seen",)),
        ("Out", "FunctionNodeInvertMatrix", {}, (">Under",)),
        ("Signed", "FunctionNodeCombineTransform", {}, (None, None, ">Sign")),
        ("Hung", _TIMES, {}, ("Out", ">Space")),
        ("Alone", _TIMES, {}, ("Hung", "Signed")),
        ("Own", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, ("Alone",)),
        ("Turn", "FunctionNodeRotateRotation", _LOCAL, ("Over.Rotation", "Own.Rotation")),
        ("Turned", "FunctionNodeRotateRotation", _LOCAL, ("Turn", "Held.Rotation")),
        ("Whole", "FunctionNodeCombineTransform", {}, ("Place", "Turned", None)),
    )

    GIVES = (("Matrix", "NodeSocketMatrix", "Whole"),)


class _MixSpace(NodeTable):
    """One more space mixed into those before it, as Maya's parent and orient constraints mix
    several: a node of it a space, in a row, any number of them. The places are their weighed
    mean. A turn goes on from what the ones before it give toward this one's, by a share of the
    way there:

    - *Average*: the way as the two are spelled, and as far along it as the sum of their
      weighed quaternions points (``MaEval.targets_turn``). A rotation in Geometry Nodes keeps
      the side its angles spell, as Maya's does, so of two more than half a turn apart the way
      is the long one. *Side* is a turn the space's is spelled near.
    - *Shortest*, *Longest*: the one way or the other, by the space's share of all the weights.

    A space of no weight is passed over; where the turns cancel, it is turned as *Canceled* is."""

    NAME = "Mix Space"

    SOCKETS = (
        # what the spaces before it give
        ("Place", "NodeSocketVector", None, (0.0, 0.0, 0.0)),
        ("Turn", "NodeSocketRotation", None, None),
        ("Mixed", "NodeSocketFloat", None, 0.0),
        # this one: where its target stands, what it holds its node off by, its weight of the total
        ("Space", "NodeSocketMatrix", None, None),
        ("Offset", "NodeSocketMatrix", None, None),
        ("Weight", "NodeSocketFloat", None, 1.0),
        ("Total", "NodeSocketFloat", None, 1.0),
        ("Way", "NodeSocketMenu", None, "Average"),
        ("Side", "NodeSocketRotation", None, None),
        ("Canceled", "NodeSocketRotation", None, None),
    )

    #: What each gives the next of a row, the first two what a row gives.
    SO_FAR = ("Place", "Turn", "Mixed")

    #: Each way's item, by the graph's word (``RigGraph.BLEND_INTERPS``).
    ITEMS = {"average": "Average", "shortest": "Shortest", "longest": "Longest"}

    _LOCAL, _WHOLE = {"rotation_space": "LOCAL"}, 2.0 * math.pi

    NODES = (
        ("Share", _MATH, {"operation": "DIVIDE"}, (">Weight", ">Total")),
        ("Held", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, (">Offset",)),
        ("Point", "FunctionNodeTransformPoint", {}, ("Held.Translation", ">Space")),
        ("Moved", _VECTOR, {"operation": "MULTIPLY_ADD"}, ("Point", "Share", ">Place")),
        # its turn, spelled on the side of the one it is to stand near
        ("Parts", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, (">Space",)),
        ("Turned", "FunctionNodeRotateRotation", _LOCAL, ("Parts.Rotation", "Held.Rotation")),
        ("Of Turned", "FunctionNodeRotationToQuaternion", {}, ("Turned",)),
        ("Of Side", "FunctionNodeRotationToQuaternion", {}, (">Side",)),
        ("Turned Axis", _THREE, {}, ("Of Turned.X", "Of Turned.Y", "Of Turned.Z")),
        ("Side Axis", _THREE, {}, ("Of Side.X", "Of Side.Y", "Of Side.Z")),
        ("Along Axis", _VECTOR, {"operation": "DOT_PRODUCT"}, ("Turned Axis", "Side Axis")),
        ("Along", _MATH, {"operation": "MULTIPLY_ADD"}, ("Of Turned.W", "Of Side.W", "Along Axis.Value")),
        ("Far", _MATH, {"operation": "LESS_THAN"}, ("Along", 0.0)),
        ("A Turn On", _MATH, {"operation": "MULTIPLY"}, ("Far", _WHOLE)),
        ("On", "FunctionNodeAxisAngleToRotation", {}, ((0.0, 0.0, 1.0), "A Turn On")),
        ("Spelled", "FunctionNodeRotateRotation", _LOCAL, ("Turned", "On")),
        # the way there from the turn so far, as the two are spelled
        ("Back", "FunctionNodeInvertRotation", {}, (">Turn",)),
        ("Between", "FunctionNodeRotateRotation", _LOCAL, ("Back", "Spelled")),
        ("Way", "FunctionNodeRotationToAxisAngle", {}, ("Between",)),
        # how far along it their weighed sum points, and how long that is
        ("Of Between", "FunctionNodeRotationToQuaternion", {}, ("Between",)),
        ("Between Axis", _THREE, {}, ("Of Between.X", "Of Between.Y", "Of Between.Z")),
        ("Sine", _VECTOR, {"operation": "LENGTH"}, ("Between Axis",)),
        ("Aside", _MATH, {"operation": "MULTIPLY"}, ("Share", "Sine.Value")),
        ("Ahead", _MATH, {"operation": "MULTIPLY_ADD"}, ("Share", "Of Between.W", ">Mixed")),
        ("Half Taken", _MATH, {"operation": "ARCTAN2"}, ("Aside", "Ahead")),
        ("To The Sum", _MATH, {"operation": "MULTIPLY"}, ("Half Taken", 2.0)),
        ("Sum", _THREE, {}, ("Aside", "Ahead", 0.0)),
        ("Sum Length", _VECTOR, {"operation": "LENGTH"}, ("Sum",)),
        # or the short way there, and the long: all of it onto the first, whatever its share. Another's may
        # be less than none, or past all of it, as a tangent plays a weight past its keys
        ("Short", _MATH, {"operation": "WRAP"}, ("Way.Angle", math.pi, -math.pi)),
        ("Short Sign", _MATH, {"operation": "SIGN"}, ("Short",)),
        ("Long", _MATH, {"operation": "MULTIPLY_ADD"}, ("Short Sign", -_WHOLE, "Short")),
        ("Is First", _MATH, {"operation": "LESS_THAN"}, (">Mixed", 1e-5)),
        ("Left", _MATH, {"operation": "SUBTRACT"}, (1.0, "Share")),
        ("Taken", _MATH, {"operation": "MULTIPLY_ADD"}, ("Is First", "Left", "Share")),
        ("By Short", _MATH, {"operation": "MULTIPLY"}, ("Short", "Taken")),
        ("By Long", _MATH, {"operation": "MULTIPLY"}, ("Long", "Taken")),
        ("Share Alone", _MATH, {"operation": "ABSOLUTE"}, ("Share",)),
        ("Weighs", _MATH, {"operation": "GREATER_THAN"}, ("Share Alone", 1e-5)),
        ("Any", _MATH, {"operation": "MAXIMUM"}, (">Mixed", "Weighs")),
        # what it comes to
        ("By Average", _THREE, {}, ("To The Sum", "Sum Length", 0.0)),
        ("By Shortest", _THREE, {}, ("By Short", "Any", 0.0)),
        ("By Longest", _THREE, {}, ("By Long", "Any", 0.0)),
        ("By Way", "GeometryNodeMenuSwitch", {"data_type": "VECTOR", "items": ("Average", "Shortest", "Longest")}, (">Way", "By Average", "By Shortest", "By Longest")),
        ("Step", "ShaderNodeSeparateXYZ", {}, ("By Way",)),
        ("Going", "FunctionNodeAxisAngleToRotation", {}, ("Way.Axis", "Step.X")),
        ("Gone", "FunctionNodeRotateRotation", _LOCAL, (">Turn", "Going")),
        ("Cancels", "FunctionNodeCompare", {"data_type": "FLOAT", "operation": "LESS_THAN"}, ("Step.Y", 1e-5)),
        ("Mean", "GeometryNodeSwitch", {"input_type": "ROTATION"}, ("Cancels", "Gone", ">Canceled")),
    )

    GIVES = (
        ("Place", "NodeSocketVector", "Moved"),
        ("Turn", "NodeSocketRotation", "Mean"),
        ("Mixed", "NodeSocketFloat", "Step.Y"),
        ("Spelled", "NodeSocketRotation", "Spelled"),
    )


class _MixSize(NodeTable):
    """The size one more *Space* gives a node, over that of those before it, as Maya's scale
    constraint works it out (``MaEval._of_scaleConstraint``): its own (what it is in *Under*, where
    its channels count from), by that of what it hangs in (*Above*) and by that of what turns the
    world into what the node does (*Within*), each parted as Maya parts one; to the power of its
    *Weight*. No length read in the world is that where one of them leans by an uneven size."""

    NAME = "Mix Size"

    SOCKETS = (
        ("Size", "NodeSocketVector", None, (1.0, 1.0, 1.0)),  # what those before it give
        ("Space", "NodeSocketMatrix", None, None),
        ("Under", "NodeSocketMatrix", None, None),
        ("Above", "NodeSocketMatrix", None, None),
        ("Within", "NodeSocketMatrix", None, None),
        ("Weight", "NodeSocketFloat", None, 1.0),
    )

    NODES = (
        ("Back", "FunctionNodeInvertMatrix", {}, (">Under",)),
        ("Alone", _TIMES, {}, ("Back", ">Space")),
        ("Own", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, ("Alone",)),
        ("Over", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, (">Above",)),
        ("Into", "FunctionNodeInvertMatrix", {}, (">Within",)),
        ("In", "GeometryNodeGroup", {"table": SPLIT_MATRIX}, ("Into",)),
        ("Hung", _VECTOR, {"operation": "MULTIPLY"}, ("Own.Scale", "Over.Scale")),
        ("Seen", _VECTOR, {"operation": "MULTIPLY"}, ("Hung", "In.Scale")),
        ("Lengths", _VECTOR, {"operation": "ABSOLUTE"}, ("Seen",)),
        ("Each", "ShaderNodeSeparateXYZ", {}, ("Lengths",)),
        *((f"By {axis}", _MATH, {"operation": "POWER"}, (f"Each.{axis}", ">Weight")) for axis in "XYZ"),
        ("Weighed", _THREE, {}, ("By X", "By Y", "By Z")),
        ("Whole", _VECTOR, {"operation": "MULTIPLY"}, (">Size", "Weighed")),
    )

    GIVES = (("Size", "NodeSocketVector", "Whole"),)


BLEND_MATRIX, ADD_MATRIX, SEEN_SPACE, MIX_SPACE, MIX_SIZE = _BlendMatrix(), _AddMatrix(), _SeenSpace(), _MixSpace(), _MixSize()
