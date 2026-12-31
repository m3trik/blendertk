# !/usr/bin/python
# coding=utf-8
"""The Geometry Nodes groups that stand for what Blender has no modifier, constraint or node
for: a formula of Maya's, worked out live with no Python, its inputs named as Maya names them.

One is made once in a file, by a formula (:class:`NodeGroup`, fed by :class:`Wiring`) or from
rows of data (:class:`NodeTable`), and known again by what it computes, never by its name.
What a modifier gives one is read and set through :class:`NodeInputs` alone.

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Mapping
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union


class Wiring:
    """Makes the nodes of one group's tree, a formula at a time: what a node is fed is a
    number, a vector, or another node's output."""

    def __init__(self, tree: Any):
        self.tree = tree
        self.given = tree.nodes.new("NodeGroupInput").outputs

    def node(self, kind: str, *feeds: Any, out: int = 0, **settings: Any) -> Any:
        """A node of *kind*, *settings* set and its open inputs fed in order (``None``: as it
        comes): its output *out*."""
        made = self.tree.nodes.new(kind)
        for name, value in settings.items():
            setattr(made, name, value)
        self.feed(made, *feeds)
        return [s for s in made.outputs if s.enabled][out]

    def feed(self, made: Any, *feeds: Any, **named: Any) -> None:
        """Feed the open inputs of the node *made* in order, then those *named*; a menu's own blank
        one is none. What is added to a node by hand is fed by its name: where it stands among
        the node's own inputs is not the same in every Blender."""
        opened = [s for s in made.inputs if s.enabled and s.type != "CUSTOM"]
        for socket, feed in (*zip(opened, feeds), *((made.inputs[name], feed) for name, feed in named.items())):
            if feed is None:
                continue
            if hasattr(feed, "node"):
                self.tree.links.new(feed, socket)
            elif socket.type == "VECTOR" and not hasattr(feed, "__len__"):
                socket.default_value = (feed,) * 3
            else:
                socket.default_value = feed

    def one(self, op: str, *feeds: Any) -> Any:
        """One sum of numbers (a Math node)."""
        return self.node("ShaderNodeMath", *feeds, operation=op)

    def each(self, op: str, *feeds: Any) -> Any:
        """One sum of vectors, part by part."""
        return self.node("ShaderNodeVectorMath", *feeds, operation=op)

    def three(self, *feeds: Any) -> Any:
        return self.node("ShaderNodeCombineXYZ", *feeds)

    def parts(self, vector: Any) -> List[Any]:
        made = self.tree.nodes.new("ShaderNodeSeparateXYZ")
        self.tree.links.new(vector, made.inputs[0])
        return list(made.outputs)

    def where(self, test: Any, then: Any, other: Any) -> Any:
        """*then* where *test* is 1, *other* where it is 0."""
        return self.node("GeometryNodeSwitch", test, other, then, input_type="FLOAT")

    def total(self, *feeds: Any) -> Any:
        """All of *feeds* added."""
        held = feeds[0]
        for feed in feeds[1:]:
            held = self.one("ADD", held, feed)
        return held

    def times(self, *feeds: Any) -> Any:
        """All of *feeds* multiplied."""
        held = feeds[0]
        for feed in feeds[1:]:
            held = self.one("MULTIPLY", held, feed)
        return held

    def repeat(self, turns: Any, **held: Tuple[str, Any]) -> Tuple[Any, Any]:
        """The two nodes of a zone worked through *turns* times: what each of *held*, ``{name: (its
        kind, what it is first)}``, is in a turn, an output of the one, it hands on by an input of
        the other, whose outputs are the last turn's."""
        start, stop = self.tree.nodes.new("GeometryNodeRepeatInput"), self.tree.nodes.new("GeometryNodeRepeatOutput")
        start.pair_with_output(stop)
        stop.repeat_items.clear()
        for name, (kind, _first) in held.items():
            stop.repeat_items.new(kind, name)
        self.feed(start, turns, **{name: first for name, (_kind, first) in held.items()})
        return start, stop

    def placed(self, name: str) -> Any:
        """The object given as the input *name*, as the mesh sees it: its node."""
        made = self.tree.nodes.new("GeometryNodeObjectInfo")
        made.transform_space = "RELATIVE"
        self.tree.links.new(self.given[name], made.inputs["Object"])
        return made

    def move(self, position: Any, bent: Any, share: Any) -> None:
        """Give the mesh on, each point moved *share* of the way from *position* to *bent*."""
        self.put(self.each("MULTIPLY", self.each("SUBTRACT", bent, position), self.three(share, share, share)), "Offset")

    def put(self, points: Any, into: str = "Position") -> None:
        """Give the mesh on, each point set to its own of *points* (moved by it, *into*
        ``"Offset"``)."""
        place = self.tree.nodes.new("GeometryNodeSetPosition")
        self.tree.links.new(self.given["Geometry"], place.inputs["Geometry"])
        self.tree.links.new(points, place.inputs[into])
        self.give(place.outputs[0])

    def stand(self, frame: Any, named: str, **more: Any) -> None:
        """Give one point, whose attribute *named* holds the *frame*, and each of *more*, a matrix or
        a vector, the one of its name: of no size, for Blender draws one of any as a ball."""
        point = self.node("GeometryNodePoints", 1, None, 0.0)
        for name, held in {named: frame, **more}.items():
            point = self.node("GeometryNodeStoreNamedAttribute", point, None, name, held, data_type="FLOAT_VECTOR" if held.type == "VECTOR" else "FLOAT4X4", domain="POINT")
        self.give(point)

    def part(self, group: "NodeGroup", *feeds: Any) -> List[Any]:
        """The outputs of a node of *group*, its inputs fed in order. A long formula is made of a
        few: Blender works a tree out anew at each thing it is told of it, so one of 500 nodes
        takes a minute to make where five of 100 take seconds."""
        made = self.tree.nodes.new("GeometryNodeGroup")
        made.node_tree = group.tree()
        self.feed(made, *feeds)
        return list(made.outputs)

    def give(self, *feeds: Any) -> None:
        """Give *feeds* on, an output of the group each, in order."""
        out = self.tree.nodes.new("NodeGroupOutput")
        for feed, socket in zip(feeds, out.inputs):
            self.tree.links.new(feed, socket)


