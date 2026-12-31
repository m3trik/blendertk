# !/usr/bin/python
# coding=utf-8
"""How Blender's own IK stands a chain with a pole, by nothing but how far its goal is (schema
15.64).

Blender turns the chain as one, so that where it ends points at its goal and the way its pole
angle says points at its pole; then it solves, from there. So all the solve adds, the turn of
the chain's first bone past that aim and the turn (and size) of each bone after it, goes by the
goal's distance alone, whatever way the goal lies (measured in 5.1: a millionth of the chain
over chains held within limits, stiff, stretched, locked, posed and off any one plane). That is
an aim constraint and a few driven keys to any app that has the two.

An IK no pole holds bends its chain by as much, but turns it from where the chain starts by the
least turn that reaches (measured: alike to the last digit while the goal lies along the line the
chain starts on, a degree and a half off at 45 degrees from it for a knee that is a hinge). So a
chain whose pole is switched, two IKs of which each is muted as the other works, is one bend, and
says when its pole holds it (:meth:`IkReach.switched`).

The table is told in a scene of its own, on a copy that holds nothing but the IK: neither the
scene a person works in nor its goal is ever moved.

``import bpy`` and ``mathutils`` are deferred into the call bodies.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_graph_folds import IkFold, _RigGraphFoldsInternal
from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal
from blendertk.rig_utils._rig_utils import RigUtils


class IkReach:
    """How the bones of an IK chain with a pole stand at each distance of its goal."""

    #: How far a line between two places of the table may leave the solver midway: a turn in
    #: radians, a size in shares of itself; the least step, a share of the chain's length; and
    #: the step below which one that halving brings no nearer is the solver's own jump (it ends
    #: a step sooner there), which no table takes.
    NEAR, LEAST, JUMP = 1e-4, 1e-4, 1.0 / 256.0
    #: The table's ends, shares of the chain's length, and how many even steps lead to the
    #: whole of it: a goal at the chain's own start tells it no way, and no bone is stretched
    #: past five times its length (measured).
    START, STEPS, FAR = 0.02, 32, 8.0
    #: How a bone's settings hold an IK's turn of it, each at what it is where it holds none.
    _FREE = {f"{name}_{axis}": still for name, still in (("use_ik_limit", False), ("lock_ik", False), ("ik_stiffness", 0.0)) for axis in "xyz"}

    @classmethod
    def held(cls, bone: Any) -> bool:
        """Whether the pose bone *bone* holds what an IK makes of it: limits, locks, stiffness."""
        return any(getattr(bone, name) != still for name, still in cls._FREE.items())

    @staticmethod
    def stretches(con: Any, solved: Sequence[Any]) -> bool:
        """Whether the IK *con* sizes any of the bones *solved* it turns."""
        return con.use_stretch and any(bone.ik_stretch > 0.0 for bone in solved)

    @classmethod
    def plain(cls, owner: Any, con: Any) -> bool:
        """Whether any app's solver bends the chain of the IK *con* on the pose bone *owner* as
        Blender's does: one bone or two, held by nothing, its pole angle still, the second's own
        keys a hinge's (:meth:`hinged`)."""
        solved = IkFold.solved(owner, con)
        if len(solved) > 2 or cls.stretches(con, solved) or any(map(cls.held, solved)):
            return False
        if RigUtils.own_keys(solved[-1], ("rotate",)) and not cls.hinged(solved, con):
            return False
        return not _RigGraphFoldsInternal._driven_or_keyed(owner.id_data, con.path_from_id("pole_angle"))

    @classmethod
    def bends(cls, solved: Sequence[Any]) -> bool:
        """Whether the pose bones *solved*, as their own channels stand them, bend at all: a chain
        that starts straight, or of one bone, is bent by nothing but its pole."""
        stood = [bone.bone.matrix_local if bone.parent is None else bone.parent.bone.matrix_local.inverted() @ bone.bone.matrix_local for bone in solved]
        ways = [(rest @ bone.matrix_basis).to_3x3().normalized().col[1].copy() for rest, bone in zip(stood[1:], solved[1:])]
        return any(way.x * way.x + way.z * way.z > cls.HINGE**2 for way in ways)

    #: How far (radians) a joint's keys may turn it off its hinge, or near straight, and it be
    #: that hinge still.
    HINGE = 1e-3

    @classmethod
    def hinged(cls, solved: Sequence[Any], con: Any = None, prefers: Any = None) -> bool:
        """Whether its own channels turn the second of the two pose bones *solved* about the one
        hinge, to the one side of straight, wherever the IK *con* takes any part (at every
        frame, with none), the turn *prefers* off its rest among them. Blender's solve starts
        from there, so any other leaves the bend to each frame's own start, and to a jump
        where it goes through straight; another app's starts from the one angle its joint
        prefers. One bone bends at none."""
        if len(solved) != 2:
            return len(solved) < 2
        from mathutils import Vector

        first, second = solved
        root, dial = second.path_from_id(), con.path_from_id("influence") if con is not None else ""
        curves = [curve for curve in CoreUtils.animating_fcurves(second.id_data) if not curve.mute]
        turns = [curve for curve in curves if curve.data_path.startswith(f"{root}.rotation_")]
        shares = [curve for curve in curves if curve.data_path == dial]
        times = [key.co[0] for curve in (*turns, *shares) for key in curve.keyframe_points] or [0.0]
        rest = (first.bone.matrix_local.inverted() @ second.bone.matrix_local).to_quaternion()
        starts = [prefers] if prefers is not None else []
        for frame in range(math.floor(min(times)), math.ceil(max(times)) + 1):
            if all(curve.evaluate(frame) > 0.0 for curve in shares):
                starts.append(cls._own_turn(second, turns, frame))
        along = Vector((0.0, 1.0, 0.0))
        stood = [(rest @ start, along.cross(rest @ start @ along)) for start in starts]
        bent, hinge = max(stood, key=lambda at: at[1].length, default=(None, None))
        if bent is None or hinge.length <= cls.HINGE:
            return True
        hinge = hinge.normalized()
        for turn, side in stood:
            swung = turn @ bent.inverted()
            off = Vector(swung.axis).cross(hinge).length * math.sin(min(swung.angle, math.pi / 2.0)) if swung.angle > cls.HINGE else 0.0
            if off > cls.HINGE or side.dot(hinge) <= cls.HINGE:
                return False
        return True

    @staticmethod
    def _own_turn(bone: Any, curves: Sequence[Any], frame: float) -> Any:
        """The turn the pose bone *bone*'s own channels hold at *frame*, as *curves* play them."""
        from mathutils import Euler, Quaternion

        mode = bone.rotation_mode
        name = NodeUtils.TURNED_BY.get(mode, "rotation_euler")
        held = list(getattr(bone, name))
        for curve in curves:
            if curve.data_path.endswith(name):
                held[curve.array_index] = curve.evaluate(frame)
        if mode == "QUATERNION":
            return Quaternion(held).normalized()
        return Quaternion(held[1:], held[0]) if mode == "AXIS_ANGLE" else Euler(held, mode).to_quaternion()

    @classmethod
    def twist(cls, owner: Any, con: Any) -> float:
        """How far, in degrees, the IK *con* on the pose bone *owner* stands the bend of its chain
        off the plane through its pole (``_RigGraphNetworksInternal._ik_twist``), its goal at
        halfway from folded to straight: its whole solve's, whatever part of it the bones take
        and however straight they stand now. A pole angle keeps it as the goal moves (measured:
        within 0.004 degrees over five goals)."""
        from mathutils import Matrix

        solved = IkFold.solved(owner, con)
        with _Bench(owner, con, solved, float(con.pole_angle)) as bench:
            lengths = [bone.bone.length for bone in solved]
            stood = bench.stands(max(lengths) / sum(lengths))
            twist = _RigGraphNetworksInternal._ik_twist(stood[-1], len(stood), bench.pole, Matrix(NodeUtils.joint_turn(solved[-1].bone)).to_3x3().transposed())
        above = solved[0].parent  # at rest there, whatever its pose mirrors
        return twist if above is None else twist * math.copysign(1.0, above.matrix.determinant())

    @classmethod
    def limits_of(cls, armature: Any, bone: Any) -> Dict[Tuple[str, int], Tuple[Any, Any]]:
        """As ``RigUtils.limits_of``, how far the IK that turns the pose bone *bone* of *armature*,
        itself or the hidden twin it copies, may turn it, where that bends it as another app's
        solver does: with no pole, or at a fold (``IkFold.parts``). Of a chain Blender's own
        solver alone bends, ``bend`` holds what they make of it."""
        solved = RigUtils.switched_by(armature, bone) or bone
        if not any(getattr(solved, f"use_ik_limit_{axis}") for axis in "xyz"):
            return {}
        led = [(owner, con) for owner in armature.pose.bones for con in owner.constraints if con.type == "IK" and not con.mute and solved in IkFold.solved(owner, con)]
        if not any(con.pole_target is None and not cls.switched(owner) or IkFold.parts(owner, con) for owner, con in led):
            return {}
        out = {}
        for index, axis in enumerate("xyz"):
            if getattr(solved, f"use_ik_limit_{axis}"):
                ends = getattr(solved, f"ik_min_{axis}"), getattr(solved, f"ik_max_{axis}")
                sides = tuple(None if abs(abs(end) - math.pi) < 1e-6 else end for end in ends)
                if sides != (None, None):
                    out["rotation_euler", index] = sides
        return out

    @classmethod
    def switched(cls, owner: Any) -> Optional[Tuple[Any, Any]]:
        """``(the one with no pole, the one with it)`` of the two IKs that take the chain of the
        pose bone *owner* in turn: alike in all but their pole, what mutes each keyed or driven.
        ``None`` where it holds any other."""
        from blendertk.rig_utils._rig_graph_stacks import StackProgram

        muted = lambda con: _RigGraphFoldsInternal._driven_or_keyed(owner.id_data, con.path_from_id("mute"))  # noqa: E731
        held = [con for con in owner.constraints if con.type == "IK" and con.target is not None and (muted(con) or not con.mute)]
        if len(held) != 2 or not all(map(muted, held)) or (held[0].pole_target is None) == (held[1].pole_target is None):
            return None
        free, poled = sorted(held, key=lambda con: con.pole_target is not None)
        said = [{name: value for name, value in StackProgram.settings(con).items() if name != "pole_angle"} for con in (free, poled)]
        alike = said[0] == said[1] and (free.target, free.subtarget, free.influence) == (poled.target, poled.subtarget, poled.influence)
        return (free, poled) if alike else None

    @staticmethod
    def outplayed(owner: Any, con: Any) -> bool:
        """Whether *con* on the pose bone *owner* is an IK Blender never comes to: of those on one
        bone it solves by the first that takes any of its goal, and one before it always does."""
        solves = [one for one in owner.constraints if one.type == "IK" and one.target is not None and (one.target.type != "ARMATURE" or one.subtarget)]
        plays = lambda one, name: _RigGraphFoldsInternal._driven_or_keyed(owner.id_data, one.path_from_id(name))  # noqa: E731
        before = solves[: solves.index(con)] if con in solves else []
        return any(not one.mute and one.influence and not any(plays(one, name) for name in ("mute", "enabled", "influence")) for one in before)

    @classmethod
    def _alone(cls, owner: Any, con: Any, solved: Sequence[Any], free: Any = None) -> bool:
        """Whether the goal's distance alone says how *con* stands *solved*: nothing else that
        moves has a part in it. A bone past the first is where a solve starts from, so its own
        channels hold still; the first's turn is no part of it but where that bone holds what
        the solve makes of it, or where no pole holds the chain in turn (*free*, the IK that has
        none: :meth:`switched`), which takes the whole of its solve."""
        armature = owner.id_data
        if con.use_rotation or not con.use_location or con.ik_type != "COPY_POSE" or armature.pose.ik_solver != "LEGACY":
            return False
        first, after = solved[0], solved[1:]
        # A part of the solve is mixed over what a bone's own limit leaves of its turn.
        whole = con.influence == 1.0 and not _RigGraphFoldsInternal._driven_or_keyed(armature, con.path_from_id("influence"))
        if free is not None and not (whole and free.influence == 1.0):
            return False
        if RigUtils.moves_itself(first, ("rotate", "scale") if free is not None or cls.held(first) else ("scale",)) or any(map(RigUtils.moves_itself, after)):
            return False
        if not all(bone.bone.use_inherit_rotation for bone in after):  # it hangs in no frame of the chain's
            return False
        if cls.stretches(con, solved) and (
            any(abs(size - 1.0) > 1e-6 for bone in solved for size in bone.scale) or any(bone.bone.inherit_scale != "FULL" for bone in after)
        ):
            return False
        for bone in after if not cls.held(first) else solved:
            if any(one not in (con, free) and not one.mute and not cls.outplayed(bone, one) and not (whole and RigUtils.starts_solve(bone, one)) for one in RigUtils.rig_constraints(bone)):
                return False
        names = {bone.name for bone in solved}
        for bone in armature.pose.bones:  # chains that share a bone are solved as one
            for one in bone.constraints:
                if one not in (con, free) and one.type in ("IK", "SPLINE_IK") and not one.mute and not cls.outplayed(bone, one) and names & {held.name for held in IkFold.solved(bone, one)}:
                    return False
        roots = {f"{con.path_from_id()}.": ("",), **{f"{bone.path_from_id()}.": ("ik_", "use_ik_", "lock_ik_") for bone in solved}}
        roots.update({f"{bone.path_from_id()}.constraints[": ("",) for bone in after})
        dials = {con.path_from_id(name) for name in ("influence", "pole_angle")}
        dials.update(one.path_from_id("mute") for one in (con, free) if free is not None)
        anim = armature.animation_data
        for curve in (*CoreUtils.animating_fcurves(armature), *(anim.drivers if anim else ())):
            path = curve.data_path
            if path not in dials and not curve.mute and any(path.startswith(root) and path[len(root) :].startswith(names) for root, names in roots.items()):
                return False
        return True

    @classmethod
    def stated(cls, owner: Any, con: Any, free: Any = None) -> Dict[str, Any]:
        """How the IK *con* on the pose bone *owner* stands its chain, as a record says it
        (``params.bend``): ``aim``, the way in its first bone's own axes that is turned to the
        goal, and ``up``, the two of them the pole angle turns between, toward the pole;
        ``reach``, how far the goal stands from where the chain starts (meters, in the frame
        that bone hangs in), rising; and at each, by bone, ``turns`` (XYZ, radians), the first's
        past that aim, about its own axes, and each other's from the frame it hangs in; and
        ``sizes``, where any stretches. Empty where the distance alone does not say it
        (:meth:`_alone`). *free*: the IK with no pole that takes the chain in turn with it."""
        solved = IkFold.solved(owner, con)
        if not solved or con.pole_target is None or con.target is None or not cls._alone(owner, con, solved, free):
            return {}
        still = len(solved) == 1 and not cls.held(solved[0]) and not cls.stretches(con, solved)
        with _Bench(owner, con, solved) as bench:
            table = [(1.0, bench.at(1.0))] if still else cls._table(bench)  # one bone stands alike at any
            aim = bench.aim
        turns: List[List[List[float]]] = []
        for told in zip(*(row[0] for _share, row in table)):
            angles = None
            turns.append([])
            for turn in told:
                angles = turn.to_euler("XYZ", angles) if angles is not None else turn.to_euler("XYZ")
                turns[-1].append([round(v, 8) + 0.0 for v in angles])
        out = {"aim": [float(v) for v in aim], "up": [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], "reach": [share * bench.length for share, _row in table], "turns": turns}
        if cls.stretches(con, solved):
            out["sizes"] = [[round(size, 8) for size in told] for told in zip(*(row[1] for _share, row in table))]
        return out

    @classmethod
    def _table(cls, bench: "_Bench") -> List[Tuple[float, Any]]:
        """``[(share of the chain's length, how it stands there)]``, as near together as a line
        between two needs to be."""
        seen: Dict[float, Any] = {}

        def at(share: float) -> Any:
            if share not in seen:
                seen[share] = bench.at(share)
            return seen[share]

        ends = [cls.START + (1.0 - cls.START) * step / cls.STEPS for step in range(cls.STEPS + 1)] + [cls.FAR]
        due = [(low, high, math.inf) for low, high in zip(ends, ends[1:])]
        while due:
            low, high, was = due.pop()
            mid = (low + high) / 2.0
            (a, small), (b, large), (c, size) = at(low), at(high), at(mid)
            off = [one.slerp(two, 0.5).rotation_difference(three).angle for one, two, three in zip(a, b, c)]
            off += [abs((one + two) / 2.0 - three) for one, two, three in zip(small, large, size)]
            worst = max(min(v, abs(2.0 * math.pi - v)) for v in off)
            if worst > cls.NEAR and high - low > (cls.LEAST if worst < 0.85 * was else cls.JUMP):
                due += [(low, mid, worst), (mid, high, worst)]
        return sorted(seen.items(), key=lambda row: row[0])


