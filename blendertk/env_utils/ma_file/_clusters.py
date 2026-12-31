# !/usr/bin/python
# coding=utf-8
"""Maya's ``cluster`` and ``softMod`` both ways.

A mesh one carries wears a node group by Maya's formula (:class:`_Cluster`), its handle the Empty
the modifier points at and the points it takes a vertex group, by Maya's name: live with no
Python. A ``softMod`` is a cluster that takes less of a point the farther that is, so its group is
the same formula with that beside the weight, and bends a curve too, whose points hold no weight.
Blender's own Hook is no cluster: it counts from where the mesh stands now, and takes a
share of the way a point goes, where Maya takes one of each of the handle's channels.

Three places say what a cluster was made by, each the way it is in Maya: where the handle is
when it carries nothing (*rest*, under what it hangs under), where that was as it was bound
(*bound*, under the control it is bound to, if any), and where the mesh stood (*mesh*).
"""

from typing import Any, Collection, Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.env_utils.ma_file._own_moves import PlaceInputs
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.rig_utils._blend_matrix import SPLIT_PLACE
from blendertk.rig_utils._deform_numbers import DeformNumbers


class _Span(NodeGroup):
    """The part of :class:`_Cluster` that is one span of a *Falloff Curve* (``ptk.MaStops``): its
    value at a place up to its end, and the one given it from there on."""

    TAKES = ("place", "past", "place 0", "value 0", "slope 0", "place 1", "value 1", "slope 1", "interp")

    def __init__(self) -> None:
        super().__init__("maya_ramp_span", [(name, "NodeSocketFloat", None) for name in self.TAKES], self._wired, mesh=False, gives=(("value", "NodeSocketFloat"),))

    @classmethod
    def _wired(cls, w: Wiring) -> None:
        one, times, (place, past, start, low, leaves, end, high, comes, how) = w.one, w.times, (w.given[name] for name in cls.TAKES)
        span, rise = one("SUBTRACT", end, start), one("SUBTRACT", high, low)
        share = w.node("ShaderNodeClamp", one("DIVIDE", one("SUBTRACT", place, start), span), 0.0, 1.0)
        left = one("SUBTRACT", 1.0, share)
        bows = times(share, left, span, one("SUBTRACT", times(leaves, left), times(comes, share)))
        spline = one("ADD", times(rise, share, share, one("ADD", 1.0, times(left, 2.0))), bows)
        smooth = times(rise, one("SUBTRACT", 0.5, times(one("COSINE", times(share, np.pi)), 0.5)))
        ways = {ptk.MaStops.LINEAR: times(rise, share), ptk.MaStops.SMOOTH: smooth, ptk.MaStops.SPLINE: spline}
        goes = w.total(*(times(one("COMPARE", how, float(kind), 0.5), way) for kind, way in ways.items()))
        w.give(w.where(one("GREATER_THAN", place, end), past, one("ADD", low, goes)))


_SPAN = _Span()


