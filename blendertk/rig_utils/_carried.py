# !/usr/bin/python
# coding=utf-8
"""What Maya's own attributes that ride an object by name show here (``ptk.MaNodes.CARRIED``).

Blender holds no shear: a sheared node's ``shearXY``, ``shearXZ`` and ``shearYZ`` ride its
object as custom properties, keys too, and a Geometry Nodes modifier shears what it draws
as Maya does beneath its scale (``ptk.MaMatrix.shear_beneath``), its three numbers driven
by simple expressions of those properties and the object's scale: live with no Python, and
read back as the shear it shows (never as a deformer of its own). An object's own matrix
lacks it, so whatever takes that for where Maya has the node asks :meth:`Carried.world`, and
a node tree that reads it puts the same three numbers after it (``_MatrixTree``).
"""
from typing import Any, Mapping, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk

from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.rig_utils._rig_utils import RigUtils


class Carried:
    """The shear an object carries, and the modifier that shows it."""

    #: The modifier's name on each object.
    MODIFIER = "shear"
    #: Each of the group's inputs, and the expression of the object's properties and scale
    #: that drives it (``ptk.MaMatrix.shear_beneath``).
    INPUTS = {"a": "xy * sy / sx", "b": "xz * sz / sx", "c": "yz * sz / sy"}
    #: What each of an expression's names reads of the object.
    READS = {**{name: f'["{of}"]' for name, of in zip(("xy", "xz", "yz"), ptk.MaNodes.CARRIED)}, **{f"s{axis}": f"scale[{at}]" for at, axis in enumerate("xyz")}}
    #: Where each input stands in the group's matrix, by column and row (Blender counts
    #: both from 1, a column's four numbers together).
    CELLS = {"a": (2, 1), "b": (3, 1), "c": (3, 2)}

    #: The node group every shear's modifier shares (made below, of :meth:`_shears`).
    SHEAR: NodeGroup

    @classmethod
    def apply(cls, obj: Any, values: Mapping[str, float], at: int = 0) -> None:
        """Give *obj* the carried *values* (``{shearXY: ..}``) and the modifier that shows
        them, the one numbered *at*: the first, so what deforms it finds it sheared, or past
        what has it stand where its own place is."""
        for name, value in values.items():
            obj[name] = float(value)
        if obj.type != "MESH" or obj.modifiers.get(cls.MODIFIER) is not None:
            return
        modifier = cls.SHEAR.wear(obj, cls.MODIFIER, {})
        obj.modifiers.move(len(obj.modifiers) - 1, at)
        inputs = NodeInputs(modifier)
        for name in cls.INPUTS:
            cls.drive(RigUtils._driver_add(obj, inputs.path(name)), obj, name)

    @classmethod
    def hang(cls, obj: Any) -> None:
        """Hang what *obj* holds through its shear as it stands now (:meth:`beneath`): Maya
        places it beneath its parent's whole matrix, shear and all, which a parent's inverse
        holds here."""
        from mathutils import Matrix

        beneath = Matrix(cls.beneath(cls.values(obj))[0].tolist())
        for kid in obj.children:
            if kid.parent_type == "OBJECT":
                kid.matrix_parent_inverse = beneath @ kid.matrix_parent_inverse

    @staticmethod
    def hung(kid: Any) -> Optional[np.ndarray]:
        """The shear *kid* was hung through (:meth:`hang`): the upper triangle before the turn
        of its parent inverse, a 4 x 4; ``None`` where that sizes it by axis, so was no such."""
        placed = np.array(kid.matrix_parent_inverse, "f8")[:3, :3]
        try:  # placed = triangle @ turn: Cholesky from the last row up
            upper = np.linalg.cholesky((placed @ placed.T)[::-1, ::-1])[::-1, ::-1]
        except np.linalg.LinAlgError:
            return None
        sizes, out = np.diag(upper), np.eye(4)
        out[:3, :3] = upper / sizes
        return out if np.ptp(sizes) <= 1e-5 * sizes.max() else None

    @classmethod
    def lift(cls, obj: Any) -> Tuple[Mapping[str, float], Sequence[Tuple[Any, Any]], int]:
        """Take the shear *obj* carries off it, and out of what its children hang by
        (:meth:`hung`). What it was, for :meth:`give_back`."""
        from mathutils import Matrix

        values = {name: float(obj[name]) for name in ptk.MaNodes.CARRIED if name in obj.keys()}
        hung = [(kid, kid.matrix_parent_inverse.copy()) for kid in obj.children if kid.parent_type == "OBJECT"]
        for kid, inverse in hung:
            through = cls.hung(kid)
            if through is not None:
                kid.matrix_parent_inverse = Matrix(through.tolist()).inverted() @ inverse
        for name in values:
            del obj[name]
        modifier, at = obj.modifiers.get(cls.MODIFIER), 0
        if modifier is not None and cls.is_effect(modifier):
            at = obj.modifiers.find(modifier.name)
            inputs = NodeInputs(modifier)
            for name in cls.INPUTS:
                obj.driver_remove(inputs.path(name))
            obj.modifiers.remove(modifier)
        return values, hung, at

    @classmethod
    def give_back(cls, obj: Any, lifted: Tuple[Mapping[str, float], Sequence[Tuple[Any, Any]], int]) -> None:
        """Have *obj* carry again what :meth:`lift` took off it."""
        values, hung, at = lifted
        cls.apply(obj, values, at)
        for kid, inverse in hung:
            kid.matrix_parent_inverse = inverse

    @classmethod
    def drive(cls, fcurve: Any, obj: Any, name: str) -> None:
        """Have the driver *fcurve* work out the input *name* (:attr:`INPUTS`) of *obj*'s shear."""
        driver = fcurve.driver
        driver.type, driver.expression = "SCRIPTED", cls.INPUTS[name]
        for var, path in cls.READS.items():
            held = driver.variables.new()
            held.name, held.targets[0].id, held.targets[0].data_path = var, obj, path

    @classmethod
    def driven(cls, fcurve: Any) -> Optional[Tuple[Any, str]]:
        """``(object, input's name)`` the driver *fcurve* works out (:meth:`drive`, the other
        way); ``None`` for another."""
        driver = fcurve.driver
        name = next((name for name, said in cls.INPUTS.items() if said == driver.expression), None)
        read = {var.name: var.targets[0].data_path for var in driver.variables if var.type == "SINGLE_PROP"}
        of = {var.targets[0].id for var in driver.variables}
        return (of.pop(), name) if name is not None and len(of) == 1 and read == cls.READS else None

    @classmethod
    def _shears(cls, wiring: Wiring) -> None:
        """What the shear draws, through a matrix whose cells :attr:`CELLS` are its inputs."""
        made, links = wiring.tree.nodes.new, wiring.tree.links.new
        cells, move, out = made("FunctionNodeCombineMatrix"), made("GeometryNodeTransform"), made("NodeGroupOutput")
        move.inputs["Mode"].default_value = "Matrix"
        for name, (column, row) in cls.CELLS.items():
            links(wiring.given[name], cells.inputs[(column - 1) * 4 + row - 1])
        links(wiring.given["Geometry"], move.inputs["Geometry"])
        links(cells.outputs[0], move.inputs["Transform"])
        links(move.outputs[0], out.inputs[0])
        cells.location, move.location, out.location = (200, -150), (400, 0), (600, 0)

    @classmethod
    def is_effect(cls, modifier: Any) -> bool:
        """Whether *modifier* shows what its object carries: no deformer of its own."""
        return cls.SHEAR.worn(modifier)

    @staticmethod
    def values(obj: Any) -> Optional[np.ndarray]:
        """*obj*'s carried shear and its scale now (``shearXY, shearXZ, shearYZ, sx, sy,
        sz``); ``None`` where it carries none."""
        names = ptk.MaNodes.CARRIED
        if not any(name in obj.keys() for name in names):
            return None
        return np.array([float(obj.get(name, 0.0)) for name in names] + list(obj.scale), "f8")

    @classmethod
    def world(cls, obj: Any) -> Any:
        """Where Maya has *obj* now: its own matrix, with the shear it carries."""
        from mathutils import Matrix

        values = cls.values(obj)
        return obj.matrix_world.copy() if values is None else obj.matrix_world @ Matrix(cls.beneath(values)[0].tolist())

    @staticmethod
    def beneath(rows: np.ndarray) -> np.ndarray:
        """``(n, 4, 4)``: the shear beneath the scale of each row of :meth:`values`."""
        rows = np.atleast_2d(rows)
        out = np.tile(np.eye(4), (len(rows), 1, 1))
        for at, row in enumerate(rows):
            out[at, :3, :3] = ptk.MaMatrix.shear_beneath(row[:3], row[3:])
        return out


Carried.SHEAR = NodeGroup("maya_shear", [(name, "NodeSocketFloat", None) for name in Carried.INPUTS], Carried._shears)
