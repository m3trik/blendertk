# !/usr/bin/python
# coding=utf-8
"""Solves that share bones: which of them a bone takes, in Maya and in Blender.

Maya solves one handle after the other and has a joint take the last of them that is on at all: a
part of it is mixed with what the joint holds of its own, never with another handle's solve. Which
is last is ``MaIk.chains``'s to say, and a rig graph's ``rank``. Blender solves a bone by the first
IK of its stack that takes any of its goal, and chains held by different bones one after the other,
the one that starts lower last, each from the pose the last left and mixed with that.

So a stack of two on one bone is Maya's two handles over one chain, told from the last solved. Any
other pair is built on twin chains, each of whose copies waits while a later one is on.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.rig_utils._ik_reach import IkReach
from blendertk.rig_utils._rig_graph_folds import IkFold
from blendertk.rig_utils._rig_graph_undo import HeldPart
from blendertk.rig_utils._rig_utils import RigUtils


class SharedSolves:
    """How a twin's copy says that it waits for others, and the order Blender solves chains in."""

    @staticmethod
    def waiting(share: str, others: Sequence[str]) -> str:
        """The strength of a copy that takes *share* where none of *others*, how much later ones do, is any.

        Example:
            >>> SharedSolves.waiting("b", ["o0"]), SharedSolves.waiting("b > 0", ["o0", "o1"]), SharedSolves.waiting("1.0", ["o0"])
            ('(b) * (o0 <= 0.0)', '(b > 0) * (max(o0, o1) <= 0.0)', 'o0 <= 0.0')"""
        if not others:
            return share
        on = others[0] if len(others) == 1 else f"max({', '.join(others)})"
        off = f"{on} <= 0.0"
        return off if share == "1.0" else f"({share}) * ({off})"

    @staticmethod
    def told(expression: str) -> Tuple[str, List[str]]:
        """``(share, others)`` of what :meth:`waiting` says; ``(expression, [])`` of any other.

        Example:
            >>> SharedSolves.told("(b > 0) * (max(o0, o1) <= 0.0)"), SharedSolves.told("o0 <= 0"), SharedSolves.told("b * 0.5")
            (('b > 0', ['o0', 'o1']), ('1.0', ['o0']), ('b * 0.5', []))"""
        try:
            body = ast.parse(expression.strip(), mode="eval").body
        except SyntaxError:
            return expression, []
        share, off = (ast.unparse(body.left), body.right) if isinstance(body, ast.BinOp) and isinstance(body.op, ast.Mult) else ("1.0", body)
        if not isinstance(off, ast.Compare) or not isinstance(off.ops[0], ast.LtE) or ast.unparse(off.comparators[0]) not in ("0", "0.0"):
            return expression, []
        others = off.left.args if isinstance(off.left, ast.Call) and ast.unparse(off.left.func) == "max" else [off.left]
        return (share, [one.id for one in others]) if all(isinstance(one, ast.Name) for one in others) else (expression, [])

    @staticmethod
    def lowest(solved: Sequence[Any]) -> List[int]:
        """How Blender orders the chain of pose bones *solved* among those that share some of its
        bones: by how deep it starts, then by how deep it ends, the deepest last."""
        return [len(solved[end].parent_recursive) for end in (0, -1)]


