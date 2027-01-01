# !/usr/bin/python
# coding=utf-8
"""A rig graph's ``program`` record in Blender: a Geometry Nodes tree (schema 15.23).

A program (``ptk.RigProgram``) is logic with statements: locals, loops that stop
early, vectors. A stock Blender states it as a node tree that runs with no Python:
each value a node, each loop a Repeat zone, each branch a Switch, and a Geometry
Attribute constraint carries each output out to an empty the rig's drivers read.

No table names a node. :class:`_ProgramNodes` finds, for each word and operator a
program uses on the types it uses them on, a node Blender lists that agrees with the
reference (``ptk.RigProgram.value``) on sample values, and keeps what it found per
Blender build. A word no node agrees with is built from its definition in the form
(``ptk.RigProgram.DEFINED``).

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

import ast
import functools
import itertools
import math
import random
import struct
from typing import Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.rig_utils._blend_matrix import DECOMPOSE_MATRIX
from blendertk.rig_utils._carried import Carried
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs
from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal
from blendertk.rig_utils._rig_graph_program_tables import _ProgramTable
from blendertk.rig_utils._rig_utils import RigUtils


class _ProgramNodes:
    """Which node, set how, builds each shape of the form, found by measurement.

    A shape is one step of an expression with its operands as holes ``a`` to ``d``
    (``a + b``, ``sin(a)``, ``b if a else c``, ``a.x``), on the types of its
    operands. Its recipe is a node type, the settings it is given, the input each hole
    feeds and the output that is the value; ``node`` is ``None`` for a hole passed on
    as it is (a number read as a vector, an ``int`` as a ``float``). Every node Blender
    lists whose enabled sockets carry plain values, in every setting of its options, is
    a candidate, run on :attr:`SAMPLES` sample values beside the reference; the first
    that agrees on all of them is the recipe.
    """

    #: The form's types as Blender's socket types, and as its attribute types.
    SOCKETS = {"float": "VALUE", "int": "INT", "Vec": "VECTOR", "bool": "BOOLEAN", "Rot": "ROTATION"}
    STORED = {"float": "FLOAT", "int": "INT", "Vec": "FLOAT_VECTOR", "bool": "BOOLEAN", "Rot": "QUATERNION"}
    #: What a socket takes as the reference does: a bool as a number, a number as the
    #: vector it fills.
    TAKES = {"VALUE": ("float", "int", "bool"), "INT": ("int", "bool"), "VECTOR": ("Vec", "float", "int"), "BOOLEAN": ("bool",), "ROTATION": ("Rot",)}
    HOLES = "abcd"
    SAMPLES = 32
    #: Moves when what is measured, or how, changes: what was kept under another is
    #: measured again.
    FORM = 5

    #: The one every program of a session reads (:meth:`shared`).
    _SHARED: Optional["_ProgramNodes"] = None

    def __init__(self):
        self._found: Optional[Dict[str, Optional[Dict[str, Any]]]] = None
        self._kinds: Optional[List[Dict[str, Any]]] = None

    @classmethod
    def shared(cls) -> "_ProgramNodes":
        """The finder every program of a session reads: what is kept is read once, and
        what one program measures, the next finds."""
        if cls._SHARED is None:
            cls._SHARED = cls()
        return cls._SHARED

    @staticmethod
    def key(shape: str, types: Sequence[str]) -> str:
        return f"{shape}|{','.join(types)}"

    def recipes(self, wanted: Iterable[Tuple[str, Tuple[str, ...]]]) -> Dict[str, Optional[Dict[str, Any]]]:
        """``{key: recipe}`` of each wanted ``(shape, types)``, measuring those not yet
        kept. A recipe without ``node`` is a shape no node agrees with (``type`` still
        says what it gives); ``None``, one the reference gives nothing for on those types."""
        wanted = list(dict.fromkeys(wanted))
        found = self._kept()
        missing = [want for want in wanted if self.key(*want) not in found]
        if missing:
            found.update(self._measure(missing))
            self._keep()
        return {self.key(*want): found[self.key(*want)] for want in wanted}

    def told(self, node: Any, types: Collection[str]) -> Dict[str, Optional[Dict[str, Any]]]:
        """``{key: recipe}`` of each shape of the form on *types* that *node*, set as it is,
        builds: what a tree of recipes not kept here (another Blender's, a person's own node)
        is read by. Of that node alone, so not kept: a build takes the plainest of all."""
        import bpy

        scratch = bpy.data.node_groups.new("rig_program_kind", "GeometryNodeTree")
        try:
            fresh = scratch.nodes.new(node.bl_idname)
            settings = {option: getattr(node, option) for option in self._options(fresh)}
            kind = self._kind(fresh, settings) if self._set(fresh, settings) else None
        finally:
            bpy.data.node_groups.remove(scratch)
        if kind is None:
            return {}
        wanted = [want for want in self.grammar() if set(want[1]) <= set(types) and any(self._fits(kind, want[1], self.typed(*want)))]
        return self._measure(wanted, [kind])

    # -- the cache --------------------------------------------------------------------

    @classmethod
    def _path(cls):
        import bpy

        build = f"{bpy.app.version_string}-{bpy.app.build_hash.decode() if isinstance(bpy.app.build_hash, bytes) else bpy.app.build_hash}"
        return ptk.UserConfig.cache_dir("rig_program", create=True) / f"nodes_{build}_{cls.FORM}.json"

    def _kept(self) -> Dict[str, Optional[Dict[str, Any]]]:
        if self._found is None:
            self._found = ptk.FileUtils.read_json(self._path(), {})
        return self._found

    def _keep(self) -> None:
        try:
            ptk.FileUtils.write_json(self._path(), self._found, indent=0, sort_keys=True)
        except OSError:
            pass  # measured again next time

    # -- the samples ------------------------------------------------------------------

    @staticmethod
    def _single(value: float) -> float:
        """*value* as Blender holds it: a 32-bit float."""
        return struct.unpack("f", struct.pack("f", value))[0]

    @classmethod
    def _samples(cls) -> Dict[str, List[List[Any]]]:
        """``{type: [values of hole a, of b, ...]}``: the edges each type has (zero, one,
        signs, a whole number, no turn, a half turn, an equal or nearly equal pair), then
        seeded values."""
        n, chance, holes = cls.SAMPLES, random.Random(15_23), range(len(cls.HOLES))
        edges = [0.0, 1.0, -1.0, 0.5, -0.5, 2.0, -2.0, 0.25, -0.75, 3.0, -3.0, 10.0, -10.0, 0.9, -0.9, 1.5]
        floats = [[cls._single(edges[(j + 5 * h) % len(edges)] if j < len(edges) else chance.uniform(-20.0, 20.0)) for j in range(n)] for h in holes]
        whole = [0, 1, -1, 2, -2, 3, -3, 5, -5, 7, -7, 10, -10, 4, -4, 6]
        ints = [[whole[(j + 3 * h) % len(whole)] if j < len(whole) else chance.randint(-20, 20) for j in range(n)] for h in holes]
        axes = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, -2.0)]
        vecs = [[ptk.RigProgram.Vec(*(axes[(j + h) % len(axes)] if j < len(axes) else (cls._single(chance.uniform(-5.0, 5.0)) for _ in range(3)))) for j in range(n)] for h in holes]
        still = [(0.0, 0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.5, -0.5, 0.5, -0.5)]
        rots = [[ptk.RigProgram.Rot(*(still[(j + h) % len(still)] if j < len(still) else (chance.gauss(0.0, 1.0) for _ in range(4)))) for j in range(n)] for h in holes]
        for values in (floats, ints, vecs, rots):  # a pair that is equal, and one nearly so
            for j in range(n - 6, n - 3):
                values[1][j] = values[0][j]
        for j in range(n - 3, n):
            floats[1][j] = cls._single(floats[0][j] + 1e-4)
        bools = [[bool(j >> h & 1) for j in range(n)] for h in holes]
        return {"float": floats, "int": ints, "Vec": vecs, "bool": bools, "Rot": rots}

    @classmethod
    def _agrees(cls, want: Any, got: Any) -> bool:
        if isinstance(want, ptk.RigProgram.Rot):  # by either of the two quaternions a turn has
            return any(all(abs(w - side * g) <= 1e-5 for w, g in zip(want, got)) for side in (1.0, -1.0))
        if isinstance(want, tuple):
            return all(abs(w - g) <= 1e-5 * (1.0 + abs(w)) for w, g in zip(want, got))
        if isinstance(want, (bool, int)) and not isinstance(got, float):
            return int(want) == int(got)
        return math.isfinite(got) and abs(want - got) <= 1e-5 * (1.0 + abs(want))

    # -- the candidates ---------------------------------------------------------------

    def _candidates(self, tree) -> List[Dict[str, Any]]:
        """Every node Blender lists whose enabled sockets carry plain values, in every
        setting of its options: ``{"node", "settings", "inputs": [(index, socket type,
        zero is its default)], "outputs": [(index, socket type)]}``."""
        if self._kinds is not None:
            return self._kinds
        import bpy

        kinds: List[Dict[str, Any]] = []
        for name in sorted(dir(bpy.types)):
            kind = getattr(bpy.types, name)
            if not (isinstance(kind, type) and issubclass(kind, bpy.types.Node)) or kind is bpy.types.Node:
                continue
            try:
                node = tree.nodes.new(kind.bl_rna.identifier)
            except (RuntimeError, TypeError):
                continue
            options = self._options(node)
            for setting in itertools.product(*options.values()):
                settings = dict(zip(options, setting))
                held = self._kind(node, settings) if self._set(node, settings) else None
                if held is not None:
                    kinds.append(held)
            tree.nodes.remove(node)
        self._kinds = kinds
        return kinds

    @staticmethod
    def _options(node: Any) -> Dict[str, List[Any]]:
        """``{option: its choices}`` of *node*, those any node has left out."""
        import bpy

        base = {prop.identifier for prop in bpy.types.Node.bl_rna.properties}
        options = [prop for prop in node.bl_rna.properties if prop.identifier not in base and not prop.is_readonly and prop.type in ("ENUM", "BOOLEAN")]
        return {prop.identifier: [item.identifier for item in prop.enum_items] if prop.type == "ENUM" else [False, True] for prop in options}

    def _kind(self, node: Any, settings: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The new *node*, given *settings*, as a candidate; ``None`` where it is none."""
        sockets = [s for s in (*node.inputs, *node.outputs) if s.enabled]
        if not any(s.enabled for s in node.outputs) or not all(s.type in self.TAKES and s.inferred_structure_type in ("SINGLE", "DYNAMIC") for s in sockets):
            return None
        inputs = [(i, s.type, self._is_zero(s)) for i, s in enumerate(node.inputs) if s.enabled]
        return {"node": node.bl_idname, "settings": settings, "inputs": inputs, "outputs": [(i, s.type) for i, s in enumerate(node.outputs) if s.enabled]}

    @staticmethod
    def _set(node, settings: Dict[str, Any]) -> bool:
        """*node* given *settings*, set again until they hold (an option can reset
        another, or be refused in the state another left, as a Compare's operation and
        data type); False where they do not."""
        for _ in range(len(settings) + 1):
            if all(getattr(node, name) == value for name, value in settings.items()):
                return True
            for name, value in settings.items():
                try:
                    setattr(node, name, value)
                except (TypeError, ValueError, AttributeError):
                    pass  # refused in the state another option left: set again next pass
        return False

    @staticmethod
    def _is_zero(socket) -> bool:
        value = getattr(socket, "default_value", 0)
        return all(part == 0 for part in value) if hasattr(value, "__len__") else value == 0

    def _fits(self, kind: Dict[str, Any], types: Sequence[str], result: str):
        """Each way *kind* can take *types* and give *result*: ``(inputs, zeroed,
        output)``, the holes' inputs in order and the unfed inputs set to zero."""
        outputs = [index for index, socket in kind["outputs"] if socket == self.SOCKETS[result]]
        if not outputs:
            return
        for chosen in itertools.permutations(kind["inputs"], len(types)):
            if all(t in self.TAKES[socket] for (_, socket, _), t in zip(chosen, types)):
                held = {index for index, _, _ in chosen}
                unfed = [index for index, socket, zero in kind["inputs"] if index not in held and not zero and socket in ("VALUE", "INT")]
                for output in outputs:
                    yield [index for index, _, _ in chosen], [], output
                    if unfed:
                        yield [index for index, _, _ in chosen], unfed, output

    # -- the measure ------------------------------------------------------------------

    #: The most candidates one measuring tree holds: Blender updates a whole tree on
    #: each edit, so a tree's build grows with the square of its size.
    BATCH = 16
    #: How many of a shape's candidates are run before the next are, where none agreed.
    ROUND = 8

    @staticmethod
    def _is_defined(shape: str) -> bool:
        """Whether *shape* calls a defined word: one that is built from its definition
        unless a node takes exactly its operands."""
        part = ast.parse(shape, mode="eval").body
        return isinstance(part, ast.Call) and part.func.id in ptk.RigProgram.DEFINED

    def _ways(self, kinds: List[Dict[str, Any]], types: Sequence[str], result: str, exact: bool):
        """Every recipe that may build a shape on *types* giving *result*, the plainest
        first: a hole passed on, then nodes by how many inputs they take."""
        if len(types) == 1 and types[0] in self.TAKES[self.SOCKETS[result]]:
            yield {"node": None}
        for kind in kinds:
            if exact and len(kind["inputs"]) != len(types):
                continue
            for inputs, zeroed, output in self._fits(kind, types, result):
                yield {"node": kind["node"], "settings": kind["settings"], "inputs": inputs, "zeroed": zeroed, "output": output}

    def _measure(self, wanted: List[Tuple[str, Tuple[str, ...]]], kinds: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Optional[Dict[str, Any]]]:
        """Each wanted shape's recipe: its candidates (of *kinds*, else every node's) run on
        the samples, in rounds of small trees, until one agrees with the reference or none is
        left."""
        import bpy

        samples, n = self._samples(), self.SAMPLES
        mesh = bpy.data.meshes.new("rig_program_measure")
        holder = bpy.data.objects.new("rig_program_measure", mesh)
        found: Dict[str, Optional[Dict[str, Any]]] = {}
        try:
            mesh.from_pydata([(0.0, 0.0, 0.0)] * n, [], [])
            for kind, holes in samples.items():
                for hole, values in enumerate(holes):
                    if kind == "Rot":  # Blender's quaternion is w first
                        values = [(w, x, y, z) for x, y, z, w in values]
                    flat = [part for value in values for part in value] if kind in ("Vec", "Rot") else values
                    mesh.attributes.new(f"{kind}{hole}", self.STORED[kind], "POINT").data.foreach_set("vector" if kind == "Vec" else "value", flat)
            bpy.context.scene.collection.objects.link(holder)
            modifier = holder.modifiers.new("measure", "NODES")
            scratch = bpy.data.node_groups.new("rig_program_kinds", "GeometryNodeTree")
            try:
                kinds = kinds or sorted(self._candidates(scratch), key=lambda kind: len(kind["inputs"]))
            finally:
                bpy.data.node_groups.remove(scratch)
            plans: Dict[str, Tuple[List[Any], str, Tuple[str, ...], Any]] = {}
            for shape, types in wanted:
                key = self.key(shape, types)
                want = [ptk.RigProgram.value(shape, {self.HOLES[h]: samples[t][h][j] for h, t in enumerate(types)}) for j in range(n)]
                result = self.typed(shape, types) if any(value is not None for value in want) else None
                found[key] = None if result is None else {"type": result}
                if result is not None:
                    plans[key] = (want, result, tuple(types), self._ways(kinds, types, result, self._is_defined(shape)))
            pending = list(plans)
            while pending:
                batch = [(key, way) for key in pending for way in itertools.islice(plans[key][3], self.ROUND)]
                got = [values for k in range(0, len(batch), self.BATCH) for values in self._run(batch[k : k + self.BATCH], plans, modifier, holder)]
                for (key, way), values in zip(batch, got):
                    if "node" not in found[key] and all(w is None or self._agrees(w, g) for w, g in zip(plans[key][0], values)):
                        found[key].update(way)
                tried = {key: sum(1 for k, _ in batch if k == key) for key in pending}
                pending = [key for key in pending if "node" not in found[key] and tried[key] == self.ROUND]
        finally:
            bpy.data.objects.remove(holder)
            bpy.data.meshes.remove(mesh)
        return found

    def _run(self, batch, plans, modifier, holder) -> List[List[Any]]:
        """What each ``(key, recipe)`` of *batch* gives on the samples, in one tree."""
        import bpy

        n = self.SAMPLES
        tree = bpy.data.node_groups.new("rig_program_measure", "GeometryNodeTree")
        try:
            tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
            tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
            entry, leave = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
            reads: Dict[Tuple[str, int], Any] = {}

            def read(kind: str, hole: int):
                if (kind, hole) not in reads:
                    node = tree.nodes.new("GeometryNodeInputNamedAttribute")
                    node.data_type = self.STORED[kind]
                    node.inputs["Name"].default_value = f"{kind}{hole}"
                    reads[kind, hole] = next(s for s in node.outputs if s.enabled and s.name == "Attribute")
                return reads[kind, hole]

            geometry = entry.outputs[0]
            for number, (key, way) in enumerate(batch):
                _, result, types, _ = plans[key]
                if way["node"] is None:
                    value = read(types[0], 0)
                else:
                    node = tree.nodes.new(way["node"])
                    self._set(node, way["settings"])
                    for hole, index in enumerate(way["inputs"]):
                        tree.links.new(read(types[hole], hole), node.inputs[index])
                    for index in way["zeroed"]:
                        node.inputs[index].default_value = 0
                    value = node.outputs[way["output"]]
                store = tree.nodes.new("GeometryNodeStoreNamedAttribute")
                store.data_type, store.domain = self.STORED[result], "POINT"
                store.inputs["Name"].default_value = f"c{number}"
                tree.links.new(geometry, store.inputs["Geometry"])
                tree.links.new(value, next(s for s in store.inputs if s.enabled and s.name == "Value"))
                geometry = store.outputs["Geometry"]
            tree.links.new(geometry, leave.inputs[0])
            modifier.node_group = tree
            graph = CoreUtils._evaluated_depsgraph()
            graph.update()
            evaluated = holder.evaluated_get(graph)
            measured = evaluated.to_mesh()
            got: List[List[Any]] = []
            try:
                for number, (key, _) in enumerate(batch):
                    result = plans[key][1]
                    attribute = measured.attributes[f"c{number}"]
                    if result == "Vec":
                        flat = [0.0] * (3 * n)
                        attribute.data.foreach_get("vector", flat)
                        got.append([tuple(flat[3 * j : 3 * j + 3]) for j in range(n)])
                    elif result == "Rot":
                        flat = [0.0] * (4 * n)
                        attribute.data.foreach_get("value", flat)
                        got.append([(*flat[4 * j + 1 : 4 * j + 4], flat[4 * j]) for j in range(n)])
                    else:
                        values = [0.0 if result == "float" else 0] * n
                        attribute.data.foreach_get("value", values)
                        got.append(values)
            finally:
                evaluated.to_mesh_clear()
            return got
        finally:
            modifier.node_group = None
            bpy.data.node_groups.remove(tree)

    @classmethod
    def typed(cls, shape: str, types: Sequence[str]) -> Optional[str]:
        """The type the form gives *shape* on *types* (``ptk.RigProgram.kind``, the one
        typing every reader of the form shares); ``None`` where it has no value on them."""
        try:
            return ptk.RigProgram.kind(shape, dict(zip(cls.HOLES, types)))
        except ValueError:
            return None  # no shape of the form on that many operands

    @classmethod
    @functools.lru_cache(maxsize=None)
    def grammar(cls) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
        """Every shape of the form on every types its holes may hold: what a node may be read
        back as (:meth:`told`), its operators the build's own
        (``_ProgramTree``) and its calls every word of the form."""
        operators = [f"a.{axis}" for axis in "xyzw"] + ["-a", "+a", "not a", "a and b", "a or b", "b if a else c"]
        operators += [f"a {sign} b" for sign in (*_ProgramTree.SIGNS.values(), *_ProgramTree.COMPARE.values())]
        form = ptk.RigProgram
        counts = {**{word: {len(taken) for taken in takes} for word, (_gives, takes) in form.SIGNATURES.items()}, **{word: {len(params)} for word, (params, _said) in form.DEFINED.items()}}
        calls = [f"{word}({', '.join(cls.HOLES[:n])})" for word in form.CALLS for n in sorted(counts[word])]
        kinds = tuple(cls.SOCKETS)
        return tuple(
            (shape, types)
            for shape in (*operators, *calls)
            for types in itertools.product(kinds, repeat=len({part.id for part in ast.walk(ast.parse(shape, mode="eval")) if isinstance(part, ast.Name) and part.id in cls.HOLES}))
            if cls.typed(shape, types)
        )  # fmt: skip