class _Cluster(NodeGroup):
    """The node group that carries a shape's points as a ``cluster`` does (``ptk.MaCluster``); about
    pivots of its handle that stand apart, or are moved, where it has *pivots*; or as a ``softMod``
    does (``ptk.MaFalloff``) whose curve has so many *stops*."""

    REST, BOUND, MESH_AT = PlaceInputs("rest", "under"), PlaceInputs("bound", "boundTo"), PlaceInputs("mesh", "meshIn")
    #: ``ptk.MaCluster.pivots``, as Maya calls them, the first two told from the handle's own origin.
    PIVOTS = ("rotatePivot", "scalePivot", "scalePivotTranslate", "rotatePivotTranslate")
    #: What each stop of the curve is given by.
    STOP = (("Position", "NodeSocketFloat", 0.0), ("FloatValue", "NodeSocketFloat", 1.0), ("Interp", "NodeSocketInt", ptk.MaStops.SMOOTH))
    #: Which points it is given, by which it takes none of the others where it masks.
    GIVEN = "given"
    #: Where it falls off from, in the space of an object (none: the world), and which axes count:
    #: those of the shape's own that a point moves along, and those of the world it is far by.
    CENTER, ALONG = ("falloffCenter", "centerIn"), ("falloffIn", "falloffInWorld")
    #: How near a stop a point is at it, of the radius: what single precision leaves.
    AT = 1e-6
    _OF: Dict[Tuple[bool, int], "_Cluster"] = {}

    def __init__(self, pivots: bool = False, stops: int = 0) -> None:
        self.pivots, self.stops = pivots or bool(stops), stops
        inputs = [
            ("handle", "NodeSocketObject", None),
            Shares.INPUT,
            ("envelope", "NodeSocketFloat", 1.0),
            ("relative", "NodeSocketBool", False),
            *(self._falls_by() if stops else [("whole", "NodeSocketBool", True)]),
            *((name, "NodeSocketVector", None) for name in (self.PIVOTS if self.pivots else ())),
            *(row for place in (self.REST, self.BOUND, self.MESH_AT) for row in place.inputs()),
        ]
        named = "maya_softMod" + (f"_{stops}" if stops != 2 else "") if stops else "maya_cluster" + ("_pivots" if pivots else "")
        super().__init__(named, inputs, self._wired)

    @classmethod
    def of(cls, pivots: bool, stops: int) -> "_Cluster":
        """The one about *pivots*, or of so many *stops*."""
        key = pivots or bool(stops), stops
        if key not in cls._OF:
            cls._OF[key] = cls(*key)
        return cls._OF[key]

    @classmethod
    def worn_by(cls, modifier: Any) -> Optional["_Cluster"]:
        """The one *modifier* is one of; ``None`` of any other modifier."""
        if modifier.type != "NODES" or modifier.node_group is None:
            return None
        names = cls.sockets(modifier.node_group)
        group = cls.of(cls.PIVOTS[0] in names, sum(name.startswith("falloffCurve[") for name in names) // len(cls.STOP)) if "boundTo" in names else None
        return group if group is not None and group.worn(modifier) else None

    def _falls_by(self) -> List[Tuple[Any, ...]]:
        """The inputs that are a ``softMod``'s own."""
        return [
            ("falloffRadius", "NodeSocketFloat", 5.0),
            PlaceInputs.CENTIMETER,
            (self.CENTER[0], "NodeSocketVector", None),
            (self.CENTER[1], "NodeSocketObject", None),
            *((name, "NodeSocketVector", (1.0, 1.0, 1.0)) for name in self.ALONG),
            ("falloffAroundSelection", "NodeSocketBool", False),
            ("falloffMasking", "NodeSocketBool", True),
            (self.GIVEN, "NodeSocketFloat", 1.0),
            *((self.stop(at, name), kind, unset) for at in range(self.stops) for name, kind, unset in self.STOP),
        ]

    @staticmethod
    def stop(at: int, name: str) -> str:
        """The input that is the part *name* of the stop *at* (:attr:`STOP`), as Maya calls it."""
        return f"falloffCurve[{at}].{name}"

    def _wired(self, w: Wiring) -> None:
        """A point goes from where the mesh stood into the handle's own frame as it was bound, a
        share of the handle's size, turn and move from its rest, and back from that rest."""
        inverse = lambda a: w.node("FunctionNodeInvertMatrix", a)  # noqa: E731
        by = lambda point, frame: w.node("FunctionNodeTransformPoint", point, frame)  # noqa: E731
        turned = lambda point, turn: w.node("FunctionNodeRotateVector", point, turn)  # noqa: E731
        position, handle = w.node("GeometryNodeInputPosition"), w.node("GeometryNodeObjectInfo", w.given["handle"])
        rest, bound, stood = (place.wired(w) for place in (self.REST, self.BOUND, self.MESH_AT))
        share, still = w.times(w.given["weight"], w.given["envelope"]), (0.0, 0.0, 0.0)
        world = by(position, stood)
        if self.stops:
            given = w.where(w.given["falloffMasking"], w.one("GREATER_THAN", w.given[self.GIVEN], 0.0), 1.0)
            share = w.times(share, given, self._falls(w, world))
        frame = w.node("FunctionNodeMatrixMultiply", inverse(rest), handle)
        move, turn, size, _shear = w.part(SPLIT_PLACE, frame)
        about, sized, sized_on, turned_on = (w.given[name] for name in self.PIVOTS) if self.pivots else (None,) * 4
        if self.pivots:  # its own move, less what its turn and its size about them make of it
            between = w.each("SUBTRACT", w.each("SUBTRACT", w.each("ADD", sized, sized_on), about), w.each("MULTIPLY", sized, size))
            move = w.each("SUBTRACT", w.each("SUBTRACT", move, w.each("ADD", about, turned_on)), turned(between, turn))
        size = w.node("ShaderNodeMix", share, (1.0, 1.0, 1.0), size, data_type="VECTOR", clamp_factor=False)
        turn = w.node("ShaderNodeMix", share, still, turn, data_type="ROTATION", clamp_factor=False)
        move = w.node("ShaderNodeMix", share, still, move, data_type="VECTOR", clamp_factor=False)
        point = by(world, inverse(bound))
        if self.pivots:  # each of which is moved by the square of a share
            some = lambda vector: w.each("SCALE", vector, w.times(share, share))  # noqa: E731
            point = w.each("ADD", w.each("MULTIPLY", w.each("SUBTRACT", point, sized), size), w.each("ADD", w.each("SUBTRACT", sized, about), some(sized_on)))
            point = w.each("ADD", w.each("ADD", turned(point, turn), w.each("ADD", about, some(turned_on))), move)
        else:
            point = w.each("ADD", turned(w.each("MULTIPLY", point, size), turn), move)
        back = w.node("GeometryNodeSwitch", w.given["relative"], rest, bound, input_type="MATRIX")
        point = by(by(point, back), inverse(stood))
        if self.stops:  # one it takes nothing of stays
            along = w.each("MULTIPLY", w.each("SUBTRACT", point, position), w.given[self.ALONG[0]])
            w.put(w.each("SCALE", along, w.one("GREATER_THAN", w.one("ABSOLUTE", share), 0.0)), "Offset")
            return
        # A point it is not given stays, where one it takes nothing of goes as what the handle hangs under.
        stays = w.times(w.one("COMPARE", w.given["weight"], 0.0, 0.0), w.one("SUBTRACT", 1.0, w.given["whole"]))
        w.put(w.node("GeometryNodeSwitch", stays, point, position, input_type="VECTOR"))

    def _falls(self, w: Wiring, world: Any) -> Any:
        """How much it takes of a point of the *world*, by how far that is of its radius."""
        center = w.node("FunctionNodeTransformPoint", w.given[self.CENTER[0]], w.node("GeometryNodeObjectInfo", w.given[self.CENTER[1]]))
        far = w.each("LENGTH", w.each("MULTIPLY", w.each("SUBTRACT", world, center), w.given[self.ALONG[1]]))
        around, radius = w.given["falloffAroundSelection"], w.given["falloffRadius"]
        size = w.one("ABSOLUTE", radius)
        far = w.one("DIVIDE", far, w.times(size, w.given[PlaceInputs.CENTIMETER[0]]))
        far = w.where(around, 0.0, far)  # each point it takes is as far as from itself
        reaches = w.where(around, w.one("GREATER_THAN", radius, 0.0), w.one("SUBTRACT", 1.0, w.one("LESS_THAN", size, ptk.MaFalloff.LEAST)))
        for at in range(self.stops):  # one of nothing takes nothing of a point there, which then stays
            stop = w.given[self.stop(at, self.STOP[0][0])]
            far = w.where(w.one("COMPARE", far, stop, self.AT), stop, far)
        return w.where(w.times(reaches, w.one("LESS_THAN", far, 1.0)), self._curve(w, far), 0.0)

    def _curve(self, w: Wiring, far: Any) -> Any:
        """What its curve is at *far*: that of the span *far* is in, whose slope at a stop is that
        between the two beside it, at an end half that of its span."""
        stops, last, slopes = [[w.given[self.stop(at, name)] for name, *_how in self.STOP] for at in range(self.stops)], self.stops - 1, []
        for at in range(self.stops if last else 0):
            (start, low, _how), (end, high, _next) = stops[max(at - 1, 0)], stops[min(at + 1, last)]
            slopes.append(w.times(w.one("DIVIDE", w.one("SUBTRACT", high, low), w.one("SUBTRACT", end, start)), 1.0 if 0 < at < last else 0.5))
        held = stops[last][1]
        for at in reversed(range(last)):
            (start, low, how), (end, high, _next) = stops[at : at + 2]
            (held,) = w.part(_SPAN, far, held, start, low, slopes[at], end, high, slopes[at + 1], how)
        return held


CLUSTER = _Cluster.of(False, 0)


class Clusters:
    """The clusters and the soft modifications of one file as they are made here (:class:`MaMaking`'s part)."""

    def __init__(self, nodes: Any):
        """*nodes*: the scene's ``ptk.MaNodes``."""
        self.nodes = nodes
        self._bones: Collection[int] = ()
        self._worn: List[Tuple[Any, _Cluster, Any, int, bool]] = []  # [(a modifier made, its group, its cluster, the shape's node, whether a skin alone places what it carries)]
        #: ``{the name of a mesh, or a curve: [why it arrives without what one moves of it]}``.
        self.left: Dict[str, List[str]] = {}

    def settle(self, bones: Collection[int]) -> None:
        """Take in which nodes are *bones*."""
        self._bones = bones

    def wear(self, obj: Any, step: Any, uid: int) -> None:
        """Give *obj* the modifier that carries it as the ``cluster``, or the ``softMod``, *step* of the
        mesh node *uid* draws does, in its place among what deforms it."""
        mesh, shape = self.nodes.mesh(uid), self.nodes.nodes[uid].shape
        found = ptk.MaDeforms(self.nodes.values, shape, mesh).pulls(step)
        if found is None:
            return
        order = [other.id for other in mesh.deforms]
        self.bend(obj, step, uid, found, self.nodes.posed(uid) and order.index(step.id) > order.index(mesh.skin.id))

    def bend(self, obj: Any, step: Any, uid: int, found: Tuple[Any, Any, Any], posed: bool = False) -> None:
        """:meth:`wear`, where *found* is what *step* does (``ptk.MaDeforms.pulls``), to a mesh or a
        curve; *posed*: a skin alone has placed it by then."""
        (held, shares, given), values = found, self.nodes.values
        ends = [self.nodes.of_node.get(end.id) for end in (*held.held_by(values), *filter(None, self._center(held)[:1]))]
        # A bone's place no node group finds, nor that of a node that is none here.
        why = "it goes with a bone" if None in ends or any(end in self._bones for end in ends) else "its skin and its node both move it" if posed and self.nodes.moves(uid) else ""
        if why:
            self.left.setdefault(obj.name, []).append(why)
            return
        stops = held.falloff.stops.stops if held.falloff is not None else ()
        turned, sized, *moved = held.pivots(values)
        group = _Cluster.of(any(np.abs(vector).max() > 1e-9 for vector in (sized - turned, *moved)), len(stops))
        said = {"envelope": values.number(step, "envelope", 1.0), "relative": held.relative}
        if stops:
            said.update({"falloffRadius": held.falloff.radius, "falloffAroundSelection": held.falloff.around, "falloffMasking": held.falloff.masked})
            said.update({group.stop(at, name): value for at, stop in enumerate(stops) for (name, *_how), value in zip(group.STOP, stop)})
        else:
            said["whole"] = bool(given.all())
        modifier = group.wear(obj, step.name, said)
        if obj.type == "MESH":
            Shares.wear(modifier, shares)
            if stops and not held.falloff.masked:  # else its shares say it
                Shares.wear(modifier, given, group.GIVEN)
        self._worn.append((modifier, group, held, uid, posed))

    def _center(self, held: Any) -> Tuple[Any, ...]:
        """What the center of *held* goes with, and where in that it is (``ptk.MaFalloff.about``);
        nothing of a cluster."""
        return () if held.falloff is None else ptk.MaFalloff.about(self.nodes.values, held.node)

    def tie(self, objects: Dict[int, Any], shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Point each modifier at its handle, once every object is made (*objects*, by node),
        and say what its numbers key (*shapes*, by ``ptk.MaNodes.weighed``)."""
        for modifier, _group, held, _uid, _posed in self._worn:
            NodeInputs(modifier)["handle"] = objects.get(self.nodes.of_node.get(held.handle.id))
            if modifier.id_data.type == "MESH":
                DeformNumbers.tie(modifier, held.node, self.nodes, shapes)

    def pivoted(self) -> Set[int]:
        """The nodes of the handles whose pivots are no one point to a share of them, which where
        the handle itself stands does not tell."""
        return {self.nodes.of_node[held.handle.id] for _modifier, group, held, _uid, _posed in self._worn if group.pivots}

    def stand(self, landing: Any) -> None:
        """Say the places each was made by, once everything stands as *landing* stood it."""
        values, of_node = self.nodes.values, self.nodes.of_node
        column = lambda held: np.reshape(held, (4, 4)).T  # noqa: E731
        for modifier, group, held, uid, posed in self._worn:
            handle = of_node[held.handle.id]
            bound_to, over, right = held.bound_to(values)[0], None if self.nodes.rides(handle) else self.nodes.hangs_under(handle), landing.right_of(handle)
            for place, at, stated, more in (
                (group.REST, over, np.eye(4), column(held.stands_in(values) or ptk.MaMatrix.IDENTITY) @ column(held.rests)),
                (group.BOUND, bound_to and of_node[bound_to.id], np.linalg.inv(column(held.before)), np.eye(4)),
            ):
                obj = landing.objects.get(at)
                own = landing.upright @ stated if obj is None else np.linalg.inv(landing.right_of(at))
                place.give(modifier, obj, own @ more @ right)
            stood = column(values.matrix(held.node, f"geomMatrix[{self.nodes.mesh(uid).index(held.node)}]"))
            if posed:  # what its skin gives stands where it does, and the object hangs on the skeleton
                group.MESH_AT.give(modifier, modifier.id_data, landing.upright @ stood @ np.linalg.inv(landing.upright @ self.nodes.world(uid)))
            else:
                group.MESH_AT.give(modifier, None, landing.upright @ stood @ landing.right_of(uid))
            inputs = NodeInputs(modifier)
            for at, (name, vector) in enumerate(zip(group.PIVOTS, held.pivots(values)) if group.pivots else ()):
                inputs[name] = (np.linalg.inv(right[:3, :3]) @ (vector - right[:3, 3] if at < 2 else vector)).tolist()
            if group.stops:
                self._stand_off(modifier, group, held, landing, landing.right_of(uid))

    def _stand_off(self, modifier: Any, group: _Cluster, held: Any, landing: Any, right: Any) -> None:
        """Say where a ``softMod`` falls off from, and along which axes; *right*: what stands between
        its shape's node and the object."""
        inputs, (owner, point) = NodeInputs(modifier), self._center(held)
        about = owner and self.nodes.of_node[owner.id]
        obj, unit = landing.objects.get(about), float(np.cbrt(np.linalg.det(landing.upright[:3, :3])))
        inputs[group.CENTER[1]] = obj
        inputs[group.CENTER[0]] = ((landing.upright if obj is None else np.linalg.inv(landing.right_of(about))) @ [*point, 1.0])[:3].tolist()
        inputs[PlaceInputs.CENTIMETER[0]] = unit
        for name, turn in zip(group.ALONG, (right[:3, :3], np.linalg.inv(landing.upright[:3, :3]))):
            along = np.linalg.inv(turn) @ np.diag(np.array(held.falloff.along, "f8")) @ turn
            if np.abs(along - np.diag(np.diag(along))).max() > 1e-6:  # it is drawn along no axis of its node's
                self.left.setdefault(modifier.id_data.name, []).append("Falloff In along an axis that is none of its own here")
                modifier.id_data.modifiers.remove(modifier)
                return
            inputs[name] = np.round(np.diag(along), 6).tolist()


class Pulled(NamedTuple):
    """One modifier the file states as a ``cluster``, or as a ``softMod``."""

    modifier: Any
    handle: Any
    bound_to: Optional[Any]  # the object its rest is bound to, by whose node the file wires it
    before: Any  # what takes the world to that rest, as the file states it: a 4 x 4 of columns
    rests: Any  # the handle's own frame that carries nothing, so too
    mesh: Any  # where the mesh stood
    shares: Optional[Any]  # how much it takes of each point; ``None``: all of each
    given: Optional[Any]  # which it is given: a flag of each, or ``True`` of all; ``None``: those it takes something of
    falloff: Optional[Any] = None  # how a ``softMod`` falls off (``ptk.MaFalloff``)
    about: Optional[Any] = None  # the object its center goes with
    times: float = 1.0  # what its radius is more there than here

    caged = True  # beside a lattice's (``_lattices._Bend``): stated whatever it bends


class ClusterStating:
    """The modifiers of the scene that are stated as ``cluster`` and ``softMod`` deformers
    (``Bends``'s part): the node groups :class:`_Cluster` where their handle still hangs, and turns
    about the point, that their places say. One re-hung since is sampled."""

    #: How near two places are one, of how large their axes are and of how far they stand: what
    #: single precision leaves of either.
    NEAR = 2e-6

    def __init__(self, places: Any, shares: Shares):
        """*places*: what states the scene (``ScenePlaces``, played); *shares*: what is painted."""
        self.places, self.shares = places, shares
        self._made: Dict[Any, Tuple[Any, List[Any]]] = {}  # {what one is: (the cluster, the meshes it carries)}

    @classmethod
    def _same(cls, a: Any, b: Any) -> bool:
        off, axes, reach = np.abs(a - b), np.abs(a[:3, :3]).max(), np.abs(a[:3, 3]).max()
        return bool(off[:3, :3].max() <= cls.NEAR * axes and off[:3, 3].max() <= cls.NEAR * max(1.0, reach))

    @staticmethod
    def handles(objects: Iterable[Any]) -> Iterator[Any]:
        """The Empties that carry points of *objects* as a ``cluster`` or a ``softMod``."""
        for modifier in (modifier for obj in objects for modifier in obj.modifiers):
            handle = NodeInputs(modifier)["handle"] if _Cluster.worn_by(modifier) is not None else None
            if handle is not None and handle.type == "EMPTY" and not handle.is_instancer:
                yield handle

    def read(self, modifier: Any, skinned: bool) -> Optional[Pulled]:
        """*modifier* as a ``cluster``, or a ``softMod``; ``None`` where it is none, or the file cannot
        hold it. *skinned*: a skin moves the mesh before it."""
        group = _Cluster.worn_by(modifier)
        if group is None or DeformNumbers.plays(modifier, DeformNumbers.held(modifier) if modifier.id_data.type == "MESH" else ()):
            return None
        places, inputs = self.places, NodeInputs(modifier)
        handle, relative = inputs["handle"], bool(inputs["relative"])
        node, obj, down = places.nodes.get(handle), modifier.id_data, np.linalg.inv(places.upright)
        above = None if node is None or node.free else node.above  # one that takes nothing of what it hangs under stands in the world
        if node is None or node.crossed is not None and not node.carries or above is not None and above.bone:
            return None
        (under, rest), (bound_to, bound), (stood_in, stood) = (place.read(modifier) for place in (group.REST, group.BOUND, group.MESH_AT))
        right = places.right_of(node)
        if under != (None if above is None else above.obj):
            return None
        own, rests = down if above is None else np.linalg.inv(places.right_of(above)), np.eye(4)
        own = own if node.within is None else own @ node.within
        if not self._same(rest, own @ right):
            rests = np.linalg.inv(own) @ rest @ np.linalg.inv(right)
            if relative or np.abs(rests[:3, :3].T @ rests[:3, :3] - np.eye(3)).max() > 1e-5:
                return None
        if not self._pivoted(node, group, inputs, right, rests):
            return None
        if bound_to is not None:
            held = places.nodes.get(bound_to)
            if held is None or relative or not self._same(bound, np.linalg.inv(places.right_of(held)) @ right):
                return None
            before = np.eye(4)
        else:
            there = places.upright @ bound
            before = np.eye(4) if self._same(right, there) else right @ np.linalg.inv(there)
        if stood_in is None:
            stood = places.upright @ stood @ np.linalg.inv(places.right_of(places.nodes[obj]))
        elif stood_in == obj and skinned and len(places.nodes[obj].world) == 1:
            stood = places.upright @ stood @ down @ places.nodes[obj].world[0]
        else:
            return None
        if relative:  # which reads nothing before its handle's own frame: the mesh is told from there
            stood, before = before @ stood, np.eye(4)
        stood = np.eye(4) if self._same(np.eye(4), stood) else stood
        shares = Shares.read(modifier) if obj.type == "MESH" else None
        if not group.stops:
            if shares is None or inputs["whole"]:
                return Pulled(modifier, handle, bound_to, before, rests, stood, shares, True)
            return Pulled(modifier, handle, bound_to, before, rests, stood, np.where(shares != 0.0, shares, 1.0), shares != 0.0)
        given, fall = Shares.read(modifier, group.GIVEN) if obj.type == "MESH" else None, self._falloff(modifier, group, inputs)
        if fall is None or given is not None and fall[0].around and not fall[0].masked:
            return None
        given = given != 0.0 if given is not None else None if fall[0].masked else True
        return Pulled(modifier, handle, bound_to, before, rests, stood, shares, given, *fall)

    def _pivoted(self, node: Any, group: _Cluster, inputs: Any, right: Any, rests: Any) -> bool:
        """Whether the handle *node* turns and sizes about the points there that the modifier's
        *inputs* say, its own *right* and *rests* as :meth:`read` has them."""
        if node.pivoted is not None and max(map(len, node.pivoted)) > 1:
            return False
        center, offset = node.pivot or (np.zeros(3), np.zeros(3))
        turned, turned_on, sized, sized_on = node.pivots or (center, offset - center, center, np.zeros(3))
        if np.abs(turned).max() > 1e-6 and np.abs(rests[:3, :3] - np.eye(3)).max() > 1e-6:
            return False
        stated = np.array([turned - right[:3, 3], sized - right[:3, 3], sized_on, rests[:3, :3].T @ turned_on])
        said = np.array([inputs[name] for name in group.PIVOTS] if group.pivots else np.zeros((4, 3)), "f8") @ right[:3, :3].T
        return bool(np.abs(said - stated).max() <= 1e-5 * max(1.0, float(np.abs([turned, sized, stated[3]]).max())))

    def _falloff(self, modifier: Any, group: _Cluster, inputs: Any) -> Optional[Tuple[Any, Any, float]]:
        """``(how a ``softMod`` falls off, the object its center goes with, what its radius is more in
        the file)``; ``None`` where the file cannot hold it."""
        places, about = self.places, inputs[group.CENTER[1]]
        node = places.nodes.get(about) if about is not None else None
        if about is not None and (node is None or node.bone):
            return None
        point = (places.upright if about is None else places.right_of(node)) @ [*inputs[group.CENTER[0]], 1.0]
        counts = []
        for name, turn in zip(group.ALONG, (places.right_of(places.nodes[modifier.id_data])[:3, :3], places.upright[:3, :3])):
            counts.append(turn @ np.diag(np.array(inputs[name], "f8")) @ np.linalg.inv(turn))
        along = np.round(np.diag(counts[0])) != 0.0
        stops = [tuple(float(f"{inputs[group.stop(at, name)]:.7g}") for name, *_how in group.STOP) for at in range(group.stops)]
        at = [place for place, *_how in stops]
        if any(np.abs(held - np.diag(along.astype("f8"))).max() > 1e-4 for held in counts) or at != sorted({*at}):
            return None
        unit = float(inputs[PlaceInputs.CENTIMETER[0]]) * float(np.cbrt(np.linalg.det(places.upright[:3, :3])))
        center = tuple(float(f"{part:.7g}") if abs(part) > 1e-6 else 0.0 for part in point[:3])
        return ptk.MaFalloff(center, 0.0, ptk.MaStops(stops), tuple(along.tolist()), bool(inputs["falloffAroundSelection"]), bool(inputs["falloffMasking"])), about, unit if abs(unit - 1.0) > 1e-5 else 1.0

    def state(self, obj: Any, bend: Pulled, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """As ``Bends.state``: by the ``cluster`` other meshes are carried by alike too."""
        ma, places, modifier, fall = self.places.ma, self.places, bend.modifier, bend.falloff
        played, relative = Shares.played(places, modifier), bool(NodeInputs(modifier)["relative"])
        named = ptk.MaText.spelled(modifier.name)
        key = (
            bend.handle, bend.bound_to, relative, named, np.round(bend.before, 6).tobytes(), np.round(bend.rests, 6).tobytes(), tuple(tuple(rows) for rows in played.values()),
            DeformNumbers.driven(modifier), places.states.alike(modifier), fall and (*fall._replace(stops=tuple(fall.stops.stops)), bend.about),
        )  # fmt: skip
        node, carried = self._made.get(key, (None, ()))
        if node is None or obj in carried:
            node, carried = self._made[key] = self._make(bend, named, relative), []
        at = len(carried)
        carried.append(obj)
        ma.wire(*last, node, f"ip[{at}].ig")
        ma.wire(held, self.places.parts.OWN[held.type][0], node, f"orggeom[{at}]")
        ma.put(node, f"gm[{at}]", *map(float, bend.mesh.T.ravel()), kind="matrix")
        self.shares.state(held, named, node, at, bend.shares, bend.given)
        return node, f"og[{at}]"

    def _make(self, bend: Pulled, named: str, relative: bool) -> Any:
        """The ``cluster``, or the ``softMod``, *bend* is, called *named*."""
        ma, places, kind = self.places.ma, self.places, "cluster" if bend.falloff is None else "softMod"
        of = lambda obj: places.made[places.nodes[obj]]  # noqa: E731
        node = ptk.MaCluster.make(ma, ma.free_name(named, kind), of(bend.handle), relative, kind)
        Shares.ease(places, node, bend.modifier, {"falloffRadius": bend.times})
        if bend.falloff is not None:
            bend.falloff.say(ma, node, bend.about and of(bend.about))
        if bend.bound_to is not None:
            ma.wire(of(bend.bound_to), "wim", node, "pm")
        elif not np.array_equal(bend.before, np.eye(4)):
            ma.put(node, "pm", *map(float, bend.before.T.ravel()), kind="matrix")
        if not np.array_equal(bend.rests, np.eye(4)):
            ma.put(node, "wcm", *map(float, bend.rests.T.ravel()), kind="matrix")
        return node


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
