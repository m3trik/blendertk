# !/usr/bin/python
# coding=utf-8
"""The shapes of a mesh no shape key gives, both ways: Blender adds up a mesh's shape keys once,
before anything bends it, each so far from the mesh at rest (``ptk.MaStack``).

- A blend shape after a skin, a lattice, a bend or a cluster is shape keys still, whose sum waits
  for its turn: :data:`HOLD` takes it off the mesh before the first of them, :data:`MOVES` gives
  it on in the blend shape's place.
- Points moved by hand on a mesh something bent are a vector of each (:data:`MOVES` too), and so
  is each target of a blend shape that comes later than the one the shape keys are.
- A target that is another mesh, as it stands now, is :data:`TARGET`, pointed at that mesh; one
  that is a NURBS surface, whose points ride beside what it draws (``NurbsCage``), :data:`BY_NET`.

A shape key that moves nothing holds the weight of each of the last two, which a driver has it
take.

All of it is live with no Python, and goes home as the nodes it was.
"""

from typing import Any, Collection, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file._own_moves import PlaceInputs
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.node_utils._nurbs_surface import NurbsCage
from blendertk.rig_utils._shape_weights import ShapeWeights


class FramedGroup(NodeGroup):
    """A node group whose moves are told in a frame of the file's: *between* is what takes that to
    the mesh's own points, or, with *toWorld*, to the world, which the object is then taken out
    of: it hangs on the skeleton where the file's mesh does not."""

    BETWEEN, INTO = PlaceInputs("between", None), "toWorld"
    #: Whether what it tells are places in the mesh's own object, not moves in the file's node.
    places = False
    #: The attribute of Blender's own that holds the points as they are before the shape keys.
    REST = "rest_position"

    @classmethod
    def _frame(cls, w: Wiring, frame: Any) -> Any:
        """*frame*, or with *toWorld* that as the mesh's object sees it."""
        here = w.node("GeometryNodeObjectInfo", w.node("GeometryNodeSelfObject"))
        return w.node("GeometryNodeSwitch", w.given[cls.INTO], frame, w.node("FunctionNodeMatrixMultiply", w.node("FunctionNodeInvertMatrix", here), frame), input_type="MATRIX")

    @staticmethod
    def _held(w: Wiring, name: str) -> Any:
        return w.node("GeometryNodeInputNamedAttribute", name, data_type="FLOAT_VECTOR")

    def frame_of(self, modifier: Any) -> Tuple[bool, Any]:
        """``(toWorld, between)`` as *modifier* is set."""
        return bool(NodeInputs(modifier)[self.INTO]), self.BETWEEN.read(modifier)[1]

    def attribute(self, modifier: Any, name: str) -> str:
        """The attribute the input *name* of *modifier* takes each point's own of; empty where
        it is one for all."""
        return NodeInputs(modifier).attribute(name)

    def take(self, modifier: Any, name: str, attribute: str) -> None:
        """Have the input *name* of *modifier* be each point's own of *attribute*."""
        NodeInputs(modifier).take(name, attribute)


class _Hold(FramedGroup):
    """Takes what the shape keys add off the mesh and holds it (:attr:`KEPT`) for later."""

    KEPT = "shape_moves"

    def __init__(self) -> None:
        super().__init__("maya_shapes_held", [], self._wired)

    @classmethod
    def _wired(cls, w: Wiring) -> None:
        position, rest = w.node("GeometryNodeInputPosition"), cls._held(w, cls.REST)
        kept = w.node("GeometryNodeStoreNamedAttribute", w.given["Geometry"], None, cls.KEPT, w.each("SUBTRACT", position, rest), data_type="FLOAT_VECTOR", domain="POINT")
        w.give(w.node("GeometryNodeSetPosition", kept, None, rest))


