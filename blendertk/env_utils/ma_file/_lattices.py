# !/usr/bin/python
# coding=utf-8
"""A lattice deformer both ways: Maya's ``ffd`` (``ptk.MaLattice``) and Blender's Lattice.

The two bend a point alike where only the points of the cell it stands in bend it, each by
how near it stands (``ptk.MaLattice.piecewise_linear``, Maya's own default), and it stands
inside the lattice's rest: such an ``ffd`` is a Lattice object whose axes blend linearly,
and each mesh it bends wears a Lattice modifier. Blender's object holds its rest where it
stands; an ``ffd`` whose rest stands apart from its points (one keyed, the other still) is a
Lattice at the rest, all its points hooked to an Empty that is the lattice's transform.

Any other blend (Bernstein's over more points, a point bent beyond the rest) no Lattice of
Blender's gives: the lattice is then a wire cage whose vertices are its points, and each
mesh wears a node group (:class:`_Cage`) that bends it by Maya's formula, live with no
Python. Moving the cage or its vertices bends the mesh, as moving a Lattice does.

What moves a lattice's points in Maya moves them here: a Lattice takes shape keys, a Hook a
cluster and keys on its points; a cage, a mesh, takes whatever a mesh does (a skin, another
lattice, a delta mush), dressed by the same code.

What only Maya's node says (its reach, what it does past its rest) rides the Lattice's data
by Maya's name where it is not Maya's own default, and goes back while it still bends alike.

Blender's Lattice is a keyed one (``ptk.LatticeKeys``): the ``ffd`` that bends as it does is
told from its keys, and what only it says (which key, how many points) rides Maya's
``lattice`` shape by Blender's name, where the ``ffd`` alone would not say it is one.
"""

import math
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_groups import NodeGroup, NodeInputs, Wiring
from blendertk.env_utils.ma_file._curves import Curves
from blendertk.env_utils.ma_file._clusters import ClusterStating, Pulled
from blendertk.env_utils.ma_file._late_shapes import HOLD, TARGETS, Late, LateStating
from blendertk.env_utils.ma_file._point_keys import PointKeys
from blendertk.env_utils.ma_file._mushes import MUSH, Mushed, MushStating
from blendertk.env_utils.ma_file._nonlinears import Bent, NonlinearStating
from blendertk.env_utils.ma_file._shares import Shares
from blendertk.env_utils.ma_file._skin_shares import Eased, SkinShareStating
from blendertk.env_utils.ma_file._wires import Strung, WireStating
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._deform_numbers import DeformNumbers


class _Cage(NodeGroup):
    """The node group that bends a mesh as an ``ffd`` does, by a cage's vertices."""

    #: Its inputs after the mesh, named as Maya names them.
    INPUTS = (
        ("lattice", "NodeSocketObject", None),
        ("baseLattice", "NodeSocketObject", None),
        ("sDivisions", "NodeSocketInt", 2),
        ("tDivisions", "NodeSocketInt", 2),
        ("uDivisions", "NodeSocketInt", 2),
        ("local", "NodeSocketBool", True),
        ("localInfluenceS", "NodeSocketInt", 2),
        ("localInfluenceT", "NodeSocketInt", 2),
        ("localInfluenceU", "NodeSocketInt", 2),
        ("outsideLattice", "NodeSocketInt", 0),
        ("outsideFalloffDist", "NodeSocketFloat", 1.0),
        Shares.INPUT,
        ("envelope", "NodeSocketFloat", 1.0),
    )

    def __init__(self) -> None:
        super().__init__("maya_ffd", self.INPUTS, self._wired)

    @staticmethod
    def _wired(w: Wiring) -> None:
        """The formula of ``ptk.MaLattice.deform``, each value a node: a point's place in
        the rest (``at``), the window of points that bend it along each axis (``first``,
        ``degree``, ``u``), the sum of those points by Bernstein's weights (one Repeat zone
        over the points, one within it over a weight's factors), and how much of it the
        point takes past the rest (``share``)."""
        tree, held, node, one, each, three, parts = w.tree, w.given, w.node, w.one, w.each, w.three, w.parts

        def item(zone: Any, name: str) -> Tuple[Any, Any]:
            return zone[0].outputs[name], zone[1].inputs[name]

        position = node("GeometryNodeInputPosition")
        cage, rest = w.placed("lattice"), w.placed("baseLattice")
        into = node("FunctionNodeInvertMatrix", rest.outputs["Transform"])
        at = node("FunctionNodeTransformPoint", position, into)

        # the points that bend one, along each axis
        count = three(held["sDivisions"], held["tDivisions"], held["uDivisions"])
        reach = three(held["localInfluenceS"], held["localInfluenceT"], held["localInfluenceU"])
        window = node("GeometryNodeSwitch", held["local"], count, each("MINIMUM", reach, count), input_type="VECTOR")
        window = each("MAXIMUM", window, 1.0)
        degree = each("SUBTRACT", window, 1.0)
        along = each("MULTIPLY", each("ADD", at, 0.5), each("SUBTRACT", count, 1.0))
        cell = each("MINIMUM", each("MAXIMUM", each("FLOOR", along), 0.0), each("SUBTRACT", count, 2.0))
        first = each("SUBTRACT", cell, each("FLOOR", each("MULTIPLY", degree, 0.5)))
        first = each("MINIMUM", each("MAXIMUM", first, 0.0), each("SUBTRACT", count, window))
        u = each("DIVIDE", each("SUBTRACT", along, first), degree)

        # their sum, a turn a point
        ws, wt, wu = parts(window)
        turns = one("MULTIPLY", one("MULTIPLY", ws, wt), wu)
        points = w.repeat(turns, sum=("VECTOR", (0.0, 0.0, 0.0)))
        turn = points[0].outputs["Iteration"]
        row = one("FLOOR", one("DIVIDE", one("ADD", turn, 0.5), ws))
        which = three(
            one("SUBTRACT", turn, one("MULTIPLY", row, ws)),
            one("SUBTRACT", row, one("MULTIPLY", one("FLOOR", one("DIVIDE", one("ADD", row, 0.5), wt)), wt)),
            one("FLOOR", one("DIVIDE", one("ADD", row, 0.5), wt)),
        )
        # one's weight along each axis: ``degree`` factors, ``(degree - m + 1) / m * u`` for each
        # m up to its place, ``1 - u`` for the rest
        most = one("MAXIMUM", one("MAXIMUM", *parts(degree)[:2]), parts(degree)[2])
        factors = w.repeat(most, weight=("VECTOR", (1.0, 1.0, 1.0)))
        m = one("ADD", factors[0].outputs["Iteration"], 1.0)
        m = three(m, m, m)
        upto = lambda end: each("MINIMUM", each("MAXIMUM", each("ADD", each("SUBTRACT", end, m), 1.0), 0.0), 1.0)  # noqa: E731
        low, whole = upto(which), upto(degree)
        rise = each("MULTIPLY", each("DIVIDE", each("ADD", each("SUBTRACT", degree, m), 1.0), m), u)
        factor = each("ADD", each("MULTIPLY", low, rise), each("MULTIPLY", each("SUBTRACT", whole, low), each("SUBTRACT", 1.0, u)))
        factor = each("ADD", factor, each("SUBTRACT", 1.0, whole))
        so_far, next_one = item(factors, "weight")
        tree.links.new(each("MULTIPLY", so_far, factor), next_one)
        wx, wy, wz = parts(factors[1].outputs["weight"])
        px, py, pz = parts(each("ADD", first, which))
        index = one("ADD", px, one("MULTIPLY", held["sDivisions"], one("ADD", py, one("MULTIPLY", held["tDivisions"], pz))))
        sample = tree.nodes.new("GeometryNodeSampleIndex")
        sample.data_type, sample.domain = "FLOAT_VECTOR", "POINT"
        tree.links.new(cage.outputs["Geometry"], sample.inputs["Geometry"])
        tree.links.new(node("GeometryNodeInputPosition"), next(s for s in sample.inputs if s.enabled and s.name == "Value"))
        tree.links.new(one("ROUND", index), sample.inputs["Index"])
        placed = next(s for s in sample.outputs if s.enabled)
        weight = one("MULTIPLY", one("MULTIPLY", wx, wy), wz)
        so_far, next_one = item(points, "sum")
        tree.links.new(each("ADD", so_far, each("MULTIPLY", placed, three(weight, weight, weight))), next_one)
        bent = points[1].outputs["sum"]

        # how much of it a point takes past the rest
        beyond = each("MAXIMUM", each("SUBTRACT", each("ABSOLUTE", at), 0.5), 0.0)
        bx, by, bz = parts(beyond)
        inside = one("LESS_THAN", one("MAXIMUM", one("MAXIMUM", bx, by), bz), ptk.MaLattice.FACE)
        fades = [one("MAXIMUM", one("SUBTRACT", 1.0, one("DIVIDE", b, held["outsideFalloffDist"])), 0.0) for b in (bx, by, bz)]
        near = one("MULTIPLY", one("MULTIPLY", fades[0], fades[1]), fades[2])
        near = one("MULTIPLY", near, one("GREATER_THAN", held["outsideFalloffDist"], 0.0))
        share = one("ADD", one("COMPARE", held["outsideLattice"], 1.0, 0.1), one("MULTIPLY", one("COMPARE", held["outsideLattice"], 2.0, 0.1), near))
        w.move(position, bent, w.times(one("MAXIMUM", inside, share), held[Shares.INPUT[0]], held["envelope"]))


