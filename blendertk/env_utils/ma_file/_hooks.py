# !/usr/bin/python
# coding=utf-8
"""What holds a curve's own points, or a lattice's, both ways: Blender's *Hook* modifiers and
Maya's ``cluster``.

A hook takes a point where its object goes, wherever the curve itself does, so what runs down
the curve or lies along it goes too: a node group (``_clusters``) moves only what is drawn. A
cluster is that hook where it takes each of its points whole and counts them from where the
curve stands (``ptk.MaDeforms.holds``). A curve that moves is counted from as it moves, by a
``multMatrix`` of its own (``ptk.MaCluster.count``). One Maya's tool made counts from where its
curve stood then: where that has gone since, its points go as far again, by one more hook, after
the rest, to an empty that goes as the curve does (:meth:`Hooks._take_on`).

A hook has one *Strength*, a cluster an *Envelope* and a weight a point, so a cluster is a hook
for each weight of it, and those are one cluster again. In part a hook takes a point straight
there and a cluster along the arc of its handle's turn: one is the other where the handle does
not turn (``ptk.MaCluster.shares_evenly``).
"""

from typing import Any, Collection, Dict, Iterable, Iterator, List, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file._curves import Curves
from blendertk.env_utils.ma_file._lattices import Lattices
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor


class Hooks:
    """The hooks of one file's curves and lattices as they are made here (:class:`MaMaking`'s part)."""

    def __init__(self, nodes: Any):
        """*nodes*: the scene's ``ptk.MaNodes``."""
        self.nodes = nodes
        self._made: List[Tuple[Any, Any, Any, int]] = []  # [(a modifier made, its cluster, what takes a point into that, the curve's node)]
        #: ``{(a curve's node, where it was bound, the cluster where that is off at times): (what takes the points
        #: bound there on, those points)}`` (:meth:`_take_on`).
        self._gone: Dict[Tuple[int, Tuple[float, ...], int], Tuple[Any, List[int]]] = {}
        #: {a curve's name: what deforms it in the file, and is left there}
        self.left: Dict[str, List[str]] = {}

    def wear(self, obj: Any, uid: int, lattices: Any) -> None:
        """Give *obj* a hook for each cluster that holds points of the curve, or the lattice, node
        *uid* draws, for each share it takes of them (*lattices*: ``Lattices``, which say whose
        points those are)."""
        values, shape, gone = self.nodes.values, self.nodes.nodes[uid].drawn, {}
        rest = None if obj.type == "LATTICE" else ptk.MaCurveShape.rest(self.nodes.values, shape)
        for step, held, points, into, shares, stood in ptk.MaDeforms(self.nodes.values, shape, self.nodes.mesh(uid)).held():
            if rest is None:
                own = lattices.back(uid, dict(zip(points.tolist(), shares[:, None])))
                points, shares = np.array(list(own), "i8"), np.round([float(share[0]) for share in own.values()], 6)
            for share in sorted({*shares.tolist()}, reverse=True):
                modifier = obj.modifiers.new(self.nodes.given(self.nodes.scene.nodes[step.id]), "HOOK")
                taken = points[shares == share]
                modifier.vertex_indices_set((taken if rest is None else Curves.held_points(rest, taken)).tolist())
                modifier.strength = share
                self._made.append((modifier, held, into, uid))
            if stood is not None:
                always = not ptk.MaDeforms.off(values, step) and values.source(step, ptk.MaDeformNumbers.STATE) is None
                gone.setdefault((uid, tuple(stood), 0 if always else step.id), []).extend(Curves.held_points(rest, points).tolist())
        self._gone.update((key, (obj.modifiers.new(f"{obj.name}.gone", "HOOK"), rows)) for key, rows in gone.items())

    def tie(self, shapes: Dict[int, List[Tuple[Any, Any]]]) -> None:
        """Say what the envelope of each cluster keys (*shapes*, by ``ptk.MaNodes.weighed``)."""
        for modifier, held, _into, _uid in self._made:
            if self.nodes.values.source(held.node, "envelope") is not None:
                shapes.setdefault(self.nodes.weighed(held.node), []).append(((modifier.id_data, modifier.path_from_id("strength")), None))

    def steps(self) -> List[Tuple[List[Any], Any]]:
        """``[(the hooks that together are one cluster, it)]`` of each that is off at times."""
        found: Dict[Tuple[int, int], Tuple[List[Any], Any]] = {}
        for modifier, held, _into, uid in self._made:
            found.setdefault((uid, held.node.id), ([], held.node))[0].append(modifier)
        for (uid, _stood, step), (hook, _rows) in self._gone.items():
            if step:
                found[uid, step][0].append(hook)
        values = self.nodes.values
        return [(hooks, step) for hooks, step in found.values() if ptk.MaDeforms.off(values, step) or values.source(step, ptk.MaDeformNumbers.STATE) is not None]

    def leave(self, obj: Any, uid: int) -> None:
        """Tell what moves the points of *obj*, the curve node *uid* draws, and is no hook here:
        a skin aside, or clusters alone, which its rig's build binds (``RigGraphBuilder``) where the
        curve is where they were bound."""
        shapes = self.nodes.nodes[uid].curves
        steps = self.nodes.mesh(uid).deforms if shapes else []
        kinds = {step.type for step in steps} - {"skinCluster"}
        held = ptk.MaDeforms(self.nodes.values, shapes[0], self.nodes.mesh(uid)).held() if kinds == {"cluster"} and len(shapes) == 1 else None
        if held is not None and all(stood is None for *_held, stood in held):
            return
        if kinds:
            over = ptk.MaDeforms(self.nodes.values, shapes[0], self.nodes.mesh(uid))
            told = [(step.type, step.type == "softMod" and over.unpulled(step)) for step in steps if step.type in kinds]
            self.left[obj.name] = [f"{kind}: {why}" if why else kind for kind, why in told]

    def stand(self, landing: Any, bones: Dict[int, Tuple[Any, str]]) -> None:
        """Hook each to its handle, and say where that was as it was hooked, once everything
        stands as *landing* stood it. *bones*: ``{a node: (its armature, its bone)}``."""
        from mathutils import Matrix

        for modifier, held, into, uid in self._made:
            handle = self.nodes.of_node[held.handle.id]
            arm, bone = bones.get(handle, (None, ""))
            modifier.object = arm or landing.objects.get(handle)
            modifier.subtarget = bone
            modifier.matrix_inverse = Matrix(np.linalg.inv(landing.right_of(handle, arm)) @ np.reshape(into, (4, 4)).T @ landing.right_of(uid))
        for (uid, stood, _step), (hook, rows) in self._gone.items():
            self._take_on(hook, rows, landing.upright @ np.reshape(stood, (4, 4)).T @ landing.right_of(uid))

    @staticmethod
    def _take_on(hook: Any, rows: List[int], stood: Any) -> None:
        """Have *hook* take the points *rows* of its curve, which other hooks take, as far again as that has
        gone from where it *stood* as those were bound: by an empty that stands where its curve is, and
        is its child from there. Both in the world: a group over it all counts twice in Maya too.
        (No child of its own: one of a curve waits for the curve's points.)"""
        from mathutils import Matrix

        obj = hook.id_data
        stands = RigUtils.make_frame(f"{obj.name}.gone", kind="place")
        RigUtils._constraint(stands, "COPY_TRANSFORMS", obj)
        RigUtils._constraint(stands, "CHILD_OF", obj, inverse_matrix=Matrix(np.linalg.inv(stood)))
        hook.vertex_indices_set(rows)
        hook.object, hook.matrix_inverse = stands, Matrix.Identity(4)