class _Moves(FramedGroup):
    """Moves each point by so much of a vector of its own."""

    def __init__(self) -> None:
        super().__init__("maya_moves", [("moves", "NodeSocketVector", None), ("weight", "NodeSocketFloat", 1.0), ("mask", "NodeSocketFloat", 1.0), (self.INTO, "NodeSocketBool", False), *self.BETWEEN.inputs()], self._wired)

    @classmethod
    def _wired(cls, w: Wiring) -> None:
        share = w.times(w.given["weight"], w.given["mask"])
        moves = w.each("MULTIPLY", w.given["moves"], w.three(share, share, share))
        w.put(w.node("FunctionNodeTransformDirection", moves, cls._frame(w, cls.BETWEEN.wired(w))), "Offset")


class _Target(FramedGroup):
    """Brings each point so far toward the same one of another mesh, as that stands now, or, *by_net*,
    of the points of a surface."""

    def __init__(self, name: str, by_net: bool) -> None:
        self.by_net = by_net
        inputs = [
            ("target", "NodeSocketObject", None),
            ("weight", "NodeSocketFloat", 0.0),
            ("envelope", "NodeSocketFloat", 1.0),
            ("mask", "NodeSocketFloat", 1.0),
            ("fromRest", "NodeSocketBool", True),
            ("fromWorld", "NodeSocketBool", False),
            (self.INTO, "NodeSocketBool", False),
            *self.BETWEEN.inputs(),
        ]
        super().__init__(name, inputs, self._wired)

    def _wired(self, w: Wiring) -> None:
        """A mesh of another number of points, or none, moves nothing."""
        cls = type(self)
        position, there = w.node("GeometryNodeInputPosition"), w.tree.nodes.new("GeometryNodeObjectInfo")
        w.feed(there, w.given["target"])
        shape, count = there.outputs["Geometry"], lambda held: w.node("GeometryNodeAttributeDomainSize", held)
        shape, many = NurbsCage.net(w, shape) if self.by_net else (shape, count(shape))
        frame = cls.BETWEEN.wired(w)
        frame = w.node("GeometryNodeSwitch", w.given["fromWorld"], frame, w.node("FunctionNodeMatrixMultiply", frame, there.outputs["Transform"]), input_type="MATRIX")
        point = w.node("GeometryNodeSampleIndex", shape, position, w.node("GeometryNodeInputIndex"), data_type="FLOAT_VECTOR", domain="POINT")
        point = w.node("FunctionNodeTransformPoint", point, cls._frame(w, frame))
        start = w.node("GeometryNodeSwitch", w.given["fromRest"], position, cls._held(w, cls.REST), input_type="VECTOR")
        alike = w.one("COMPARE", many, count(w.given["Geometry"]), 0.5)
        share = w.times(w.given["weight"], w.given["envelope"], w.given["mask"], alike)
        w.put(w.each("MULTIPLY", w.each("SUBTRACT", point, start), w.three(share, share, share)), "Offset")


HOLD, MOVES, TARGET, BY_NET = _Hold(), _Moves(), _Target("maya_target", False), _Target("maya_target_net", True)
#: The two that bring a mesh, or a surface, to another as it stands now.
TARGETS = (TARGET, BY_NET)