class NodeInputs(Mapping):
    """What a Geometry Nodes *modifier* gives the inputs of its group: each read and set by the
    input's name or by its key (``Socket_2``), and listed by its key. An input that holds no
    value (the mesh, a matrix) is none of them; a modifier with no group has none.

    Blender 5.2 made these properties of a type of its own (``modifier.properties.inputs``),
    where before each was a custom property of the modifier, and moved their data paths along:
    nothing else in the package spells either.
    """

    def __init__(self, modifier: Any):
        self.modifier = modifier
        self._typed = getattr(getattr(modifier, "properties", None), "inputs", None)
        sockets = NodeGroup.sockets(modifier.node_group) if modifier.node_group is not None else {}
        held = [key for key in sockets.values() if self._holds(key)]
        self._keys = {**{key: key for key in held}, **{name: key for name, key in sockets.items() if key in held}}

    def _holds(self, key: str) -> bool:
        """Whether the input *key* holds a value."""
        return key in self.modifier.keys() if self._typed is None else hasattr(getattr(self._typed, key, None), "value")

    def __iter__(self) -> Iterator[str]:
        return iter(dict.fromkeys(self._keys.values()))

    def __len__(self) -> int:
        return len(set(self._keys.values()))

    def __getitem__(self, name: str) -> Any:
        key = self._keys[name]
        return self.modifier[key] if self._typed is None else getattr(self._typed, key).value

    def __setitem__(self, name: str, value: Any) -> None:
        key = self._keys[name]
        if self._typed is None:
            self.modifier[key] = value
        else:
            getattr(self._typed, key).value = value
        self.modifier.id_data.update_tag()  # neither a custom property nor 5.2's own tells of its change

    def path(self, name: str) -> str:
        """The data path of the input *name* on the object, for a key or a driver."""
        key = self._keys[name]
        return self.modifier.path_from_id() + (f'["{key}"]' if self._typed is None else f".properties.inputs.{key}.value")

    def attribute(self, name: str) -> str:
        """The attribute the input *name* takes each point's own of; empty where it is one for all."""
        key = self._keys[name]
        if self._typed is None:
            return str(self.modifier.get(f"{key}_attribute_name", "")) if self.modifier.get(f"{key}_use_attribute") else ""
        held = getattr(self._typed, key)
        return held.attribute_name if getattr(held, "type", "") == "ATTRIBUTE" else ""

    def take(self, name: str, attribute: str) -> None:
        """Have the input *name* be each point's own of *attribute*."""
        key = self._keys[name]
        if self._typed is None:
            self.modifier[f"{key}_use_attribute"], self.modifier[f"{key}_attribute_name"] = True, attribute
        else:
            held = getattr(self._typed, key)
            held.type, held.attribute_name = "ATTRIBUTE", attribute
        self.modifier.id_data.update_tag()


