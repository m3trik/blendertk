# !/usr/bin/python
# coding=utf-8
"""A rig graph's ``transform/matrix`` record in Blender (schema 7.4, 15.21, 15.23).

A matrix record is a product of world matrices, inverses, constants and weighted
blends in the source's row order. ``K * X * inverse(parent)`` on a node's offset parent
matrix is Blender's own Child Of, in the owner's own space, and a weighted sum of what bones
move from their rests its Armature constraint. Any other is a Geometry
Nodes tree of no Python (:class:`_MatrixTree`), one node per factor: a constant a
Combine Matrix, a node's world a Combine Matrix of the numbers drivers read off it (a
bone's, its armature's world times its own there), an inverse an Invert Matrix, a blend
one *Blend Matrix* group and a sum *Add Matrix* ones (``_blend_matrix``), an aim one *Aim Matrix* group
(``_aim_matrix``; one that goes by shapes, a group for each: :data:`_MatrixTree.WAYS`), a pin one *UV Pin* group and what a mesh carries one *Proximity Pin*
(``_rig_graph_rivets``), a matrix of numbers one Combine Transform or one Combine Matrix of them.
A Geometry Attribute constraint applies it: to the node it places, before the node's own
channels; to an empty standing for a derived node, as its world.

The source's axes and units enter as ``G`` (Blender world = ``G @`` source world), told
once before the product and beside each world in it, a node's own landed frame as the
constant after its world; all stand as nodes of their own, so the tree reads back as the
record it was (:meth:`_MatrixTree.read`), its lengths in their unit.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.node_utils._node_groups import NodeInputs
from blendertk.node_utils._nurbs_surface import NurbsCage
from blendertk.rig_utils._aim_matrix import AIM_MATRIX, AIM_SPACE
from blendertk.rig_utils._blend_matrix import ADD_MATRIX, BLEND_MATRIX, MIX_SIZE, MIX_SPACE, SEEN_SPACE, SPELL_TURN, SPLIT_MATRIX
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._rig_graph_programs import _RigGraphProgramsInternal
from blendertk.rig_utils._rig_graph_paths import CURVE_TANGENT
from blendertk.rig_utils._rig_graph_rivets import CARRY, FACES, PIN, SURFACE_NORMAL
from blendertk.rig_utils._rig_graph_surfaces import SURFACE_FACING, SURFACE_PIN
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils


class _MatrixTree:
    """One matrix expression as nodes of a Geometry Nodes *tree*, and the expression a
    tree so built computes.

    Factors are ``("world", id)``, ``("inv", id)``, ``("const", Matrix)``, ``("inverse",
    factors)``, ``("blend", factors, factors, weight, {part: share})``, ``("sum", ((factors,
    weight), ...))``, ``("mix", way, (space, ...))`` (a constraint's own mix of the spaces it
    holds a node in, :meth:`mix`), ``("face", {word: value})`` (its own aim, :meth:`face`),
    ``("aim", factors, {word: value})``,
    ``("pin", world, u, v, {word: value})``, ``("carry", factors, world, {word: value})``,
    ``("compose", {part: three numbers})`` and ``("rows", twelve numbers)``
    (``ptk.RigMatrix``, its nodes and constants resolved), in the source's row order
    (``_RigGraphMatricesInternal._matrix_terms``). Built, a product is a chain of
    Multiply Matrices nodes in Blender's column order; read, the chain is flattened,
    but for a node's world times its frame (:meth:`framed`), one factor. To be read, a tree
    is told what each of its driven inputs *reads* of a node's matrix: ``{identifier:
    (object, bone name, column, row)}``, a bone ``None`` for the shear the object carries.
    """

    #: The group that gives the way an aim points by a shape, by the role of that in its record.
    WAYS = {SURFACE_NORMAL: "surface", SURFACE_FACING: "surface", CURVE_TANGENT: "curve"}
    #: The parts a Combine Transform is made of, as a matrix expression names them.
    NAMED = ("translate", "rotate", "scale")

    def __init__(
        self, tree: Any, grouped: Optional[Callable[[Any], Any]] = None, reads: Optional[Dict[str, Tuple[Any, Optional[str], int, int]]] = None,
        ridden: Optional[Callable[[str], Tuple[Any, Optional[Any]]]] = None,
    ):  # fmt: skip
        self.tree = tree
        self.ridden = ridden  # ``(the mesh object of a node, its frame)``, for a pin on it
        self.grouped = grouped or (lambda table: table.tree())  # the group a table states
        self.reads = reads or {}
        #: What takes the world of the file a record is read for to the one the tree is told in
        #: (its ``G``), a turn in column order: a rig that came up one way and leaves up
        #: another. ``None`` where the two are up alike.
        self.crossed: Optional[Any] = None
        #: The socket of the three angles a node turns by (:meth:`spelled`).
        self.turned: Callable[[str], Any] = lambda node_id: None
        #: What the number *socket* takes stands at now (:meth:`spells`).
        self.stood: Callable[[Any], float] = lambda socket: float(socket.default_value)

    # -- built ----------------------------------------------------------------------

    def new(self, idname: str) -> Any:
        return self.tree.nodes.new(idname)

    def link(self, socket: Any, into: Any) -> None:
        self.tree.links.new(socket, into)

    def tell(self, socket: Any, number: float) -> None:
        """Have the unlinked number *socket* hold *number*, where it holds another: at each one set
        Blender goes over every node tree of the file."""
        if str(socket.default_value) != str(float(number)):  # 0.0 is not -0.0
            self._set(socket, number)

    @staticmethod
    def _set(socket: Any, number: float) -> None:
        socket.default_value = number

    def constant(self, matrix: Any) -> Any:
        node = self.new("FunctionNodeCombineMatrix")
        for index, value in enumerate(v for column in matrix.col for v in column):
            self.tell(node.inputs[index], value)  # column by column, as its inputs run
        return node.outputs[0]

    def product(self, factors: List[Any]) -> Any:
        """The product of matrix sockets *factors*, left to right (identity for none)."""
        from mathutils import Matrix

        if not factors:
            return self.constant(Matrix.Identity(4))
        out = factors[0]
        for factor in factors[1:]:
            node = self.new("FunctionNodeMatrixMultiply")
            self.link(out, node.inputs[0])
            self.link(factor, node.inputs[1])
            out = node.outputs[0]
        return out

    def framed(self, world: Any, frame: Optional[Any]) -> Any:
        """A node's world socket times the constant *frame* its source's axes are in."""
        return world if frame is None else self.product([world, self.constant(frame)])

    def inverse(self, socket: Any) -> Any:
        node = self.new("FunctionNodeInvertMatrix")
        self.link(socket, node.inputs["Matrix"])
        return node.outputs["Matrix"]

    def feed(self, number: str, into: Any, weighed: Callable[[str], Any]) -> None:
        """Give the socket *into* a *number*: itself, or the socket *weighed* works it out on."""
        still = ptk.RigMatrix.number(number)
        if still is None:
            self.link(weighed(number), into)
        else:
            self.tell(into, still)

    def group(self, table: Any) -> Any:
        """A node of the group *table* states (``NodeTable``)."""
        node = self.new("GeometryNodeGroup")
        node.node_tree = self.grouped(table)
        return node

    def blend(self, first: Any, second: Any, weight: str, shares: Dict[str, str], weighed: Callable[[str], Any]) -> Any:
        """From *first* toward *second* by *weight*, each part by its share of that: a *Blend
        Matrix* (``_blend_matrix``)."""
        node = self.group(BLEND_MATRIX)
        self.link(first, node.inputs["Matrix"])
        self.link(second, node.inputs["Toward"])
        self.feed(weight, node.inputs["Weight"], weighed)
        for name, _kind, word, _unset in BLEND_MATRIX.SOCKETS:
            if word is not None:
                self.feed(ptk.RigMatrix.share(shares, word), node.inputs[name], weighed)
        return node.outputs[0]

    def sum(self, parts: Sequence[Tuple[Any, str]], weighed: Callable[[str], Any]) -> Any:
        """Each ``(matrix socket, weight)`` of *parts* added: an *Add Matrix* of the first two,
        and one for each after them (``_blend_matrix``)."""
        (whole, by), *others = parts
        for other in others or [None]:
            node = self.group(ADD_MATRIX)
            for (held, weight), (side, at) in zip(((whole, by), other or (None, "0.0")), ADD_MATRIX.PAIRS):
                if held is not None:
                    self.link(held, node.inputs[side])
                self.feed(weight, node.inputs[at], weighed)
            whole, by = node.outputs[0], "1.0"
        return whole

    #: A degree, as a turn's node takes one: the numbers fed to it stay the degrees they are.
    DEGREE = math.radians(1.0)

    def compose(self, said: Dict[str, Sequence[str]], weighed: Callable[[str], Any]) -> Any:
        """The matrix of the numbers *said* of each part, a turn's in degrees."""
        whole = self.new("FunctionNodeCombineTransform")
        for slot, name in enumerate(self.NAMED):
            held = self.new("ShaderNodeCombineXYZ")
            for number, into in zip(said[name], held.inputs):
                self.feed(number, into, weighed)
            if name == "rotate":
                degrees, held = held, self.new("ShaderNodeVectorMath")
                held.operation = "SCALE"
                self.link(degrees.outputs[0], held.inputs[0])
                held.inputs["Scale"].default_value = self.DEGREE
                turn = self.new("FunctionNodeEulerToRotation")
                self.link(held.outputs[0], turn.inputs[0])
                held = turn
            self.link(held.outputs[0], whole.inputs[slot])
        return whole.outputs[0]

    def turn(self, quaternion: Sequence[float]) -> Any:
        """The turn *quaternion* (w first), on the side it says."""
        node = self.new("FunctionNodeQuaternionToRotation")
        for into, value in zip(node.inputs, quaternion):
            into.default_value = value
        return node.outputs[0]

    def then(self, turn: Any, first: Any) -> Any:
        """The turn *first*, then *turn*, each on its own side."""
        node = self.new("FunctionNodeRotateRotation")
        node.rotation_space = "LOCAL"
        self.link(turn, node.inputs[0])
        self.link(first, node.inputs[1])
        return node.outputs[0]

    def spelled(self, said: Dict[str, Any], built: Callable[[List[Tuple]], Any], turned: Callable[[str], Any]) -> Any:
        """The turn of a space, on the side its angles spell (:meth:`mix`): *built* gives the
        matrix socket of terms, *turned* the three angles a node turns by, or the turn of one that
        turns by a quaternion (no ``order``), which has a side of its own."""
        angles, held = turned(said["id"]), self.turn(said["after"])
        if said["order"] is None:
            held = self.then(held, angles)
        for letter in [None] if said["order"] == "xyz" else reversed(said["order"] or ""):  # an Euler turns by X, Y, then Z
            alone = angles
            if letter is not None:
                only = self.new("ShaderNodeVectorMath")
                only.operation = "MULTIPLY"
                self.link(angles, only.inputs[0])
                only.inputs[1].default_value = [float(letter == axis) for axis in "xyz"]
                alone = only.outputs[0]
            own = self.new("FunctionNodeEulerToRotation")
            self.link(alone, own.inputs[0])
            held = self.then(held, own.outputs[0])
        held = self.then(held, self.turn(said["before"]))
        if said.get("above") is not None:
            group = self.group(SPELL_TURN)
            self.link(built(said["above"]), group.inputs[0])
            held = self.then(next(out for out in group.outputs if out.name == "Rotation"), held)
        return held

    def mix(self, way: str, spaces: Sequence[Dict[str, Any]], g: Any, framed: Callable[[str], Any], weighed: Callable[[str], Any]) -> Any:
        """What the constraint that holds its node in *spaces* gives, mixing their turns by *way*
        (``RigGraph.BLEND_INTERPS``): one *Mix Space* each, in a row (``_blend_matrix``). A space:
        its ``frame`` and the ``offset`` it holds the node at, terms; the frame it is seen from
        (``within``, terms, none for the world); its ``weight``; and
        where its turn is on the side its angles spell, those (``spelled``: the node ``id`` they
        are, their ``order``, none for a quaternion, what is turned ``before`` them and ``after``, quaternions, then by
        the frame it hangs in, seen from the driven's, spelled itself (``above``), terms, where
        the two are not one). Any other is on the side nearest the first's.
        One whose turn leans by a size (``seen``) says the driven's frame (``within``, and as its
        turn sees it ``between``), what it hangs in itself (``above``) and what its own channels
        count from there (``under``), terms, and its own size's signs (``sign``): a *Seen Space*."""
        node, first, total, back = None, None, None, None
        for space in spaces:
            fixed = ptk.RigMatrix.number(space["weight"])
            if total is None:
                total = fixed if fixed is not None else weighed(space["weight"])
            elif fixed is not None and isinstance(total, float):
                total += fixed
            else:
                added = self.new("ShaderNodeMath")
                for into, number in zip(added.inputs, (total, fixed if fixed is not None else weighed(space["weight"]))):
                    if isinstance(number, float):
                        into.default_value = number
                    else:
                        self.link(number, into)
                total = added.outputs[0]
        for space in spaces:
            before, node = node, self.group(MIX_SPACE)
            first = first or node
            seen, told = space.get("seen"), node
            if seen is not None:
                told = self.group(SEEN_SPACE)
                self.link(told.outputs[0], node.inputs["Space"])
                told.inputs["Sign"].default_value = seen["sign"]
            for name, terms in (("Space", space["frame"]), ("Offset", space["offset"]), *((name.title(), seen[name]) for name in ("above", "under", "within", "between") if seen)):
                if terms:
                    held = self.build(terms, g, framed, weighed)
                    if name == "Space" and space.get("within"):
                        back = back or self.inverse(self.build(space["within"], g, framed, weighed))
                        held = self.product([back, held])
                    self.link(held, told.inputs[name])
            self.feed(space["weight"], node.inputs["Weight"], weighed)
            if isinstance(total, float):
                node.inputs["Total"].default_value = total
            else:
                self.link(total, node.inputs["Total"])
            node.inputs["Way"].default_value = MIX_SPACE.ITEMS[way]
            if before is not None:
                for name in MIX_SPACE.SO_FAR:
                    self.link(before.outputs[name], node.inputs[name])
            if space.get("spelled"):
                self.link(self.spelled(space["spelled"], lambda terms: self.build(terms, g, framed, weighed), self.turned), node.inputs["Side"])
            elif before is not None:
                self.link(first.outputs["Spelled"], node.inputs["Side"])
        whole = self.new("FunctionNodeCombineTransform")
        for name, into in zip(MIX_SPACE.SO_FAR, whole.inputs[:2]):
            self.link(node.outputs[name], into)
        return whole.outputs[0]

    def size(self, start: Sequence[float], spaces: Sequence[Dict[str, Any]], built: Callable[[List[Tuple]], Any], weighed: Callable[[str], Any]) -> Any:
        """The matrix of the size a constraint gives its node by *spaces*, no root of it taken: one
        *Mix Size* each, in a row from *start* (``_blend_matrix``). A space: its ``space``, what its
        own channels count from (``under``), what it hangs in (``above``) and what the node does
        (``within``), terms, none for the world; and its ``weight``."""
        node = None
        for space in spaces:
            before, node = node, self.group(MIX_SIZE)
            if before is None:
                node.inputs["Size"].default_value = tuple(start)
            else:
                self.link(before.outputs[0], node.inputs["Size"])
            for name in ("space", "under", "above", "within"):
                if space[name]:
                    self.link(built(space[name]), node.inputs[name.title()])
            self.feed(space["weight"], node.inputs["Weight"], weighed)
        whole = self.new("FunctionNodeCombineTransform")
        self.link(node.outputs[0], whole.inputs[2])
        return whole.outputs[0]

    def sized(self, node: Any, g: Any, world: Callable, weight: Callable[[Any], str]) -> Tuple:
        """The term of the Combine Transform *node* that ends a row of *Mix Size* (:meth:`size`,
        the other way): what it starts from, and each ``(node, weight)``."""
        spaces, held = [], self.from_socket(node.inputs[2])
        while held is not None:
            one = held.node
            read = self.read(self.factors(self.from_socket(one.inputs["Space"])), g, world, weight)
            spaces.insert(0, (next(term[1] for term in read if term[0] == "world"), self.number(one.inputs["Weight"], weight)))
            held = self.from_socket(one.inputs["Size"])
        return "size", tuple(one.inputs["Size"].default_value), tuple(spaces)

    def face(self, said: Dict[str, Any], built: Callable[[List[Tuple]], Any], weighed: Callable[[str], Any]) -> Any:
        """How the constraint that aims its node turns it, in the frame that hangs in: an *Aim
        Space* (``_aim_matrix``). *said*, by its inputs' names: matrices as terms, which *built*
        gives the socket of, else what the input holds; the *Way*, the shapes it goes by, each
        ``{"role", "shape", "world", "weight", what a record says of a mesh}``, a group of
        :attr:`WAYS` each in a row."""
        node = self.group(AIM_SPACE)
        for name, kind, _word, _unset in AIM_SPACE.SOCKETS:
            if not said.get(name):
                continue
            if name == "Way":
                way = None
                for one in said[name]:
                    caged = NurbsCage.of(one["shape"]) is not None
                    group = next(group for group, role in self.WAYS.items() if role == one["role"] and (group is SURFACE_FACING) == caged)
                    held = self.group(group)
                    held.inputs[group.shape].default_value = one["shape"]
                    for word in FACES.keys() & one.keys():
                        held.inputs[FACES[word][0]].default_value = one[word]
                    self.link(built(one["world"]), held.inputs["World"])
                    self.link(self.from_socket(node.inputs["Place"]), held.inputs["Place"])
                    self.feed(one["weight"], held.inputs["Weight"], weighed)
                    if way is not None:
                        self.link(way, held.inputs["Way"])
                    way = held.outputs[0]
                self.link(way, node.inputs[name])
            elif kind == "NodeSocketMatrix":
                self.link(built(said[name]), node.inputs[name])
            elif kind in self.THREE and any(isinstance(number, str) for number in said[name]):  # it plays
                three = self.new("ShaderNodeCombineXYZ")
                for number, into in zip(said[name], three.inputs):
                    self.feed(number, into, weighed)
                if self.THREE[kind] is not None:
                    three, vector = self.new(self.THREE[kind]), three
                    self.link(vector.outputs[0], three.inputs[0])
                self.link(three.outputs[0], node.inputs[name])
            else:
                node.inputs[name].default_value = said[name]
        return node.outputs[0]

    #: What makes three numbers what a socket of each kind takes: nothing, of a vector; a turn by them.
    THREE = {"NodeSocketVector": None, "NodeSocketRotation": "FunctionNodeEulerToRotation"}

    def faced(self, node: Any, weight: Callable[[Any], str]) -> Dict[str, Any]:
        """What the *Aim Space* *node* says (:meth:`face`, the other way): each matrix it goes by
        what stands there (:meth:`unframed`), else what the input holds; the shapes it goes by, less
        their worlds; and whether it aims less a size its up goes by (:meth:`set_aside`). Three
        numbers one of which plays are expressions, each as *weight* tells it."""
        said: Dict[str, Any] = self.set_aside(node, "Above", "Within")
        for name, kind, _word, _unset in AIM_SPACE.SOCKETS:
            socket = node.inputs[name]
            if kind == "NodeSocketMatrix":
                fed = self.from_socket(socket)
                said[name] = self.unframed(self.factors(fed)[-1]) if fed is not None and name in ("Target", "Up Object") else None
            elif name == "Way":
                said[name], fed = [], self.from_socket(socket)
                while fed is not None:
                    held = fed.node.inputs
                    group = next((group for group in self.WAYS if group.is_node(fed.node)), None)
                    if group is None or held[group.shape].default_value is None:
                        raise ptk.RigRefusal(f"an aim goes by what {fed.node.name} gives, which is the way of no shape")
                    words = {word: held[name].default_value for word, (name, *_kind) in FACES.items() if name in held}
                    said["Way"].insert(0, {"role": self.WAYS[group], "shape": held[group.shape].default_value, "weight": self.number(held["Weight"], weight), **words})
                    fed = self.from_socket(held["Way"])
            elif kind in self.THREE and socket.is_linked:
                fed = self.from_socket(socket)
                if self.THREE[kind] is not None:
                    fed = self.from_socket(fed.node.inputs[0])
                said[name] = [self.number(into, weight) for into in fed.node.inputs]
            elif kind == "NodeSocketVector":
                said[name] = tuple(AIM_SPACE.held(v) for v in socket.default_value)
            else:
                said[name] = socket.default_value
        return said

    def rows(self, numbers: Sequence[str], weighed: Callable[[str], Any]) -> Any:
        """The matrix whose rows, as its source has them, are the twelve *numbers*."""
        node = self.new("FunctionNodeCombineMatrix")  # its inputs run column by column: a source's row
        for at, number in enumerate(numbers):
            self.feed(number, node.inputs[at // 3 * 4 + at % 3], weighed)
        return node.outputs[0]

    def aim(self, matrix: Any, said: Dict[str, Any], weighed: Callable[[str], Any]) -> Any:
        """The *Aim Matrix* of socket *matrix* by an aim's words, each matrix a socket."""
        node = self.group(AIM_MATRIX)
        self.link(matrix, node.inputs["Matrix"])
        for name, kind, word, _unset in AIM_MATRIX.SOCKETS:
            value = said.get(word)
            if value is None:
                continue
            number = AIM_MATRIX.number(value) if word in ("on", "weight") else None
            if kind == "NodeSocketMatrix":
                self.link(value, node.inputs[name])
            elif word in ("on", "weight") and number is None:
                self.link(weighed(value), node.inputs[name])
            else:
                node.inputs[name].default_value = AIM_MATRIX.ITEMS[value] if kind == "NodeSocketMenu" else bool(number) if word == "on" else number if number is not None else value
        return node.outputs[0]

    def pin(self, node_id: str, u: str, v: str, said: Dict[str, Any], weighed: Callable[[str], Any]) -> List[Any]:
        """The factors of the frame the mesh of *node_id* carries at *u*, *v* of its map, in its
        source's frame of it: a *UV Pin* (``_rig_graph_rivets``) after what takes Blender's to that."""
        node, _frame, before = self._on_mesh(PIN, node_id, said)
        self.feed(u, node.inputs["U Value"], weighed)
        self.feed(v, node.inputs["V Value"], weighed)
        return [*before, node.outputs[0]]

    def carry(self, matrix: Any, node_id: str, said: Dict[str, Any]) -> List[Any]:
        """The factors of socket *matrix* as the mesh of *node_id* takes it along, in its source's
        frame of it: a *Proximity Pin*, between what takes that to Blender's and back."""
        node, frame, before = self._on_mesh(CARRY, node_id, said)
        self.link(matrix if frame is None else self.product([self.constant(frame), matrix]), node.inputs["Matrix"])
        node.inputs["Coordinate Mode"].default_value = ptk.RigMatrix.ALONG.index(said["along"])
        return [*before, node.outputs[0]]

    def _on_mesh(self, table: Any, node_id: str, said: Dict[str, Any]) -> Tuple[Any, Optional[Any], List[Any]]:
        """``(a node of the group *table* on the mesh of *node_id*, the frame that is held in,
        the factor that takes it back)``."""
        mesh, frame = self.ridden(node_id)
        back = [] if frame is None else [self.constant(frame.inverted())]
        if NurbsCage.of(mesh) is not None:
            if table is not PIN:
                raise ptk.RigRefusal(f"{mesh.name} is a NURBS surface, which takes nothing along but by a place of it")
            node = self.group(SURFACE_PIN)
            node.inputs["Surface"].default_value = mesh
            return node, frame, back
        maps = [layer.name for layer in mesh.data.uv_layers]
        named = said["map"] or next(iter(maps), "")
        if named not in maps and (said["map"] or said.get("along") != ptk.RigMatrix.ALONG[0]):
            raise ptk.RigRefusal(f"{mesh.name} has no UV map {named!r}")
        node = self.group(table)
        for name, value in (("Mesh", mesh), ("UV Map", named), ("Quad Split", int(said["split"]))):
            node.inputs[name].default_value = value
        return node, frame, back

    def build(self, terms: List[Tuple], g: Any, framed: Callable[[str], Any], weighed: Callable[[str], Any]) -> Any:
        """The column-order product of row-order *terms*, in the source's units: a node's
        world ``G^-1 @`` its Blender world framed (*framed*), an inverse that one's inverse
        ``@ G``, a constant its transpose, a blend its two sides by the weight *weighed*
        gives a socket for."""
        factors: List[Any] = []
        for term in reversed(terms):
            if term[0] == "world":
                factors += [self.constant(g.inverted()), framed(term[1])]
            elif term[0] == "inv":
                factors += [self.inverse(framed(term[1])), self.constant(g)]
            elif term[0] == "const":
                factors.append(self.constant(term[1].transposed()))
            elif term[0] == "inverse":
                factors.append(self.inverse(self.build(term[1], g, framed, weighed)))
            elif term[0] == "transpose":
                node = self.new("FunctionNodeTransposeMatrix")
                self.link(self.build(term[1], g, framed, weighed), node.inputs[0])
                factors.append(node.outputs[0])
            elif term[0] == "sum":
                factors.append(self.sum([(self.build(one, g, framed, weighed), weight) for one, weight in term[1]], weighed))
            elif term[0] == "compose":
                factors.append(self.compose(term[1], weighed))
            elif term[0] == "rows":
                factors.append(self.rows(term[1], weighed))
            elif term[0] == "mix":
                factors.append(self.mix(term[1], term[2], g, framed, weighed))
            elif term[0] == "size":
                factors.append(self.size(term[1], term[2], lambda held: self.build(held, g, framed, weighed), weighed))
            elif term[0] == "face":
                factors.append(self.face(term[1], lambda held: self.build(held, g, framed, weighed), weighed))
            elif term[0] == "pin":
                factors += self.pin(term[1][1], *term[2:], weighed)
            elif term[0] == "carry":
                factors += self.carry(self.build(term[1], g, framed, weighed), term[2][1], term[3])
            elif term[0] == "aim":
                factors.append(self.aim(self.build(term[1], g, framed, weighed), ptk.RigMatrix.within(term[2], lambda held: self.build(held, g, framed, weighed)), weighed))
            else:
                _kind, first, second, weight, shares = term
                factors.append(self.blend(self.build(first, g, framed, weighed), self.build(second, g, framed, weighed), weight, shares, weighed))
        return self.product(factors)

    # -- read -----------------------------------------------------------------------

    @staticmethod
    def from_socket(socket: Any) -> Any:
        return socket.links[0].from_socket if socket.is_linked else None

    def _held(self, socket: Any) -> Optional[Tuple[Any, str]]:
        """``(object, bone name)`` whose matrix the Combine Matrix *socket* holds, each of its
        numbers read off its own place in that one (a bone ``None``: the shear the object
        carries); ``None`` where it holds none."""
        if socket is None or socket.node.bl_idname != "FunctionNodeCombineMatrix":
            return None
        fed = {divmod(index, 4): self.from_socket(into) for index, into in enumerate(socket.node.inputs) if into.is_linked}
        read = {at: self.reads.get(source.identifier) if source.node.bl_idname == "NodeGroupInput" else None for at, source in fed.items()}
        if not read or None in read.values() or any(held[2:] != at for at, held in read.items()):
            return None
        held, *others = {held[:2] for held in read.values()}
        cells = {(column - 1, row - 1) for column, row in Carried.CELLS.values()} if held[1] is None else {(column, row) for column in range(4) for row in range(3)}
        return held if not others and set(read) == cells else None

    def stands(self, socket: Any) -> Optional[Tuple[Any, str]]:
        """``(object, bone name)`` whose world *socket* gives: an object's its own matrix, with
        the shear it carries after it, a bone's its armature's times the bone's; ``None`` where
        it gives no node's."""
        if socket is not None and socket.node.bl_idname == "FunctionNodeMatrixMultiply":
            under, held = (self._held(self.from_socket(into)) for into in socket.node.inputs)
            return (held[0], held[1] or "") if held and held[1] != "" and under == (held[0], "") else None
        held = self._held(socket)
        return held if held and held[1] == "" else None

    def factors(self, socket: Any) -> List[Any]:
        """The factor sockets of the product *socket* gives, left to right; a node's
        world times its frame (:meth:`framed`) one.

        Raises:
            RigRefusal: One of them is fed by nothing: a link its builder made is gone."""
        if socket is None:
            raise ptk.RigRefusal("a matrix of the tree is fed by nothing")
        node = socket.node
        if node.bl_idname != "FunctionNodeMatrixMultiply" or self.stands(socket) or self.stands(self.from_socket(node.inputs[0])):
            return [socket]
        return self.factors(self.from_socket(node.inputs[0])) + self.factors(self.from_socket(node.inputs[1]))

    def unframed(self, socket: Any) -> Tuple[Optional[Tuple[Any, str]], Optional[Any]]:
        """``(node, frame)`` of a factor :meth:`framed` made: whose world it is
        (:meth:`stands`), and the constant after it; no node, or no frame, ``None``."""
        stood = self.stands(socket)
        if stood is None and socket.node.bl_idname == "FunctionNodeMatrixMultiply":
            world, frame = (self.from_socket(into) for into in socket.node.inputs)
            return self.stands(world), self.matrix_of(frame)
        return stood, None

    @staticmethod
    def matrix_of(socket: Any) -> Optional[Any]:
        """The constant a Combine Matrix *socket* holds, else ``None``."""
        from mathutils import Matrix

        node = getattr(socket, "node", None)
        if node is None or node.bl_idname != "FunctionNodeCombineMatrix" or any(s.is_linked for s in node.inputs):
            return None
        values = [float(s.default_value) for s in node.inputs]
        return Matrix([values[0:4], values[4:8], values[8:12], values[12:16]]).transposed()  # stated column by column

    #: How far a constant may stand from none and be none: what single precision leaves of
    #: a product of the places it was worked out from.
    NOTHING = 1e-4

    @classmethod
    def merged(cls, terms: List[Tuple]) -> List[Tuple]:
        """Row-order *terms* with constants side by side one, and one that is none left out."""
        from mathutils import Matrix

        out: List[Tuple] = []
        for term in terms:
            if term[0] == "const" and out and out[-1][0] == "const":
                term = ("const", out.pop()[1] @ term[1])
            out.append(term)
        return [term for term in out if term[0] != "const" or not cls.near(term[1], Matrix.Identity(4), cls.NOTHING)]

    @classmethod
    def undone(cls, terms: Sequence[Tuple]) -> List[Tuple]:
        """Row-order *terms* with each node's world beside its own inverse taken out, and the
        constants that then stand side by side one (:meth:`merged`)."""
        out: List[Tuple] = []
        for term in terms:
            out = cls.merged([*out, term])
            if len(out) > 1 and {out[-1][0], out[-2][0]} == {"world", "inv"} and out[-1][1] == out[-2][1]:
                del out[-2:]
        return cls.merged(out)

    @staticmethod
    def near(a: Any, b: Any, tolerance: float = 1e-6) -> bool:
        return all(abs(x - y) <= tolerance * max(1.0, abs(y)) for ra, rb in zip(a, b) for x, y in zip(ra, rb))

    def read(self, factors: List[Any], g: Any, world: Callable[[Tuple[Any, str], Optional[Any]], Tuple[str, Optional[Any]]], weight: Callable[[Any], str]) -> List[Tuple]:
        """The row-order terms the column product of *factors* gives in the source's
        units (:meth:`build`, the other way). *world* names the node an object or a bone
        (:meth:`stands`) is, given the frame the tree read it in, and the turn ``D`` between that frame and
        the one a writer states the node in (``None`` where they agree); *weight* the
        expression a blend's factor is fed by."""
        gi = g.inverted()
        terms: List[List[Tuple]] = []
        index = 0
        while index < len(factors):
            here = factors[index]
            held = self.matrix_of(here)
            after = factors[index + 1] if index + 1 < len(factors) else None
            if held is not None and after is not None and self.near(held, gi) and self.unframed(after)[0]:
                node_id, turn = world(*self.unframed(after))  # Gi @ W @ C = crossed @ (written world) @ D
                terms.append(([("const", turn.transposed())] if turn is not None else []) + [("world", node_id)] + self._over())
                index += 2
                continue
            g_after = self.matrix_of(after) if after is not None else None
            if here.node.bl_idname == "FunctionNodeInvertMatrix" and g_after is not None and self.near(g_after, g):
                inside = self.from_socket(here.node.inputs["Matrix"])
                if self.unframed(inside)[0]:
                    node_id, turn = world(*self.unframed(inside))  # inverse(crossed @ W @ D) = D^-1 @ W^-1 @ crossed^-1
                    terms.append(self._over(back=True) + [("inv", node_id)] + ([("const", turn.inverted().transposed())] if turn is not None else []))
                    index += 2
                    continue
            if held is not None:
                terms.append([("const", held.transposed())])
            elif here.node.bl_idname == "FunctionNodeInvertMatrix":
                terms.append([("inverse", self.read(self.factors(self.from_socket(here.node.inputs["Matrix"])), g, world, weight))])
            elif here.node.bl_idname == "FunctionNodeTransposeMatrix":
                terms.append([("transpose", self.read(self.factors(self.from_socket(here.node.inputs[0])), g, world, weight))])
            elif AIM_MATRIX.is_node(here.node):
                terms.append([("aim", self.read(self.factors(self.from_socket(here.node.inputs["Matrix"])), g, world, weight), self.aimed(here.node, g, world, weight))])
            elif AIM_SPACE.is_node(here.node):
                terms.append([("face", self.faced(here.node, weight))])
            elif BLEND_MATRIX.is_node(here.node):
                terms.append(self.blended(here.node, g, world, weight))
            elif PIN.is_node(here.node) or SURFACE_PIN.is_node(here.node):
                on, said = self.pinned(here.node, world)
                terms.append([("pin", on, *(self.number(here.node.inputs[f"{way} Value"], weight) for way in "UV"), said)])
            elif CARRY.is_node(here.node):
                on, said = self.pinned(here.node, world)
                terms.append([("carry", self.read(self.factors(self.from_socket(here.node.inputs["Matrix"])), g, world, weight), on, said)])
            elif ADD_MATRIX.is_node(here.node):
                terms.append(self.summed(here.node, g, world, weight))
            elif here.node.bl_idname == "FunctionNodeCombineTransform" and MIX_SPACE.is_node(getattr(self.from_socket(here.node.inputs[0]), "node", here.node)):
                terms.append([self.mixed(here.node, g, world, weight)])
            elif here.node.bl_idname == "FunctionNodeCombineTransform" and MIX_SIZE.is_node(getattr(self.from_socket(here.node.inputs[2]), "node", here.node)):
                terms.append([self.sized(here.node, g, world, weight)])
            elif here.node.bl_idname == "FunctionNodeCombineTransform" and [getattr(self.from_socket(s), "node", here.node).bl_idname for s in here.node.inputs[:3]] == self.COMPOSED:
                terms.append([self.composed(here.node, weight)])
            elif here.node.bl_idname == "FunctionNodeCombineMatrix":
                terms.append([("rows", tuple(self.number(here.node.inputs[row * 4 + at], weight) for row in range(4) for at in range(3)))])
            else:
                raise ptk.RigRefusal(f"no matrix term is given by {here.node.bl_idname}")
            index += 1
        return [term for part in reversed(terms) for term in part]

    def _over(self, back: bool = False) -> List[Tuple]:
        """The term :attr:`crossed` is after a node's world, in row order; *back*, before its
        inverse. None where the file's world is the tree's."""
        if self.crossed is None:
            return []
        return [("const", (self.crossed.inverted() if back else self.crossed).transposed())]

    def _under_one(self, sides: List[List[Tuple]]) -> List[Tuple]:
        """:meth:`_over` once, after what is mixed of *sides*, taken off the end of each: a
        mix of matrices all turned one way after is the mix, turned so. None, and the sides
        as they were, where one of them ends otherwise."""
        over = self._over()
        if not over or not all(side and side[-1] == over[0] for side in sides):
            return []
        for side in sides:
            side.pop()
        return over

    #: What feeds the three parts of a Combine Transform :meth:`compose` made.
    COMPOSED = ["ShaderNodeCombineXYZ", "FunctionNodeEulerToRotation", "ShaderNodeCombineXYZ"]

    def number(self, socket: Any, weight: Callable[[Any], str]) -> str:
        """What *socket* takes, as :meth:`feed` gave it."""
        fed = self.from_socket(socket)
        return weight(fed) if fed is not None else repr(AIM_MATRIX.held(float(socket.default_value)))

    def blended(self, node: Any, g: Any, world: Callable, weight: Callable[[Any], str]) -> List[Tuple]:
        """The terms of the *Blend Matrix* *node* (:meth:`blend`, the other way)."""
        first, second = (self.read(self.factors(self.from_socket(node.inputs[side])), g, world, weight) for side in ("Matrix", "Toward"))
        shares = {word: self.number(node.inputs[name], weight) for name, _kind, word, _unset in BLEND_MATRIX.SOCKETS if word is not None}
        over = self._under_one([first, second])
        return [("blend", first, second, self.number(node.inputs["Weight"], weight), shares), *over]

    def pinned(self, node: Any, world: Callable) -> Tuple[Tuple, Dict[str, Any]]:
        """``(the term of its mesh, what else it says)`` of the *UV Pin* or *Proximity Pin*
        *node*, or the pin on a NURBS surface (:meth:`_on_mesh`, the other way)."""
        if SURFACE_PIN.is_node(node):
            surface = node.inputs["Surface"].default_value
            if NurbsCage.of(surface) is None:
                raise ptk.RigRefusal("a pin is on no NURBS surface")
            return ("world", world((surface, ""), None)[0]), {"map": "", "split": ptk.RigGraph.RIVET_MESH["split"]}
        mesh, named = node.inputs["Mesh"].default_value, node.inputs["UV Map"].default_value
        way = node.inputs.get("Coordinate Mode")
        said = {"split": int(node.inputs["Quad Split"].default_value), **({} if way is None else {"along": ptk.RigMatrix.ALONG[int(way.default_value)]})}
        by_map = said.get("along") != ptk.RigMatrix.ALONG[0]
        if mesh is None or mesh.type != "MESH" or by_map and named not in mesh.data.uv_layers:
            raise ptk.RigRefusal(f"a pin is on no UV map {named!r} of a mesh" if by_map else "a pin is on no mesh")
        said["map"] = "" if not by_map or named == mesh.data.uv_layers[0].name else named
        return ("world", world((mesh, ""), None)[0]), said

    def summed(self, node: Any, g: Any, world: Callable, weight: Callable[[Any], str]) -> List[Tuple]:
        """The terms of the *Add Matrix* *node* (:meth:`sum`, the other way), what it adds a
        whole sum to one of that."""
        parts: List[Tuple] = []
        for side, at in ADD_MATRIX.PAIRS:
            fed = self.from_socket(node.inputs[side])
            if fed is None:
                continue
            held, by = self.read(self.factors(fed), g, world, weight), self.number(node.inputs[at], weight)
            if held[0][0] == "sum" and by == "1.0" and held[1:] == self._over()[: len(held) - 1]:
                parts += [([*one, *held[1:]], share) for one, share in held[0][1]]
            else:
                parts.append((held, by))
        over = self._under_one([one for one, _share in parts])
        return [("sum", tuple(parts)), *over]

    def mixed(self, node: Any, g: Any, world: Callable, weight: Callable[[Any], str]) -> Tuple:
        """The term of the Combine Transform *node* that ends a row of *Mix Space* (:meth:`mix`,
        the other way). Of a space whose turn is on the side its angles spell, ``far``: whether
        that is, where the tree stands now, another than the first's. Of a *Seen Space*, its
        ``sign`` and what :meth:`set_aside` says; ``halves``, which of those angles stand a half turn
        (:meth:`halved`)."""
        row, held = [], self.from_socket(node.inputs[0])
        while held is not None:
            row.insert(0, held.node)
            held = self.from_socket(held.node.inputs["Turn"])
        spaces, sides = [], []
        for one in row:
            seen = self.from_socket(one.inputs["Space"])
            told = seen.node if seen is not None and SEEN_SPACE.is_node(seen.node) else one
            fed = {name: self.from_socket(held.inputs[name]) for name, held in (("Space", told), ("Offset", told), ("Side", one))}
            frame, offset = (self.read(self.factors(fed[name]), g, world, weight) if fed[name] is not None else [] for name in ("Space", "Offset"))
            self._under_one([frame])
            del frame[next((at + 1 for at, term in enumerate(frame) if term[0] == "world"), len(frame)) :]  # after it, the frame it is seen from
            spaces.append({"frame": frame, "offset": offset, "weight": self.number(one.inputs["Weight"], weight)})
            if told is not one:
                spaces[-1].update(self.set_aside(told, "Within", "Between"), sign=tuple(told.inputs["Sign"].default_value))
            sides.append(self.spells(fed["Side"]) if fed["Side"] is not None and not MIX_SPACE.is_node(fed["Side"].node) else None)
        for one, space, side in zip(row, spaces, sides):
            if side is not None and sides[0] is not None:
                space["far"], space["halves"] = sum(a * b for a, b in zip(side, sides[0])) < 0.0, self.halved(self.from_socket(one.inputs["Side"]))
        return "mix", next(word for word, item in MIX_SPACE.ITEMS.items() if item == row[0].inputs["Way"].default_value), tuple(spaces)

    def set_aside(self, node: Any, counted: str, read: str) -> Dict[str, bool]:
        """``aside``, where the frame the input *read* of *node* tells a turn in is not the one its
        driven's channels count from, the input *counted*: whether that turn is told less the size
        of what it hangs in, a factor more (``RigGraphBuilder._counted``)."""
        counts, reads = (len(self.factors(fed)) if (fed := self.from_socket(node.inputs[name])) is not None else 0 for name in (counted, read))
        return {} if counts == reads else {"aside": reads > counts}

    def halved(self, socket: Any) -> Dict[str, int]:
        """``{axis: 1 or -1}``: each angle the turn *socket* is :meth:`spelled` by that stands a half turn now, forward or back."""
        node = socket.node
        if node.bl_idname == "FunctionNodeRotateRotation":
            return {**self.halved(self.from_socket(node.inputs[0])), **self.halved(self.from_socket(node.inputs[1]))}
        if node.bl_idname != "FunctionNodeEulerToRotation":
            return {}
        only, held = [1.0] * 3, self.from_socket(node.inputs[0]).node
        if held.bl_idname == "ShaderNodeVectorMath":
            only, held = list(held.inputs[1].default_value), self.from_socket(held.inputs[0]).node
        angles = {axis: self.stood(into) * share for axis, into, share in zip("xyz", held.inputs, only)}
        return {axis: 1 if angle > 0.0 else -1 for axis, angle in angles.items() if abs(abs(angle) - math.pi) < 1e-5}

    def spells(self, socket: Any) -> List[float]:
        """The quaternion (x, y, z, w) the turn *socket* stands at, on its own side, of the nodes
        :meth:`spelled` makes one with."""
        node = socket.node
        if node.bl_idname == "FunctionNodeQuaternionToRotation":
            w, x, y, z = map(self.stood, node.inputs)
            return [x, y, z, w]
        if node.bl_idname == "FunctionNodeRotateRotation":
            after, before = (self.spells(self.from_socket(into)) for into in node.inputs[:2])
            return ptk.MaMatrix.turned_by(before, after)
        if node.bl_idname == "FunctionNodeEulerToRotation":
            only, held = [1.0] * 3, self.from_socket(node.inputs[0]).node
            if held.bl_idname == "ShaderNodeVectorMath":
                only, held = list(held.inputs[1].default_value), self.from_socket(held.inputs[0]).node
            return ptk.MaMatrix.spun([self.stood(into) * share for into, share in zip(held.inputs, only)])
        if SPELL_TURN.is_node(node) or SPLIT_MATRIX.is_node(node):
            turn = self.stands_at(self.from_socket(node.inputs[0]))
            if SPELL_TURN.is_node(node):
                return ptk.MaMatrix.spun(ptk.MaMatrix.euler(ptk.MaMatrix.parts([float(v) for column in turn.col for v in column])[2]))
            turn = turn.to_quaternion()
            return [turn.x, turn.y, turn.z, turn.w]
        raise ptk.RigRefusal(f"no turn is spelled by {node.bl_idname}")

    def stands_at(self, socket: Any) -> Any:
        """The matrix the *socket* of a product of nodes, their inverses, constants and numbers
        (:meth:`compose`) gives now."""
        from mathutils import Euler, Matrix

        whole = Matrix.Identity(4)
        for factor in self.factors(socket):
            stood, frame = self.unframed(factor)
            if stood is not None:
                obj, bone = stood
                held = RigUtils.world_of(obj, bone)
                held = held if frame is None else held @ frame
            elif factor.node.bl_idname == "FunctionNodeInvertMatrix":
                held = self.stands_at(self.from_socket(factor.node.inputs[0])).inverted()
            elif factor.node.bl_idname == "FunctionNodeCombineTransform":
                place, turn, size = ([self.stood(socket) for socket in sockets] for sockets in self._composes(factor.node).values())
                held = Matrix.LocRotScale(place, Euler(map(math.radians, turn)), size)
            else:
                held = self.matrix_of(factor)
            if held is None:
                raise ptk.RigRefusal(f"no matrix stands at {factor.node.bl_idname}")
            whole = whole @ held
        return whole

    def composed(self, node: Any, weight: Callable[[Any], str]) -> Tuple:
        """The term of the Combine Transform *node* :meth:`compose` made."""
        return "compose", {name: tuple(self.number(socket, weight) for socket in sockets) for name, sockets in self._composes(node).items()}

    def _composes(self, node: Any) -> Dict[str, List[Any]]:
        """The sockets the numbers of each part go in at of the Combine Transform *node*
        :meth:`compose` made, a turn's in degrees."""
        said = {}
        for name, into in zip(self.NAMED, node.inputs):
            held = self.from_socket(into).node
            if name == "rotate":
                held = self.from_socket(self.from_socket(held.inputs[0]).node.inputs[0]).node
            said[name] = list(held.inputs)
        return said

    def aimed(self, node: Any, g: Any, world: Callable, weight: Callable[[Any], str]) -> Dict[str, Any]:
        """The words of the *Aim Matrix* *node* (:meth:`aim`, the other way)."""
        said: Dict[str, Any] = {}
        for name, kind, word, _unset in AIM_MATRIX.SOCKETS:
            socket = node.inputs[name]
            fed = self.from_socket(socket)
            if word is None:
                continue
            if kind == "NodeSocketMatrix":
                said[word] = self.read(self.factors(fed), g, world, weight) if fed is not None else None
            elif word in ("on", "weight"):
                said[word] = weight(fed) if fed is not None else AIM_MATRIX.held(float(socket.default_value))
            elif fed is not None:
                raise ptk.RigRefusal(f"an aim's {word} is fed by {fed.node.bl_idname}")
            elif kind == "NodeSocketMenu":
                said[word] = next(choice for choice, item in AIM_MATRIX.ITEMS.items() if item == socket.default_value)
            else:
                said[word] = tuple(AIM_MATRIX.held(v) for v in socket.default_value)
        return said

    @staticmethod
    def text(terms: List[Tuple], roles: Dict[str, str], constants: List[List[float]]) -> str:
        """*terms* as the graph states a matrix expression (``ptk.RigMatrix``): each node its
        role, each constant ``kN`` (*constants* gains its rows)."""

        def said(term: Tuple) -> Tuple:
            if term[0] == "const":
                constants.append([float(v) for row in term[1] for v in row])
                return ("const", len(constants) - 1)
            node = ("node", roles[term[1]])
            return node if term[0] == "world" else ("inverse", [node])

        return ptk.RigMatrix.text(ptk.RigMatrix.each(terms, said))


class _RigGraphMatricesInternal(_RigGraphProgramsInternal):
    """The builder's half of a ``transform/matrix`` record."""

    def _build_matrix(self, record: Any, params: Dict[str, Any]) -> None:
        """``transform/matrix``: a derived node's world, carried by an empty under its
        name; a node's offset parent matrix, as Blender's Child Of or its Armature where it is one
        (:meth:`_build_child_of`, :meth:`_build_summed`) or a path (:meth:`_ride_over`), else the tree applied before the node's own channels,
        its constants those that hold the node where it stands; a node's own matrix, the tree
        in place of its channels, which hold no shear here."""
        target_id = record.target["id"]
        channels = record.target.get("channels") or ["offset_parent"]
        whole = set(channels) == set(ptk.RigGraph.OWN)
        terms = self._matrix_terms(params["expr"], record)
        leaf = self._rig.leaf(target_id)
        if channels == ["world"]:
            self._derived[target_id] = self._matrix_carrier(record, terms, record.name or leaf)
            return
        if not whole and channels != ["offset_parent"]:
            raise ptk.RigRefusal(f"no matrix target channels {channels!r}")
        if whole:
            self._mute_target_keys(record)
            self._lift_shear(target_id)
        elif self._ride_over(record) or any(build(record, target_id, terms, ptk.RigGraph.parent_of(target_id)) for build in (self._build_child_of, self._build_summed)):
            return
        self._matrix_placed(record, terms, target_id, record.name or f"{leaf}_{'decomposeMatrix' if whole else 'offsetMatrix'}", whole)

    def _lift_shear(self, target_id: str) -> None:
        """Take the shear the object of *target_id* arrived with off it (``Carried``): what
        places it here holds its own."""
        obj = self._own_object(target_id)
        if obj is not None and Carried.values(obj) is not None:
            self._track("shear", obj, Carried.lift(obj))

    def _matrix_host(
        self, record: Any, terms: List[Tuple], name: str, outer: Callable[[_MatrixTree, Any], Any], frame: Optional[Callable[[str], Any]] = None, stands: Optional[Dict[str, Any]] = None
    ) -> Tuple[Any, _MatrixTree]:  # fmt: skip
        """``(host, its tree)``: a mesh object named *name* whose Geometry Nodes give one
        point the matrix ``M``: *outer* of the record's product, each node it names read
        by drivers off that node's world, each blend's weight a driven input. *frame*: what
        takes a node's world here to its source's (:meth:`_frame_of`). *stands*: the objects
        read by names of their own, as they stand, no node's."""
        import bpy

        tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
        self._track("node_group", None, tree)
        tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        entry, leave = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
        made = _MatrixTree(tree, self._shared_group, ridden=self._ridden)
        host = self._host(name)
        worlds: List[Any] = []
        weights: Dict[str, str] = {}  # {expression: the input it feeds}
        self._worlds = {}

        def framed(node_id: str) -> Any:
            if stands is not None and node_id in stands:
                return self._held_matrix(tree, stands[node_id], False, entry, worlds)
            return made.framed(self._world_socket(tree, node_id, entry, worlds), (frame or self._frame_of)(node_id))

        def weighed(expr: str) -> Any:
            if expr not in weights:
                weights[expr] = tree.interface.new_socket(f"w{len(weights)}", in_out="INPUT", socket_type="NodeSocketFloat").identifier
            return next(s for s in entry.outputs if s.identifier == weights[expr])

        made.turned = lambda node_id: self._turned_socket(tree, node_id, entry, worlds)
        point = tree.nodes.new("GeometryNodePoints")
        point.inputs["Count"].default_value, point.inputs["Radius"].default_value = 1, 0.0
        store = tree.nodes.new("GeometryNodeStoreNamedAttribute")
        store.data_type, store.domain = "FLOAT4X4", "POINT"
        store.inputs["Name"].default_value = "M"
        made.link(point.outputs[0], store.inputs["Geometry"])
        made.link(outer(made, made.build(terms, self._g(), framed, weighed)), store.inputs["Value"])
        made.link(store.outputs[0], leave.inputs[0])
        BLEND_MATRIX.arrange(tree)
        modifier = host.modifiers.new(name, "NODES")
        modifier.node_group = tree
        self._drive_worlds(host, modifier, worlds)
        inputs = NodeInputs(modifier)
        for expr, identifier in weights.items():
            self._scalar_driver(host, inputs.path(identifier), None, expr, record.sources)
        return host, made

    def _turned_socket(self, tree: Any, node_id: str, entry: Any, driven: List[Any]) -> Any:
        """A socket of *tree*: the three angles the object or the bone *node_id* names holds of its
        own, a vector, or the quaternion one turned by that does, its turn; by group inputs that
        drivers read off them as they are, whole turns and all. Where something else turns it whole and
        nothing plays them, none turns it by them: those Maya spells that turn by, of one that rides a
        mesh or runs along a curve (:meth:`_angle_held`); as they stand of any other, which goes on
        from what it was."""
        held = self._landed(node_id)
        if held is None or held.rotation_mode == "AXIS_ANGLE":
            raise ptk.RigRefusal(f"{node_id}: its turn is no three angles")
        channel, kind, names = ("rotation_quaternion", "FunctionNodeQuaternionToRotation", "wxyz") if held.rotation_mode == "QUATERNION" else ("rotation_euler", "ShaderNodeCombineXYZ", "xyz")
        played = not self._turned_whole(node_id) or self._driven_or_keyed(held.id_data, held.path_from_id(channel)) or self._driven_axes(node_id, "rotate")
        node, stem = tree.nodes.new(kind), "" if held == held.id_data else f"{held.path_from_id()}."
        turned = [] if played or channel != "rotation_euler" else [record for record in self._turning(node_id, "x") if record.op in ptk.RigGraph.SPELLS]
        for index, into in enumerate(node.inputs):
            if not played and not turned:
                into.default_value = getattr(held, channel)[index]
                continue
            item = tree.interface.new_socket(f"{held.name}.rotation {names[index]}", in_out="INPUT", socket_type="NodeSocketFloat")
            tree.links.new(next(s for s in entry.outputs if s.identifier == item.identifier), into)
            ends = self._angle_held(node_id, index, turned) if turned else (held.id_data, f"{stem}{channel}[{index}]")
            driven.append((item.identifier, lambda fc, ends=ends: RigUtils.add_prop_var(fc, "v", *ends)))
        return node.outputs[0]

    def _turned_whole(self, node_id: str) -> bool:
        """Whether a record other than a channel's turns the node *node_id* about every axis, by
        nothing of the turn it holds of its own."""
        turning = [r for r in self._rig.records if r.shape != "channel" and node_id in r.target_ids() and "rotate" in r.writes()]
        return any(r.params.get("blend") in (None, 1.0) and not (r.params.get("skip") or {}).get("rotate") for r in turning)

    def _ridden(self, node_id: str) -> Tuple[Any, Optional[Any]]:
        """``(the mesh object of node *node_id*, the frame it is held in)`` for a pin on it: it
        keeps its points as they rest, where the pin finds its place."""
        mesh = self._own_object(node_id)
        if mesh is None or mesh.type != "MESH":
            raise ptk.RigRefusal(f"a pin needs an imported mesh, and {node_id!r} is none")
        if NurbsCage.of(mesh) is None and (not mesh.add_rest_position_attribute or self._held_elsewhere("rest", mesh)):
            mesh.add_rest_position_attribute = True
            self._share(mesh, "rest")
        return mesh, self._frame_of(node_id)

    def _frame_of(self, node_id: str) -> Optional[Any]:
        """The constant that takes node *node_id*'s Blender world onto its source's: the
        frame its bone or object holds its source's in (:meth:`_frame_in`), then the point it
        stands at taken out (``rest.origin``: Blender holds an object by the point it turns
        about, 15.25); ``None`` where the two stand alike."""
        if node_id in self._derived:
            return None
        obj = self._own_object(node_id)
        held = obj if obj is not None else self._bone(node_id)
        if held is None:
            return None
        frame, origin = self._frame_in(held), self._origin_of(node_id)
        if not origin:
            return frame
        moved = self._stated_matrix([*ptk.MaMatrix.IDENTITY[:12], *(-float(v) for v in origin), 1.0])
        return moved if frame is None else frame @ moved

    def _origin_of(self, node_id: str) -> Optional[Sequence[float]]:
        """The point of node *node_id*, in its source's frame of it, that Blender holds it by
        where that is another than its matrix's (``rest.origin``)."""
        node = self._rig.node(node_id) if self._rig is not None else None
        return (node.rest or {}).get("origin") if node is not None else None

    def _matrix_carrier(self, record: Any, terms: List[Tuple], name: str) -> Any:
        """An empty whose world is the derived node's: ``G @`` the product."""
        carrier = self._helper(name)
        host, _made = self._matrix_host(record, terms, f"{name}.matrix", lambda made, socket: made.product([made.constant(self._g()), socket]))
        held = carrier.constraints.new("GEOMETRY_ATTRIBUTE")
        held.name = name
        held.target, held.attribute_name, held.domain, held.data_type = host, "M", "POINT", "FLOAT4X4"
        held.owner_space, held.mix_mode, held.apply_target_transform = "WORLD", "REPLACE", False
        return carrier

    def _matrix_placed(self, record: Any, terms: List[Tuple], target_id: str, name: str, whole: bool = False) -> None:
        """The tree on node *target_id*: ``A @ G @ product @ K`` before its own channels, in
        its own space. ``A @ G`` and ``K`` take the frame of what it hangs under, as the
        source has that one, to where its channels count from and back (:meth:`_over_rest`):
        the product is the source's own, its constants with it. *whole*: in place of its
        channels, and ``K`` what takes the source's frame of the node to its own here."""

        from mathutils import Matrix

        owner, bone = self._own_object(target_id), None
        if owner is None:
            bone = self._bone(target_id)
            if bone is None:
                raise ptk.RigRefusal(f"no imported object or bone for {target_id!r}")
            self._slide_own(bone)
            owner = bone[0].pose.bones[bone[1]]
        parent = ptk.RigGraph.parent_of(target_id)
        g = self._g()
        k = self._over_rest(owner, parent) if parent else g.inverted() @ RigUtils.root_under(owner)

        after = (self._frame_of(target_id) or Matrix.Identity(4)).inverted() if whole else k

        def outer(made: _MatrixTree, socket: Any) -> Any:
            return made.product([made.constant(k.inverted_safe() @ g.inverted()), made.constant(g), socket, made.constant(after)])

        host, _made = self._matrix_host(record, terms, name, outer)
        self._constrain_to(
            target_id, "GEOMETRY_ATTRIBUTE", host, **self._own_space_of(owner),
            name=name, attribute_name="M", domain="POINT", data_type="FLOAT4X4", mix_mode="REPLACE" if whole else "BEFORE_FULL", apply_target_transform=False,
        )  # fmt: skip

    def _own_space_of(self, owner: Any) -> Dict[str, Any]:
        """The settings that have a constraint of *owner* count its own channels from where they
        start (``RigUtils.own_space``): one empty for all that hang alike on a bone."""
        space = RigUtils.own_space(owner)
        return {"owner_space": space, **({"space_object": self._riding(owner.parent, owner.parent_bone, RigUtils.rest_under(owner))} if space == "CUSTOM" else {})}

    def _over_rest(self, owner: Any, parent: str) -> Any:
        """Where the own channels of *owner* count from in the frame of *parent*, the node it
        hangs under, as the source has that one."""
        frame, rest = self._frame_of(parent), RigUtils.rest_under(owner)
        return rest if frame is None else frame.inverted() @ rest

    def _matrix_terms(self, expr: str, record: Any) -> List[Tuple]:
        """A ``transform/matrix`` expression -> its factors, row order, each as
        :class:`_MatrixTree` takes it: a node its id, a constant its rows, an inverse taken
        into the product it is of."""
        roles = {s.get("role"): s for s in record.sources}
        constants = record.params.get("constants") or []

        def held(term: Tuple) -> Tuple:
            if term[0] == "const":
                return ("const", self._row_matrix(constants[term[1]]))
            if term[0] == "pin":
                return ("pin", held(term[1]), *term[2:])
            if term[0] == "carry":
                return ("carry", resolved(term[1]), held(term[2]), term[3])
            source = roles.get(term[1]) or {}
            if not isinstance(source.get("id"), str) or "measure" in source:
                raise ptk.RigRefusal(f"no matrix form for {term[1]!r}")
            return ("world", source["id"])

        def resolved(terms: List[Tuple]) -> List[Tuple]:
            out: List[Tuple] = []
            for term in terms:
                if term[0] == "inverse":
                    out += [invert(each) for each in reversed(resolved(term[1]))]
                elif term[0] == "transpose":
                    out.append(("transpose", resolved(term[1])))
                elif term[0] == "blend":
                    out.append(("blend", resolved(term[1]), resolved(term[2]), *term[3:]))
                elif term[0] == "sum":
                    out.append(("sum", tuple((resolved(one), weight) for one, weight in term[1])))
                elif term[0] in ("compose", "rows"):
                    out.append(term)
                elif term[0] == "aim":
                    out.append(("aim", resolved(term[1]), ptk.RigMatrix.within(term[2], resolved)))
                else:
                    out.append(held(term))
            return out

        def invert(term: Tuple) -> Tuple:
            if term[0] == "const":
                return ("const", term[1].inverted())
            if term[0] == "inverse":
                return term[1][0] if len(term[1]) == 1 else ("inverse", [("inverse", term[1])])
            return {"world": ("inv", term[1]), "inv": ("world", term[1])}.get(term[0]) or ("inverse", [term])

        return resolved(ptk.RigMatrix.terms(expr))

    def _build_child_of(self, record: Any, target_id: str, terms: List[Tuple], parent: Optional[str]) -> bool:
        """``K * X * inverse(parent)`` on a node's offset parent matrix, ``K * X`` on a root
        object's: the node rides X in
        its parent's stead, its own channels under K. Blender's Child Of says it whole, read
        in the owner's own space (a bone's, or a parented object's; the world a root's): its world is
        ``X @ inverse @ channels``, the parent's motion apart, where the source has
        ``X @ K @ channels`` over its own frame of the parent (:meth:`_over_rest`): the
        inverse is K between the two, X's own frame with it. Made under the network's name,
        no helper; whether it was this form."""
        from mathutils import Matrix

        body = terms[1:] if terms and terms[0][0] == "const" else terms
        if not body or body[0][0] != "world" or body[1:] != ([("inv", parent)] if parent else []) or body[0][1] == target_id:
            return False
        owner = self._own_object(target_id)
        bone = None if owner is not None else self._bone(target_id)
        if owner is None and bone is None or (parent is None) != (bone is None and RigRoot.above(owner) is None):
            return False
        source = body[0][1]
        if source in self._derived:
            target, subtarget = self._derived[source], None
        elif self._own_object(source) is not None:
            target, subtarget = self._anchor(source)
        else:
            target, subtarget = self._bone(source) or (None, None)
        if target is None:
            raise ptk.RigRefusal(f"no imported object or bone for {source!r}")
        if bone is not None:
            self._slide_own(bone)
            owner = bone[0].pose.bones[bone[1]]
        frame = self._frame_of(source)
        held = terms[0][1].transposed() if len(terms) > len(body) else Matrix.Identity(4)
        inverse = held @ (self._over_rest(owner, parent) if parent else self._g().inverted())
        self._constrain_to(
            target_id, "CHILD_OF", target, subtarget,
            **self._own_space_of(owner), target_space="WORLD", set_inverse_pending=False,
            inverse_matrix=inverse if frame is None else frame @ inverse,
        )  # fmt: skip
        return True

    def _build_summed(self, record: Any, target_id: str, terms: List[Tuple], parent: Optional[str]) -> bool:
        """``P * sum(M, weight, ...) * inverse(P)`` on a node's offset parent matrix, P what it hangs
        under and each M ``inverse(above) * K * joint``, K that joint's rest undone where what its
        armature is or hangs under stands (:meth:`_rests_undone`), or nothing at all: what
        Blender's Armature constraint moves its owner by, over its own channels, whoever worked
        it out and wherever the factors all of them share are told. Blender takes the mean of
        what it weighs, and nothing where that is none (``ptk.RigExpr.is_mean``): the sum of its
        targets may be one part of another, which makes it that. Whether it was this form."""

        def parted(factors: Sequence[Tuple], weight: str) -> List[Tuple[Sequence[Tuple], str, str]]:
            """``(factors, its weight, what that is taken by)`` of each part of the sum in *factors*,
            itself of *weight*; of them whole, where they hold none."""
            at = [index for index, term in enumerate(factors) if term[0] == "sum"]
            if len(at) != 1:
                return [(factors, weight, "1.0")]
            return [([*factors[: at[0]], *one, *factors[at[0] + 1 :]], share, weight) for one, share in factors[at[0]][1]]

        if not any(term[0] == "sum" for term in terms):
            return False
        before, after = [("inv", parent)] if parent else [], [("world", parent)] if parent else []
        targets, weights, takes, rests = [], [], [], []
        for factors, share, _whole in parted([*before, *terms, *after], "1.0"):
            for one, weight, by in parted(factors, share):
                moved = _MatrixTree.undone(one)
                if not moved:
                    rests.append(f"({weight}) * ({by})")
                    continue
                bone = self._bone(moved[-1][1]) if moved[-1][0] == "world" and self._own_object(moved[-1][1]) is None else None
                above = moved[0][1] if moved[0][0] == "inv" else None
                undone = moved[1 if above else 0 : -1]
                if bone is None or len(undone) > 1 or undone and undone[0][0] != "const" or not self._rests_undone(bone, moved[-1][1], above, undone[0][1] if undone else None):
                    return False
                targets.append(bone)
                weights.append(str(weight))
                takes.append(str(by))
        if len(set(takes)) > 1:  # each by its own: what it is in all
            weights, takes = [ptk.RigExpr.reduce(f"({weight}) * ({by})") for weight, by in zip(weights, takes)], ["1.0"]
        if not targets or not self._means(record, weights, takes[0], " + ".join(rests) or "0.0"):
            return False
        if any(self._weighs_past(weight, record.sources) for weight in weights):
            return False
        con = self._constrain_to(target_id, "ARMATURE", None)
        for armature, name in targets:
            held = con.targets.new()
            held.target, held.subtarget = armature, name
        keyed = self._in_time(record.sources)
        for index, weight in enumerate(weights):
            path, still = f"{con.path_from_id()}.targets[{index}].weight", ptk.RigMatrix.number(weight)
            if weight in keyed:
                self._key(con.id_data, path, keyed[weight])
            elif still is None:
                self._scalar_driver(con.id_data, path, None, weight, record.sources)
            else:
                con.targets[index].weight = still
        return True

    def _weighs_past(self, weight: Any, sources: Sequence[Mapping[str, Any]] = (), most: float = 1.0) -> bool:
        """Whether *weight*, a number, one keyed in time, a plug or math over *sources*, goes below
        none or above all (*most*), where Blender keeps a target's weight and an influence and another
        app goes straight on: its keys do, or it does somewhere what it reads may stand
        (``RigUtils.goes_past``), of a plug another record drives whatever that may give it."""
        if ptk.RigGraph.is_plug(weight):
            weight, sources = self._inlined("weight", [dict(weight, role="weight")])
        keyed = weight if ptk.RigGraph.is_keyed(weight) else self._in_time(sources).get(weight)
        if keyed is not None or not isinstance(weight, str):
            low, high = (float(weight),) * 2 if keyed is None else ptk.KeyCurve.from_dict(keyed["keys"]).value_bounds()
            return low < -_MatrixTree.NOTHING or high > most + _MatrixTree.NOTHING
        weight, sources = self._inlined(weight, sources, {plug: record for plug, record in self._channel_drives.items() if record.op != "curve"})
        said = {source["role"]: source["keys"] for source in sources if "keys" in source}
        said.update({role: held["keys"] for role, held in self._in_time(sources).items()})
        read, curves = {}, {role: ptk.KeyCurve.from_dict(keys) for role, keys in said.items()}
        led = {source.get("role"): self._channel_drives[source["plug"]] for source in sources if source.get("plug") in self._channel_drives}
        curves.update({role: ptk.RigCurve.curve(record.params, float(self._source.get("fps") or 24.0)) for role, record in led.items()})
        for source in sources:
            if source.get("role") in ptk.RigExpr.names(weight) and "plug" in source and self._split(source["plug"])[1] not in self._CHANNEL_PATH:
                block, path, index, *_unit = self._channel_target(source["plug"])
                read[source["role"]] = block, path if index is None else f"{path}[{index}]"
        return RigUtils.goes_past(weight, read, curves, most)

    @staticmethod
    def _in_time(sources: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """``{role: keys}`` of each of *sources* that is a weight keyed in time."""
        return {str(source.get("role")): source["weight"] for source in sources if ptk.RigGraph.is_keyed(source.get("weight"))}

    @classmethod
    def _means(cls, record: Any, weights: Sequence[str], by: str, rest: str) -> bool:
        """Whether what *weights*, over the sources of *record*, add up to is their mean
        (``ptk.RigExpr.is_mean``): of two keyed in time, where each is what the other leaves."""
        keyed = cls._in_time(record.sources)
        if not any(name in keyed for text in (*weights, by, rest) for name in ptk.RigExpr.names(text)):
            return ptk.RigExpr.is_mean(weights, by, rest)
        curves = [ptk.KeyCurve.from_dict(keyed[weight]["keys"]) for weight in weights if weight in keyed]
        return (ptk.RigExpr.reduce(by), ptk.RigExpr.reduce(rest)) == ("1.0", "0.0") and len(curves) == len(weights) and ptk.RigGraph.shares(curves)

    def _rests_undone(self, bone: Tuple[Any, str], node_id: str, above: Optional[str], held: Optional[Any]) -> bool:
        """Whether the constant *held* (by rows; none ``None``) between the inverse of the node *above* and
        the world of *node_id*, the joint *bone* is, undoes that bone's rest where its armature
        stands in *above*: the armature is it, or stands still under it (with none, in the
        world)."""
        from mathutils import Matrix

        armature, name = bone
        under = self._own_object(above) if above else None
        if above and under is None:
            return False
        stands = Matrix.Identity(4)
        if under != armature:
            hung = armature.parent == under and armature.parent_type == "OBJECT"
            if not hung or len(armature.constraints) or RigUtils.moves_itself(armature):
                return False
            stands = self._world(armature) if under is None else self._world(under).inverted_safe() @ self._world(armature)
        frames = [self._frame_of(node_id), self._frame_of(above) if above else self._g()]
        frame, base = (Matrix.Identity(4) if each is None else each for each in frames)
        undone = frame @ (Matrix.Identity(4) if held is None else held.transposed()) @ base.inverted()
        return _MatrixTree.near(undone, (stands @ armature.data.bones[name].matrix_local).inverted_safe(), _MatrixTree.NOTHING)