class _Value:
    """A value of the program being built: a socket of one tree, or a number known
    while building (``fixed``); while the shapes are only gathered, neither."""

    __slots__ = ("type", "socket", "const", "tree")
    UNSET = object()

    def __init__(self, type: str, socket=None, const: Any = UNSET, tree=None):
        self.type, self.socket, self.const, self.tree = type, socket, const, tree

    @property
    def fixed(self) -> bool:
        return self.const is not _Value.UNSET


class _Scope:
    """One node group the program is built in, under the group that holds it: a value
    of a group above reaches it as one of its inputs."""

    def __init__(self, tree, parent: Optional["_Scope"] = None):
        self.tree, self.parent, self.made = tree, parent, 0
        self.entry, self.leave = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
        self.inputs: Dict[int, Tuple[_Value, Any]] = {}
        self.seen: Dict[Any, _Value] = {}
        self.nodes: Dict[Any, Any] = {}

    def local(self, value: _Value) -> _Value:
        """*value* as this group reads it."""
        if value.socket is None or value.tree is self.tree:
            return value
        key = value.socket.as_pointer()
        if key not in self.inputs:
            outer = self.parent.local(value)
            item = self.tree.interface.new_socket(f"v{len(self.inputs)}", in_out="INPUT", socket_type=_ProgramTree.INTERFACE[value.type])
            self.inputs[key] = (outer, next(s for s in self.entry.outputs if s.identifier == item.identifier))
        return _Value(value.type, self.inputs[key][1], tree=self.tree)