class NodeGroup:
    """One node group, which everything that uses it shares.

    Parameters:
        name: What a new one is called.
        inputs: Its inputs: ``(name, socket type, default)``, then a socket's own settings
            where it has any (``{"subtype": "ANGLE"}``); or what gives them, first asked when
            the group is.
        wire: Wires its formula, to its outputs too (:meth:`Wiring.give`).
        mesh: Whether it is given the mesh that wears it, ahead of *inputs*.
        gives: Its outputs: ``(name, socket type)``.
    """

    MESH = ("Geometry", "NodeSocketGeometry", None)
    #: What wires its formula.
    WIRING = Wiring

    def __init__(
        self,
        name: str,
        inputs: Union[Sequence[Tuple], Callable[[], Sequence[Tuple]]],
        wire: Callable[[Any], None],
        mesh: bool = True,
        gives: Sequence[Tuple[str, str]] = (MESH[:2],),
    ):
        self.name, self._inputs, self._wire, self._mesh, self.gives = name, inputs, wire, mesh, tuple(gives)
        self._computes = ""  # :meth:`said` of it, once asked

    @property
    def inputs(self) -> Tuple[Tuple, ...]:
        """Its inputs, the mesh among them."""
        if callable(self._inputs):
            self._inputs = tuple(self._inputs())
        return (*((self.MESH,) if self._mesh else ()), *self._inputs)

    # -- made and known ---------------------------------------------------------------

    def tree(self) -> Any:
        """The group: the file's own, or a new one."""
        import bpy

        held = next((tree for tree in bpy.data.node_groups if self.is_one(tree)), None)
        if held is None:
            held = self._made()
            self._computes = self._computes or self.said(held)  # or it is made once more to be known
        return held

    def _made(self) -> Any:
        import bpy

        tree = bpy.data.node_groups.new(self.name, "GeometryNodeTree")
        items = []
        for name, kind, _unset, *more in self.inputs:
            items.append(tree.interface.new_socket(name, in_out="INPUT", socket_type=kind))
            for setting, value in dict(*more).items():
                setattr(items[-1], setting, value)
        for name, kind in self.gives:
            tree.interface.new_socket(name, in_out="OUTPUT", socket_type=kind)
        self._wire(self.WIRING(tree))
        for item, (_name, _kind, unset, *_more) in zip(items, self.inputs):  # a menu takes one of its items once it is wired
            if unset is not None:
                item.default_value = unset
        self.arrange(tree)
        return tree

    def is_one(self, tree: Optional[Any]) -> bool:
        """Whether *tree* is this group: it takes and gives the same, and computes the same.
        One a person rewired, muted a node of or set a number in is their own."""
        if tree is None or tree.bl_idname != "GeometryNodeTree" or self._face(tree) != [(name, kind) for name, kind, *_more in (*self.inputs, *self.gives)]:
            return False
        return self.said(tree) == self._as_made()

    def _as_made(self) -> str:
        """What the group computes; asking leaves none in the file."""
        import bpy

        if not self._computes:
            had = {held.name_full for held in bpy.data.node_groups}
            self._computes = self.said(self._made())
            for held in [held for held in bpy.data.node_groups if held.name_full not in had]:
                bpy.data.node_groups.remove(held)
        return self._computes

    @staticmethod
    def _face(tree: Any) -> List[Tuple[str, str]]:
        """What *tree* takes, then what it gives."""
        items = [item for item in tree.interface.items_tree if item.item_type == "SOCKET"]
        return [(item.name, item.socket_type) for way in ("INPUT", "OUTPUT") for item in items if item.in_out == way]

    #: What each group was read to compute, by its number in the session, while none is changed.
    _READ: Optional[Dict[int, str]] = None

    @classmethod
    @contextlib.contextmanager
    def unchanged(cls) -> Iterator[None]:
        """For as long as nothing changes a group, as while a scene is only read: what one
        computes is read once, however often it is asked."""
        had = NodeGroup._READ
        NodeGroup._READ = {} if had is None else had
        try:
            yield
        finally:
            NodeGroup._READ = had

    @classmethod
    def said(cls, tree: Any) -> str:
        """What *tree* computes, in one word: each node that leads to what it gives, by its
        kind, its settings, the numbers of its open inputs and what feeds the others, and whether
        any of it plays; where links go round, that they do. Where a node lies, its name, its color
        and its place among the others are no part of it."""
        with cls.unchanged():
            read = NodeGroup._READ
            if tree.session_uid not in read:
                read[tree.session_uid] = cls._said(tree)
            return read[tree.session_uid]

    @classmethod
    def _said(cls, tree: Any) -> str:
        """:meth:`said` of *tree*, read from its nodes."""
        import bpy

        ends = {node.paired_output.name: node.name for node in tree.nodes if getattr(node, "paired_output", None)}  # a zone's two
        links: Dict[Tuple[str, str], List[Any]] = {}  # read once: a socket's own ``links`` walks the whole tree's
        for link in tree.links:
            links.setdefault((link.to_node.name, link.to_socket.identifier), []).append((link.from_node.name, link.from_socket.name, link.is_muted))

        def told(value: Any) -> Any:
            if isinstance(value, bpy.types.NodeTree):
                return cls.said(value)
            if isinstance(value, float):
                return f"{value + 0.0:.6g}"
            if isinstance(value, (set, frozenset)):
                return sorted(value)
            return [told(part) for part in value] if hasattr(value, "__len__") and not isinstance(value, str) else getattr(value, "name", value)

        def word(node: Any, takes: Sequence[Tuple[Any, List[Tuple]]]) -> str:
            fed = [(socket.name, [(known.get(name, "round"), *rest) for name, *rest in given] or told(getattr(socket, "default_value", None))) for socket, given in takes]
            settings = [(name, told(getattr(node, name))) for name in cls._settings_of(node)]
            return hashlib.sha1(repr((node.bl_idname, settings, fed, known.get(ends.get(node.name, "")))).encode("utf-8")).hexdigest()

        played = tree.animation_data
        plays = ["plays"] if played is not None and (played.action or played.drivers or played.nla_tracks) else []
        known: Dict[str, str] = {node.name: "given" for node in tree.nodes if node.bl_idname == "NodeGroupInput"}
        leaves = [node.name for node in tree.nodes if node.bl_idname == "NodeGroupOutput"]
        waiting, begun = list(leaves), set()
        while waiting:  # each after all that feed it
            node = tree.nodes[waiting[-1]]
            begun.add(node.name)
            takes = [(socket, links.get((node.name, socket.identifier), [])) for socket in node.inputs if socket.enabled and socket.type != "CUSTOM"]
            feeds = [*(name for _socket, given in takes for name, *_rest in given), *filter(None, (ends.get(node.name),))]
            left = [name for name in dict.fromkeys(feeds) if name not in known and name not in begun]
            if not left:  # one begun and not known waits for this one: the links go round
                known[node.name] = word(node, takes)
                waiting.pop()
            waiting += left
        return " ".join(sorted(known[name] for name in leaves) + plays)

    _SETTINGS: Dict[str, Tuple[str, ...]] = {}

    @classmethod
    def _settings_of(cls, node: Any) -> Tuple[str, ...]:
        """The settings of *node*'s kind that say what it computes: those any node has are its
        looks, but for *mute*."""
        import bpy

        if node.bl_idname not in cls._SETTINGS:
            looks = {prop.identifier for prop in bpy.types.Node.bl_rna.properties} - {"mute"}
            cls._SETTINGS[node.bl_idname] = tuple(prop.identifier for prop in node.bl_rna.properties if prop.identifier not in looks and not prop.is_readonly and prop.type != "COLLECTION")
        return cls._SETTINGS[node.bl_idname]

    # -- used -------------------------------------------------------------------------

    @classmethod
    def groups(cls, tree: Any) -> Iterator[Any]:
        """*tree*, and each group its nodes are of."""
        yield tree
        for node in tree.nodes:
            if node.bl_idname == "GeometryNodeGroup" and node.node_tree is not None:
                yield from cls.groups(node.node_tree)

    @classmethod
    def surfaces(cls, modifier: Any) -> Iterator[Any]:
        """The objects whose mesh the group *modifier* wears reads, of all it is given or names:
        of any other it takes no more than the place."""

        def read(tree: Any, given: Dict[str, Any]) -> Iterator[Any]:
            def of(socket: Any) -> Any:
                link = next(iter(socket.links), None)
                return given.get(link.from_socket.identifier) if link is not None and link.from_node.bl_idname == "NodeGroupInput" else getattr(socket, "default_value", None)

            for node in tree.nodes:
                if node.bl_idname == "GeometryNodeObjectInfo" and node.outputs["Geometry"].is_linked:
                    yield of(node.inputs["Object"])
                elif node.bl_idname == "GeometryNodeGroup" and node.node_tree is not None:
                    yield from read(node.node_tree, {socket.identifier: of(socket) for socket in node.inputs if socket.type == "OBJECT"})

        if modifier.type == "NODES" and modifier.node_group is not None:
            yield from (held for held in read(modifier.node_group, dict(NodeInputs(modifier))) if held is not None)

    @classmethod
    def stores(cls, modifier: Any, name: str) -> bool:
        """Whether *modifier* gives its mesh the attribute *name*: its group, or one in that, stores it."""
        trees = cls.groups(modifier.node_group) if modifier.type == "NODES" and modifier.node_group is not None else ()
        return any(node.bl_idname == "GeometryNodeStoreNamedAttribute" and node.inputs["Name"].default_value == name for tree in trees for node in tree.nodes)

    #: What shows a modifier: its eye in the view, and that in a render.
    EYES = ("show_viewport", "show_render")

    @classmethod
    def _eyes_driven(cls, modifier: Any) -> Dict[str, bool]:
        """``{the path of an eye of *modifier* that is driven: whether what plays drives it}``."""
        from blendertk.core_utils._core_utils import CoreUtils

        paths, anim = {f"{modifier.path_from_id()}.{eye}" for eye in cls.EYES}, modifier.id_data.animation_data
        return {fc.data_path: CoreUtils.driver_plays(fc) for fc in (anim.drivers if anim else ()) if fc.data_path in paths and not fc.mute}

    @classmethod
    def works(cls, modifier: Any) -> Optional[bool]:
        """Whether *modifier* is at work, by its eyes in the view and in a render: ``None`` where it
        is in one of them alone, or as the scene plays some of the time (:meth:`half_seen`)."""
        import bpy

        from blendertk.core_utils._core_utils import CoreUtils

        scene, says, driven = bpy.context.scene, set(), cls._eyes_driven(modifier)
        if any(driven.values()):
            return None
        keys = {fc.data_path: fc for fc in CoreUtils.animating_fcurves(modifier.id_data) if not fc.mute and fc.data_path not in driven}
        for eye in cls.EYES:
            keyed = keys.get(f"{modifier.path_from_id()}.{eye}")
            says.update([getattr(modifier, eye)] if keyed is None else (keyed.evaluate(frame) >= 1.0 for frame in range(scene.frame_start, scene.frame_end + 1)))
        return says.pop() if len(says) == 1 else None

    @classmethod
    def half_seen(cls, modifier: Any) -> str:
        """What a person is told of *modifier* where it is at work some of the time (:meth:`works`),
        which Maya has no switch for: how that is. Empty of any other."""
        if cls.works(modifier) is not None:
            return ""
        how = "is shown or hidden by a driver" if any(cls._eyes_driven(modifier).values()) else "is hidden in the view or in a render alone, or some of the time"
        return f"{how}, which Maya has no switch for"

    def is_node(self, node: Any) -> bool:
        """Whether *node* is one of this group's, and at work."""
        return node.bl_idname == "GeometryNodeGroup" and not node.mute and self.is_one(node.node_tree)

    def worn(self, modifier: Any) -> bool:
        """Whether *modifier* is one of this group's."""
        return modifier.type == "NODES" and self.is_one(modifier.node_group)

    def wear(self, obj: Any, name: str, settings: Dict[str, Any]) -> Any:
        """A modifier of *obj* called *name*, set to *settings* by its inputs' names."""
        modifier = obj.modifiers.new(name, "NODES")
        modifier.node_group = self.tree()
        inputs = NodeInputs(modifier)
        for said, value in settings.items():
            inputs[said] = value
        return modifier

    @staticmethod
    def sockets(tree: Any) -> Dict[str, str]:
        """``{input's name: its key on a modifier}`` of the group *tree*."""
        return {item.name: item.identifier for item in tree.interface.items_tree if getattr(item, "in_out", "") == "INPUT"}

    @classmethod
    def path(cls, modifier: Any, name: str) -> str:
        """The path of the input *name* of *modifier* (:meth:`NodeInputs.path`)."""
        return NodeInputs(modifier).path(name)

    @staticmethod
    def arrange(tree: Any) -> None:
        """Set *tree*'s nodes out in columns, each to the right of all that feed it."""
        feeds: Dict[str, List[str]] = {node.name: [] for node in tree.nodes}
        for link in tree.links:
            feeds[link.to_node.name].append(link.from_node.name)
        columns: Dict[str, int] = {}
        waiting = list(feeds)
        while waiting:
            name = waiting[-1]
            left = [feed for feed in feeds[name] if feed not in columns]
            if left:
                waiting += left
                continue
            waiting.pop()
            columns[name] = 1 + max((columns[feed] for feed in feeds[name]), default=-1)
        rows: Dict[int, float] = {}
        places: List[float] = []
        for node in tree.nodes:
            at = columns[node.name]
            places += (200.0 * at, rows.get(at, 0.0))
            rows[at] = places[-1] - 60.0 - 24.0 * (len(node.inputs) + len(node.outputs))
        tree.nodes.foreach_set("location", places)  # told once: Blender works a tree out anew at each it is told


