# !/usr/bin/python
# coding=utf-8
"""A program's node tree read back as its program (schema 15.23): the reverse of
``_rig_graph_programs``.

A tree states its program in what Blender keeps of it: each node's type, settings and
links, each loop's items and each group's outputs named as the locals they hold. A
value node is the shape whose measured recipe it is (``_ProgramNodes``, the table the
build used, the node itself measured where it lacks it), never read by its name. A Repeat
zone is a counted loop of as many turns. A group that computes what a word's does
(``_ProgramWord``) is the word, one that reads a table (``_ProgramTable``) is a
``lookup`` of it, and any other its body inlined, so a word a person rewired, or an older
tree's, reads as what it computes. A value read more than once is a local of its own,
declared in the innermost loop whose locals it reads.

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

import ast
import copy
import re
import struct
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.node_utils._node_groups import NodeGroup
from blendertk.rig_utils._rig_graph_program_tables import _ProgramTable
from blendertk.rig_utils._rig_graph_programs import _ProgramNodes, _ProgramWord


class _ProgramReading:
    """The program a tree built by ``_ProgramTree`` computes, as text of the form
    (``ptk.RigProgram``): its inputs ``I[k]`` its group's, its outputs ``O[k]`` the
    places of the points it gives (three to a point).

    Parameters:
        mesh: The mesh its modifier is on, which holds the tables it reads.
    """

    #: A socket's type as the form's.
    TYPES = {socket: kind for kind, socket in _ProgramNodes.SOCKETS.items()}

    def __init__(self, mesh: Any = None):
        self.nodes, self.mesh = _ProgramNodes.shared(), mesh
        #: The tables the program read last looks up, in their order (``params.tables``).
        self.tables: List[Dict[str, Any]] = []

    def read(self, group: Any, places: Sequence[int]) -> str:
        """The program *group* computes, setting ``O[k]`` for each output place *k*
        (a point's index times three, plus its axis)."""
        self._index: Optional[Dict[str, List[Tuple[str, Tuple[str, ...], Dict[str, Any]]]]] = None
        self._measured: Dict[Tuple[str, str, frozenset], List[Tuple[str, Tuple[str, ...], Dict[str, Any]]]] = {}
        self._defaults: Dict[Tuple[str, str], List[Any]] = {}
        self._values: Dict[Tuple[Tuple[int, ...], int], ast.expr] = {}
        self._zones: Dict[Tuple[Tuple[int, ...], int], int] = {}
        self._deps: Dict[Tuple[Tuple[int, ...], int], Set[Tuple[Tuple[int, ...], int]]] = {}
        self._calls: Dict[Tuple[int, ...], Any] = {}
        self._words: Dict[int, Optional[NodeGroup]] = {}
        self._looked: List[int] = []
        self.tables = []
        self._taken: Set[str] = set()
        self._scopes: List[List[ast.stmt]] = [[]]
        top: Tuple[int, ...] = ()
        self._calls[top] = None
        switches = self._switches(group)
        body = self._scopes[0]
        with ptk.CoreUtils.deep_calls():  # a value is read through every node before it
            for place in places:
                point, axis = divmod(int(place), 3)
                value = self._input(switches[axis].inputs[f"Item_{point}"], top, "float")
                body.append(ast.Assign([ast.Subscript(ast.Name("O", ast.Load()), ast.Constant(int(place)), ast.Store())], value))
            text = ast.unparse(ast.fix_missing_locations(ast.Module(body, [])))
        errors = ptk.RigProgram.validate(text, self.tables)
        if errors:
            raise ptk.RigRefusal(f"the tree reads back as no program: {errors[0]}")
        return text

    # -- the tree's ends --------------------------------------------------------------

    @staticmethod
    def _switches(group: Any) -> List[Any]:
        """The Index Switch of each axis the points' ``O`` is made of.

        Raises:
            RigRefusal: One of them is gone, or what stores them."""
        stores = (node for node in group.nodes if node.bl_idname == "GeometryNodeStoreNamedAttribute" and node.inputs["Name"].default_value == "O")
        combine = next((link.from_node for store in stores for s in store.inputs if s.enabled and s.name == "Value" for link in s.links), None)
        switches = [link.from_node for socket in combine.inputs[:3] for link in socket.links] if combine is not None else []
        if [node.bl_idname for node in switches] != ["GeometryNodeIndexSwitch"] * 3:
            raise ptk.RigRefusal("the tree stores no output of its own on each axis")
        return switches

    @staticmethod
    def _leave(tree: Any) -> Any:
        """The node the group *tree* gives what it computes by."""
        leave = next((n for n in tree.nodes if n.bl_idname == "NodeGroupOutput" and n.is_active_output), None)
        if leave is None:
            raise ptk.RigRefusal(f"the group {tree.name} gives nothing")
        return leave

    @staticmethod
    def _ahead(back: Any) -> Any:
        """The node that begins the Repeat zone ending in *back*."""
        ahead = next((n for n in back.id_data.nodes if n.bl_idname == "GeometryNodeRepeatInput" and n.paired_output == back), None)
        if ahead is None:
            raise ptk.RigRefusal(f"the zone {back.name} ends begins nowhere")
        return ahead

    # -- values -----------------------------------------------------------------------

    def _input(self, socket: Any, ctx: Tuple[int, ...], kind: Optional[str] = None) -> ast.expr:
        """What flows into the input *socket* in *ctx*: its link's value, else the number
        it holds, as *kind* (the form's type the hole takes)."""
        links = [link for link in socket.links if link.is_valid and not link.is_muted]
        if links:
            source = links[0].from_socket
            value = self._value(source, ctx)
            have = self.TYPES.get(source.type)
            if kind and have and have != kind and kind in ("float", "int", "Vec"):
                return ast.Call(ast.Name(kind, ast.Load()), [value], [])
            return value
        return self._number(socket.default_value, kind or self.TYPES.get(socket.type, "float"))

    def _value(self, socket: Any, ctx: Tuple[int, ...]) -> ast.expr:
        """The value of the output *socket* in *ctx*: a local's name where it is one."""
        key = (ctx, socket.as_pointer())
        if key in self._values:
            return copy.deepcopy(self._values[key])
        node = socket.node
        kind = self.TYPES.get(socket.type, "float")
        name: Optional[str] = None
        if node.bl_idname == "NodeGroupInput" and not ctx:  # the program's own input
            value = ast.Subscript(ast.Name("I", ast.Load()), ast.Constant(int(socket.name[1:])), ast.Load())
        elif node.bl_idname == "NodeGroupInput":
            caller = self._calls[ctx]
            outer = next(s for s in caller.inputs if s.identifier == socket.identifier)
            value = self._input(outer, ctx[:-1])
        elif self._word(node) is not None:
            value = self._call(node, self._word(node), ctx)
        elif node.bl_idname == "GeometryNodeGroup":
            inner = ctx + (node.as_pointer(),)
            self._calls[inner] = node
            leave = self._leave(node.node_tree)
            value = self._input(next(s for s in leave.inputs if s.identifier == socket.identifier), inner)
            name = socket.name
        elif node.bl_idname == "GeometryNodeRepeatInput":
            self._loop(node.paired_output, ctx)
            return copy.deepcopy(self._values[key])
        elif node.bl_idname == "GeometryNodeRepeatOutput":
            self._loop(node, ctx)
            return copy.deepcopy(self._values[key])
        elif node.bl_idname == "GeometryNodeInputSceneTime":
            value = ast.Name("frame" if socket.name == "Frame" else "time", ast.Load())
        else:
            value = self._apply(node, socket, ctx)
        uses = len([link for link in socket.links if link.is_valid and not link.is_muted])
        if not self._plain(value) and (uses > 1 or name and name[0] != "_" and " " not in name):  # a flag of the tree's own
            value = self._bind(value, kind, name or "v", self._scope_of(self._depends(socket, ctx)))
        self._values[key] = value
        return copy.deepcopy(value)

    # -- groups that are a word -------------------------------------------------------

    def _word(self, node: Any) -> Optional[NodeGroup]:
        """The shared group *node* is one of (a defined word, or what reads a table), by
        what it computes; ``None`` for any other node."""
        if node.bl_idname != "GeometryNodeGroup" or node.node_tree is None:
            return None
        key = node.node_tree.as_pointer()
        if key not in self._words:
            self._words[key] = next((group for group in (*_ProgramWord.like(node.node_tree), *_ProgramTable.like(node.node_tree)) if group.is_one(node.node_tree)), None)
        return self._words[key]

    def _call(self, node: Any, group: NodeGroup, ctx: Tuple[int, ...]) -> ast.expr:
        """The call of the word *group* that *node* is, its operands what flows in."""
        if isinstance(group, _ProgramWord):
            return ast.Call(ast.Name(group.word, ast.Load()), [self._input(s, ctx, kind) for s, kind in zip(node.inputs, group.types)], [])
        if self.mesh is None:
            raise ptk.RigRefusal("the tree reads a table, and no mesh that holds it is given")
        number, domain = group.call(node)
        if number not in self._looked:
            self._looked.append(number)
            self.tables.append(self._shortened(_ProgramTable.held(self.mesh, number, group.axes, domain)))
        at = [self._input(node.inputs[f"At {axis}"], ctx, "float") for axis in range(group.axes)]
        return ast.Call(ast.Name(ptk.RigProgram.LOOKUP, ast.Load()), [ast.Constant(self._looked.index(number)), *at], [])

    @classmethod
    def _shortened(cls, held: Any) -> Any:
        """Every number of the table *held* as :meth:`_short` writes it."""
        if isinstance(held, dict):
            return {name: cls._shortened(part) for name, part in held.items()}
        return [cls._shortened(part) for part in held] if isinstance(held, list) else cls._short(held)

    # -- a node's shape ---------------------------------------------------------------

    def _apply(self, node: Any, socket: Any, ctx: Tuple[int, ...]) -> ast.expr:
        """The shape the node of *socket* is, its holes what flows into them."""
        output = list(node.outputs).index(socket)
        found = self._match(node, output, self._indexed().get(node.bl_idname, ())) or self._match(node, output, self._told(node))
        if found is None:
            raise ptk.RigRefusal(f"no shape of the form is {node.bl_idname} {self._settings(node)}")
        shape, types, recipe = found
        said = ast.parse(shape, mode="eval").body
        read = self._local if isinstance(said, ast.Attribute) else self._input  # only a local's parts are read
        holes = {_ProgramNodes.HOLES[h]: read(node.inputs[index], ctx, types[h]) for h, index in enumerate(recipe["inputs"])}

        class Fill(ast.NodeTransformer):
            def visit_Name(self, part: ast.Name) -> ast.AST:
                return copy.deepcopy(holes[part.id]) if part.id in holes else part

        return Fill().visit(said)

    def _local(self, socket: Any, ctx: Tuple[int, ...], kind: str) -> ast.Name:
        """What flows into the input *socket* in *ctx* as a local of *kind*, made where it is none."""
        value = self._input(socket, ctx, kind)
        if isinstance(value, ast.Name):
            return value
        sources = [link.from_socket for link in socket.links]
        name = self._bind(value, kind, "v", self._scope_of(set().union(*(self._depends(source, ctx) for source in sources))))
        self._values.update({(ctx, source.as_pointer()): name for source in sources if self.TYPES.get(source.type) == kind})
        return name

    # -- the table, read backward -----------------------------------------------------

    def _match(self, node: Any, output: int, listed: Sequence[Tuple[str, Tuple[str, ...], Dict[str, Any]]]) -> Optional[Tuple[str, Tuple[str, ...], Dict[str, Any]]]:
        """The recipe of those *listed* that *node* is, giving its *output*: its settings, every input it
        reads a hole, its zeroed inputs zero and the rest as a new node has them. The
        recipe each of whose holes can hold what is there (:meth:`_holds`), whose holes
        are all linked, then the fewest holes, then the types its holes hold: a link's,
        and its own socket's where it holds a number. Of those alike, the first as the
        form is listed (:meth:`_listed`): the tree says what it reads back as, never
        the order its recipes were measured in."""
        best, rank = None, None
        for shape, types, recipe in listed:
            if recipe["output"] != output or not all(getattr(node, k, None) == v for k, v in recipe["settings"].items()):
                continue
            holes, zeroed = recipe["inputs"], set(recipe["zeroed"])
            enabled = [i for i, s in enumerate(node.inputs) if s.enabled]
            linked = {i for i in enabled if node.inputs[i].is_linked}
            if not linked <= set(holes) or any(not _ProgramNodes._is_zero(node.inputs[i]) for i in zeroed):
                continue
            if not all(self._holds(node.inputs[i], types[h]) for h, i in enumerate(holes)):
                continue
            fresh = self._fresh(node.bl_idname, recipe["settings"])
            if any(i not in holes and i not in zeroed and not self._same(node.inputs[i].default_value, fresh[i]) for i in enabled):
                continue
            agree = sum(
                1 for h, i in enumerate(holes)
                if self.TYPES.get((node.inputs[i].links[0].from_socket if node.inputs[i].is_linked else node.inputs[i]).type) == types[h]
            )  # fmt: skip
            score = (all(i in linked for i in holes), -len(holes), agree)
            if rank is None or score > rank:
                best, rank = (shape, types, recipe), score
        return best

    def _holds(self, socket: Any, kind: str) -> bool:
        """Whether a hole of *kind* can be what *socket* holds: a turn feeds a turn's and
        nothing else does, a vector feeds only a hole that takes one (the form has no
        number of a vector), and the number a vector's socket holds is one number only
        where its parts are alike."""
        have = self.TYPES.get((socket.links[0].from_socket if socket.is_linked else socket).type)
        if "Rot" in (kind, have) or kind == "Vec":
            return kind == have or "Rot" not in (kind, have)
        if socket.is_linked:
            return have != "Vec"
        value = getattr(socket, "default_value", None)
        return not hasattr(value, "__len__") or len(set(value)) == 1

    def _indexed(self) -> Dict[str, List[Tuple[str, Tuple[str, ...], Dict[str, Any]]]]:
        """The kept recipes by the node they build."""
        if self._index is None:
            self._index = {}
            for shape, types, recipe in self._listed(self.nodes._kept()):
                self._index.setdefault(recipe["node"], []).append((shape, types, recipe))
        return self._index

    @staticmethod
    def _listed(recipes: Dict[str, Optional[Dict[str, Any]]]) -> List[Tuple[str, Tuple[str, ...], Dict[str, Any]]]:
        """*recipes*, ``{key: recipe}``, in one order whatever order they were measured in: an
        operator before a word that computes the same (``a * b`` before ``dot(a, b)``), then as
        each is spelled."""
        kept = [(key.rpartition("|"), recipe) for key, recipe in recipes.items() if recipe and recipe.get("node")]
        kept.sort(key=lambda held: (isinstance(ast.parse(held[0][0], mode="eval").body, ast.Call), held[0][0], held[0][2]))
        return [(shape, tuple(types.split(",")) if types else (), recipe) for (shape, _, types), recipe in kept]

    def _told(self, node: Any) -> List[Tuple[str, Tuple[str, ...], Dict[str, Any]]]:
        """What *node* itself is, measured on the types it is fed: a node no kept recipe builds."""
        fed = [link.from_socket for socket in node.inputs for link in socket.links] + [socket for socket in node.inputs if socket.enabled]
        types = {self.TYPES[socket.type] for socket in fed if socket.type in self.TYPES}
        key = (node.bl_idname, repr(self._settings(node)), frozenset(types))
        if key not in self._measured:
            self._measured[key] = self._listed(self.nodes.told(node, types))
        return self._measured[key]

    def _fresh(self, idname: str, settings: Dict[str, Any]) -> List[Any]:
        """Each input's value on a new node of *idname* given *settings*."""
        import bpy

        key = (idname, repr(sorted(settings.items())))
        if key not in self._defaults:
            scratch = bpy.data.node_groups.new("rig_program_read", "GeometryNodeTree")
            try:
                node = scratch.nodes.new(idname)
                _ProgramNodes._set(node, settings)
                self._defaults[key] = [self._held(s.default_value) if hasattr(s, "default_value") else None for s in node.inputs]
            finally:
                bpy.data.node_groups.remove(scratch)
        return self._defaults[key]

    @staticmethod
    def _held(value: Any) -> Any:
        return tuple(value) if hasattr(value, "__len__") and not isinstance(value, str) else value

    @classmethod
    def _same(cls, a: Any, b: Any) -> bool:
        return cls._held(a) == cls._held(b)

    @staticmethod
    def _settings(node: Any) -> Dict[str, Any]:
        """*node*'s options, as they are set."""
        return {option: getattr(node, option) for option in _ProgramNodes._options(node)}

    # -- loops ------------------------------------------------------------------------

    def _loop(self, back: Any, ctx: Tuple[int, ...]) -> None:
        """The Repeat zone ending in *back*, as a counted loop where it is first read: its
        items declared before it with their first values, each turn's new values set
        together at its end."""
        ahead = self._ahead(back)
        zone = (ctx, ahead.as_pointer())
        outer = self._scopes[self._scope_of(self._depends(back.outputs[0], ctx))]
        # A new zone's own Geometry item carries nothing of the program.
        items = [item.name for item in back.repeat_items if item.socket_type != "GEOMETRY"]
        held: Dict[str, str] = {}
        for item in items:
            socket = next(s for s in ahead.inputs if s.name == item)
            kind = self.TYPES.get(socket.type, "float")
            first = self._input(socket, ctx, kind)
            held[item] = self._declare(item, kind, first, outer)
        for item in items:
            self._values[(ctx, next(s for s in ahead.outputs if s.name == item).as_pointer())] = ast.Name(held[item], ast.Load())
        turn = self._declare("turn", "int", ast.Constant(0), outer)
        self._zones[zone] = len(self._scopes)
        self._scopes.append([])
        news: List[Tuple[str, ast.expr]] = []
        for item in items:
            socket = next(s for s in back.inputs if s.name == item)
            value = self._input(socket, ctx, self.TYPES.get(socket.type, "float"))
            if not (isinstance(value, ast.Name) and value.id == held[item]):
                if not self._plain(value):
                    value = self._bind(value, self.TYPES.get(socket.type, "float"), f"next_{item}", len(self._scopes) - 1)
                news.append((held[item], value))
        body = self._scopes.pop()
        del self._zones[zone]
        for name, value in news:
            body.append(ast.Assign([ast.Name(name, ast.Store())], value))
        body.append(ast.Assign([ast.Name(turn, ast.Store())], ast.BinOp(ast.Name(turn, ast.Load()), ast.Add(), ast.Constant(1))))
        turns = int(ahead.inputs["Iterations"].default_value)
        test = ast.Compare(ast.Name(turn, ast.Load()), [ast.Lt()], [ast.Constant(turns)])
        outer.append(ast.While(test, body, []))
        for item in items:
            self._values[(ctx, next(s for s in back.outputs if s.name == item).as_pointer())] = ast.Name(held[item], ast.Load())

    # -- scopes -----------------------------------------------------------------------

    def _scope_of(self, deps: Set[Tuple[Tuple[int, ...], int]]) -> int:
        """The scope a value reading the zones *deps* is declared in: the innermost open
        loop among them, else the program's own."""
        return max((self._zones[zone] for zone in deps if zone in self._zones), default=0)

    def _depends(self, socket: Any, ctx: Tuple[int, ...]) -> Set[Tuple[Tuple[int, ...], int]]:
        """The zones whose items the output *socket* reads in *ctx*."""
        key = (ctx, socket.as_pointer())
        if key in self._deps:
            return self._deps[key]
        self._deps[key] = set()  # a zone's items read themselves through it
        node, found = socket.node, set()
        if node.bl_idname == "GeometryNodeRepeatInput":
            found = {(ctx, node.as_pointer())}
        elif node.bl_idname == "GeometryNodeRepeatOutput":  # what the loop reads, but its own items
            ahead = self._ahead(node)
            for inner in (*ahead.inputs, *node.inputs):
                for link in inner.links:
                    found |= self._depends(link.from_socket, ctx)
            found.discard((ctx, ahead.as_pointer()))
        elif node.bl_idname == "NodeGroupInput":
            caller = self._calls.get(ctx)
            if caller is not None:
                outer = next(s for s in caller.inputs if s.identifier == socket.identifier)
                for link in outer.links:
                    found |= self._depends(link.from_socket, ctx[:-1])
        elif node.bl_idname == "GeometryNodeGroup" and self._word(node) is None:
            inner = ctx + (node.as_pointer(),)
            self._calls[inner] = node
            leave = self._leave(node.node_tree)
            for link in next(s for s in leave.inputs if s.identifier == socket.identifier).links:
                found |= self._depends(link.from_socket, inner)
        else:
            for inner in node.inputs:
                for link in inner.links:
                    found |= self._depends(link.from_socket, ctx)
        self._deps[key] = found
        return found

    def _bind(self, value: ast.expr, kind: str, base: str, scope: int) -> ast.Name:
        return ast.Name(self._declare(base, kind, value, self._scopes[scope]), ast.Load())

    def _declare(self, base: str, kind: str, value: ast.expr, into: List[ast.stmt]) -> str:
        """A new local *base* (numbered where taken) of *kind* set to *value* in *into*."""
        base = re.sub(r"\W+", "_", base).strip("_")  # ``O[1]``, ``stop 1``: the tree's own
        stem = base if base.isidentifier() and base not in ("I", "O", *ptk.RigProgram.CLOCK, *ptk.RigProgram.CALLS) else "v"
        name, number = stem, 1
        while name in self._taken:
            number += 1
            name = f"{stem}_{number}"
        self._taken.add(name)
        into.append(ast.AnnAssign(ast.Name(name, ast.Store()), ast.Name(kind, ast.Load()), value, 1))
        return name

    # -- numbers ----------------------------------------------------------------------

    @staticmethod
    def _plain(value: ast.expr) -> bool:
        """Whether *value* is a name or a number: read again for nothing."""
        if isinstance(value, ast.UnaryOp):
            value = value.operand
        return isinstance(value, (ast.Name, ast.Constant, ast.Subscript))

    @classmethod
    def _number(cls, value: Any, kind: str) -> ast.expr:
        """The number *value* as the form writes one of *kind*."""
        if kind == "Vec":
            parts = tuple(value) if hasattr(value, "__len__") else (value,) * 3
            return ast.Call(ast.Name("Vec", ast.Load()), [cls._number(part, "float") for part in parts], [])
        if kind == "Rot":  # held as its angles
            return ast.Call(ast.Name("euler", ast.Load()), [cls._number(value, "Vec")], []) if any(value) else ast.Call(ast.Name("Rot", ast.Load()), [ast.Constant(part) for part in ptk.RigProgram.Rot()], [])
        if hasattr(value, "__len__"):  # a number a vector socket holds in each part
            value = value[0]
        if kind == "bool":
            return ast.UnaryOp(ast.Not(), ast.Constant(0 if value else 1))
        if kind == "int":
            return ast.Constant(int(value))
        return ast.Constant(cls._short(float(value)))

    @staticmethod
    def _short(value: float) -> float:
        """*value*, a 32-bit float, written in the fewest digits that read back as it."""
        single = struct.unpack("f", struct.pack("f", value))[0]
        for digits in range(1, 18):
            text = float(f"{single:.{digits}g}")
            if struct.unpack("f", struct.pack("f", text))[0] == single:
                return text
        return single