CAGE = _Cage()


class Lattices:
    """The lattices of one file as they are made here (:class:`MaMaking`'s part)."""

    #: ``{what only Maya's node says: Maya's own as its lattice tool makes one}``.
    SAID = {"local": True, "localInfluenceS": 2, "localInfluenceT": 2, "localInfluenceU": 2, "outsideLattice": 0, "outsideFalloffDist": 1.0}

    def __init__(self, nodes: Any):
        """*nodes*: the scene's ``ptk.MaNodes``."""
        self.nodes = nodes
        self._plain: Dict[int, Any] = {}  # {a lattice shape's id: Blender's own Lattice that bends as it does}
        self._worn: List[Tuple[Any, Any]] = []  # [(a modifier made, the ffd it is)]

    def plain(self, held: Any) -> Optional["ptk.LatticeKeys"]:
        """Blender's own Lattice that bends as *held* does; ``None`` where none does."""
        if held.lattice.id not in self._plain:
            self._plain[held.lattice.id] = self._plainly(held)
        return self._plain[held.lattice.id]

    def _plainly(self, held: Any) -> Optional["ptk.LatticeKeys"]:
        if held.deforms and not (held.spread is not None and self.nodes.bent(self.nodes.of_node[held.lattice.parents[0]]) and not self._one_holds(held)):
            return None  # what moves its points holds none of a Lattice's: a mesh's points it does
        # Blender moves a point past the lattice with the nearest face; Maya leaves it alone.
        alike = held.node is None or held.spread is not None and held.outside == 0 and held.faces_stand
        encloses = alike or self.nodes.encloses(held)
        if held.keys is not None and (encloses is not False or max(held.spread or (1.0,)) > 1.0) and (not held.deforms or self._goes_back(held)) and (not held.played or held.keys.alike):
            return held.keys
        if held.node is None or encloses and held.piecewise_linear:
            return ptk.LatticeKeys((ptk.LatticeKeys.LINEAR,) * 3, held.divisions, held.first)
        return None

    def _one_holds(self, held: Any) -> bool:
        """Whether one cluster alone takes every point of *held*, each whole: hooked so, a Lattice
        is a rest that stands apart from the lattice that hook's object is (:meth:`tie`)."""
        uid = self.nodes.of_node[held.lattice.parents[0]]
        found = [] if self.nodes.shapes(uid) else ptk.MaDeforms(self.nodes.values, held.lattice, self.nodes.mesh(uid)).held()
        return len(found) == 1 and len(found[0][2]) == len(held.first) and bool((found[0][4] == 1.0).all())

    def _goes_back(self, held: Any) -> bool:
        """Whether what moves the points of *held* moves those of the Lattice it was told from."""
        uid, count = self.nodes.of_node[held.lattice.parents[0]], len(held.first)
        rows = [self.full(moves, count) for _at, _name, _weight, steps in self.nodes.shapes(uid) for _full, moves in steps]
        for _step, _held, points, _into, shares, _stood in ptk.MaDeforms(self.nodes.values, held.lattice, self.nodes.mesh(uid)).held():
            rows.append(self.full(dict(zip(points.tolist(), shares[:, None])), count))
        masked = any(self.nodes.shape_weights(uid, at)[1] for at, *_rest in self.nodes.shapes(uid))
        return all(held.keys.back(moves) is not None for moves in rows) and not (masked and held.keys.axes is not None)

    @staticmethod
    def full(moves: Mapping[int, Any], count: int) -> Any:
        """*moves*, by point, as a row a point of *count*."""
        rows = np.zeros((count, len(next(iter(moves.values()), (0.0,) * 3))))
        for point, move in moves.items():
            if point < count:
                rows[point] = move
        return rows

    def back(self, uid: int, moves: Mapping[int, Any]) -> Dict[int, Any]:
        """*moves*, by point of the lattice node *uid* is in the file, by point of its Lattice."""
        held = self.nodes.lattice(uid)[0]
        keys = self.plain(held)
        if keys is None or keys.axes is None:
            return dict(moves)
        rows = keys.back(self.full(moves, len(held.first)))
        return {point: rows[point] for point in np.flatnonzero(np.abs(rows).max(axis=1) > ptk.LatticeKeys.STILL).tolist()}

    def data(self, uid: int, name: str) -> Any:
        """What the object of node *uid*, part of a lattice, draws, named *name*: a Lattice
        where it holds the rest of a plain one (:meth:`plain`), a cage of wires where it holds
        the points of another; ``None`` (an Empty) for the other half of either."""
        import bpy

        held, part = self.nodes.lattice(uid)
        if self.plain(held):
            return None if part == "points" else self._lattice(held, name)
        if part == "rest":
            return None
        cage = bpy.data.meshes.new(name)
        cage.from_pydata(held.first, self._edges(held.divisions), [])
        return cage

    def _lattice(self, held: Any, name: str) -> Any:
        import bpy

        made = bpy.data.lattices.new(name)
        keys = self.plain(held)
        # Sized while an object holds it, it fills the unit cube it is in Maya, and that one
        # made by hand is; with none, its points stand one apart (``NodeUtils.lattice_cube``).
        holder = bpy.data.objects.new(name, made)
        for names, values in ((keys.COUNTS, keys.count), (keys.KINDS, keys.kinds)):
            for name, value in zip(names, values):
                setattr(made, name, value)
        bpy.data.objects.remove(holder)
        made.points.foreach_set("co_deform", keys.points.astype("f4").ravel())
        for said, value in self.said(held).items() if held.node is not None and held.keys is None else ():
            if value != self.SAID[said]:
                made[said] = value
        return made

    @staticmethod
    def said(held: Any) -> Dict[str, Any]:
        """What only Maya's node says of the lattice *held* (:attr:`SAID`), by Maya's names."""
        reach = {f"localInfluence{axis}": n for axis, n in zip("STU", held.reach)}
        return {"local": held.local, **reach, "outsideLattice": held.outside, "outsideFalloffDist": held.falloff}

    @staticmethod
    def _edges(divisions: Sequence[int]) -> List[Tuple[int, int]]:
        """The wires of a cage: each point to the next along each axis."""
        s, t, u = divisions
        at = np.arange(s * t * u).reshape(u, t, s)
        rows = [np.stack([a.ravel(), b.ravel()], 1) for a, b in ((at[..., :-1], at[..., 1:]), (at[:, :-1], at[:, 1:]), (at[:-1], at[1:]))]
        return [tuple(row) for row in np.concatenate(rows).tolist()]

    def wear(self, obj: Any, step: Any, uid: int) -> None:
        """Give *obj* the modifier that bends it as the ``ffd`` *step* of the mesh node *uid*
        draws does, in its place among what deforms it."""
        held, found = self.nodes.lattices.get(step.id), ptk.MaDeforms(self.nodes.values, self.nodes.nodes[uid].shape, self.nodes.mesh(uid)).bends(step)
        if held is None or found is None:
            return
        name = ptk.MaDeformNumbers.called(step.name)
        if self.plain(held):
            modifier = obj.modifiers.new(name, "LATTICE")
            modifier.strength, modifier.vertex_group = held.envelope, Shares.paint(obj, name, found[1])
        else:
            count = dict(zip(("sDivisions", "tDivisions", "uDivisions"), held.divisions))
            modifier = CAGE.wear(obj, name, {**count, **self.said(held), "envelope": held.envelope})
            Shares.wear(modifier, found[1])
        self._worn.append((modifier, held))

    def tie(self, objects: Dict[int, Any], shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Point each modifier at the lattice it bends by, once every object is made
        (*objects*, by node), hook each plain one whose rest stands apart to its transform,
        and say what each envelope keys (*shapes*, by :meth:`ptk.MaNodes.weighed`)."""

        def of(shape: Any) -> Any:
            return objects.get(self.nodes.of_node.get(shape.parents[0]))

        for uid, obj in objects.items():
            found = self.nodes.lattice(uid) if uid in self.nodes.nodes else None
            if found is not None and obj.data is not None:
                PointKeys.tie(obj, found[0].played, self.nodes, shapes)
            if found is None or found[1] != "rest":
                continue
            if obj.type == "LATTICE":
                hook = obj.modifiers.new("Hook", "HOOK")
                hook.object, hook.falloff_type = of(found[0].lattice), "NONE"
                hook.vertex_indices_set(range(len(obj.data.points)))
                hook.matrix_inverse = [list(row) for row in np.linalg.inv(NodeUtils.lattice_cube(obj))]
            else:
                obj.empty_display_type, obj.empty_display_size = "CUBE", 0.5
        for modifier, held in self._worn:
            bends, rest = of(held.lattice), of(held.base)
            if modifier.type == "LATTICE":
                modifier.object = rest or bends
            else:
                inputs = NodeInputs(modifier)
                inputs["lattice"], inputs["baseLattice"] = bends, rest or bends
            DeformNumbers.tie(modifier, held.node, self.nodes, shapes)


class _Bend:
    """One modifier the file states as an ``ffd``."""

    def __init__(self, modifier: Any, lattice: Any, rest: Any, said: Optional[Mapping[str, Any]] = None):
        self.modifier = modifier
        #: The object whose place is the lattice's, and the one whose place is its rest
        #: (one object, where they stand and move together).
        self.lattice, self.rest = lattice, rest
        self.said = dict(said or {})  # what the ``ffd`` holds past Maya's own (``Lattices.said``'s names)
        self.shares: Optional[Any] = None  # how much it takes of each point; ``None``: all of each

    @property
    def caged(self) -> bool:
        return self.modifier.type == "NODES"


class Bends:
    """What bends the meshes of the scene, as it is stated (:class:`MaStating`'s part): each
    Lattice object as a ``lattice`` shape, and each modifier that bends a mesh by one as an
    ``ffd``, where Maya bends it alike; each that is a ``nonLinear`` (``NonlinearStating``),
    a ``cluster`` (``ClusterStating``), a ``deltaMush`` (``MushStating``) or a shape no shape
    key gives (``LateStating``). One hidden in the view and in a render is its node switched off
    (``ptk.MaDeforms.OFF``), and left out where the file cannot hold it.

    A Lattice modifier is stated where its lattice is sent and wholly read (its points moved
    by shape keys, hooks and keys of their own, and by nothing else: :meth:`unsaid`), and
    nothing on its mesh but skins and what is stated here deforms it; a cage's
    (:class:`_Cage`) always is. Past a Lattice, Blender carries a
    point with the nearest face: the ``ffd`` is told as wide as what it bends, on every frame,
    unless its faces stand. Any other modifier is sampled with what else deforms its mesh."""

    #: How far off, in centimeters, a bend told in steps is said to be.
    TOLD_OFF = 1e-3

    def __init__(self, places: Any):
        """*places*: what states the scene (``ScenePlaces``, played)."""
        self.places = places
        self._found: Optional[Dict[Any, Dict[str, _Bend]]] = None  # {a mesh: {a modifier's name: its bend}}
        #: ``{a lattice's object: (its divisions, its points, what only Blender says of it)}``.
        self._told: Dict[Any, Tuple[Any, Any, Dict[str, Any]]] = {}
        #: ``{a lattice's object: (the object that holds its points, where they rest, what takes one
        #: of that there)}`` (``PointKeys.state``).
        self._plays: Dict[Any, Tuple[Any, Any, Tuple[Any, Any]]] = {}
        self._spreads: Dict[Any, Tuple[float, ...]] = {}  # how much wider each rest is told than its lattice
        self._unsaid: Dict[str, List[str]] = {}  # {the name of a lattice that lands still: what the file has nothing for}
        self._shapes: Dict[Any, Any] = {}  # {(an object, a part): its shape}
        self._made: Dict[Tuple[Any, str], Any] = {}  # {(an object, its modifier's name): the deformer it is stated as}
        self._ffds: Dict[Any, Tuple[Any, List[Any]]] = {}  # {what one is: (the ffd, the meshes it bends)}
        shares = Shares(places)
        self.shares, self.nonlinears, self.late = shares, NonlinearStating(places, shares), LateStating(places)
        self.clusters, self.mushes = ClusterStating(places, shares), MushStating(places, shares)
        self.wires = WireStating(places, shares)
        self.skins = SkinShareStating(places, self.late)

    # ------------------------------------------------------------------ which are
    @staticmethod
    def rested(obj: Any) -> bool:
        """Whether a deformer *obj* wears counts from its points as they rest, which it keeps
        for that: the deformer's to say, no setting a person gave."""
        return any(group.worn(modifier) for modifier in obj.modifiers for group in (MUSH, HOLD, *TARGETS))

    @staticmethod
    def placed(modifier: Any) -> bool:
        """Whether *modifier* bends its mesh by what stands in the scene by itself, and may be
        stated (:meth:`reads`): a lattice, a cage or a ``nonLinear``."""
        return modifier.type == "LATTICE" or CAGE.worn(modifier) or NonlinearStating.placed(modifier)

    @staticmethod
    def reads(obj: Any) -> Iterator[Tuple[str, Callable[[], Tuple[float, ...]]]]:
        """``(a modifier's name, what reads the numbers it bends by now)`` of each modifier of
        *obj* that may be stated: how much of its bend a lattice's or a cluster's gives, all a
        ``nonLinear``'s is set to."""
        for modifier in obj.modifiers if obj.type == "MESH" else ():
            read = DeformNumbers.reads(modifier)
            if read is not None:
                yield modifier.name, read

    def plugs(self, obj: Any, word: str) -> Optional[List[Tuple[Any, str, float, float]]]:
        """``[(a deformer, its attribute, a scale, an offset)]``: where the file holds the number
        *word* of *obj*'s modifiers (``ptk.MaChannels.deform_plugs``); ``None`` of one stated by
        the points it gives."""
        modifier, number = DeformNumbers.words(obj).get(word, (None, ""))
        if modifier is None:
            return []
        node = self._made.get((obj, modifier.name))
        if node is None:
            return None
        return [(node, *held) for held in self.nonlinears.factors.get(node.id, ())] if number == DeformNumbers.FACTOR else [(node, number, 1.0, 0.0)]

    def stated(self, modifier: Any) -> bool:
        """Whether *modifier* is stated as a deformer."""
        return modifier.name in self.of(modifier.id_data)

    def of(self, obj: Any) -> Dict[str, _Bend]:
        """``{a modifier's name: its bend}`` of what is stated of *obj*'s."""
        if self._found is None:
            self._found = {}
            self._find()
        return self._found.get(obj, {})

    def _find(self) -> None:
        """Work out what is stated (:attr:`_found`): what each mesh's modifiers read as, then
        each Lattice, as wide as all it bends, what is hidden only where nothing shown is."""
        found = {obj: self._read(obj) for obj in self.places.sent if obj.type == "MESH" and obj in self.places.nodes}
        read, reach, unsure = {obj: bends for obj, (bends, _early) in found.items() if bends}, {}, set()
        off = self.places.states.off
        shown = {bend.lattice for bends in read.values() for bend in bends.values() if not (bend.caged or off(bend.modifier))}
        for obj, bends in read.items():
            early = found[obj][1]
            plain = [bend for bend in bends.values() if not (bend.caged or bend.lattice in shown and off(bend.modifier))]
            played = self._bounds(obj, [bend for bend in plain if bend in early])
            for bend in plain:
                most = played[bend.modifier.name] if bend in early else self._reach(obj, bend.rest)
                reach[bend.lattice] = np.maximum(reach.get(bend.lattice, 0.0), most)
                if bend in early or not self._still_beside(obj, bend.rest):
                    unsure.add(bend.lattice)
        said = {}
        for bends in read.values():
            for bend in bends.values():
                if not bend.caged and bend.lattice not in said:
                    said[bend.lattice] = self._tell(bend, reach[bend.lattice], bend.lattice in unsure)
                    if said[bend.lattice] is None:
                        self._leave(bend.rest)
                if not bend.caged and said[bend.lattice] is not None:
                    bend.said = said[bend.lattice]
        self._found = read
        self._keep(lambda bend: bend.caged or said[bend.lattice] is not None)
        while self._keep(lambda bend: not (isinstance(bend, _Bend) and bend.caged) or self._holds(bend.lattice)):
            pass  # a cage that something not stated moves has no points the file holds

    def _keep(self, holds: Callable[[Any], bool]) -> bool:
        """Let go of each bend found that the file no longer *holds*, and of all that its mesh wears
        unless it is hidden; whether there was any."""
        lost = [(obj, name) for obj, bends in self._found.items() for name, bend in bends.items() if not holds(bend)]
        for obj, name in lost:
            if self.places.states.off(obj.modifiers[name]):
                self._found[obj].pop(name, None)
            else:
                self._found[obj] = {}
        return bool(lost)

    def _leave(self, lattice: Any) -> None:
        """Note what of the Lattice object *lattice* keeps what it bends from being stated so."""
        data, shown = lattice.data, [m for m in lattice.modifiers if not self.places.states.off(m)]
        others = [m.type.replace("_", " ").title() for m in shown if m.type != "HOOK"]
        why = [f"a modifier on its points: {name}" for name in others]
        if shown and not others:
            why.append("a hook that fades, turns points in part or has no object in the file")
        keyed = PointKeys.of(lattice)
        why += ["a driver on its points"] if keyed is None else []
        why += ["its Vertex Group"] if data.vertex_group else ["its Outside"] if data.use_outside else []
        if keyed and not why:
            why = ["keys on its points, kept where its Interpolation is Linear and what it bends stands within it"]
        if why:
            self._unsaid[lattice.name] = why

    def unsaid(self) -> List[str]:
        """What a log says of the lattices that land as they stand."""
        what = "still: the file holds nothing for what moves the points, so what was bent by that lands as a mesh of the result"
        return [ptk.MaUnread.told(self._unsaid, "lattice lands", "lattices land", what)] if self._unsaid else []

    def _holds(self, cage: Any) -> bool:
        """Whether all that moves the vertices of the object *cage* is stated, as a mesh's is."""
        from blendertk.anim_utils.deformation import Deformation

        found, places = self._found.get(cage, {}), self.places
        shown = [m for m in cage.modifiers if not (places.states.off(m) or Carried.is_effect(m) or places.moves_own(m) or m.name in found)]
        return not Deformation.absolute(cage) and all(m.type == "ARMATURE" and places.states.on(m) and m.object in places._arms(places.nodes[cage]) for m in shown)

    def _worked(self, modifier: Any) -> Any:
        """What *modifier* of a curve is stated as; ``None`` where it is nothing a curve is bent by as
        a mesh is (``ptk.MaDeforms.worked``)."""
        return self.wires.read(modifier, False) or self.clusters.read(modifier, False)

    def worked(self, obj: Any) -> bool:
        """Whether what is stated of a mesh too, and nothing else but shape keys, moves the points of the
        Curve object *obj*, or would where it is hidden."""
        line = obj.data.splines[0]
        if np.asarray(Curves.follow(line)).any() or line.type == "BEZIER":
            return False
        found, states = [(held, self._worked(held)) for held in obj.modifiers], self.places.states
        return any(bend for _held, bend in found) and all(states.off(held) or bend and states.whole(held) for held, bend in found)

    def work(self, obj: Any, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """Bend the curve *held* states, as it comes from *last*, as each modifier of *obj* does
        (:meth:`worked`)."""
        for modifier in obj.modifiers:
            bend = self._worked(modifier)
            if bend is not None:
                last = (self.wires if isinstance(bend, Strung) else self.clusters).state(obj, bend, held, last)
                self.note(modifier, last[0])
        return last

    def note(self, modifier: Any, node: Any) -> None:
        """Take the deformer *node* to be what *modifier* is stated as, and say there what shows it."""
        self._made[modifier.id_data, modifier.name] = node
        self.places.states.state(node, modifier)

    def _bent(self, modifier: Any, before: bool, skinned: bool) -> Any:
        """The deformer the *modifier* of a mesh is stated as, *before* it something that bends the mesh,
        or a skin, or neither; ``None`` where it is none, or the file cannot hold it."""
        stated = self._bend(modifier) or self.nonlinears.read(modifier, before)
        return stated or self.clusters.read(modifier, skinned) or self.mushes.read(modifier, skinned) or self.wires.read(modifier, skinned)

    def _read(self, obj: Any) -> Tuple[Dict[str, _Bend], List[_Bend]]:
        """``(what of obj's modifiers may be stated, those that something bends it before)``."""
        found, early, before, skinned, bent = {}, [], bool(obj.data.shape_keys), False, False
        states, eased = self.places.states, self.skins.read(obj)
        skins = [m for m in obj.modifiers if m.type == "ARMATURE" and not states.off(m)]
        drawer = self.places.surfaces.drawer(obj)
        for modifier in obj.modifiers:
            if Carried.is_effect(modifier) or self.places.moves_own(modifier) or modifier == drawer:
                continue
            if modifier.name in eased:  # the skin's own
                found[modifier.name] = eased[modifier.name]
                continue
            if states.off(modifier):
                bend = self._bent(modifier, before, skinned)
                if bend is not None:
                    found[modifier.name] = bend
                    early += [bend] if before else []
                continue
            if modifier.type != "ARMATURE":
                shown = states.whole(modifier)
                bend = (self._bent(modifier, before, skinned) or self.late.read(modifier, skinned, bent)) if shown else None
                if bend is None:
                    if shown and modifier.type == "LATTICE" and modifier.object in self.places.nodes:
                        self._leave(modifier.object)
                    return {}, []
                found[modifier.name] = bend
                if isinstance(bend, Late):  # what is held is the shape keys, until it is given
                    before, bent = bend.kind != "held", bent or not (bend.kind == "held" or bend.rests)
                    continue
                early += [bend] if before else []
            before, bent, skinned = True, True, skinned or modifier.type == "ARMATURE"
        if not self.late.whole(obj, found):
            return {}, []
        alone = skins and self.places.own_move(obj) is None
        if alone and self.places.nodes[obj].base is not None:  # its skin alone places it in the file: it stands elsewhere there before that
            last = max(obj.modifiers.find(m.name) for m in skins)
            if any(isinstance(found.get(modifier.name), (_Bend, Bent)) for modifier in list(obj.modifiers)[:last]):  # each other says itself where its mesh stood
                return {}, []
        return found, early

    def _bend(self, modifier: Any) -> Optional[_Bend]:
        """*modifier* as an ``ffd``; ``None`` where it is none or the file cannot hold it."""
        nodes = self.places.nodes
        if CAGE.worn(modifier):
            inputs = NodeInputs(modifier)
            said = {name: inputs[name] for name, _kind, _default in CAGE.INPUTS if name not in ("envelope", Shares.INPUT[0])}
            cage, rest = said.pop("lattice"), said.pop("baseLattice")
            count = [said.pop(name) for name in ("sDivisions", "tDivisions", "uDivisions")]
            whole = cage in nodes and cage.type == "MESH" and len(cage.data.vertices) == math.prod(count) and min(count) > 1
            played = PointKeys.of(cage) if whole else None
            if played is None or rest not in nodes:
                return None
            points = self.places.rows(cage.data.vertices, "co", 3, "f4").reshape(-1, 3)
            points = PointKeys.rest(self.places.centered(cage.data, points), played, count)
            self._told[cage] = tuple(count), points, {}
            center = self.places._center_of(cage.data)
            self._plays[cage] = cage, points, (np.ones(3), np.zeros(3) if center is None else center)
            bend = _Bend(modifier, cage, rest, said)
            bend.shares = Shares.read(modifier)
            return bend
        lattice = modifier.object if modifier.type == "LATTICE" else None
        if lattice is None or lattice not in nodes or not self._whole(lattice):
            return None
        bend = self._hooked(modifier, lattice)
        if bend is not None and modifier.vertex_group:
            bend.shares = Shares.of(modifier.id_data, modifier.vertex_group, modifier.invert_vertex_group)
        return bend

    def _hooked(self, modifier: Any, lattice: Any) -> Optional[_Bend]:
        """The Lattice *modifier* as an ``ffd``, by what holds the points of its *lattice*."""
        nodes = self.places.nodes
        hooks, states = self.places.hooks.worn(lattice), self.places.states
        if not hooks and not lattice.data.shape_keys:
            return _Bend(modifier, lattice, lattice)
        # all its points held by one other object: that is the lattice, this its rest
        hook = hooks[0] if len(hooks) == 1 and hooks[0].type == "HOOK" and not (states.off(hooks[0]) or states.plays(hooks[0]) or lattice.data.shape_keys) else None
        by = hook and hook.object
        whole = by in nodes and by.type == "EMPTY" and not (hook.subtarget or hook.vertex_group) and hook.strength == 1.0
        whole = whole and hook.falloff_type == "NONE" and len(set(hook.vertex_indices)) == len(lattice.data.points) and not self.places.plays(hook, "strength")
        if not whole:
            return _Bend(modifier, lattice, lattice) if self.places.hooks.bent(lattice) else None
        if not self._keys(lattice).linear or self._shapes.setdefault((by, "of"), lattice) is not lattice:
            return None
        at = np.column_stack((self._points(lattice), np.ones(len(lattice.data.points))))
        into = np.array(hook.matrix_inverse, "f8")
        if PointKeys.of(lattice) and np.abs(into[:3, :3] - np.diag(np.diag(into))[:3, :3]).max() > 1e-6:
            return None  # what a key moves along one axis goes along more there
        points = (at @ into.T)[:, :3]
        pivot = np.zeros(3) if nodes[by].pivot is None else nodes[by].pivot[0]  # what it holds is measured back from its own point
        self._told[by] = self._keys(lattice).count, points + pivot, {}
        self._plays[by] = lattice, points + pivot, (np.diag(into)[:3], into[:3, 3] + pivot)
        return _Bend(modifier, by, lattice)

    @staticmethod
    def _whole(lattice: Any) -> bool:
        """Whether the Lattice object *lattice* holds nothing but its points, and shape keys or keys
        of them."""
        from blendertk.anim_utils.deformation import Deformation

        data = lattice.data
        return not (Deformation.absolute(lattice) or data.vertex_group or data.use_outside or PointKeys.of(lattice) is None) and min(data.points_u, data.points_v, data.points_w) > 1

    def _points(self, lattice: Any, now: bool = False) -> Any:
        """Where the points of *lattice* stand, in its own space, before anything moves them, or as
        their keys have them *now*."""
        if lattice.data.shape_keys:
            return self.places.rows(lattice.data.shape_keys.reference_key.points, "co", 3, "f4").reshape(-1, 3).astype("f8")
        points, played = self.places.rows(lattice.data.points, "co_deform", 3, "f4").reshape(-1, 3).astype("f8"), PointKeys.of(lattice)
        if played and not now:
            times, plus = self._into(lattice)
            points = (PointKeys.rest(points * times + plus, played, [getattr(lattice.data, name) for name in ptk.LatticeKeys.COUNTS]) - plus) / times
        return points

    @staticmethod
    def _into(lattice: Any) -> Tuple[Any, Any]:
        """``(times, plus)`` that takes a point of the Lattice object *lattice* into its unit cube."""
        cube = NodeUtils.lattice_cube(lattice)
        times = 1.0 / np.diag(cube)[:3]
        return times, -cube[:3, 3] * times

    def _keys(self, lattice: Any, now: bool = False) -> "ptk.LatticeKeys":
        """The Lattice object *lattice*, its points (:meth:`_points`) in the unit cube of its rest."""
        (times, plus), data = self._into(lattice), lattice.data
        points = self._points(lattice, now) * times + plus
        kinds, count = ([getattr(data, name) for name in names] for names in (ptk.LatticeKeys.KINDS, ptk.LatticeKeys.COUNTS))
        return ptk.LatticeKeys(kinds, count, points)

    def _tell(self, bend: _Bend, reach: Any, unsure: bool) -> Optional[Dict[str, Any]]:
        """What the ``ffd`` of *bend*, whose Lattice bends what is within *reach* of its
        middle along each axis, holds (:attr:`_told` its points): what the lattice's data says
        of it where Maya's bends alike by that too, else each axis by its own points alone;
        ``None`` where none bends as it does. *unsure*: whether the file would not say of
        itself that all of it is within."""
        keys, apart = self._keys(bend.rest), bend.rest is not bend.lattice
        within = [0.5 if r <= 0.5 + ptk.MaLattice.FACE else float(r) for r in reach]
        if apart and max(within) > 0.5:
            return None  # what a face carries moves by the rest, and by the lattice's object
        hooks = self.places.hooks
        moves = [] if apart or not hooks.bent(bend.rest) else hooks.moves(bend.rest)
        played = [] if apart or not PointKeys.of(bend.rest) else [PointKeys.reach(bend.rest, keys.points, self._into(bend.rest))]
        told = None if apart else keys.told(within, also=moves + played)
        if not apart:
            if told is None or played and not told.alike or hooks.bent(bend.rest) and not hooks.tell(bend.rest, keys, told):
                return None  # a key on a point is one there, or one on each of the many that point comes to
            self._spreads[bend.rest] = told.spread
            self._plays[bend.rest] = bend.rest, keys.points, self._into(bend.rest)
            size = float(np.linalg.norm(self.places.nodes[bend.rest].world[0, :3, :3], axis=0).max())
            if told.off * size > self.TOLD_OFF:
                self.places.notices.append(f"{bend.rest.name} bends near the scene's curve, up to {told.off * size:.2g} cm off")
        wide = told is not None and max(told.spread) > 1.0
        divisions, points = self._told[bend.lattice][:2] if apart else (told.divisions, told.points)
        held = ptk.MaLattice(None, None, None, divisions, points)
        held.local, held.reach, held.spread, held.deforms = True, (2, 2, 2) if apart else told.reach, None if apart else told.spread, moves + played
        plain = held.reach == (2, 2, 2) and not wide and keys.linear
        if plain:
            data = bend.rest.data
            says = {name: data.get(name, value) for name, value in Lattices.SAID.items()}
            held.local, held.reach = bool(says["local"]), tuple(int(says[f"localInfluence{axis}"]) for axis in "STU")
            held.outside, held.falloff = int(says["outsideLattice"]), float(says["outsideFalloffDist"])
            if not held.piecewise_linear:
                held.local, held.reach, held.outside, held.falloff = True, (2, 2, 2), 0, 1.0
        stands = not apart and held.faces_stand
        if stands and max(within) > 0.5:
            held.outside = 0
        alone = plain and (stands and held.outside == 0 or not unsure)  # the file itself says so
        if apart:
            self._told[bend.lattice] = divisions, points, {} if alone else dict(zip(keys.KINDS, keys.kinds))
        else:
            self._told[bend.lattice] = divisions, points, {} if alone else keys.said(told)
        return Lattices.said(held)

    # ------------------------------------------------------------------ where they stand
    def _reach(self, obj: Any, rest: Any) -> Any:
        """How far from the middle of the unit cube *rest* holds any point of *obj* stands
        along each axis, on any frame."""
        world, over = self.places.nodes[obj].world, self.places.nodes[rest]
        points = self.places.centered(obj.data, self.places.rows(obj.data.vertices, "co", 3, "f4").reshape(-1, 3))
        return self._most(points, self.places.under(over.world, world, real=over.sized)) if len(points) else np.zeros(3)

    @staticmethod
    def _most(points: Any, frames: Any) -> Any:
        return np.max([np.abs(points @ frame[:3, :3].T + frame[:3, 3]).max(axis=0) for frame in frames], axis=0)

    def _bounds(self, obj: Any, bends: Sequence[_Bend]) -> Dict[str, Any]:
        """:meth:`_reach` of each of *bends*, which something bends *obj* before
        (:meth:`played`)."""
        most: Dict[str, Any] = {}
        for bend in bends:
            into, reach = np.linalg.inv(NodeUtils.lattice_cube(bend.rest)), np.zeros(3)
            for points, place in self.played(obj, bend.modifier, bend.rest):
                if len(points):
                    reach = np.maximum(reach, self._most(points, (into @ place)[None]))
            most[bend.modifier.name] = reach
        return most

    def played(self, obj: Any, modifier: Any, about: Any) -> Iterator[Tuple[Any, Any]]:
        """``(the points of obj as modifier finds them, obj's place in the object about)`` now
        and at each frame played: the scene is played for them."""
        scene = self.places.scene
        off = [(m, m.show_viewport) for m in list(obj.modifiers)[obj.modifiers.find(modifier.name) :]]
        with self.places.states.live([m for m, _shown in off]), CoreUtils.frames_played(scene) as go:
            try:
                for held, _shown in off:
                    held.show_viewport = False
                for frame in (None, *self.places.frames):
                    if frame is not None:
                        go(frame)
                    graph = CoreUtils._evaluated_depsgraph()
                    graph.update()
                    held, by = obj.evaluated_get(graph), about.evaluated_get(graph)
                    points = self.places.rows(held.data.vertices, "co", 3, "f4").reshape(-1, 3)
                    yield points, np.linalg.inv(np.array(by.matrix_world, "f8")) @ np.array(held.matrix_world, "f8")
            finally:
                for held, shown in off:
                    held.show_viewport = shown

    def _still_beside(self, obj: Any, rest: Any) -> bool:
        """Whether nothing moves *obj* or *rest*, or what holds one of them and not the other
        (``ptk.MaNodes.encloses`` asks the file the same)."""
        chains = []
        for held in (obj, rest):
            node, chain = self.places.nodes[held], []
            while node is not None:
                chain.append(node)
                node = node.above
            chains.append(chain)
        apart = [n for chain, other in (chains, chains[::-1]) for n in chain if n not in other]
        return not any(self._moves(node) for node in apart)

    def _moves(self, node: Any) -> bool:
        placed = not (node.bone or node.shown) and self.places.placing(node.obj)
        return placed or any(np.ptp(rows, axis=0).max() > 1e-6 for rows in node.place)

    # ------------------------------------------------------------------ as nodes
    def draw(self, node: Any, made: Any) -> bool:
        """State the part of a lattice *node*'s object is, if it is one, as a shape of *made*."""
        obj = node.obj
        self.of(obj)
        bends = [bend for held in self._found.values() for bend in held.values() if isinstance(bend, _Bend)]
        bend = next((bend for bend in bends if obj in (bend.lattice, bend.rest)), None)
        if bend is None:
            if obj.type != "LATTICE":
                return False
            keys = self._keys(obj)  # it bends nothing: its points as they are
            if min(keys.count) < 2:
                return False
            hooks = self.places.hooks
            bent = hooks.bent(obj)
            moves = hooks.moves(obj) if bent else []
            told = keys.told(near=math.inf, also=moves)
            still = bool(PointKeys.of(obj)) and not told.alike  # no key of it is one there
            if still:
                keys = self._keys(obj, now=True)
                told = keys.told(near=math.inf)
            if still or bent and not hooks.tell(obj, keys, told):
                self._leave(obj)
            self._told[obj] = told.divisions, told.points, {} if keys.linear else keys.said(told)
            if not still:
                self._plays[obj] = obj, keys.points, self._into(obj)
            self._lattice(obj)
        elif obj is bend.lattice:
            self._lattice(obj)
        else:
            self._rest(bend)
        return True

    def _lattice(self, obj: Any) -> Any:
        """The ``lattice`` shape of the object *obj*."""
        if (obj, "points") not in self._shapes:
            places, ma = self.places, self.places.ma
            made = places.made[places.nodes[obj]]
            if obj.type == "EMPTY":
                shape = ma.make("lattice", f"{made.name}Shape", made, 'setAttr -k off ".v"')
            else:
                shape = places._shape("lattice", made, obj)
            divisions, points, marks = self._told[obj]
            moved = obj in places.hooks.told or obj.type == "MESH" and (self.of(obj) or obj.data.shape_keys or places._arms(places.nodes[obj]))
            held = ma.make("lattice", f"{shape.name}Orig", made, 'setAttr -k off ".v"', 'setAttr ".io" yes') if moved else shape
            PointKeys.state(places, held, shape.name, divisions, points, self._plays.get(obj))
            for name, value in marks.items():
                ma.give(shape, name, value)
            if obj.type == "LATTICE":
                places._own(shape, obj.data, but=Lattices.SAID)
            self._shapes[obj, "points"] = shape
            if moved and obj.type == "LATTICE":
                last, keys = (held, "wl"), obj.data.shape_keys
                if keys and len(keys.key_blocks) > 1:
                    last = places._keys(held, last, obj, obj.data, [key.name for key in keys.key_blocks[1:]])
                ma.wire(*places.hooks.state(obj, held, last), shape, "li")
            elif moved:
                worn = [m for m in obj.modifiers if m.type == "ARMATURE" and places.states.on(m)]
                last = places.moved_by(made, shape, held, (held, "wl"), obj, obj.data, self.of(obj), places._arms(places.nodes[obj]), worn)
                ma.wire(*last, shape, "li")
        return self._shapes[obj, "points"]

    def _rest(self, bend: _Bend) -> Any:
        """The ``baseLattice`` shape of *bend*'s rest: its object's own; or where one object is
        both, that of a transform beside it where it stands still, and under it where it moves
        or is told wider than it (``ptk.LatticeKeys``)."""
        if (bend.rest, "rest") not in self._shapes:
            places, ma = self.places, self.places.ma
            node = places.nodes[bend.rest]
            made = places.made[node]
            if bend.rest is bend.lattice:
                spread = self._spreads.get(bend.rest, (1.0,) * 3)
                under = self._moves(node) or max(spread) > 1.0
                made = ma.make("transform", ptk.MaLattice.rest_name(made.name), made if under else places.made.get(node.above))
                if max(spread) > 1.0:
                    ma.put(made, "s", *spread, kind="double3")
                elif not under:
                    places._channels(node, made)
            self._shapes[bend.rest, "rest"] = ma.make("baseLattice", f"{made.name}Shape", made, 'setAttr ".ihi" 0', 'setAttr -k off ".v"')
        return self._shapes[bend.rest, "rest"]

    def state(self, obj: Any, modifier: Any, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """Bend what *last* gives of the mesh *held* (*obj*'s) as *modifier* does: by the
        ``ffd`` other meshes are bent by alike too, as Maya makes one of several.

        Returns:
            The ``ffd`` (or ``nonLinear``, or ``cluster``), and the plug that gives the mesh on.
        """
        out = self._state(obj, modifier, held, last)
        if isinstance(self.of(obj)[modifier.name], Eased):  # the skin's own: that says it (:meth:`note`)
            self._made[obj, modifier.name] = out[0]
        else:
            self.note(modifier, out[0])
        return out

    def _state(self, obj: Any, modifier: Any, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        ma, bend = self.places.ma, self.of(obj)[modifier.name]
        if isinstance(bend, Bent):
            return self.nonlinears.state(obj, bend, held, last)
        if isinstance(bend, Pulled):
            return self.clusters.state(obj, bend, held, last)
        if isinstance(bend, Mushed):
            return self.mushes.state(obj, bend, held, last)
        if isinstance(bend, Strung):
            return self.wires.state(obj, bend, held, last)
        if isinstance(bend, Late):
            return self.late.state(obj, bend, held, last)
        if isinstance(bend, Eased):  # said with the skin
            return last
        played = np.asarray(self.places.values["bend", obj, modifier.name], "f8").ravel()
        named = ptk.MaText.spelled(modifier.name)
        key = bend.lattice, bend.rest, named, tuple(bend.said.items()), tuple(played), DeformNumbers.driven(modifier), self.places.states.alike(modifier)
        ffd, bent = self._ffds.get(key, (None, ()))
        if ffd is None or obj in bent:
            ffd, bent = self._ffds[key] = ma.make("ffd", named), []
            for name, value in bend.said.items():
                if value != self.OWN.get(name, Lattices.SAID[name]):
                    ma.put(ffd, name, value)
            self.shares.ease(self.places, ffd, modifier)
            shape, rest = self._lattice(bend.lattice), self._rest(bend)
            for source, out, into in ((shape, "wm", "dlm"), (shape, "lo", "dlp"), (rest, "wm", "blm")):
                ma.wire(source, out, ffd, into)
        at = len(bent)
        bent.append(obj)
        ma.wire(*last, ffd, f"ip[{at}].ig")
        ma.wire(held, self.places.parts.OWN[held.type][0], ffd, f"orggeom[{at}]")
        self.shares.state(held, named, ffd, at, bend.shares)
        return ffd, f"og[{at}]"

    #: What an ``ffd`` node holds where nothing is said, where its tool makes it otherwise.
    OWN = {"local": False}