class PlacingGroup(NodeGroup):
    """A group that says where an object stands: it gives one point, whose attribute
    :attr:`STANDS` holds the frame a *Geometry Attribute* constraint has the object take."""

    STANDS = "frame"
    #: Whether that frame is told in the space of the object that wears the group, not the world's.
    WITHIN = False

    def modifier(self, con: Any) -> Optional[Any]:
        """The modifier whose group of this kind places what the constraint *con* moves; None
        where it is held some other way."""
        return next(iter(self.row(con)), None)

    def row(self, con: Any) -> List[Any]:
        """All of them at work, in the order each goes on from the one before (:meth:`modifier`):
        one hidden in the view and in a render as long as the scene plays is switched off (:meth:`works`)."""
        if con.type != "GEOMETRY_ATTRIBUTE" or con.mute or con.target is None or con.attribute_name != self.STANDS:
            return []
        return [held for held in con.target.modifiers if self.works(held) is not False and self.worn(held)]

    def held(self) -> Dict[str, Any]:
        """How the *Geometry Attribute* constraint is set of what stands where the group says."""
        return {"attribute_name": self.STANDS, "domain": "POINT", "data_type": "FLOAT4X4", "owner_space": "WORLD", "mix_mode": "REPLACE", "apply_target_transform": self.WITHIN}