class _Bench:
    """The bones of an armature on an object that holds one IK, its goal and its pole, in a scene of
    its own: at rest and held by nothing, as an object made anew has them, but the chain, which is given its own."""

    #: Which way the goal is stepped, and which way of that the pole stands: any will do.
    WAY, SIDE = (0.6, 0.0, 0.8), (0.0, 1.0, 0.0)
    #: What of a pose bone says where a solve starts from, and how it holds what one makes of it.
    CHANNELS, HOLDS = ("rotation_mode", "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale"), ("ik_", "use_ik_", "lock_ik_")

    #: What of an object says where it stands with none of its own: a landing's turn, undone but for the last digit
    #: of a single, which a solve tells to that digit.
    STANDS = ("rotation_mode", "delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale")

    def __init__(self, owner: Any, con: Any, solved: Sequence[Any], pole_angle: float = 0.0):
        self._owner, self._con, self._solved, self._angle = owner, con, solved, pole_angle
        places = [bone.bone.head_local for bone in solved] + [solved[-1].bone.tail_local]
        self.length = sum((b - a).length for a, b in zip(places, places[1:]))
        self.aim: Sequence[float] = ()

    def __enter__(self) -> "_Bench":
        import bpy
        from mathutils import Matrix, Vector

        armature = self._owner.id_data
        self._scene = bpy.data.scenes.new("reach")
        self._made = [bpy.data.objects.new("reach", held) for held in (armature.data, None, None)]
        try:
            self._rig, self._goal, self._pole = self._made
            self._rig.data = armature.data  # which gives it its bones at once
            self._rig.pose.ik_solver = armature.pose.ik_solver
            for one in self._made:
                self._scene.collection.objects.link(one)
            for name in self.STANDS:
                setattr(self._rig, name, getattr(armature, name))
            self._rig.matrix_world = Matrix.Identity(4)
            names = [bone.name for bone in self._solved]
            for bone in dict.fromkeys((*self._solved, self._owner)):
                here = self._rig.pose.bones[bone.name]
                holds = (name for name in bone.bl_rna.properties.keys() if name.startswith(self.HOLDS))
                for name in (*self.CHANNELS, *holds) if bone.name in names else ():  # the mode first: to set it spells the turn anew
                    setattr(here, name, getattr(bone, name))
                for held in bone.constraints:
                    if held == self._con:
                        own = here.constraints.copy(held)
                    elif held.type == "LIMIT_ROTATION" and bone.name in names:
                        here.constraints.copy(held)
            own.target, own.subtarget, own.pole_target, own.pole_subtarget = self._goal, "", self._pole, ""
            own.influence, own.pole_angle, own.mute = 1.0, self._angle, False
            self._names = names
            self._way, side = Vector(self.WAY), Vector(self.SIDE)
            # With no step taken the solver leaves the chain where it starts from: aimed.
            steps, own.iterations = own.iterations, 0
            self._start = Vector()
            self._start = self.stands(0.5)[0].head.copy()
            self._pole.location = self.pole = self._start + side * self.length
            aimed = self.stands(0.5)[0].matrix.to_3x3().normalized()
            self.aim = aimed.transposed() @ self._way
            self._aimed, own.iterations = aimed.transposed(), steps
        except Exception:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc: Any) -> None:
        import bpy

        for one in self._made:
            bpy.data.objects.remove(one)
        bpy.data.scenes.remove(self._scene)

    def stands(self, share: float) -> List[Any]:
        """The chain's bones with the goal *share* of its length away."""
        self._goal.location = self._start + self._way * share * self.length
        layer = self._scene.view_layers[0]
        layer.update()
        self._played = self._rig.evaluated_get(layer.depsgraph)
        return [self._played.pose.bones[name] for name in self._names]

    def at(self, share: float) -> Tuple[List[Any], List[float]]:
        """``(turns, sizes)`` of its bones with the goal there: the first's turn past the aim."""
        stood = [bone.matrix.to_3x3() for bone in self.stands(share)]
        turns = [self._aimed @ stood[0].normalized(), *(above.normalized().transposed() @ held.normalized() for above, held in zip(stood, stood[1:]))]
        sizes = [held.to_scale().x for held in stood]
        return [turn.to_quaternion() for turn in turns], [size / above for size, above in zip(sizes, (1.0, *sizes))]