class HookStating:
    """The Hook modifiers of the scene's curves that are stated as ``cluster`` deformers
    (:class:`MaStating`'s part)."""

    def __init__(self, places: Any):
        """*places*: what states the scene (``ScenePlaces``, played)."""
        self.places = places
        #: {a curve: (the frames, how far each of its points in the file stands at each from
        #: where what is stated moves it)}, of each whose handles do not go as its points
        #: take them (:meth:`sample`).
        self._apart: Dict[Any, Tuple[List[int], Any]] = {}
        #: ``{a Lattice object: what the ffd holds of it (``ptk.LatticeKeys.Told``)}`` (:meth:`tell`)
        self.told: Dict[Any, Any] = {}
        #: {a curve's name: how the handles that are keyed are held}
        self.played: Dict[str, List[str]] = {}
        self._left: Set[Tuple[Any, str]] = set()  # the hidden hooks no cluster is, each by its lattice and its name (:meth:`tell`)

    def bent(self, obj: Any) -> bool:
        """Whether something moves the points of the Curve, or the Lattice, object *obj*, and all that
        does is stated: its shape keys, then its hooks. Asked before the file is stated too: the
        nodes the hooks hang on are found then."""
        from blendertk.anim_utils.deformation import Deformation

        if not self.places.nodes:
            self.places.find(placed=False)
        if obj.type != "LATTICE" and (obj.type != "CURVE" or len(obj.data.splines) != 1):
            return False
        if self.worked(obj):
            return not Deformation.absolute(obj)
        worn, keyed = self.worn(obj), obj.data.shape_keys is not None and len(obj.data.shape_keys.key_blocks) > 1
        return bool(worn or keyed) and not Deformation.absolute(obj) and self._holds(obj, worn)

    def worn(self, obj: Any) -> List[Any]:
        """The modifiers of the Curve, or the Lattice, object *obj* the file is to hold: each but what takes the
        points of others on, and but a hidden one that is no cluster, which moves nothing."""
        states = self.places.states
        held = [modifier for modifier in obj.modifiers if not RigGraphExtractor.takes_on(obj, modifier)]
        return [modifier for modifier in held if not states.off(modifier) or (obj, modifier.name) not in self._left and self._holds(obj, [modifier])]

    def _holds(self, obj: Any, worn: List[Any]) -> bool:
        """Whether each of *worn*, modifiers of *obj*, is a cluster, or one with those it is beside."""
        states = self.places.states
        if not all(modifier.type == "HOOK" and (states.off(modifier) or states.whole(modifier)) for modifier in worn):
            return False
        whole = sum(map(len, self._hooks(obj, worn))) == len(worn) and all(self._node(hook) is not None and self._straight(hook) for hook in worn)
        shown = [hook for hook in worn if not states.off(hook)]
        return whole and self._goes_on(obj, shown) and all(self._goes_on(obj, [hook]) for hook in worn) and self._held(obj, worn) is not None

    def _hooks(self, obj: Any, worn: Collection[Any]) -> List[List[Any]]:
        """Those of *worn*, hooks of *obj*, that are one cluster together, for each (``RigGraphExtractor.hooks``)."""
        return RigGraphExtractor.hooks(obj, {hook.name: self.places.states.alike(hook) for hook in worn})

    def worked(self, obj: Any) -> bool:
        """Whether *obj* is a curve that is bent as a mesh is, by no hook (``Bends.worked``)."""
        return obj.type == "CURVE" and self.places.bends.worked(obj)

    def _taken_on(self, obj: Any, hook: Any) -> Optional[Any]:
        """What takes a point that *hook* takes on as the curve *obj* has gone since (``Hooks._take_on``),
        shown as that is; ``None`` where nothing does."""
        rows, after, alike = {*hook.vertex_indices}, list(obj.modifiers)[obj.modifiers.find(hook.name) + 1 :], self.places.states.alike
        return next((one for one in after if RigGraphExtractor.takes_on(obj, one) and rows & {*one.vertex_indices} and alike(one) == alike(hook)), None)

    def _goes_on(self, obj: Any, hooks: Collection[Any]) -> bool:
        """Whether what takes the points of *hooks* on (:meth:`_taken_on`) is a cluster's own law:
        each takes all of its points, whole, and no other does."""
        on = [(hook, self._taken_on(obj, hook)) for hook in hooks]
        rows = [row for hook in hooks for row in {*hook.vertex_indices}]
        for hook, one in on:
            if one is None:
                continue
            if len(rows) != len({*rows}) or not {*hook.vertex_indices} <= {*one.vertex_indices} or hook.strength != 1.0 or self.places.plays(hook, "strength"):
                return False
        return True

    def clusters(self, obj: Any) -> List[Tuple[List[Any], Any]]:
        """``[(the hooks that are one cluster, which points of the curve in the file each
        takes)]`` of each the file holds of the curve *obj*, which is :meth:`bent`: a hook that
        takes no point there (the outer handle of an open end alone) is none."""
        found = ((held, np.array(self._held(obj, held))) for held in self._hooks(obj, self.worn(obj)))
        return [(held, each) for held, each in found if each.any()]

    def rounds(self, obj: Any, line: Any) -> bool:
        """Whether *line*, a spline of the Curve object *obj*, goes home as one that comes round on few
        points (``Curves.goes``): nothing moves them, or all that does moves each as Maya would."""
        held = ptk.MaMesh()
        held.goes = Curves.goes(line)
        if held.goes is None or self.worked(obj):
            return False
        keyed = obj.data.shape_keys is not None and len(obj.data.shape_keys.key_blocks) > 1
        if not (obj.modifiers or keyed):
            return True
        if not self.bent(obj):
            return False
        rows = [taken.astype("f8")[:, None] for _hooks, each in self.clusters(obj) for taken in each]
        rows += [Lattices.full(dict(zip(at.tolist(), moves)), len(held.goes)) for _key, at, moves in self.places.moves(obj.data)] if keyed else []
        return all(np.abs(held.settled(row, 0.0) - row).max() <= self.NEAR * max(float(np.abs(row).max()), 1e-9) for row in rows)

    def states(self, modifier: Any) -> bool:
        """Whether *modifier*, of a Curve or a Lattice object, is stated: as a deformer, or as a part of one."""
        obj = modifier.id_data
        if not self.bent(obj):
            return False
        if self.worked(obj):
            return self.places.bends._worked(modifier) is not None
        held = [hook for hooks, _each in self.clusters(obj) for hook in hooks]
        return modifier in held or any(self._taken_on(obj, hook) == modifier for hook in held)

    def moves(self, lattice: Any) -> List[Any]:
        """How far each shape key of the Lattice object *lattice* takes each of its points, and each
        of its hooks that is not hidden may (as far as the lattice is long): a row a point, in its unit cube."""
        size = np.diag(NodeUtils.lattice_cube(lattice))[:3]
        count = len(lattice.data.points)
        keyed = [Lattices.full(dict(zip(at.tolist(), moves)), count) / size for _key, at, moves in self.places.moves(lattice.data)]
        shown = [hook for hook in self.worn(lattice) if not self.places.states.off(hook)]
        return keyed + [np.repeat(np.array(taken, "f8")[:, None], 3, 1) for taken in self._held(lattice, shown)]

    def tell(self, lattice: Any, keys: Any, told: Any) -> bool:
        """Take the Lattice object *lattice* (*keys*, its ``ptk.LatticeKeys``) to be stated as
        *told*, and say whether its hooks are clusters there: each point of that goes as those it is
        told from do, which where they turn is as a cluster takes it only if it is their middle; the
        rest of the hooks may only move (:meth:`_straight`). A hidden one that is none is left."""
        worn = self.worn(lattice)
        for hook, taken in zip(worn, self._held(lattice, worn)):
            own = np.array(taken, "f8")[:, None]
            shares = told.follows(own)
            apart = np.abs(told.follows(own * keys.points) - shares * told.points).max() > ptk.MaLattice.EVEN * 10.0
            part = (np.minimum(np.abs(shares), np.abs(shares - 1.0)) > ptk.MaLattice.EVEN).any()
            if (apart or part) and (self.places.plays(hook, "strength") or shares.min() < 0.0 or shares.max() > 1.0 + ptk.MaLattice.EVEN or not self._straight(hook, True) or not RigGraphExtractor.shares_evenly(lattice, hook)):
                if not self.places.states.off(hook):
                    return False
                self._left.add((lattice, hook.name))
        if self.bent(lattice):
            self.told[lattice] = told
        return True

    def follow(self, lattice: Any, moved: Dict[str, Any], masks: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """*moved* (``{a shape key: (the points of *lattice* it moves, by how much)}``) of the points
        the file has of it, and those of *masks* it has a use for: where the two are not alike, each
        key is told as far as its group lets it."""
        told, size, count = self.told[lattice], np.diag(NodeUtils.lattice_cube(lattice))[:3], len(lattice.data.points)
        out = {}
        for name, (at, moves) in moved.items():
            rows = Lattices.full(dict(zip(at.tolist(), moves)), count) / size
            if not told.alike:
                rows = told.follows(rows * (masks[name][1][:, None] if name in masks else 1.0))
            at = np.flatnonzero(rows.any(axis=1))
            at = at if len(at) else np.zeros(1, "i8")
            out[name] = at, rows[at]
        return out, masks if told.alike else {}

    def _node(self, hook: Any) -> Optional[Any]:
        target, nodes = hook.object, self.places.nodes
        if target is None or target.type != "ARMATURE" or not hook.subtarget:
            return nodes.get(target)
        return nodes.get((target, hook.subtarget))

    def _straight(self, hook: Any, part: bool = False) -> bool:
        """Whether what *hook* takes in part (*part*: it does, whatever its strength) goes straight there by the node its object is too:
        one that stands turned, and has a rotate axis or an orient beside that, turns by a share
        of each."""
        node, owner = self._node(hook), hook.object
        if hook.strength == 1.0 and not part and not self.places.plays(hook, "strength"):
            return True
        if node.owner.get(ptk.MaNodes.WITHIN) is not None:
            return False
        if not self._turned(owner):
            return True
        crossed = owner not in self.places.handles and self.places._crossed(node, node.above, self.places._orient_turn(node)) is not None
        return not crossed and self.places._given_axis(node) is None

    @staticmethod
    def _turned(owner: Any) -> bool:
        """Whether the object *owner* is turned by its own channels."""
        return {"QUATERNION": owner.rotation_quaternion.angle, "AXIS_ANGLE": owner.rotation_axis_angle[0]}.get(owner.rotation_mode, max(map(abs, owner.rotation_euler))) != 0.0

    def handles(self, objects: Iterable[Any]) -> Iterator[Any]:
        """The Empties, turned, that a hook of *objects* takes a part of a point by."""
        for hook in (modifier for obj in objects if obj.type in ("CURVE", "LATTICE") for modifier in obj.modifiers if modifier.type == "HOOK"):
            owner = hook.object
            if owner is not None and owner.type == "EMPTY" and not owner.is_instancer and self._turned(owner) and (hook.strength != 1.0 or hook.vertex_group or self.places.plays(hook, "strength")):
                yield owner

    def rests(self, node: Any, world: Any) -> List[float]:
        """What a cluster counts a share of its handle *node* from (*Weighted Compensation
        Matrix*), where that stood at *world* as it was bound."""
        places, over = self.places, node.above
        above = np.eye(4) if over is None else places.upright @ np.array(over.obj.matrix_world, "f8") @ np.linalg.inv(places.right_of(over))
        rests = np.linalg.inv(above) @ world
        if node.pivot is not None:  # what a share is counted from is moved about the handle's pivot too
            rests[:3, 3] += (rests[:3, :3] - np.eye(3)) @ node.pivot[0]
        return rests.T.ravel().tolist()

    @staticmethod
    def reads(obj: Any) -> List[Tuple[str, Any]]:
        """``[(the name of a hook of *obj*, what reads its strength now)]``, of a curve's or a lattice's."""
        hooks = [m for m in obj.modifiers if m.type == "HOOK"] if obj.type in ("CURVE", "LATTICE") else []
        return [(hook.name, lambda hook=hook: (hook.strength,)) for hook in hooks]

    @staticmethod
    def _taken(lattice: Any, hook: Any) -> Any:
        """How much of each point of the Lattice object *lattice* its *hook* takes, at full strength."""
        taken, group = np.isin(np.arange(len(lattice.data.points)), hook.vertex_indices), lattice.vertex_groups.get(hook.vertex_group)
        if group is None:
            return taken
        shares = np.array([next((held.weight for held in point.groups if held.group == group.index), 0.0) for point in lattice.data.points], "f8")
        return taken * (1.0 - shares if hook.invert_vertex_group else shares)

    def _held(self, obj: Any, hooks: Collection[Any]) -> Optional[List[Any]]:
        """Which points of *obj*'s curve in the file each of *hooks* takes; ``None`` where one
        takes a part of one there. Of a lattice, how much of each, once it is told (:meth:`tell`)."""
        if obj.type == "LATTICE":
            rows = [self._taken(obj, hook) for hook in hooks]
            told = self.told.get(obj)
            return rows if told is None or told.alike else [told.follows(taken[:, None].astype("f8"))[:, 0] for taken in rows]
        count, out = len(Curves.rows(Curves.splines(obj.data)[0])), []
        for hook in hooks:
            taken = np.zeros((count, 3))
            taken[[row for row in hook.vertex_indices if row < count]] = 1.0
            shares = np.array(Curves.shape(Curves.placed(obj.data, taken)).points)[:, 0]
            whole = np.isclose(shares, 1.0, rtol=0.0, atol=1e-9)
            if not (whole | np.isclose(shares, 0.0, rtol=0.0, atol=1e-9)).all():
                return None
            out.append(whole)
        return out

    def state(self, obj: Any, held: Any, last: Tuple[Any, str]) -> Tuple[Any, str]:
        """Each hook of *obj*, whose curve or lattice *held* states as it comes to them, over what
        *last* gives of it: ``(the last cluster, the plug that gives the curve on)``."""
        ma, places = self.places.ma, self.places
        if self.worked(obj):
            return places.bends.work(obj, held, last)
        for held_by, each in self.clusters(obj):
            hook, taken = held_by[0], each.any(axis=0)
            node, curve = self._node(hook), places.nodes[obj]
            over, moves, back = node.above, places.is_moved(obj), np.linalg.inv(places.right_of(curve))
            back = back if obj.type == "CURVE" else NodeUtils.lattice_cube(obj) @ back
            into, stands = places.right_of(node) @ np.array(hook.matrix_inverse, "f8") @ back, places.upright @ np.array(obj.matrix_world, "f8") @ back
            beside, on = False, self._taken_on(obj, hook)
            if on is not None:  # from where it stood as it was bound
                stands = places.upright @ np.linalg.inv(np.array(on.object.constraints[1].inverse_matrix, "f8")) @ back
            elif moves and over is not None and not over.bone and curve.above is over and not places.placing(obj):
                # what hangs with its handle under what moves them both: Maya's *Relative*, where that handle rests in its own frame
                stands = places.right_of(over) @ np.linalg.inv(places.upright @ np.array(over.obj.matrix_world, "f8")) @ stands
                beside = np.allclose(into, stands, rtol=0.0, atol=1e-5 * max(1.0, float(np.abs(into[:3, 3]).max())))
            elif not moves:  # as the file says it: off that by a single's last digit, it would have gone from where it was bound
                stands = places._stands(places.made[curve])
            named = ma.free_name(ptk.MaText.spelled(hook.name), "cluster")
            counted = None if moves and not beside and on is None else stands.T.ravel().tolist()
            points = None if taken.all() else np.flatnonzero(taken).tolist()
            keys = places.replays.keys(obj, hook.path_from_id("strength")) if places.span else ()
            shares, rests = [], None
            part = each.dtype != bool and not np.isin(each, (0.0, 1.0)).all()
            if keys or part or any(one.strength != 1.0 for one in held_by):
                shares = [hook.strength] if len(held_by) == 1 and not part else (np.array([one.strength for one in held_by]) @ each)[taken].tolist()
                rests = self.rests(node, stands @ np.linalg.inv(into))
                points = np.flatnonzero(taken).tolist() if len(held_by) > 1 or part else points
            last = places.parts.cluster(held, last, named, places.made[node], points, places.made[curve], into.T.ravel().tolist(), counted, beside, shares, rests)
            if keys:
                played = np.asarray(places.values["bend", obj, hook.name], "f8").ravel()
                places.animate(last[0], "en", f"{last[0].name}_envelope", "animCurveTU", played, keys)
            if last[0].name != hook.name:
                ma.give(last[0], ptk.MaNodes.GIVEN_NAME, hook.name)
            places.bends.note(hook, last[0])
        return last

    #: How far a handle may stand from where its curve's own moves take it, of the curve's reach.
    NEAR = 1e-5

    def sample(self) -> None:
        """Read, at each frame, how far the handles of each curve that is :meth:`bent` stand
        from where the moves of their own points take them: Blender stands an *Automatic* or a
        *Vector* one by the points beside it. Where that is as linear as a weight or a cluster
        is, it is stated with them (``Curves.settled``) and nothing is left to read."""
        found = {node.obj: self._law(node.obj) for node in self.places.nodes.values() if not node.bone and node.obj.type == "CURVE" and self.bent(node.obj) and not self.worked(node.obj)}
        found = {obj: law for obj, law in found.items() if self._parts(obj, law)}
        if not found:
            return
        frames = list(range(self.places.span[0], self.places.span[1] + 1)) if self.places.span else []
        rows: Dict[Any, List[Any]] = {obj: [] for obj in found}
        with self.places.states.live(), CoreUtils.frames_played(self.places.scene) as go:
            for frame in frames or [None]:
                if frame is not None:
                    go(frame)
                graph = CoreUtils._evaluated_depsgraph()
                for obj, law in found.items():
                    data, held = obj.data, obj.evaluated_get(graph)
                    try:
                        stands = Curves.rows(Curves.splines(held.to_curve(graph, apply_modifiers=True))[0])
                    finally:
                        held.to_curve_clear()
                    moved = np.where(Curves.follow(data.splines[0])[:, None], stands - self._moved(obj, law, graph), 0.0)
                    # its points in the file, told from the curve at its own center
                    rows[obj].append(np.array(Curves.shape(Curves.placed(data, moved)).points))
        self._apart = {obj: (frames, np.array(at)) for obj, at in rows.items()}

    def _law(self, obj: Any) -> Tuple[Any, List[Tuple[Any, Any]], List[Tuple[Any, List[int]]]]:
        """What moves *obj*'s points as the file states it: ``(where they rest, [(a shape key,
        how far it moves each)], [(a hook, those it takes)])``."""
        data, count = obj.data, len(Curves.rows(Curves.splines(obj.data)[0]))
        blocks = list(data.shape_keys.key_blocks) if data.shape_keys else []
        keyed = {key.name: Curves.settled(data, Curves.key_rows(key)) for key in blocks}
        rest = keyed[blocks[0].name] if blocks else Curves.rows(Curves.splines(data)[0])
        keys = [(key, keyed[key.name] - keyed[key.relative_key.name]) for key in blocks[1:] if not key.mute]
        return rest, keys, [(hook, [row for row in hook.vertex_indices if row < count]) for hook in obj.modifiers if self.places.states.on(hook)]

    def _parts(self, obj: Any, law: Any) -> bool:
        """Whether *law* (:meth:`_law`) leaves a handle of *obj* elsewhere than Blender stands
        it: halfway to a key, or a step off by a hook."""
        rest, keys, hooks = law
        if not Curves.follow(obj.data.splines[0]).any():
            return False
        reach = max(float(np.ptp(rest, axis=0).max()), 1e-6)
        tried = [rest + moves / 2.0 for _key, moves in keys]
        for _hook, taken in hooks:
            for step in np.eye(3) * reach:
                tried.append(rest.copy())
                tried[-1][taken] += step
        return any(np.abs(Curves.settled(obj.data, rows) - rows).max() > self.NEAR * 10.0 * reach for rows in tried)

    def _moved(self, obj: Any, law: Any, graph: Any) -> Any:
        """Where *law* (:meth:`_law`) takes *obj*'s points now, by *graph*."""
        rest, keys, hooks = law
        rows = rest.copy()
        for key, moves in keys:
            rows += moves * key.value
        inward = np.linalg.inv(np.array(obj.evaluated_get(graph).matrix_world, "f8"))
        for hook, taken in hooks:
            target = hook.object.evaluated_get(graph)
            stands = np.array(target.matrix_world, "f8")
            if hook.object.type == "ARMATURE" and hook.subtarget:
                stands = stands @ np.array(target.pose.bones[hook.subtarget].matrix, "f8")
            into = inward @ stands @ np.array(hook.matrix_inverse, "f8")
            rows[taken] += hook.strength * self.places.states.works(hook) * (rows[taken] @ into[:3, :3].T + into[:3, 3] - rows[taken])
        return rows

    def play(self, obj: Any, shape: Any) -> None:
        """Key the points of the curve *shape* made of *obj* that :meth:`sample` read apart from
        where what is stated moves them: over that, as Maya moves a point of a curve it bends."""
        frames, apart = self._apart.get(obj, ((), np.zeros((1, 0, 3))))
        near = self.NEAR * max(float(np.ptp(Curves.rows(Curves.splines(obj.data)[0]), axis=0).max()), 1e-6)
        played = [(at, axis) for at, axis in np.argwhere(np.abs(apart).max(axis=0) > near).tolist()]
        for at, axis in played:
            plug, values = f"controlPoints[{at}].{'xyz'[axis]}Value", apart[:, at, axis]
            self.places.ma.put(shape, plug, float(values[0]))
            if len(frames):
                self.places.parts.play(shape, plug, frames, values)
        if played:
            self.places.parts.moved(shape)
            points = obj.data.splines[0].bezier_points
            names = {point.bl_rna.properties[name].enum_items[getattr(point, name)].name for point in points for name in Curves.HELD_BY if Curves._kind(point, name) in ptk.MaNodes.FOLLOWS}
            self.played[obj.name] = sorted(names)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