class NodeTable(NodeGroup):
    """A group stated as rows of data; a subclass states them."""

    NAME = ""

    #: Each input: its name, its socket type, the word it is, what it holds unset (a menu its
    #: item, a matrix nothing: identity).
    SOCKETS: Tuple[Tuple[str, str, Optional[str], Any], ...] = ()

    #: The group's nodes: name, type, settings, and what each input in use is fed: a node of
    #: the group (its first output, or the one after the dot), an input of the group (``>``),
    #: or a value. The settings are the node's own, but for a menu's ``items``, the ``table``
    #: of the group it is a node of, and what that is ``given`` by its inputs' names.
    NODES: Tuple[Tuple[str, str, Dict[str, Any], Tuple[Any, ...]], ...] = ()

    #: Each output: its name, its socket type, and what it is fed.
    GIVES: Tuple[Tuple[str, str, str], ...] = ()

    def __init__(self) -> None:
        inputs = [(name, kind, unset) for name, kind, _word, unset in self.SOCKETS]
        super().__init__(self.NAME, inputs, self._rows, mesh=False, gives=[row[:2] for row in self.GIVES])

    def _rows(self, w: Wiring) -> None:
        """Wire the group from its rows."""

        def output(feed: Any) -> Any:
            if not isinstance(feed, str):
                return feed
            if feed.startswith(">"):
                return w.given[feed[1:]]
            name, _dot, called = feed.partition(".")
            outputs = [socket for socket in w.tree.nodes[name].outputs if socket.enabled]
            return next(socket for socket in outputs if socket.name == called) if called else outputs[0]

        for name, idname, settings, feeds in self.NODES:
            node = w.tree.nodes.new(idname)
            node.name = node.label = name
            for setting, value in settings.items():
                if setting == "items":
                    node.enum_items.clear()
                    for item in value:
                        node.enum_items.new(item)
                elif setting == "table":
                    node.node_tree = value.tree()
                elif setting == "given":
                    for given, held in value.items():
                        node.inputs[given].default_value = held
                else:
                    setattr(node, setting, value)
            w.feed(node, *map(output, feeds))
        w.give(*(output(feed) for _name, _kind, feed in self.GIVES))

    @staticmethod
    def number(value: Any) -> Optional[float]:
        """The number *value* is or spells; ``None`` for one worked out."""
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def held(value: float) -> float:
        """*value* to the digits a socket holds of one."""
        return float(f"{value:.7g}")