class _SharedSolvesBuilding:
    """The builder's: what of two solves that share bones each bone takes."""

    def _solved_after(self, record: Any) -> List[Any]:
        """The records whose solves take a joint that of *record* turns too, after it (``rank``)."""
        turned, rank = set(record.turned_ids()), record.params.get("rank", 1)
        return [
            other
            for other in self._rig.records
            if other.op in ("ik", "spline_ik") and other.params.get("rank", 1) > rank and not turned.isdisjoint(other.turned_ids())
        ]

    def _taken_after(self, record: Any, node_id: str, stands: bool = False) -> List[Any]:
        """How much of its solve each record after that of *record* gives the joint *node_id*: its
        turn, or where it *stands*, which a spline alone sets."""
        return [
            1.0 if (share := other.params.get("blend")) is None else share
            for other in self._solved_after(record)
            if node_id in other.turned_ids() and (not stands or other.op == "spline_ik" and self._roots(other.params) and other.target_ids()[0] == node_id)
        ]

    def _all_or_none(self, share: Any) -> bool:
        """Whether *share*, a number of a record, is never a part of a whole."""
        if share is None or not isinstance(share, Mapping) or ptk.RigGraph.is_keyed(share):
            return share is None or ptk.RigGraph.switches(share)
        fed = next((other for other in self._rig.records if other.target == share["plug"]), None)
        said = fed.params.get("expr") if fed is not None else None
        return bool(said) and not ptk.RigExpr.leaves(f"({said}) * (1.0 - ({said}))", None, 0.0, 0.0)

    def _plays_beside(self, record: Any, holder: Any, solved: Sequence[str]) -> bool:
        """Whether Blender, given the IK of *record* on the pose bone *holder* to turn the bones
        *solved*, has each of them take what Maya's joint does of it and of each solved after it: a twin
        of the chain takes it otherwise (:meth:`_taken_after`)."""
        for other in self._solved_after(record):
            if other.id not in self._solvers:
                return False
            con, owner = map(HeldPart.found, self._solvers[other.id][:2])
            theirs, share = [bone.name for bone in IkFold.solved(owner, con)], other.params.get("blend")
            if owner == holder:  # Blender comes to it first, and to this one where it takes nothing
                if not set(solved) <= set(theirs):
                    return False
            elif con.pole_target is None or record.params.get("constraints") and other.params.get("constraints"):  # as Blender had the two
                ours = [holder.id_data.pose.bones[name] for name in solved]
                if not self._all_or_none(None if share == 1.0 else share) or SharedSolves.lowest(ours) >= SharedSolves.lowest(IkFold.solved(owner, con)):
                    return False
            elif share not in (None, 1.0) or not self._solvers[other.id][2] or set(solved) & set(theirs) != {theirs[0]}:
                return False  # it would start from the pose this one leaves its knee in
        return True

    def _never_plays(self, record: Any, holder: Any) -> bool:
        """Whether the IK of *record* on the pose bone *holder* waits for one there that always works."""
        return any(other.params.get("blend") in (None, 1.0) and HeldPart.found(self._solvers[other.id][1]) == holder for other in self._solved_after(record) if other.id in self._solvers)

    @contextmanager
    def _set_aside(self, record: Any) -> Iterator[None]:
        """Have no IK solved after that of *record* work in the meantime: what that one is measured
        by is its own."""
        solves = [HeldPart.found(self._solvers[other.id][0]) for other in self._solved_after(record) if other.id in self._solvers]
        were = [con.mute for con in solves]
        for con in solves:
            con.mute = True
        try:
            yield
        finally:
            for con, was in zip(solves, were):
                con.mute = was


class _Solve(NamedTuple):
    """One solve of an armature: the constraint and the pose bone it is on, the bones that turn by
    it, first to last, by name, and the constraint of each that has it do so (its copy of a twin, or
    that solve itself)."""

    owner: Any
    con: Any
    turned: List[Any]
    by: Dict[str, Any]

    @property
    def key(self) -> Tuple[str, str, str]:
        return self.owner.id_data.name_full, self.owner.name, self.con.name

    def taken(self, name: str) -> Tuple[Any, Any]:
        """``(pose bone, constraint)``: what says how much of it the bone called *name* takes."""
        by = self.by[name]
        return (self.owner, by) if by == self.con else (next(bone for bone in self.turned if bone.name == name), by)