class LateShapes:
    """What of the blend shapes and the hand moves of one file's meshes no shape key gives, as it
    is made here (:class:`MaMaking`'s part)."""

    #: What the vectors of points moved by hand, or by a target, are called on the mesh.
    MOVED = "point_moves"
    #: What is said of those :attr:`left`.
    LEFT = "without what it takes, after its skin or from another mesh, where a mesh that is a bone here or moves apart from its skin stands"

    def __init__(self, nodes: Any):
        """*nodes*: the scene's ``ptk.MaNodes``."""
        self.nodes = nodes
        self._bones: Collection[int] = ()
        self._worn: List[Tuple[Any, NodeGroup, int, bool, Any]] = []  # [(a modifier made, its group, the mesh's node, whether a skin places the mesh by then, its target)]
        #: ``{a mesh's name: [what it is without]}`` (:attr:`LEFT`).
        self.left: Dict[str, List[str]] = {}

    def settle(self, bones: Collection[int]) -> None:
        """Take in which nodes are *bones*."""
        self._bones = bones

    # ------------------------------------------------------------------ what stands where
    def _hangs(self, uid: int) -> bool:
        """Whether the object of the mesh node *uid* hangs on its skeleton, not where the node does."""
        return self.nodes.posed(uid)

    def _strays(self, uid: int) -> bool:
        """Whether that node moves, of which its object then knows nothing."""
        return self._hangs(uid) and self.nodes.moves(uid)

    def posed(self, uid: int, step: Any) -> bool:
        """Whether the skin places what *step* works on, itself among them, on that skeleton."""
        mesh = self.nodes.mesh(uid)
        return self._hangs(uid) and mesh.order.index(step) >= mesh.order.index(mesh.skin)

    def place(self, modifier: Any, group: FramedGroup, uid: int, step: Any) -> None:
        """Have *modifier*, one of *group*, see the points of the mesh node *uid* as the file does
        at its *step*, once all of it stands (:meth:`stand`)."""
        self._worn.append((modifier, group, uid, self.posed(uid, step), None))

    def _drawn_by(self, shape: Any) -> Optional[int]:
        """The node whose object draws the mesh *shape*, or the cage of the surface it is, alone;
        ``None`` where none does."""
        uid = self.nodes.of_node.get(shape.parents[0]) if len(shape.parents) == 1 else None
        node = self.nodes.nodes.get(uid)
        return uid if node is not None and node.shaped and node.kind != "Lattice" and node.shape is shape and uid not in self._bones else None

    # ------------------------------------------------------------------ made
    def hold(self, obj: Any, uid: int) -> None:
        """Hold what the shape keys of *obj*, the mesh node *uid*'s, add until their turn, where
        something bends it first."""
        late = self.nodes.stack(uid).late
        if late is not None and self.can(obj, uid, late):
            obj.add_rest_position_attribute = True
            HOLD.wear(obj, f"{late.name} Held", {})

    def turns(self, obj: Any, uid: int, step: Any) -> bool:
        """As :meth:`can`, of a *step* that is the same however the mesh turns, moves or grows
        alike in all directions."""
        size = np.reshape(self.nodes.values.world(self.nodes.nodes[uid].node), (4, 4))[:3, :3]
        size = size @ size.T
        even = np.abs(size - np.eye(3) * size[0, 0]).max() <= 1e-5 * size[0, 0] and not self.nodes.moves(uid, ("scale", "shear", "offsetParentMatrix"))
        return even or self.can(obj, uid, step)

    def can(self, obj: Any, uid: int, step: Any) -> bool:
        """Whether *step* works here on the mesh node *uid*, *obj*, where that stands in the file; one that
        does not is :attr:`left`."""
        if self.posed(uid, step) and self._strays(uid):
            self.left.setdefault(obj.name, []).append(step.name)
            return False
        return True

    def wear(self, obj: Any, step: Any, uid: int, blocks: Mapping[Tuple[int, str], List[Tuple[Any, Any]]]) -> None:
        """Give *obj* what the *step* of the mesh node *uid* draws asks for in its place among what
        deforms it: *blocks*, the shape keys made of each target ``(its blend shape's id, its
        weight's plug)`` and what each moves."""
        stack = self.nodes.stack(uid)
        if step in self.nodes.mesh(uid).late and self.can(obj, uid, step):
            which, moves = ptk.MaMesh.nudges(self.nodes.values, step)
            self._moved(obj, step, uid, which, moves * self.nodes.values.number(step, "envelope", 1.0))
        for (blend, plug), live in stack.lives.items():
            if blend == step.id and (blend, plug) in blocks:
                self._target(obj, step, uid, live, blocks[blend, plug][0][0])
        if step in stack.apart and self.can(obj, uid, step):
            for block, moves in (row for (blend, plug), rows in blocks.items() if blend == step.id and (blend, plug) not in stack.lives for row in rows):
                rows = np.array([move[:3] for move in moves.values()], "f8").reshape(-1, 3)
                self._led(self._moved(obj, step, uid, np.array(list(moves), "i8"), rows), MOVES, block)
        if step is stack.late and any(HOLD.worn(modifier) for modifier in obj.modifiers):
            modifier = MOVES.wear(obj, step.name, {})
            MOVES.take(modifier, "moves", HOLD.KEPT)
            self.place(modifier, MOVES, uid, step)

    def _moved(self, obj: Any, step: Any, uid: int, which: Any, moves: Any) -> Any:
        """The modifier of *obj* that moves the points *which* by *moves* as the *step* of it does."""
        rows = np.zeros((len(obj.data.vertices), 3), "f4")
        kept = which < len(rows)
        rows[which[kept]] = moves[kept]
        held = obj.data.attributes.new(self.MOVED, "FLOAT_VECTOR", "POINT")
        held.data.foreach_set("vector", rows.ravel())
        modifier = MOVES.wear(obj, "Tweak" if step.type in ("mesh", "lattice", "nurbsSurface") else step.name, {})
        MOVES.take(modifier, "moves", held.name)
        self.place(modifier, MOVES, uid, step)
        return modifier

    @staticmethod
    def _led(modifier: Any, group: FramedGroup, block: Any) -> None:
        """Have *modifier* show as much as the shape key *block* does, of the points that takes."""
        if block.vertex_group:
            group.take(modifier, "mask", block.vertex_group)
        ShapeWeights.lead(modifier.id_data, group.path(modifier, "weight"), block)

    def _target(self, obj: Any, step: Any, uid: int, live: Any, block: Any) -> None:
        at, posed = self._drawn_by(live.mesh), self.posed(uid, step)
        if at is None or (live.world and not posed or not live.world and posed) and self._strays(uid) or not live.world and self._strays(at):
            self.left.setdefault(obj.name, []).append(live.mesh.name)
            return
        obj.add_rest_position_attribute = True
        group = BY_NET if self.nodes.nodes[at].caged else TARGET
        modifier = group.wear(obj, step.name, {"envelope": live.share, "fromRest": live.rests})
        self._led(modifier, group, block)
        self._worn.append((modifier, group, uid, posed, (at, live.world)))

    def tie(self, objects: Dict[int, Any]) -> None:
        """Point each target at its mesh, once every object is made (*objects*, by node)."""
        for modifier, _group, _uid, _posed, target in self._worn:
            if target is not None:
                NodeInputs(modifier)["target"] = objects.get(target[0])

    def stand(self, landing: Any) -> None:
        """Say the frame each tells its moves in, once everything stands as *landing* stood it."""
        for modifier, group, uid, posed, target in self._worn:
            world = lambda at: landing.upright @ self.nodes.world(at)  # noqa: E731
            if target is None:
                own = group.places or group is MOVES and group.attribute(modifier, "moves") == HOLD.KEPT  # told in the object's points already
                right = landing.right_of(uid)
                into, frame, out = posed, world(uid) @ (right if own else np.eye(4)) if posed else np.eye(4) if own else np.linalg.inv(right), None
            else:
                at, counted = target
                into, out, frame = self.between(counted, self._hangs(uid), posed, self._hangs(at), world(uid), world(at), landing.right_of(uid), landing.right_of(at))
            inputs = NodeInputs(modifier)
            inputs[group.INTO] = into
            if out is not None:
                inputs["fromWorld"] = out
            frame = frame.copy()
            if target is None and not group.places:
                frame[:3, 3] = 0.0  # a move has no place
            group.BETWEEN.give(modifier, None, frame)

    @staticmethod
    def between(counted: bool, hangs: bool, posed: bool, target_hangs: bool, world: Any, target_world: Any, right: Any, target_right: Any) -> Tuple[bool, bool, Any]:
        """How a target's points are told as the mesh's: ``(toWorld, fromWorld, between)``, *counted*
        in the world or each in its own space. A mesh that *hangs* on its skeleton, *posed* by it or
        not yet, tells nothing of its node, which stands at *world*; any other's object does, but
        for *right*, what stands between the two."""
        if counted:
            return (False, True, np.linalg.inv(world @ right)) if hangs and not posed else (True, True, np.eye(4))
        there = np.linalg.inv(target_world) if target_hangs else target_right
        return (True, target_hangs, world @ there) if posed else (False, target_hangs, np.linalg.inv(right) @ there)