class _ProgramTree:
    """A program (``ptk.RigProgram``) built as a Geometry Nodes group of no Python.

    Each operation is the node :class:`_ProgramNodes` found for it; a defined word no
    node takes is its definition, one group for the whole file where that is many nodes
    (:class:`_ProgramWord`), and a table is data of the mesh the tree is on, read by one
    group too (``_ProgramTable``). What runs under a condition is built as if it ran, and
    each value it leaves is one Switch between that and what stood before
    (:meth:`_region`): a Switch works out only the side it takes, so what does not run
    costs nothing. ``break``,
    ``continue`` and ``return`` raise flags the rest of their block runs under. A loop
    is a Repeat zone of as many turns as its counter allows (``i = c`` before it,
    ``while i < n`` and ``i = i + k`` on every path), its items the values a turn hands
    on (:meth:`_reads`), and a turn after its end passes them by; a loop whose
    text states no such bound is refused. Long code is split into groups of about
    :attr:`NODES` nodes, named so that Blender lists them in no menu.

    The group's inputs are ``I<k>``; its output is a mesh of a vertex per output
    ``O[k]``, in order, its value the ``x`` of the vector attribute ``O``.
    """

    INTERFACE = {"float": "NodeSocketFloat", "int": "NodeSocketInt", "Vec": "NodeSocketVector", "bool": "NodeSocketBool", "Rot": "NodeSocketRotation", "Geometry": NodeGroup.MESH[1]}
    ITEMS = {"float": "FLOAT", "int": "INT", "Vec": "VECTOR", "bool": "BOOLEAN", "Rot": "ROTATION"}
    ZERO = {"float": 0.0, "int": 0, "Vec": ptk.RigProgram.Vec(), "bool": False, "Rot": ptk.RigProgram.Rot()}
    SIGNS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%", ast.BitXor: "^"}
    COMPARE = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!="}
    AXES = tuple(ptk.RigProgram.Vec(*(float(r == c) for c in range(3))) for r in range(3))
    #: How many nodes one group is given before the code goes on in another: Blender goes
    #: over a whole group at each change to it, so the time one takes grows with its square.
    NODES = 20
    #: The most nodes a defined word's definition is written out in where it is used: a node
    #: that calls a group costs what about five others do.
    INLINE = 6
    #: What a ``return`` raises.
    RETURN = "stop 0"

    def __init__(self, share: Callable[[NodeGroup], Any] = NodeGroup.tree):
        """*share*: the tree of a group every program of the file shares, given it (asked once
        a group: it is known by all it computes)."""
        self.nodes, self.share = _ProgramNodes.shared(), functools.lru_cache(maxsize=None)(share)
        #: The primitives being built from their restatements (:meth:`_defined`).
        self._restating: set = set()
        self.wanted: List[Tuple[str, Tuple[str, ...]]] = []

    def build(self, text: str, name: str, tables: Sequence[Dict[str, Any]] = ()):
        """*text*, carried with *tables*, as the node group *name*: what it runs on is
        measured first, then built. Where it reads a table its first input is the mesh that
        holds them (``_ProgramTable.hold``)."""
        import bpy

        self.tables = list(tables)
        tree = self.program = ast.parse(text)
        self.types = {node.target.id: node.annotation.id for node in ast.walk(tree) if isinstance(node, ast.AnnAssign)}
        self.returns = any(isinstance(node, ast.Return) for node in ast.walk(tree))
        #: What is read after each branch, and at the head of each loop, by its node's id.
        self.read: Dict[int, frozenset] = {}
        self.ends = frozenset(f"O[{k}]" for k in ptk.RigProgram.outputs(text))
        self._reads(tree.body, self.ends, self.ends, self.ends)
        self.dry, self.scope, self.inputs = True, None, {k: _Value("float") for k in ptk.RigProgram.inputs(text)}
        self._start()
        self._block(tree.body, self.ends)
        self.recipes = self.nodes.recipes(self.wanted)
        self.dry, self.name = False, name
        group = bpy.data.node_groups.new(name, "GeometryNodeTree")
        if any(isinstance(node, ast.Call) and node.func.id == ptk.RigProgram.LOOKUP for node in ast.walk(tree)):
            group.interface.new_socket(*NodeGroup.MESH[:1], in_out="INPUT", socket_type=NodeGroup.MESH[1])
        top = self.top = _Scope(group)
        self.mesh = _Value("Geometry", top.entry.outputs[0], tree=group)
        group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        self.inputs = {}
        for k in ptk.RigProgram.inputs(text):
            item = group.interface.new_socket(f"I{k}", in_out="INPUT", socket_type="NodeSocketFloat")
            self.inputs[k] = _Value("float", next(s for s in top.entry.outputs if s.identifier == item.identifier), tree=group)
        self.scope, self.chunks = top, 0
        self._start()
        self._open()
        self._block(tree.body, self.ends)
        self._close()
        self._points(ptk.RigProgram.outputs(text))
        return group

    def word(self, word: str, types: Sequence[str], scope: _Scope) -> int:
        """The defined *word* on *types*, its operands *scope*'s inputs, built in it and given
        on; how many nodes it is."""
        params, said = ptk.RigProgram.DEFINED[word]
        body = ast.parse(said, mode="eval").body
        self.dry, self.scope = True, None
        self._expr(body, {name: _Value(kind) for name, kind in zip(params, types)})
        self.recipes = self.nodes.recipes(self.wanted)
        self.dry, self.scope = False, scope
        value = self._expr(body, {name: _Value(kind, socket, tree=scope.tree) for name, kind, socket in zip(params, types, scope.entry.outputs)})
        self._feed(scope, value, scope.leave.inputs[0])
        return scope.made

    # -- the state ----------------------------------------------------------------

    def _start(self) -> None:
        self.env: Dict[str, _Value] = {}
        #: The states the code goes back to (:meth:`_region`), kept as groups close.
        self.held: List[Dict[str, _Value]] = []
        self.depth = 0
        if self.returns:
            self.env[self.RETURN] = self._fixed(False)

    def _fixed(self, value: Any) -> _Value:
        return _Value(type(value).__name__, const=value)

    # -- groups -------------------------------------------------------------------

    def _open(self) -> None:
        """Go on in a new group under the present one."""
        import bpy

        self.chunks += 1
        tree = bpy.data.node_groups.new(f".{self.name}.{self.chunks}", "GeometryNodeTree")
        self.scope = _Scope(tree, self.scope)

    def _close(self) -> None:
        """End the present group: what it set leaves it, and it is placed in its parent."""
        scope, parent = self.scope, self.scope.parent
        tree, states = scope.tree, [self.env, *self.held]
        node, left = parent.tree.nodes.new("GeometryNodeGroup"), {}
        for state in states:
            for name, value in state.items():
                if value.tree is tree and id(value) not in left:
                    item = tree.interface.new_socket(name, in_out="OUTPUT", socket_type=self.INTERFACE[value.type])
                    tree.links.new(value.socket, next(s for s in scope.leave.inputs if s.identifier == item.identifier))
                    left[id(value)] = (value, item.identifier)
        node.node_tree = tree
        parent.made += 1
        for outer, inner in scope.inputs.values():
            self._feed(parent, outer, next(s for s in node.inputs if s.identifier == inner.identifier))
        self.scope = parent
        out = {key: _Value(value.type, next(s for s in node.outputs if s.identifier == identifier), tree=parent.tree) for key, (value, identifier) in left.items()}
        for state in states:  # one value held by several states stays one
            state.update({name: out[id(value)] for name, value in state.items() if id(value) in out})

    def _split(self) -> None:
        if self.scope.made >= self.NODES:
            self._close()
            self._open()

    def _feed(self, scope: _Scope, value: _Value, socket) -> None:
        """*value* into *socket* of *scope*'s tree: a link, or the number it holds."""
        value = scope.local(value)
        if value.fixed:
            number = value.const
            if socket.type == "ROTATION":  # held as its angles
                x, y, z = (ptk.RigProgram.value("v * r", {"v": axis, "r": number}) for axis in self.AXES)
                socket.default_value = ptk.RigProgram.value("angles(x, y, z, 1e-09)", {"x": x, "y": y, "z": z})
            elif socket.type == "VECTOR":
                socket.default_value = tuple(ptk.RigProgram.Vec.of(number))
            else:
                socket.default_value = {"BOOLEAN": bool, "INT": int}.get(socket.type, float)(number)
        else:
            scope.tree.links.new(value.socket, socket)

    # -- values -------------------------------------------------------------------

    def _apply(self, shape: str, args: Sequence[_Value]) -> _Value:
        """*shape* of *args*: folded where all are known, else its node or definition."""
        types = tuple(arg.type for arg in args)
        if all(arg.fixed for arg in args):
            value = ptk.RigProgram.value(shape, {_ProgramNodes.HOLES[i]: arg.const for i, arg in enumerate(args)})
            if value is None:
                raise ptk.RigRefusal(f"{shape} fails on {[arg.const for arg in args]}")
            return self._fixed(value)
        kind = _ProgramNodes.typed(shape, types)
        if kind is None:
            raise ptk.RigRefusal(f"{shape} has no value on {', '.join(types)}")
        call = ast.parse(shape, mode="eval").body
        word = call.func.id if isinstance(call, ast.Call) else None
        # A word stated over others: built from that where no node takes its operands
        # (a defined word; a primitive Blender has no like of, by its restatement,
        # once: one restated over another that is restated over it ends there).
        stated = word in ptk.RigProgram.DEFINED or (word in ptk.RigProgram.RESTATED and word not in self._restating)
        if self.dry:
            self.wanted.append((shape, types))
            if stated:
                self._defined(word, args)
            return _Value(kind)
        recipe, scope = self.recipes[_ProgramNodes.key(shape, types)], self.scope
        args = [scope.local(arg) for arg in args]
        if recipe.get("node", "") is None:
            return _Value(recipe["type"], args[0].socket, tree=scope.tree)
        seen = (shape, types, *(arg.socket.as_pointer() if not arg.fixed else ("=", arg.const) for arg in args))
        if seen in scope.seen:
            return scope.seen[seen]
        if "node" not in recipe:
            if not stated:
                raise ptk.RigRefusal(f"Blender has no node for {shape} on {', '.join(types)}")
            group = _ProgramWord.of(word, types) if word in ptk.RigProgram.DEFINED else None
            made = self._call(group, dict(zip(ptk.RigProgram.DEFINED[word][0], args)), kind) if group is not None and group.size > self.INLINE else self._defined(word, args)
            scope.seen[seen] = made
            return made
        # One node gives every value it has: a vector's three parts are one Separate XYZ.
        same = (recipe["node"], repr(recipe["settings"]), repr(recipe["zeroed"]), *sorted(zip(recipe["inputs"], map(str, seen[2:]))))
        node = scope.nodes.get(same)
        if node is None:
            node = scope.nodes[same] = scope.tree.nodes.new(recipe["node"])
            _ProgramNodes._set(node, recipe["settings"])
            for arg, index in zip(args, recipe["inputs"]):
                self._feed(scope, arg, node.inputs[index])
            for index in recipe["zeroed"]:
                node.inputs[index].default_value = 0
            scope.made += 1
        value = scope.seen[seen] = _Value(recipe["type"], node.outputs[recipe["output"]], tree=scope.tree)
        return value

    def _call(self, group: NodeGroup, feeds: Mapping[str, Any], kind: str) -> _Value:
        """A node of the shared *group*, its inputs fed by name (a value, or what the socket
        holds): the one value it gives, of *kind*."""
        scope = self.scope
        node = scope.tree.nodes.new("GeometryNodeGroup")
        node.node_tree = self.share(group)
        for name, feed in feeds.items():
            if isinstance(feed, _Value):
                self._feed(scope, feed, node.inputs[name])
            else:
                node.inputs[name].default_value = feed
        scope.made += 1
        return _Value(kind, node.outputs[0], tree=scope.tree)

    def _lookup(self, number: int, at: Sequence[_Value]) -> _Value:
        """Table *number* read at *at* (``_ProgramTable``)."""
        if self.dry:
            return _Value("float")
        form = "domain" if "domain" in self.tables[number] else "axes"
        feeds: Dict[str, Any] = {NodeGroup.MESH[0]: self.mesh, "Table": f"table{number}"}
        for axis, value in enumerate(at):
            feeds[f"At {axis}"] = value
            if form == "domain":
                feeds[f"Low {axis}"], feeds[f"High {axis}"] = map(float, self.tables[number][form][axis])
        return self._call(_ProgramTable.of(form, len(at)), feeds, "float")

    def _defined(self, word: str, args: Sequence[_Value]) -> _Value:
        """*word* of *args* as the form states it over its other words
        (``RigProgram.DEFINED``, else its ``RESTATED``)."""
        params, expression = ptk.RigProgram.DEFINED.get(word) or ptk.RigProgram.RESTATED[word]
        restated = word not in ptk.RigProgram.DEFINED
        if restated:
            self._restating.add(word)
        try:
            return self._expr(ast.parse(expression, mode="eval").body, dict(zip(params, args)))
        finally:
            if restated:
                self._restating.discard(word)

    def _as(self, value: _Value, kind: str) -> _Value:
        if value.type == kind:
            return value
        if kind == "bool":
            return self._truth(value)
        return self._apply(f"{kind}(a)", [value])

    def _truth(self, value: _Value) -> _Value:
        return value if value.type == "bool" else self._apply("not a", [self._apply("not a", [value])])

    def _and(self, a: _Value, b: _Value) -> _Value:
        return self._apply("a and b", [self._truth(a), self._truth(b)])

    def _or(self, a: _Value, b: _Value) -> _Value:
        return self._apply("a or b", [self._truth(a), self._truth(b)])

    def _not(self, a: _Value) -> _Value:
        return self._apply("not a", [a])

    def _expr(self, node: ast.AST, names: Optional[Dict[str, _Value]] = None) -> _Value:
        """The value of the expression *node*; *names* binds a definition's parameters."""
        if isinstance(node, ast.Constant):
            return self._fixed(node.value)
        if isinstance(node, ast.Name):
            if names is not None:
                return names[node.id]
            if node.id in ptk.RigProgram.CLOCK:
                return self._clock(node.id)
            return self.env[node.id]
        if isinstance(node, ast.Subscript):
            if node.value.id != "I":
                raise ptk.RigRefusal(f"{node.value.id}[{node.slice.value}] is no value a program reads")
            return self.inputs[node.slice.value]
        if isinstance(node, ast.Attribute):
            return self._apply(f"a.{node.attr}", [self._expr(node.value, names)])
        if isinstance(node, ast.BinOp):
            return self._apply(f"a {self.SIGNS[type(node.op)]} b", [self._expr(node.left, names), self._expr(node.right, names)])
        if isinstance(node, ast.UnaryOp):
            sign = {ast.USub: "-", ast.UAdd: "+", ast.Not: "not "}[type(node.op)]
            return self._apply(f"{sign}a", [self._expr(node.operand, names)])
        if isinstance(node, ast.BoolOp):
            join = self._and if isinstance(node.op, ast.And) else self._or
            value = self._expr(node.values[0], names)
            for part in node.values[1:]:
                value = join(value, self._expr(part, names))
            return self._truth(value)
        if isinstance(node, ast.Compare):
            left, value = self._expr(node.left, names), None
            for op, right_node in zip(node.ops, node.comparators):
                right = self._expr(right_node, names)
                step = self._apply(f"a {self.COMPARE[type(op)]} b", [left, right])
                value, left = step if value is None else self._and(value, step), right
            return value
        if isinstance(node, ast.IfExp):
            test = self._truth(self._expr(node.test, names))
            body, orelse = self._expr(node.body, names), self._expr(node.orelse, names)
            kind = _ProgramNodes.typed("b if a else c", ("bool", body.type, orelse.type))
            return self._select(test, self._as(body, kind), self._as(orelse, kind))
        if isinstance(node, ast.Call) and node.func.id == ptk.RigProgram.LOOKUP:
            return self._lookup(node.args[0].value, [self._expr(arg, names) for arg in node.args[1:]])
        if isinstance(node, ast.Call):
            args = [self._expr(arg, names) for arg in node.args]
            return self._apply(f"{node.func.id}({', '.join(_ProgramNodes.HOLES[: len(args)])})", args)
        raise ptk.RigRefusal(f"{type(node).__name__} is no part of a program")

    def _select(self, test: _Value, yes: _Value, no: _Value) -> _Value:
        if test.fixed:
            return yes if test.const else no
        return self._apply("b if a else c", [test, yes, no])

    def _clock(self, name: str) -> _Value:
        if self.dry:
            return _Value("float")
        scope = self.scope
        if ("clock", name) not in scope.seen:
            node = scope.tree.nodes.new("GeometryNodeInputSceneTime")
            scope.made += 1
            scope.seen["clock", "frame"] = _Value("float", node.outputs["Frame"], tree=scope.tree)
            scope.seen["clock", "time"] = _Value("float", node.outputs["Seconds"], tree=scope.tree)
        return scope.seen["clock", name]

    # -- statements ---------------------------------------------------------------

    def _flags(self) -> Tuple[str, str, str]:
        """What a ``break``, a ``continue`` and a ``return`` raise here, each a name no local has."""
        return (f"stop {self.depth}", f"skip {self.depth}", self.RETURN)

    def _block(self, body: Sequence[ast.stmt], needed: frozenset, start: int = 0) -> None:
        """The statements of *body* from *start* on, *needed* what is read after them."""
        for index in range(start, len(body)):
            if not self.dry:
                self._split()
            self.here = (body, index)
            self._statement(body[index])
            if index + 1 == len(body) or not self._jumps(body[index]):
                continue
            flags = {name: self.env[name] for name in self._flags() if name in self.env}
            raised = [flag for flag in flags.values() if not (flag.fixed and not flag.const)]
            if any(flag.fixed for flag in raised):
                return
            if raised:
                stopped = raised[0]
                for flag in raised[1:]:
                    stopped = self._or(stopped, flag)

                def rest():
                    self.env.update(dict.fromkeys(flags, self._fixed(False)))
                    self._block(body, needed, index + 1)

                return self._region(self._not(stopped), rest, None, needed)

    def _region(self, test: _Value, yes, no, needed: frozenset) -> None:
        """What *yes* builds where *test* holds and what *no* does where it does not: each
        built as if it ran, and each value *needed* after them that they leave otherwise
        one Switch between the two."""
        if test.fixed:
            branch = yes if test.const else no
            return branch() if branch else None
        before = {**self.env, "?": test}
        self.held.append(before)
        ends = []
        for branch in (yes, no):
            self.env = {name: value for name, value in before.items() if name != "?"}
            if branch:
                branch()
            ends.append(self.env)
            self.held.append(self.env)
        del self.held[-3:]
        self.env, test = {}, before["?"]
        for name in dict.fromkeys((*ends[0], *ends[1])):
            taken, other = (end.get(name) for end in ends)
            if taken is other:
                self.env[name] = taken
            elif name in needed or " " in name:
                kind = (taken or other).type
                zero = self._fixed(self.ZERO[kind])
                self.env[name] = self._select(test, taken or zero, self._as(other or zero, kind))

    def _statement(self, node: ast.stmt) -> None:
        if isinstance(node, ast.AnnAssign):
            self.env[node.target.id] = self._as(self._expr(node.value), node.annotation.id)
        elif isinstance(node, ast.Assign):
            target = node.targets[0]
            if isinstance(target, ast.Subscript):
                self.env[f"O[{target.slice.value}]"] = self._as(self._expr(node.value), "float")
            else:
                self.env[target.id] = self._as(self._expr(node.value), self.types[target.id])
        elif isinstance(node, ast.If):
            needed = self.read[id(node)]
            self._region(self._truth(self._expr(node.test)), lambda: self._block(node.body, needed), lambda: self._block(node.orelse, needed), needed)
        elif isinstance(node, ast.While):
            self._while(node)
        elif isinstance(node, (ast.Break, ast.Continue, ast.Return)):
            self.env[self._flags()[(ast.Break, ast.Continue, ast.Return).index(type(node))]] = self._fixed(True)

    def _while(self, node: ast.While) -> None:
        """The loop as a Repeat zone: what a turn hands on the zone's items, its body a
        group a turn after its end does not run. One of just so many turns, whatever happens
        in it, asks at none whether it goes on, and hands no count on that only counts."""
        turns, counter = self._turns(node, *self.here)
        needed = self.read[id(node)]
        self.depth += 1
        stop, skip, ret = self._flags()
        kinds = {name: self.types.get(name, "float") for name in sorted(self._assigned(node.body) & needed) if name != counter}
        if counter is None:
            kinds[stop] = "bool"
        if self.returns:
            kinds[ret] = "bool"
        outside, scope = dict(self.env), self.scope
        start = {name: self.env.get(name) or self._fixed(self.ZERO[kind]) for name, kind in kinds.items()}
        start[stop] = self._fixed(False)
        if self.dry:
            inner = {name: _Value(kind) for name, kind in kinds.items()}
        else:
            ahead, back = scope.tree.nodes.new("GeometryNodeRepeatInput"), scope.tree.nodes.new("GeometryNodeRepeatOutput")
            ahead.pair_with_output(back)
            scope.made += 2
            ahead.inputs["Iterations"].default_value = turns
            for name, kind in kinds.items():
                back.repeat_items.new(self.ITEMS[kind], name)
            for name, kind in kinds.items():
                self._feed(scope, self._as(start[name], kind), ahead.inputs[name])
            inner = {name: _Value(kind, ahead.outputs[name], tree=scope.tree) for name, kind in kinds.items()}
        self.env.update(inner)
        if counter is None:
            ended = self._or(inner[stop], inner[ret]) if ret in kinds else inner[stop]
            runs = self._select(ended, self._fixed(False), self._truth(self._expr(node.test)))
        else:
            runs = self._fixed(True)
        self.env.update({name: self._fixed(False) for name in (stop, skip, ret) if name != ret or ret in kinds})
        if not self.dry:
            self._open()
        self._block(node.body, needed)
        if not self.dry:
            self._close()
        inner[stop] = self._fixed(True)  # a turn that does not run is one after its end
        after = {name: self._select(runs, self._as(self.env[name], kind), inner[name]) for name, kind in kinds.items()}
        if not self.dry:
            for name in kinds:
                self._feed(scope, after[name], back.inputs[name])
            after = {name: _Value(kind, back.outputs[name], tree=scope.tree) for name, kind in kinds.items()}
        self.env = outside
        self.env.update({name: value for name, value in after.items() if name != stop})
        if counter is not None:
            self.env[counter] = self._fixed(outside[counter].const + turns)
        self.depth -= 1

    def _reads(self, body: Sequence[ast.stmt], after: frozenset, broken: frozenset, next_turn: frozenset) -> frozenset:
        """The locals and outputs read from the head of *body* on before they are set, where
        *after* are read after it, *broken* after the loop it is in and *next_turn* at that
        loop's head. Kept in :attr:`read`: of a branch, what is read after it by any way
        out; of a loop, what is read at its head, which each turn hands on to the next."""

        def names(node: ast.AST) -> set:
            return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)}

        for node in reversed(body):
            if isinstance(node, (ast.AnnAssign, ast.Assign)):
                after = (after - self._assigned([node])) | names(node.value)
            elif isinstance(node, ast.If):
                self.read[id(node)] = after | broken | next_turn | self.ends
                after = self._reads(node.body, after, broken, next_turn) | self._reads(node.orelse, after, broken, next_turn) | names(node.test)
            elif isinstance(node, ast.While):
                head, known = after | names(node.test), None
                while head != known:
                    known, head = head, head | self._reads(node.body, head, after, head)
                self.read[id(node)] = after = head | self.ends
            elif isinstance(node, (ast.Break, ast.Continue, ast.Return)):
                after = {ast.Break: broken, ast.Continue: next_turn, ast.Return: self.ends}[type(node)]
        return frozenset(after)

    @classmethod
    def _assigned(cls, body: Sequence[ast.stmt]) -> set:
        """The locals and outputs (``O[k]``) *body* sets, at any depth."""
        names = set()
        for statement in body:
            for node in ast.walk(statement):
                if isinstance(node, ast.AnnAssign):
                    names.add(node.target.id)
                elif isinstance(node, ast.Assign):
                    target = node.targets[0]
                    names.add(f"O[{target.slice.value}]" if isinstance(target, ast.Subscript) else target.id)
        return names

    @staticmethod
    def _number(node: ast.AST) -> Optional[float]:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            return -node.operand.value
        return None

    def _turns(self, node: ast.While, body: Sequence[ast.stmt], index: int) -> Tuple[int, Optional[str]]:
        """``(how many times *node* turns at most, its counter)``, as its text states:
        ``i = c`` before it, ``while i < n`` (or ``<=``), and ``i = i + k`` on every path that
        goes on. The counter ``None`` but where it turns just so many times and nothing in it
        reads the count: a step of one of its own, and no way out of it before."""
        test = node.test
        if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.left, ast.Name) and isinstance(test.ops[0], (ast.Lt, ast.LtE))):
            raise ptk.RigRefusal(f"the loop 'while {ast.unparse(test)}' states no count of its turns")
        counter, bound, start = test.left.id, self._number(test.comparators[0]), None
        for before in reversed(body[:index]):
            if counter in self._assigned([before]):
                if isinstance(before, (ast.Assign, ast.AnnAssign)) and getattr(before.targets[0] if isinstance(before, ast.Assign) else before.target, "id", None) == counter:
                    start = self._number(before.value)
                break
        steps: set = set()

        def walk(statements: Sequence[ast.stmt], done: bool) -> Optional[bool]:
            for statement in statements:
                if isinstance(statement, (ast.Assign, ast.AnnAssign)) and counter in self._assigned([statement]):
                    value = statement.value
                    if not (isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add) and getattr(value.left, "id", None) == counter and isinstance(value.right, ast.Constant) and type(value.right.value) is int and value.right.value > 0):
                        raise ptk.RigRefusal(f"the loop on {counter} sets it other than by a step")
                    steps.add(value.right.value)
                    done = True
                elif isinstance(statement, ast.If):
                    ends = [walk(statement.body, done), walk(statement.orelse, done)]
                    if ends == [None, None]:
                        return None
                    done = all(end for end in ends if end is not None)
                elif isinstance(statement, ast.While) and counter in self._assigned(statement.body):
                    raise ptk.RigRefusal(f"a loop inside the loop on {counter} sets it")
                elif isinstance(statement, ast.Continue):
                    if not done:
                        raise ptk.RigRefusal(f"the loop on {counter} goes on without its step")
                    return None
                elif isinstance(statement, (ast.Break, ast.Return)):
                    return None
            return done

        if start is None or bound is None or walk(node.body, False) is False or not steps:
            raise ptk.RigRefusal(f"the loop 'while {ast.unparse(test)}' states no count of its turns")
        span, step = bound - start, min(steps)
        turns = max(0, math.ceil(span / step) if isinstance(test.ops[0], ast.Lt) else math.floor(span / step) + 1)
        reads = [part for part in ast.walk(ast.Module(list(node.body), [])) if isinstance(part, ast.Name) and part.id == counter]
        plain = len(reads) == 2 and any(counter in self._assigned([part]) for part in node.body if isinstance(part, ast.Assign)) and step == 1 and not self._jumps(ast.Module(list(node.body), []))
        return turns, counter if plain and self.env.get(counter) is not None and self.env[counter].fixed else None

    def _points(self, outputs: Sequence[int]) -> None:
        """A point per three outputs, their values the ``x``, ``y`` and ``z`` of the vector
        attribute ``O``."""
        scope, tree = self.top, self.top.tree
        count = max(1, -(-len(outputs) // 3))
        points = tree.nodes.new("GeometryNodePoints")
        points.inputs["Count"].default_value = count
        points.inputs["Radius"].default_value = 0.0
        index = tree.nodes.new("GeometryNodeInputIndex").outputs[0]
        vector = tree.nodes.new("ShaderNodeCombineXYZ")
        for axis in range(3):
            switch = tree.nodes.new("GeometryNodeIndexSwitch")
            switch.data_type = "FLOAT"
            while len(switch.index_switch_items) < count:
                switch.index_switch_items.new()
            tree.links.new(index, switch.inputs["Index"])
            for point in range(count):
                place = 3 * point + axis
                value = self.env.get(f"O[{outputs[place]}]") if place < len(outputs) else None
                self._feed(scope, value or self._fixed(0.0), switch.inputs[f"Item_{point}"])
            tree.links.new(switch.outputs[0], vector.inputs[axis])
        store = tree.nodes.new("GeometryNodeStoreNamedAttribute")
        store.data_type, store.domain = "FLOAT_VECTOR", "POINT"
        store.inputs["Name"].default_value = "O"
        mesh = tree.nodes.new("GeometryNodePointsToVertices")
        tree.links.new(points.outputs[0], mesh.inputs["Points"])
        tree.links.new(mesh.outputs[0], store.inputs["Geometry"])
        tree.links.new(vector.outputs[0], next(s for s in store.inputs if s.enabled and s.name == "Value"))
        tree.links.new(store.outputs["Geometry"], scope.leave.inputs[0])

    @staticmethod
    def _jumps(node: ast.AST) -> bool:
        """Whether *node* holds a ``return``, or a ``break``/``continue`` of the loop it is in."""
        if isinstance(node, (ast.Break, ast.Continue, ast.Return)):
            return True
        if isinstance(node, ast.While):
            return any(isinstance(part, ast.Return) for part in ast.walk(node))
        return any(_ProgramTree._jumps(part) for part in ast.iter_child_nodes(node) if isinstance(part, ast.stmt))


class _ProgramWord(NodeGroup):
    """A defined word of the form (``ptk.RigProgram.DEFINED``) on operands of *types*, as one
    node group that every program of a file shares: its inputs the word's own, its nodes its
    definition's."""

    WIRING = _Scope

    @classmethod
    @functools.lru_cache(maxsize=None)
    def of(cls, word: str, types: Tuple[str, ...]) -> "_ProgramWord":
        return cls(word, types)

    def __init__(self, word: str, types: Tuple[str, ...]):
        self.word, self.types, self._size = word, types, 0
        params, _said = ptk.RigProgram.DEFINED[word]
        gives = [("Value", _ProgramTree.INTERFACE[self.kind(word, types)])]
        super().__init__(word, [(name, _ProgramTree.INTERFACE[kind], None) for name, kind in zip(params, types)], self._state, mesh=False, gives=gives)

    @classmethod
    def like(cls, tree: Any) -> Iterator["_ProgramWord"]:
        """The words *tree* may be, by the operands it takes (:meth:`is_one` says which it is)."""
        kinds = {socket: kind for kind, socket in _ProgramTree.INTERFACE.items()}
        face = cls._face(tree)[:-1]
        types = tuple(kinds.get(socket, "") for _name, socket in face)
        for word, (params, _said) in ptk.RigProgram.DEFINED.items():
            if tuple(name for name, _socket in face) == tuple(params) and cls.kind(word, types) is not None:
                yield cls.of(word, types)

    @staticmethod
    def kind(word: str, types: Sequence[str]) -> Optional[str]:
        """What *word* gives on *types*; ``None`` where it takes no such operands."""
        return _ProgramNodes.typed(f"{word}({', '.join(_ProgramNodes.HOLES[: len(types)])})", types)

    def _state(self, scope: _Scope) -> None:
        self._size = _ProgramTree().word(self.word, self.types, scope)

    @property
    def size(self) -> int:
        """How many nodes its definition is."""
        self._as_made()
        return self._size


class _RigGraphProgramsInternal(_RigGraphNetworksInternal):
    """The builder's half of a ``channel/program`` record: the program's tree on a host
    object, read by the rest of the rig through an empty per output.

    The host is a mesh object named as the program, its Geometry Nodes modifier the
    binding group: the program's group (:class:`_ProgramTree`) with each input fed, a
    plug's by a driver on the modifier's input (a simple expression), a ``place``
    measure's computed in the group from the two objects' world transforms, which
    drivers read.
    Each output ``O[k]`` is an empty under the host that a Geometry Attribute
    constraint stands at the output's vertex; a driver reading ``<program>.O[k]``
    reads that empty's X.
    """

    #: The output of *Decompose Matrix* that gives each kind of a place's numbers, and what
    #: makes numbers of a turn. A quaternion is the one of the two that Maya's own angles make.
    PLACE_PARTS = {"t": ("Translation", None), "s": ("Scale", None), "h": ("Shear", None), "q": ("Rotation", "FunctionNodeRotationToQuaternion")}

    def _networks_reset(self, rig: Any) -> None:
        super()._networks_reset(rig)
        #: ``"<program id>.O[k]" -> (empty, its axis)``: where a driver reads each output.
        self._program_outs: Dict[str, Tuple[Any, str]] = {}

    def _build_program(self, record: Any, params: Dict[str, Any]) -> None:
        import bpy

        program_id = self._split(str(record.target))[0]
        text = self._rested_turns(params["program"], program_id)
        name, tables = self._rig.leaf(program_id), params.get("tables") or ()
        before = set(bpy.data.node_groups)
        try:
            solver = _ProgramTree(self._shared_group).build(text, f"{name}.solve", tables)
            binding = bpy.data.node_groups.new(name, "GeometryNodeTree")
        finally:  # each group made, a build that raised included, goes with the record
            for group in set(bpy.data.node_groups) - before:
                self._share(group, "node_group")
        binding.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        entry, leave = binding.nodes.new("NodeGroupInput"), binding.nodes.new("NodeGroupOutput")
        call = binding.nodes.new("GeometryNodeGroup")
        call.node_tree = solver
        binding.links.new(call.outputs[0], leave.inputs[0])
        host = self._host(name)
        if NodeGroup.MESH[0] in call.inputs:  # the program's tables, which its tree reads off its mesh
            _ProgramTable.hold(host.data, tables)
            binding.interface.new_socket(NodeGroup.MESH[0], in_out="INPUT", socket_type=NodeGroup.MESH[1])
            binding.links.new(entry.outputs[0], call.inputs[NodeGroup.MESH[0]])
        modifier = host.modifiers.new(name, "NODES")
        driven, worlds = [], []
        self._places, self._worlds = {}, {}
        for source in record.sources:
            k = int(source["role"][1:])
            socket = next(s for s in call.inputs if s.name == f"I{k}")
            if source.get("measure") == "place" and source["part"][0] in self.PLACE_PARTS and not (source.get("pick") or source.get("keyed")):
                binding.links.new(self._place(binding, source, host, entry, worlds), socket)
            else:
                item = binding.interface.new_socket(f"I{k}", in_out="INPUT", socket_type="NodeSocketFloat")
                binding.links.new(next(s for s in entry.outputs if s.identifier == item.identifier), socket)
                driven.append((item.identifier, source))
        DECOMPOSE_MATRIX.arrange(binding)
        modifier.node_group = binding
        inputs = NodeInputs(modifier)
        for identifier, source in driven:
            sources = [source, {"role": "keys", "keys": source["keyed"]}] if source.get("keyed") else [source]
            self._scalar_driver(host, inputs.path(identifier), None, f"keyed(keys, {source['role']})" if len(sources) > 1 else source["role"], sources)
        self._drive_worlds(host, modifier, worlds)
        outputs = ptk.RigProgram.outputs(text)
        for point in range(0, len(outputs), 3):
            held_outs = outputs[point : point + 3]
            span = f"O{held_outs[0]}" + (f"-{held_outs[-1]}" if len(held_outs) > 1 else "")
            carrier = self._helper(f"{name}.{span}", parent=host)
            held = carrier.constraints.new("GEOMETRY_ATTRIBUTE")
            held.target, held.attribute_name, held.domain, held.data_type = host, "O", "POINT", "VECTOR"
            held.sample_index, held.mix_rot, held.mix_scl = point // 3, False, False
            for axis, k in enumerate(held_outs):
                self._program_outs[f"{program_id}.O[{k}]"] = (carrier, "LOC_" + "XYZ"[axis])

    def _rested_turns(self, text: str, program_id: str) -> str:
        """*text*, the program of *program_id*, with each joint turn it writes whole
        (``rotate.x/y/z``, each output straight onto its channel) told from where the
        joint's bone rests (``ptk.RigProgram.turned``): a joint's channels count from its
        orient, and its bone rests where it was bound, turned by what its rotate held then
        (``rest.rotate``: a HumanIK finger straight on its 2 degree orient), so a turn
        written channel by channel would land that rest twice. A joint bound at no turn is
        left as written."""
        by_joint: Dict[str, Dict[str, int]] = {}
        for record in self._rig.records:
            sources = list(record.sources or ())
            if record.op != "linear" or len(sources) != 1 or dict(record.params or {}) not in ({}, {"scale": 1.0, "offset": 0.0}):
                continue
            held, out = self._split(str(sources[0].get("plug") or ""))
            node_id, channel = self._split(str(record.target))
            if held == program_id and out.startswith("O[") and channel in ("rotate.x", "rotate.y", "rotate.z"):
                by_joint.setdefault(node_id, {})[channel[-1]] = int(out[2:-1])
        turns = []
        for node_id, outputs in by_joint.items():
            rest = getattr(self._rig.node(node_id), "rest", None) or {}
            if len(outputs) != 3 or self._bone(node_id) is None or not any(abs(float(a)) > 1e-9 for a in rest.get("rotate") or ()):
                continue
            order = ptk.RigProgramWriter.ORDERS.index(str(rest.get("rotate_order") or "xyz").lower())
            bound = ptk.MaMatrix.rotation([math.radians(float(a)) for a in rest["rotate"]], order)
            turns.append(((outputs["x"], outputs["y"], outputs["z"]), order, ptk.MaMatrix.inverse(bound)))
        return ptk.RigProgram.turned(text, turns)

    def _place(self, tree: Any, source: Dict[str, Any], host: Any, entry: Any, driven: List[Any]) -> Any:
        """The socket of *tree* giving a ``place`` measure: where ``id`` stands in the
        frame of ``space``, else in the source's world, its part. Each object's world
        transform enters by drivers (an Object Info would make the solver wait on an
        armature's whole pose)."""
        kind, axis = source["part"][0], source["part"][1]
        if kind not in self.PLACE_PARTS:
            raise ptk.RigRefusal(f"a place's {source['part']!r} is not built yet")
        table, (output, converter) = DECOMPOSE_MATRIX, self.PLACE_PARTS[kind]
        key = (source["id"], source.get("space"), tuple(source.get("frame") or ()), tuple(source.get("within") or ()))
        if key not in self._places:
            product = tree.nodes.new("FunctionNodeMatrixMultiply")
            tree.links.new(self._frame_socket(tree, key[1], entry, driven, key[2]), product.inputs[0])
            tree.links.new(self._node_world(tree, key[0], entry, driven, self._stated_matrix(key[3])), product.inputs[1])
            self._places[key] = product
        if (key, table) not in self._places:
            if table not in self._places:  # asked once a program: it is known by all it computes
                self._places[table] = self._shared_group(table)
            parts = tree.nodes.new("GeometryNodeGroup")
            parts.node_tree = self._places[table]
            tree.links.new(self._places[key].outputs[0], parts.inputs[0])
            self._places[key, table] = parts
        if (key, kind) not in self._places:
            numbers = tree.nodes.new(converter or "ShaderNodeSeparateXYZ")
            tree.links.new(self._places[key, table].outputs[output], numbers.inputs[0])
            self._places[key, kind] = numbers
        return self._places[key, kind].outputs[axis.upper()]

    def _frame_socket(self, tree: Any, space: Optional[str], entry: Any, driven: List[Any], frame: Sequence[float] = ()) -> Any:
        """A matrix socket of *tree* taking Blender's world into the frame a place is
        measured in: the inverse of node *space*'s world, else of the import's frame
        (Blender's world is ``G`` times the source's, :meth:`_g`), then the *frame* its
        source reads that in (16 numbers, the source's rows), a constant. The
        import's is undone by its parts, a size and a swap of axes, so the constant holds
        no inversion's error and a reader states it as it is."""
        if space is None:
            from mathutils import Matrix

            held = Matrix.Scale(1.0 / self._g_scale(), 4) @ self._g_turn().transposed()
            if frame:
                held = Matrix([frame[0:4], frame[4:8], frame[8:12], frame[12:16]]).transposed() @ held
            constant = tree.nodes.new("FunctionNodeCombineMatrix")
            for index, value in enumerate(v for column in held.col for v in column):
                constant.inputs[index].default_value = value  # column by column, as its inputs run
            return constant.outputs[0]
        invert = tree.nodes.new("FunctionNodeInvertMatrix")
        beside = self._stated_matrix(frame)
        tree.links.new(self._node_world(tree, space, entry, driven, None if beside is None else beside.inverted()), invert.inputs["Matrix"])
        return invert.outputs["Matrix"]

    def _node_world(self, tree: Any, node_id: str, entry: Any, driven: List[Any], within: Any = None) -> Any:
        """:meth:`_world_socket` on the node's own axes: a bone the import pointed another
        way than its joint (``_frame_of``) turned back onto them, as a matrix tree reads it,
        then after the constant *within* them."""
        world, frame = self._world_socket(tree, node_id, entry, driven), self._frame_of(node_id)
        frame = within if frame is None else frame if within is None else frame @ within
        if frame is None or self._none(frame):
            return world
        constant = tree.nodes.new("FunctionNodeCombineMatrix")
        for index, value in enumerate(v for column in frame.col for v in column):
            constant.inputs[index].default_value = value  # column by column, as its inputs run
        product = tree.nodes.new("FunctionNodeMatrixMultiply")
        tree.links.new(world, product.inputs[0])
        tree.links.new(constant.outputs[0], product.inputs[1])
        return product.outputs[0]

    def _world_socket(self, tree: Any, node_id: str, entry: Any, driven: List[Any]) -> Any:
        """A matrix socket of *tree*: the world transform of the object or bone
        *node_id* names, or of the empty a derived node's world is carried by; a bone's off
        an empty that rides it (:meth:`_riding`), since a driver's path to a number of a
        bone's matrix keeps its old name when a person renames the bone, where a parent is
        followed; an object's that carries a shear, that after its own (``Carried``)."""
        from mathutils import Matrix

        obj = self._derived.get(node_id) or self._whole(self._own_object(node_id))
        if obj is None and self._bone(node_id) is not None:
            obj = self._riding(*self._bone(node_id), Matrix.Identity(4))
        if obj is None:
            raise ptk.RigRefusal(f"a place of {node_id!r} needs an object or a bone")
        world = self._held_matrix(tree, obj, False, entry, driven)
        if Carried.values(obj) is None:
            return world
        product = tree.nodes.new("FunctionNodeMatrixMultiply")
        tree.links.new(world, product.inputs[0])
        tree.links.new(self._held_matrix(tree, obj, True, entry, driven), product.inputs[1])
        return product.outputs[0]

    def _held_matrix(self, tree: Any, obj: Any, sheared: bool, entry: Any, driven: List[Any]) -> Any:
        """A matrix socket of *tree*: where *obj* stands, the twelve numbers Blender holds
        it by group inputs that drivers read off it: whole, so a shear is in it too (a
        place, a turn and a size hold none). *sheared*: the shear *obj* carries, its three
        numbers so."""
        key = (obj.name_full, sheared)
        if key not in self._worlds:
            node = tree.nodes.new("FunctionNodeCombineMatrix")
            if sheared:
                cells = [((column - 1) * 4 + row - 1, f"shear.{name}", lambda fc, name=name: Carried.drive(fc, obj, name)) for name, (column, row) in Carried.CELLS.items()]
            else:
                cells = []
                for column, own in enumerate(("mx", "my", "mz", "t")):
                    for row, axis in enumerate("xyz"):
                        path = self._number_path(own + axis)
                        cells.append((column * 4 + row, own + axis, lambda fc, path=path: RigUtils.add_prop_var(fc, "v", obj, path)))
            for at, said, drive in cells:
                item = tree.interface.new_socket(f"{obj.name}.{said}", in_out="INPUT", socket_type="NodeSocketFloat")
                tree.links.new(next(s for s in entry.outputs if s.identifier == item.identifier), node.inputs[at])
                driven.append((item.identifier, drive))
            self._worlds[key] = node.outputs[0]
        return self._worlds[key]

    def _drive_worlds(self, host: Any, modifier: Any, worlds: List[Any]) -> None:
        """Drive each input :meth:`_held_matrix` gave *modifier*'s tree: one number of an
        object's matrix read as it is, or of a shear."""
        inputs = NodeInputs(modifier)
        for identifier, drive in worlds:
            fc = RigUtils._driver_add(host, inputs.path(identifier), None)
            self._drivers.append(host)
            self._track("driver", host, fc)
            fc.driver.type, fc.driver.expression = "SCRIPTED", "v"
            drive(fc)

    def _bind_var(self, fc: Any, name: str, source: Dict[str, Any]) -> Dict[str, str]:
        """A program's output is read as one axis of the empty holding it, three to an
        empty; any other source as before."""
        held = self._program_outs.get(source.get("plug") or "")
        if held is None:
            return super()._bind_var(fc, name, source)
        RigUtils.add_transform_var(fc, name, held[0], held[1], "WORLD_SPACE")
        return {}