class _SharedSolvesReading:
    """The extractor's: which of the solves that share bones is solved after which, for Maya to play
    them as Blender does."""

    def _never(self, form: str, held: Sequence[Tuple[Any, Any]]) -> bool:
        """Whether *form*, of how strongly each constraint of *held* acts, each after its pose bone
        (:meth:`_influence`), is none at all times. Only asked: what the graph says of them is said later."""
        said: Dict[str, Dict[str, Any]] = {}
        was = self._read_so_far()
        expr = form.format(*(self._influence(owner, con, said)[0] for owner, con in held))
        self._go_back(was)
        read = set(ptk.RigExpr.names(expr))
        curves = {name: ptk.KeyCurve.from_dict(said[name]["keys"]) for name in read if "keys" in said.get(name, ())}
        if not curves:
            return not ptk.RigExpr.leaves(expr, dict.fromkeys(read, (-1e3, 1e3)), 0.0, 0.0)
        times = {time for curve in curves.values() for time in curve.times()}
        if any({curve.pre_infinity, curve.post_infinity} != {"constant"} for curve in curves.values()):  # it goes on past its keys
            import bpy

            first, last = min(times), max(times)
            shown = [bound + way * 2.0 * (last - first) for bound, way in ((first, -1), (last, 1))]
            times.update(range(int(min(shown[0], bpy.context.scene.frame_start)), int(max(shown[1], bpy.context.scene.frame_end)) + 1))
        times = sorted(times)
        times += [(a + b) / 2.0 for a, b in zip(times, times[1:])]
        return set(curves) == read and not any(abs(ptk.RigExpr.value(expr, {name: curve.evaluate(time) for name, curve in curves.items()})) > 1e-6 for time in times)

    def _in_turns(self, held: Sequence[Tuple[Any, Any]]) -> bool:
        """Whether the two solves *held*, each a constraint after its pose bone, never both work: of how
        strongly each does (:meth:`_influence`), which Blender holds from none up, one is always none."""
        return self._never("max({}, 0.0) * max({}, 0.0)", held)

    def _whole_or_none(self, owner: Any, con: Any) -> bool:
        """Whether *con* on *owner* never takes a part of what it solves."""
        return self._never("clamp({0}, 0.0, 1.0) * (1.0 - clamp({0}, 0.0, 1.0))", [(owner, con)])

    def _behind(self, owner: Any, con: Any) -> List[Any]:
        """The IKs of the pose bone *owner* before *con* that work while it would and turn other bones
        than it: Blender comes to *con* where they take nothing, and no *Priority* of Maya's says so of
        chains that start apart. Of two over one chain it does (:meth:`_rank_solves`)."""
        among = [one for one in owner.constraints if one.type == "IK" and one.target is not None and not self._is_idle(owner, one)]
        return [
            one
            for one in (among[: among.index(con)] if con in among else ())
            if IkFold.solved(owner, one) != IkFold.solved(owner, con) and not self._in_turns([(owner, one), (owner, con)])
        ]

    def _solves_of(self, armature: Any) -> List[_Solve]:
        """Each solve of *armature* that works or waits for one that does."""
        found, copies = [], {}
        for bone in armature.pose.bones:
            for con in bone.constraints:
                if RigUtils.copied_axes(con, armature, True) == "xyz":
                    copies.setdefault(con.subtarget, []).append((bone, con))
        for bone in armature.pose.bones:
            lone = IkFold.lone(bone)[1:]
            for con in bone.constraints:
                if con.type not in ("IK", "SPLINE_IK") and con not in lone or con.target is None or self._is_idle(bone, con):
                    continue
                solved = IkFold.solved(bone, con)
                held = [copies.get(twin.name, ()) for twin in solved]
                if solved and all(len({copy[0].name for copy in copied}) == 1 for copied in held):
                    solved = [copied[-1][0] for copied in held]
                    found.append(_Solve(bone, con, solved, {copied[-1][0].name: copied[-1][1] for copied in held}))
                elif solved:
                    found.append(_Solve(bone, con, solved, {one.name: con for one in solved}))
        return found

    def _rank_solves(self, armature: Any) -> None:
        """Tell which of the solves of *armature* that share bones is solved after which (``rank``),
        and why no handles of Maya's play two of them as Blender does, where none do.

        Decided 2026-12-30, by arms posed by hand: a pair of which the later takes a part, on two
        bones, stood 14 to 137 cm off in Maya, alike as it rested, so it is keyed, and named. (A twin
        chain for the first solve would play it live; it adds joints nobody made to a rig that
        hardly any has.)"""
        solves = self._solves_of(armature)
        for solve in [solve for solve in solves if solve.con.type == "IK" and IkReach.outplayed(solve.owner, solve.con)]:
            ahead = next(one for one in solves if one.owner == solve.owner and self._always_on(one.con))
            if ahead.turned != solve.turned or self._bends_alone(*ahead[:2]):  # no *Priority* says so of the two
                self._unplayed.add(solve.key)
                solves.remove(solve)
        under: Dict[Tuple[str, str, str], Set[int]] = {solve.key: set() for solve in solves}
        for at, one in enumerate(solves):
            for beside, other in enumerate(solves[:at]):
                shared = [name for name in one.by if name in other.by]
                if not shared:
                    continue
                turns = all(self._in_turns([solve.taken(name) for solve in (one, other)]) for name in shared)
                last = {self._takes_after(one, other, name, turns) for name in shared}
                over, first = (one, other) if last == {True} else (other, one)
                why = "" if turns or len(last) == 1 else "each of the two comes first on some of the bones they share"
                if not why and not turns:
                    why = self._played_apart(over, first, shared)
                if why:
                    self._parted.update({solve.key: why for solve in (one, other)})
                    continue
                self._sharing.update((solve.key for solve in (one, other)))
                under[over.key].add(at if first is one else beside)
                for name in shared if turns else ():
                    self._waited.setdefault((armature.name_full, first.by[name].path_from_id("influence")), set()).add(self._plug_of(over.by[name]))
                for name in shared:
                    copy = first.by[name]
                    if copy.mute and self._always_on(over.by[name]):  # with the copy of some of its axes before it
                        copied = [con for con in armature.pose.bones[name].constraints if con.type == copy.type and con.subtarget == copy.subtarget]
                        self._covered.update((armature.name_full, name, con.name) for con in copied)
        ranks: Dict[int, int] = {}

        def rank(at: int) -> int:
            if at not in ranks:
                ranks[at] = 1
                ranks[at] += max(map(rank, under[solves[at].key]), default=0)
            return ranks[at]

        self._ranks.update({solve.key: rank(at) for at, solve in enumerate(solves)})

    def _rank_of(self, owner: Any, con: Any) -> Dict[str, int]:
        """What the record of the solve *con* on the pose bone *owner* says of :meth:`_rank_solves`."""
        rank = self._ranks.get((owner.id_data.name_full, owner.name, con.name), 1)
        return {"rank": rank} if rank > 1 else {}

    @classmethod
    def _takes_after(cls, one: _Solve, other: _Solve, name: str, turns: bool) -> bool:
        """Whether the bone called *name* takes the solve *one* over *other*, where both are on; *turns*:
        they never are, so one waits for the other by its strength."""
        by = [solve.by[name] for solve in (one, other)]
        solver = [con.type in ("IK", "SPLINE_IK") for con in by]
        if all(solver) and one.owner != other.owner:
            return SharedSolves.lowest(one.turned) > SharedSolves.lowest(other.turned)
        if solver[0] != solver[1]:  # Blender solves a bone past its other constraints
            return solver[0]
        among = list((one.owner if all(solver) else one.owner.id_data.pose.bones[name]).constraints)
        first = among.index(by[0]) < among.index(by[1])
        if all(solver):  # by the first that takes any of its goal
            return first
        later = by[1] if first else by[0]
        return first == (later.mute or turns and cls._waits(later))

    @classmethod
    def _always_on(cls, con: Any) -> bool:
        """Whether *con* takes some of what it solves at all times."""
        return not con.mute and con.influence > 0.0 and not any(cls._set_apart(con, name) for name in ("influence", "mute"))

    @classmethod
    def _waits(cls, copy: Any) -> bool:
        """Whether *copy*, of a twin's turn, plays where those before it on its bone are off alone
        (``RigGraphBuilder._copy_solved``)."""
        driver = cls._driver(copy.id_data, copy.path_from_id("influence"))
        return driver is not None and driver.driver.type == "SCRIPTED" and bool(SharedSolves.told(driver.driver.expression)[1])

    def _plug_of(self, copy: Any) -> Optional[str]:
        """The plug that alone says how much of its solve *copy* gives, whatever it waits for."""
        driver = self._driver(copy.id_data, copy.path_from_id("influence"))
        if driver is None or driver.driver.type != "SCRIPTED":
            return None
        share, _others = SharedSolves.told(driver.driver.expression)
        read = [var for var in driver.driver.variables if var.name in ptk.RigExpr.names(share)]
        return self._var_plug(read[0]) if len(read) == 1 else None

    def _played_apart(self, over: _Solve, first: _Solve, shared: Sequence[str]) -> str:
        """Why no two handles of Maya's play *first* and *over* as Blender does, which has the bones
        *shared* take *over* while it is on; "" where two do."""
        by = over.by[shared[-1]], first.by[shared[-1]]
        if over.owner == first.owner:  # one stack: Blender comes to the next where the first takes none
            alike = over.turned == first.turned or not any(self._keyed(one.id_data, one.path_from_id(name)) for one in by for name in ("influence", self._switch(one)))
            return "" if alike else f"{by[0].name} of its bone works as it does, which Blender comes to first"
        if SharedSolves.lowest(over.turned)[0] < SharedSolves.lowest(first.turned)[0]:
            return f"{by[0].name} starts above it and has the last word, which no handle of Maya's has"
        if by[1].mute:
            return ""
        told = f"{by[0].name} of {self._label(over.owner)} and {by[1].name} of {self._label(first.owner)} turn the same bones, and Maya's handles know nothing of each other"
        if not self._whole_or_none(*over.taken(shared[-1])):
            return told
        if by[0].type != "IK" or by[1].type != "IK":
            return ""
        outer = first.turned[-1] in over.turned[-1].parent_recursive
        inner = over.turned[-1] in first.turned[-1].parent_recursive
        return "" if outer or inner and by[0].pole_target is not None and by[1].pole_target is not None else told