class Late(NamedTuple):
    """One modifier the file states as a shape, or a part of one."""

    modifier: Any
    kind: str  # "held", "given" (the shape keys, by then), "moved" (by hand), "shape", "target"
    moves: Any = None  # how far each point goes, moved or by a shape
    key: str = ""  # the shape key that holds the weight of a shape or a target
    target: Any = None  # the object whose mesh a target is
    world: bool = False  # whether that is counted where it stands in the world
    rests: bool = False  # and from the mesh at rest
    share: float = 1.0  # how much of it a weight of 1 shows

    caged = True  # beside a lattice's (``_lattices._Bend``): stated whatever it bends


class LateStating:
    """The modifiers of the scene that are stated as blend shapes or moved points (``Bends``'s
    part): the groups of :class:`LateShapes` where each still tells its moves as the file would."""

    #: How near two frames are one, of how far they reach: what single precision leaves.
    NEAR = 2e-6

    def __init__(self, places: Any):
        """*places*: what states the scene (``ScenePlaces``, played)."""
        self.places = places
        self._wires: List[Tuple[Any, int, Late]] = []  # [(a blend shape, a target of it, the mesh it is)]

    # ------------------------------------------------------------------ read
    def read(self, modifier: Any, posed: bool, bent: bool) -> Optional[Late]:
        """*modifier* as a shape; ``None`` where it is none, or the file cannot hold it. *posed*:
        a skin moves the mesh before it; *bent*: anything does."""
        if modifier.type != "NODES":
            return None
        if HOLD.worn(modifier):
            return None if bent or not modifier.id_data.add_rest_position_attribute else Late(modifier, "held")
        if MOVES.worn(modifier):
            return self._moved(modifier, posed)
        return next((self._target(modifier, posed, bent, group) for group in TARGETS if group.worn(modifier)), None)

    def whole(self, obj: Any, found: Mapping[str, Any]) -> bool:
        """Whether those *found* of *obj*'s modifiers are blend shapes together: what one holds of
        the shape keys another gives on, and those that stand in one have one envelope and one
        place to be counted in."""
        held = [bend for bend in found.values() if isinstance(bend, Late)]
        pair = [bend.kind for bend in held if bend.kind in ("held", "given")]
        first = {(bend.share, bend.world) for bend in held if bend.kind == "target" and bend.rests}
        keys = [bend.key for bend in held if bend.key]
        return pair in ([], ["held", "given"]) and len(first) < 2 and len(set(keys)) == len(keys)

    def _hangs(self, obj: Any) -> bool:
        return self.places.own_move(obj) is None and any(m.type == "ARMATURE" and m.object is not None and self.places.states.on(m) for m in obj.modifiers)

    def _world(self, obj: Any) -> Optional[Any]:
        """Where the node of the mesh *obj* stands in the file, in the scene's own space; ``None``
        where that moves."""
        node = self.places.nodes[obj]
        return np.linalg.inv(self.places.upright) @ node.world[0] if len(node.world) == 1 else None

    def _right(self, obj: Any) -> Any:
        return self.places.right_of(self.places.nodes[obj])

    def _moved(self, modifier: Any, posed: bool) -> Optional[Late]:
        obj, named = modifier.id_data, MOVES.attribute(modifier, "moves")
        given, hangs = named == HOLD.KEPT, posed and self._hangs(obj)
        frame = self._world(obj) if hangs else np.eye(4)
        held = None if given else obj.data.attributes.get(named)
        if frame is None or not given and (held is None or held.data_type != "FLOAT_VECTOR" or held.domain != "POINT"):
            return None
        into, between = MOVES.frame_of(modifier)
        if into != hangs or not ptk.MathUtils.is_near(frame[:3, :3], between[:3, :3] @ (np.eye(3) if given else self._right(obj)[:3, :3]), self.NEAR):
            return None
        key = self._key(obj, modifier, MOVES)
        if key is None or given and key:
            return None
        return Late(modifier, "given") if given else Late(modifier, "shape" if key else "moved", self.places.rows(held.data, "vector", 3, "f4").reshape(-1, 3), key)

    def _target(self, modifier: Any, posed: bool, bent: bool, group: _Target) -> Optional[Late]:
        obj, inputs = modifier.id_data, NodeInputs(modifier)
        there, rests, out = inputs["target"], bool(inputs["fromRest"]), bool(inputs["fromWorld"])
        key, share = self._key(obj, modifier, group), float(inputs["envelope"])
        if not key or there not in self.places.nodes or there not in self.places.sent or there == obj or rests and bent or not share:
            return None
        if group.by_net == (NurbsCage.of(there) is None) or not self._alike(obj, there):
            return None
        world, hangs, target_hangs = [np.eye(4) if not held else self._world(on) for held, on in ((self._hangs(obj), obj), (self._hangs(there), there))], self._hangs(obj), self._hangs(there)
        into, between = group.frame_of(modifier)
        for counted in (False, True):
            if world[0] is None and hangs and counted != posed or world[1] is None and target_hangs and not counted:
                continue
            wants = LateShapes.between(counted, hangs, posed and hangs, target_hangs, *(np.eye(4) if held is None else held for held in world), self._right(obj), self._right(there))
            if (into, out) == wants[:2] and ptk.MathUtils.is_near(wants[2], between, self.NEAR):
                return Late(modifier, "target", key=key, target=there, world=counted, rests=rests, share=share)
        return None

    def _key(self, obj: Any, modifier: Any, group: FramedGroup) -> Optional[str]:
        """The shape key of *obj* that holds the weight of *modifier*, one of *group*, and moves
        nothing itself; empty where it is whole for good, ``None`` where it is held in any other way."""
        inputs, path = NodeInputs(modifier), group.path(modifier, "weight")
        fc = next((fc for fc in obj.animation_data.drivers if fc.data_path == path), None) if obj.animation_data else None
        if fc is None:
            plain = inputs["weight"] == inputs["mask"] == 1.0 and not (group.attribute(modifier, "weight") or group.attribute(modifier, "mask"))
            return "" if plain and not self.places.replays.keys(obj, path) else None
        name = ShapeWeights.leads(fc)
        key = obj.data.shape_keys.key_blocks[name] if name else None
        if key is None or group.attribute(modifier, "mask") != key.vertex_group or not key.vertex_group and inputs["mask"] != 1.0:
            return None
        own, told = (self.places.rows(held.data, "co", 3, "f4") for held in (key, key.relative_key))
        return name if np.array_equal(own, told) else None

    @staticmethod
    def _alike(obj: Any, other: Any) -> bool:
        """Whether the mesh *other* draws has as many points as *obj*'s, and faces, which Maya asks of one;
        or, both of them surfaces, whether they have as many."""
        cages = [NurbsCage.of(one) is not None for one in (obj, other)]
        if any(cages):
            return all(cages) and len(obj.data.vertices) == len(other.data.vertices)
        held = other.evaluated_get(CoreUtils._evaluated_depsgraph()) if other.type == "MESH" else None
        return held is not None and len(held.data.polygons) > 0 and len(held.data.vertices) == len(obj.data.vertices)

    # ------------------------------------------------------------------ stated
    @staticmethod
    def nodes(obj: Any, bends: Mapping[str, Any], keys: Iterable[str]) -> Dict[str, Tuple[List[str], List[Late]]]:
        """``{a modifier's name: ([the shape keys of the blend shape in its place], [those of them
        that are another mesh])}`` of the *keys* of *obj*, ``""`` for the one before all else, which
        those counted from the mesh at rest are of. Shapes in a row of one name are one's, a mesh
        it goes to from where it is by then the first of them."""
        at, last, places, given = "", "", {}, ""
        for name, bend in ((modifier.name, bends.get(modifier.name)) for modifier in obj.modifiers):
            stem = CoreUtils.strip_dup_suffix(name) if isinstance(bend, Late) and bend.kind in ("given", "shape", "target") and not bend.rests else ""
            if stem and (stem != last or bend.kind == "target"):
                at = name
            last = stem
            if stem and bend.kind == "given":
                given = at
            elif isinstance(bend, Late) and bend.key:
                places[bend.key] = at if stem else "", bend
        out: Dict[str, Tuple[List[str], List[Late]]] = {}
        for key in keys:
            place, bend = places.get(key, (given, None))
            held = out.setdefault(place, ([], []))
            held[0].append(key)
            if bend is not None and bend.kind == "target":
                held[1].append(bend)
        return out

    @staticmethod
    def moves(bends: Mapping[str, Any]) -> Dict[str, Tuple[Any, Any]]:
        """``{a shape key: (the points it moves, how far)}`` of each whose shape a modifier holds."""
        out = {}
        for bend in bends.values():
            if isinstance(bend, Late) and bend.kind == "shape":
                at = np.flatnonzero(bend.moves.any(axis=1))
                at = at if len(at) else np.zeros(1, "i8")
                out[bend.key] = at, bend.moves[at].astype("f8")
        return out

    def owe(self, blend: Any, index: int, live: Late) -> None:
        """Have the target *index* of *blend* be the mesh *live* says, once that is drawn (:meth:`wire`)."""
        self._wires.append((blend, index, live))

    def wire(self, shape_of: Any) -> None:
        """Wire each target owed (:meth:`owe`) to the shape *shape_of* gives of its object."""

        def follow(target: Any, blend: Any, index: int) -> None:
            shape = shape_of(target)
            self.places.ma.wire(shape, "w" if shape.type == "mesh" else "ws", blend, f"it[0].itg[{index}].iti[6000].igt")

        for blend, index, live in self._wires:
            self.places.faults.step(("followed", live.target), f"The shape {live.target.name} could not be wired: what follows it does not", follow, live.target, blend, index)
        self._wires = []

    def state(self, obj: Any, bend: Late, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """As ``Bends.state``: points moved by hand, by a ``tweak``. The rest is a blend shape's
        (:meth:`nodes`)."""
        if bend.kind != "moved":
            return last
        ma = self.places.ma
        node = ma.make("tweak", ma.free_name(ptk.MaText.spelled(bend.modifier.name), "tweak"))
        ma.wire(*last, node, "ip[0].ig")
        ma.wire(held, self.places.parts.OWN[held.type][0], node, "orggeom[0]")
        self.nudge(node, "pl[0].cp" if held.type == "nurbsSurface" else "vl[0].vt", bend, held)
        return node, "og[0]"

    def nudge(self, node: Any, plug: str, bend: Late, shape: Any = None) -> None:
        """Say how far *bend* moves each point of *shape* (*node* itself where none), under *plug*
        of *node*."""
        moves = np.asarray(self.places.parts.counted(shape or node, bend.moves))
        self.places.parts.moved(node)
        kind = "double3" if plug.endswith("cp") else "float3"
        for at in np.flatnonzero(moves.any(axis=1)).tolist():
            self.places.ma.put(node, f"{plug}[{at}]", *map(float, moves[at]), kind=kind)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
