# !/usr/bin/python
# coding=utf-8
"""What Blender says of a rig only through a mechanism, read back as the one record it is.

Blender's Spline IK neither rolls nor aims the joints it solves, so a spline chain that
turns them (Maya's advanced twist) is said as a mechanism: a solved chain the joints copy
whole, an up aim on each joint and a roll after it (``_RigGraphNetworksInternal._spline_mechanism``
builds one). Each is recognized here by its structure alone, never by a note left on it, so a
person's scene said the same way reads the same.
"""

from __future__ import annotations

import ast
import contextlib
import itertools
import math
import re
from typing import Any, Collection, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.core_utils.units import Units
from blendertk.node_utils._node_groups import NodeInputs
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._aim_matrix import AIM_SPACE
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._deform_numbers import DeformNumbers
from blendertk.rig_utils._rig_graph_folds import IkFold
from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal
from blendertk.rig_utils._rig_graph_splines import SPLINE_HANDLE, _RigGraphSplineReading
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shared_solves import SharedSolves


class _RigGraphMechanismsInternal(_RigGraphSplineReading):
    """Readers of the mechanisms a ``RigGraphExtractor`` folds into one record each. Each
    reading either takes the whole mechanism or leaves every part of it to be read as
    itself."""

    #: How near a read number must stand to the one the mechanism's rule says.
    _NEAR = 1e-6

    def _fold_splines(self, armature: Any) -> None:
        """Read each spline chain of *armature* that turns its joints as one ``spline_ik``:
        a Spline IK solving a chain no bone of which deforms, each bone of it copied whole
        (location, rotation and size, in world space) by one bone of a chain of the same
        length; on each copying bone, then, an up aim and a roll that follow the rule
        :meth:`_spline_twist` reads. What it reads is spent (``self._spent``,
        ``self._unseen``, ``self._consumed``)."""
        copiers: Dict[str, List[Any]] = {}
        for pose_bone in armature.pose.bones:
            held = [con for con in RigUtils.rig_constraints(pose_bone) if not con.mute]
            if held and self._copies_whole(held[0], armature):
                copiers.setdefault(held[0].subtarget, []).append(pose_bone)

        def fold(pose_bone: Any) -> None:
            for con in pose_bone.constraints:
                if con.mute or con.type != "SPLINE_IK" or con.target is None or con.chain_count < 2:
                    continue
                solved = [pose_bone]
                while len(solved) < con.chain_count and solved[0].parent is not None:
                    solved.insert(0, solved[0].parent)
                bones = [copiers.get(twin.name, [None])[0] for twin in solved]
                if (
                    len(solved) != con.chain_count
                    or any(len(copiers.get(twin.name, ())) != 1 for twin in solved)
                    or any(self._deforms(armature, twin.name) for twin in solved)
                    or any(b.parent != a for a, b in zip(bones, bones[1:]))
                ):
                    continue
                try:
                    self._fold_spline(armature, con, solved, bones, self._taken(armature, bones, con, self._turned(armature)))
                except ptk.RigRefusal:
                    continue

        self._one_by_one(armature.pose.bones, "the spline chain that ends at", fold)

    @staticmethod
    def _deforms(armature: Any, name: str) -> bool:
        """Whether the bone *name* moves the points of anything: it may, and a mesh *armature*
        bends holds a group of its name."""
        if not armature.data.bones[name].use_deform:
            return False
        bent = (obj for obj in armature.users_scene[0].objects if any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers)) if armature.users_scene else ()
        return any(name in obj.vertex_groups for obj in bent)

    def _fold_bends(self, armature: Any) -> None:
        """Take what stands the chain of an IK of *armature* at a fold as read with that IK
        (``IkFold.parts``), the helpers that hold it and those it is measured by with it."""

        def fold(pose_bone: Any) -> None:
            for con in pose_bone.constraints:
                parts = IkFold.parts(pose_bone, con)
                if not parts:
                    continue
                self._bent[armature.name_full, pose_bone.name, con.name] = parts
                self._spent.update((armature.name_full, bone.name, made.name) for bone, made in parts)
                for _bone, made in parts:
                    self._count(made.type)
                    self._unseen.update(held.name_full for held in (made.target, *IkFold.ends(made.target)))

        self._one_by_one(armature.pose.bones, "the bent chain that ends at", fold)

    def _fold_lone(self, armature: Any) -> None:
        """Read each bone of *armature* a builder solved by its goal's place and turn
        (``IkFold.lone``) as the ``ik`` of that one bone."""

        def fold(pose_bone: Any) -> None:
            pair = IkFold.lone(pose_bone)
            if not pair or any(map(self._in_part, pair)) or (armature.name_full, pose_bone.name, pair[1].name) in self._spent:
                return
            under = {"blend": 1.0} if RigUtils.own_keys(pose_bone, ("rotate",)) else {}  # keys beneath it, which turned down it lets play
            self._count(pair[1].type)
            self._spent.add((armature.name_full, pose_bone.name, pair[1].name))
            told = [f"{pair[1].type}:{armature.name}:{pose_bone.name}.{pair[1].name}"]
            self._read_lone(pose_bone, pair[1], self._anchor_id(pair[1].target, pair[1].subtarget), self._chain([pose_bone]), told, **under)

        self._one_by_one(armature.pose.bones, "the one-bone solve of", fold)

    def _fold_switches(self, armature: Any) -> None:
        """Read each IK or spline chain of *armature* taken in part as one ``ik`` or
        ``spline_ik`` with its ``blend`` (Maya's ``ikBlend``): a solver on a chain no bone of
        which deforms, which one of the same length takes a share of (:meth:`_taken`)."""
        copiers = self._turned(armature, self._covered)

        def fold(pose_bone: Any) -> None:
            for con in pose_bone.constraints:
                lone = con in IkFold.lone(pose_bone)[1:]
                if con.mute or not lone and (con.type not in ("IK", "SPLINE_IK") or con.chain_count < 1) or con.target is None or self._in_part(con):
                    continue
                if (armature.name_full, pose_bone.name, con.name) in self._spent or (armature.name_full, pose_bone.name, con.name) in self._parted:
                    continue  # one that turns its joints: read already (:meth:`_fold_splines`); or none of Maya's
                solved, count = [pose_bone], 1 if lone else con.chain_count
                while len(solved) < count and solved[0].parent is not None:
                    solved.insert(0, solved[0].parent)
                try:
                    taken = self._taken(armature, solved, con, copiers) if len(solved) == count else None
                except ptk.RigRefusal:
                    continue
                if taken is not None:
                    self._fold_switch(armature, con, solved, *taken)

        self._one_by_one(armature.pose.bones if copiers else (), "the switched chain that ends at", fold)

    @staticmethod
    def _turned(armature: Any, muted: Collection[Tuple[str, str, str]] = ()) -> Dict[str, List[Any]]:
        """``{bone: [(pose bone, its copy of the first one's turn), ...]}``, in the order each
        takes them (``RigUtils.copied_axes``), with those *muted* that wait for another
        (:meth:`_rank_solves`)."""
        copiers: Dict[str, List[Any]] = {}
        for pose_bone in armature.pose.bones:
            for con in pose_bone.constraints:
                if RigUtils.copied_axes(con, armature, (armature.name_full, pose_bone.name, con.name) in muted):
                    copiers.setdefault(con.subtarget, []).append((pose_bone, con))
        return copiers

    def _taken(self, armature: Any, solved: Sequence[Any], con: Any, copiers: Dict[str, List[Any]]) -> Optional[Tuple[List[Any], List[Tuple[Any, Any]], List[Tuple[str, int]], Dict[str, Any]]]:
        """``(bones, copies, drivers, params)`` where the chain *bones* takes a share of what
        *con* solves of the chain *solved*: each copies the turn of its twin there in its own
        axes (a Copy Rotation, local onto local in the owner's orientation, replacing), every
        one as strongly: a number, or a driver that reads one plug (``params.blend``). A copy
        of some of its axes before that one, whole wherever the share is above none, says those
        take the solve whole (``params.whole``). A spline's first bone stands where its twin
        does, so whole too, and one that fits its curve is sized as its twin. *copies*:
        ``(bone, constraint)``, all of those and each that holds a twin where its bone is held;
        *drivers*: ``(path, index)``, each that moves or sizes a twin as its bone's own
        channels do. ``None`` where no chain does.

        Raises:
            RigRefusal: A chain that does it any other way.
        """
        held = [copiers.get(twin.name, ()) for twin in solved]
        if not all(held):
            return None
        if any(len(copies) > 2 for copies in held) or any(self._deforms(armature, twin.name) for twin in solved):
            raise ptk.RigRefusal("a twin turns more than one bone, or a mesh")
        bones, copies = [copies[-1][0] for copies in held], [copies[-1][1] for copies in held]
        first = [copies[0][1] if len(copies) == 2 else None for copies in held]
        if any(NodeUtils.joint_over(b.bone) != a.bone for a, b in zip(bones, bones[1:])) or any(copies[0][0] != copies[-1][0] for copies in held):
            raise ptk.RigRefusal("the bones that copy are no chain")
        if not all(RigUtils.copied_axes(copy, armature, True) == "xyz" for copy in copies):
            raise ptk.RigRefusal("a bone copies part of its twin's turn alone")
        blend = self._switch_share(armature, copies)
        if not all(copy is None or self._takes_whole(armature, copy, blend) for copy in first):
            raise ptk.RigRefusal("a bone takes part of its twin's turn by another share")
        parts = [(bone, copy) for bone, pair in zip(bones, zip(first, copies)) for copy in pair if copy is not None]
        params: Dict[str, Any] = {"blend": blend}
        if any(first):
            params["whole"] = [RigUtils.copied_axes(copy, armature, True) if copy is not None else "" for copy in first]
        laid = SPLINE_HANDLE.modifier(con)
        if con.type == "SPLINE_IK" or laid is not None:
            stands = self._copied(armature, bones[0], solved[0], "COPY_LOCATION")
            off = con.use_chain_offset if laid is None else not NodeInputs(laid)["Root on Curve"]
            if (stands is None) != bool(off) or stands is not None and not self._takes_whole(armature, stands, blend):
                raise ptk.RigRefusal("the chain does not start where its twin does")
            sizes = [self._copied(armature, bone, twin, "COPY_SCALE") for bone, twin in zip(bones, solved)]
            fits = laid is None and con.y_scale_mode == "FIT_CURVE"
            if any((size is None) == fits or fits and self._share_of(armature, size) != 1.0 for size in sizes):
                raise ptk.RigRefusal("the chain is not sized as its twin")
            parts += [(bone, made) for bone, made in ((bones[0], stands), *zip(bones, sizes)) if made is not None]
        parts += [(twin, made) for bone, twin in zip(bones, solved) for made in self._placed_alike(bone, twin)]
        return bones, parts, [end for bone, twin in zip(bones, solved) for end in self._followed(armature, bone, twin, twin == solved[-1])], params

    @staticmethod
    def _copied(armature: Any, bone: Any, twin: Any, kind: str) -> Any:
        """The *kind* of copy *bone* takes of *twin*, whole and in the world; else None."""
        return next(
            (
                con
                for con in bone.constraints
                if con.type == kind and not con.mute and con.target == armature and con.subtarget == twin.name and con.owner_space == con.target_space == "WORLD" and con.use_x and con.use_y and con.use_z and not con.use_offset
            ),
            None,
        )

    @staticmethod
    def _placed_alike(bone: Any, twin: Any) -> List[Any]:
        """The constraints of *twin* that hold it where those of *bone* hold that one
        (``RigGraphBuilder._placed_as``)."""
        held = [(con.type, con.target, con.subtarget) for con in bone.constraints if con.type in IkFold.PLACING and not con.mute]
        return [con for con in twin.constraints if con.type in IkFold.PLACING and not con.mute and (con.type, con.target, con.subtarget) in held]

    def _followed(self, armature: Any, bone: Any, twin: Any, last: bool) -> List[Tuple[str, int]]:
        """``(path, index)`` of each driver that moves or sizes *twin* as the own channels of
        *bone* do (``RigGraphBuilder._follow``), or have it, the *last* of its chain, run as far as
        what hangs from that one stands. One that reads a bone there is none of did so before a person
        renamed it: Blender leaves such a path with the old name (5.1).

        Raises:
            RigRefusal: One that reads anything else.
        """
        def reads(told: str) -> bool:
            named = re.match(r'pose\.bones\["(.*)"\]\.(\w+)\[', told)
            return told.startswith(source) or named is not None and named[1] not in armature.pose.bones and named[2] in (path, "location" if last else path)

        out = []
        for path in ("location", "scale"):
            source = f"{bone.path_from_id(path)}[", *(f"{held.path_from_id('location')}[" for held in (bone.children_recursive if last and path == "scale" else ()) if NodeUtils.joint_over(held.bone) == bone.bone)
            for axis in range(3):
                fc = self._driver(armature, twin.path_from_id(path), axis)
                if fc is None:
                    continue
                if any(var.type != "SINGLE_PROP" or var.targets[0].id != armature or not reads(var.targets[0].data_path) for var in fc.driver.variables):
                    raise ptk.RigRefusal(f"{twin.name} is driven by more than its bone")
                out.append((fc.data_path, axis))
        return out

    def _spend(self, armature: Any, solved: Sequence[Any], bones: Sequence[Any], parts: Sequence[Tuple[Any, Any]], drivers: Sequence[Tuple[str, int]]) -> List[str]:
        """Take what makes the chain *bones* turn by its twins *solved* (:meth:`_taken`) as
        read: *parts*, its copies, and *drivers*. Returns their provenance."""
        for _bone, copy in parts:
            if self._driver(armature, copy.path_from_id("influence")) is not None:
                self._consumed.add((armature.name_full, copy.path_from_id("influence")))
        self._consumed.update((armature.name_full, path) for path, _axis in drivers)
        self._spent.update((armature.name_full, bone.name, copy.name) for bone, copy in parts)
        self._stood_for.update({(armature.name_full, twin.name): bone.name for twin, bone in zip(solved, bones)})
        return [*(f"{copy.type}:{armature.name}:{bone.name}.{copy.name}" for bone, copy in parts), *(f"driver:{armature.name}.{path}[{axis}]" for path, axis in drivers)]

    def _takes_whole(self, armature: Any, copy: Any, blend: Any) -> bool:
        """Whether *copy* is at its whole strength wherever the share *blend* of the solve
        (:meth:`_switch_share`) is above none."""
        try:
            taken = self._share_of(armature, copy, RigUtils.SWITCH_TAKEN)
        except ptk.RigRefusal:
            return False
        return taken == (blend if isinstance(blend, dict) else float(blend > 0.0))

    def _switch_share(self, armature: Any, copies: Sequence[Any]) -> Any:
        """The share of its solve every one of *copies* takes alike: a number, or
        ``{"plug": ...}`` where each is a driver reading that one plug as it is. Raises
        ``ptk.RigRefusal`` where they differ, or a key or another driver sets one."""
        shares = [self._share_of(armature, con) for con in copies]
        if any(share != shares[0] for share in shares):
            raise ptk.RigRefusal("the copies take shares apart")
        return shares[0]

    @staticmethod
    def _same_math(text: str, other: str) -> bool:
        """Whether two expressions say the same, however each spells its numbers (``0``, ``0.0``)."""

        def said(expression: str) -> str:
            tree = ast.parse(expression.strip(), mode="eval")
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and type(node.value) is int:
                    node.value = float(node.value)
            return ast.dump(tree)

        try:
            return said(text) == said(other)
        except SyntaxError:
            return False

    def _share_of(self, armature: Any, con: Any, form: str = "{0}") -> Any:
        """How strongly *con* acts: a number, or ``{"plug": ...}`` where a driver sets it by
        *form* of that one plug; of a copy that waits for solves after it, how strongly it does while
        none of them is on, which Maya tells by which is solved last (:meth:`_rank_solves`). Raises
        ``ptk.RigRefusal`` where a key or another driver does."""
        path = con.path_from_id("influence")
        if any(fc.data_path == path for fc in CoreUtils.animating_fcurves(armature)):
            raise ptk.RigRefusal("a key sets a share of the solve")
        fc = self._driver(armature, path)
        if fc is None:
            return round(float(con.influence), 9)
        said, others = SharedSolves.told(fc.driver.expression)
        waits = [var for var in fc.driver.variables if var.name in others]
        variables = [var for var in fc.driver.variables if var not in waits]
        if waits and not {self._var_plug(var) for var in waits} <= self._waited.get((armature.name_full, path), set()):
            raise ptk.RigRefusal("a copy waits for more than the solves after it")
        plain = fc.driver.type == "SCRIPTED" and RigUtils._driver_curve(fc) == ("{0}", [], ("", ""))
        if plain and waits and not variables:
            with contextlib.suppress(ValueError):
                return float(said)
        if not plain or len(variables) != 1 or not self._same_math(said, form.format(variables[0].name)):
            raise ptk.RigRefusal("a driver computes a share of the solve")
        plug = self._var_plug(variables[0])
        if plug is None:
            raise ptk.RigRefusal("a driver reads what no plug names")
        return {"plug": plug}

    def _fold_switch(self, armature: Any, con: Any, solved: Sequence[Any], bones: Sequence[Any], parts: Sequence[Tuple[Any, Any]], drivers: Sequence[Tuple[str, int]], params: Dict[str, Any]) -> None:
        """One ``ik`` or ``spline_ik`` on *bones* for what *con* solves of their twins *solved*,
        taken as *params* say (:meth:`_taken`)."""
        provenance = [f"{con.type}:{armature.name}:{solved[-1].name}.{con.name}", *self._spend(armature, solved, bones, parts, drivers)]
        self._spent.add((armature.name_full, solved[-1].name, con.name))
        for kind in [entry.split(":", 1)[0] for entry in provenance]:
            self._count(kind)
        target_id = self._anchor_id(con.target, getattr(con, "subtarget", ""))
        read = {"IK": self._read_ik, "SPLINE_IK": self._read_spline_ik}.get(con.type, self._read_lone)
        made = read(solved[-1], con, target_id, self._chain_beside(armature, solved, bones), provenance, **params)
        if made is not None:
            self._take_handle(made, armature, solved[-1], bones[-1])

    def _take_handle(self, made: Dict[str, Any], armature: Any, twin: Any, bone: Any) -> None:
        """Give the ``spline_ik`` *made*, taken in part, its ``handle``: the object held at the
        end of the solve by spaces that ride *twin*, the last bone it turns, and *bone*, the
        one that takes a share of that, over whatever else holds it (``RigGraphBuilder._hold_end``)."""

        for obj in self._scope:
            held = self._holds_there(obj, armature, {twin.name, bone.name})
            if not any(self._ridden(con.target)[0][1] == twin.name for con in held):
                continue
            made["sources"].append({"id": self._ensure_node(obj), "role": "handle"})
            for con in held:
                path = con.path_from_id("influence")
                if self._driver(obj, path) is not None:
                    self._consumed.add((obj.name_full, path))
                self._spent.add((obj.name_full, "", con.name))
                self._count(con.type)
                made["provenance"].append(f"{con.type}:{obj.name}.{con.name}")
            return

    @classmethod
    def _holds_there(cls, obj: Any, armature: Any, names: Collection[str]) -> List[Any]:
        """The last of the constraints of *obj*, those that put it where a builder's empty on one of
        the bones *names* of *armature* stands, and turn it so: over them nothing else acts."""

        def there(con: Any) -> bool:
            if con.type not in ("COPY_LOCATION", "COPY_ROTATION") or con.target is None:
                return False
            (above, name), between = cls._ridden(con.target)
            return bool(between) and above == armature and name in names

        held = [con for con in obj.constraints if not con.mute]
        return list(itertools.takewhile(there, reversed(held)))[::-1]

    @staticmethod
    def _ridden(stand: Any) -> Tuple[Tuple[Any, str], List[Any]]:
        """``((object, its bone's name or ""), the builder's own empties between)``: what *stand*
        rides, where it is an empty a builder stood on something, else itself."""
        name, between = "", []
        while stand is not None and stand.get("rig_graph") in (_RigGraphNetworksInternal.SPACE, _RigGraphNetworksInternal.FRAME) and RigRoot.above(stand) is not None:
            between.append(stand)
            stand, name = RigUtils.hangs_on(stand)
        return (stand, name), between

    def _chain_beside(self, armature: Any, solved: Sequence[Any], bones: Sequence[Any]) -> Tuple[List[str], Dict[str, Any]]:
        """The chain (:meth:`_chain`) of *bones*, which ends where that of their twins
        *solved* does: at the bone of it that stands there, else at its last's ``tip``."""
        joints = [self._ensure_bone(armature, bone.bone) for bone in bones]
        last, end = bones[-1].bone, solved[-1].bone
        near = max(end.length, 1e-9) * 1e-4
        ends = [kid for kid in last.children_recursive if NodeUtils.joint_over(kid) == last and not NodeUtils.is_transform_bone(kid) and (kid.head_local - end.tail_local).length <= near]
        tip = {} if ends else {"tip": [float(v) for v in last.matrix_local.inverted() @ end.tail_local]}
        if ends:
            joints.append(self._ensure_bone(armature, ends[0]))
        return joints, tip

    @staticmethod
    def _copies_whole(con: Any, armature: Any) -> bool:
        """Whether *con* puts its owner where a bone of *armature* is, whole."""
        return (
            con.type == "COPY_TRANSFORMS"
            and con.target == armature
            and bool(con.subtarget)
            and abs(con.influence - 1.0) < 1e-9
            and con.mix_mode == "REPLACE"
            and con.owner_space == con.target_space == "WORLD"
        )

    @staticmethod
    def _off_curve(owner: Any, con: Any) -> Dict[str, Any]:
        """What a ``spline_ik`` says of where its chain starts: nothing where the Spline IK
        *con* on the pose bone *owner* stands its first joint on the curve, ``carried`` where
        Chain Offset takes the whole curve along to that joint's own place, and
        ``root_on_curve`` off where it is Maya's that does so (``NodeUtils.MAYA_ROOT_PROP``)."""
        if not con.use_chain_offset:
            return {}
        return {"root_on_curve": False} if owner.get(NodeUtils.MAYA_ROOT_PROP) else {"carried": True}

    #: How far from one a curve point's radius, and from its bones' own a share of the
    #: curve, may stand and say nothing.
    SAID = 1e-6

    @classmethod
    def _fitted(cls, owner: Any, con: Any) -> Dict[str, Any]:
        """What a ``spline_ik`` says of how the Spline IK *con* on the pose bone *owner* sizes
        its chain: nothing where each bone keeps the length its own size draws it (Bone
        Original; None sizes none), ``stretch`` where the chain fits its curve (Fit Curve,
        Blender's default). A fitted chain says its ``shares`` where Even Divisions stands
        its joints otherwise than its bones' own lengths do, and its ``side``, the power of
        a bone's fit its X and Z take: Inverse Scale is -1, Volume Preservation minus half
        its bulge.

        Raises:
            RigRefusal: A sizing the graph has no word for: a curve whose radii size the
                bones, a bulge held between bounds.
        """
        curve = getattr(con.target, "data", None)
        if con.use_curve_radius and curve is not None:
            radii = [point.radius for spline in curve.splines for point in (*spline.points, *spline.bezier_points)]
            if any(abs(radius - 1.0) > cls.SAID for radius in radii):
                raise ptk.RigRefusal("its curve's radii size its bones")
        if con.y_scale_mode != "FIT_CURVE":
            return {}
        stretch: Dict[str, Any] = {"enabled": True, "mode": "arc_length"}
        if con.xz_scale_mode == "INVERSE_PRESERVE":
            stretch["side"] = -1.0
        elif con.xz_scale_mode == "VOLUME_PRESERVE":
            if con.use_bulge_min or con.use_bulge_max:
                raise ptk.RigRefusal("its bulge is held between bounds")
            if con.bulge > cls.SAID:
                stretch["side"] = -0.5 * float(con.bulge)
        if con.use_even_divisions:
            lengths, bone, count = [], owner.bone, int(con.chain_count)
            while bone is not None and (count <= 0 or len(lengths) < count):
                lengths.insert(0, float(bone.length))
                bone = bone.parent
            even = [at / len(lengths) for at in range(len(lengths) + 1)]
            if any(abs(a - b) > cls.SAID for a, b in zip(even, ptk.RigGraph.fit_shares(lengths))):
                stretch["shares"] = even
        return {"stretch": stretch}

    def _fold_spline(self, armature: Any, con: Any, solved: Sequence[Any], bones: Sequence[Any], taken: Any = None) -> None:
        """One ``spline_ik`` on *bones* for the Spline IK *con* solving *solved*, or on the
        chain that takes a share of them (*taken*, :meth:`_taken`); raises ``ptk.RigRefusal``
        where any part of the mechanism is not as its rule says."""
        label = lambda holder, what: f"{what.type}:{armature.name}:{holder.name}.{what.name}"  # noqa: E731
        provenance = [label(solved[-1], con)]
        spent = [(solved[-1].name, con.name)]
        drivers: List[str] = []
        unseen: List[Any] = []
        for twin, bone in zip(solved, bones):
            copy = RigUtils.rig_constraints(bone)[0]
            spent.append((bone.name, copy.name))
            provenance.append(label(bone, copy))
            for axis in range(3):  # a twin's size reads its bone's: the bone's own
                fc = self._driver(armature, twin.path_from_id("scale"), axis)
                if fc is not None:
                    drivers.append(fc.data_path)
                    provenance.append(f"driver:{armature.name}.{fc.data_path}[{axis}]")
        aims: List[Tuple[Any, Any]] = []
        rolls: List[Tuple[Dict[str, float], float]] = []
        for index, (twin, bone) in enumerate(zip(solved, bones)):
            rest = [c for c in RigUtils.rig_constraints(bone)[1:] if not c.mute]
            aim = rest.pop(0) if rest and rest[0].type == "TRACK_TO" else None
            roll = rest.pop(0) if rest and rest[0].type == "TRANSFORM" else None
            if rest:
                raise ptk.RigRefusal(f"{bone.name} holds more than its chain's turn")
            for made in (aim, roll):
                if made is not None:
                    spent.append((bone.name, made.name))
                    provenance.append(label(bone, made))
            aims.append((aim, self._up_aim(armature, aim, twin, index, len(bones), unseen, provenance)))
            rolls.append(self._roll(armature, bone, roll, drivers, provenance))
        params = self._spline_twist(aims, rolls, len(bones))
        sources = [{"id": self._anchor_id(con.target), "role": "curve"}]
        frames = [held for _aim, held in aims if held is not None]
        if frames:
            named = lambda frame: getattr(frame, "name_full", frame)  # noqa: E731
            starts = {named(start) for start, _end in frames}
            ends = {named(end) for _start, end in frames if end is not None}
            if len(starts) != 1 or len(ends) > 1:
                raise ptk.RigRefusal("a chain's joints aim at frames apart")
            end = next((end for _start, end in frames if end is not None), None)
            if isinstance(frames[0][0], str):  # the ids of what each points at
                params["up_ref"] = {"kind": "object", "role": "up_start", **({"end": {"role": "up_end"}} if end else {})}
                sources += [{"id": held, "role": role} for held, role in ((frames[0][0], "up_start"), (end, "up_end")) if held]
            else:
                params["up_ref"] = self._up_ref(frames[0][0], end, sources, unseen, provenance)
        if taken is None:
            chain, tip = self._chain(bones)
        else:  # the bones that turn are a hidden chain's own
            chain, tip = self._chain_beside(armature, bones, taken[0])
            provenance += self._spend(armature, bones, *taken[:3])
            params.update(taken[3])
            for key in ("aim_axis", "up_axis") if frames else ():  # told in its first joint's own axes, not its twin's
                params[key] = self._in_axes_of(taken[0][0], bones[0], params[key])
        for name in drivers:
            self._consumed.add((armature.name_full, name))
        self._spent.update((armature.name_full, owner, made) for owner, made in spent)
        self._unseen.update(obj.name_full for obj in unseen)
        for kind in [entry.split(":", 1)[0] for entry in provenance]:
            self._count(kind)
        made = self._emit("transform", "spline_ik", {"chain": chain, "channels": ["rotate"]}, sources, {**params, **self._off_curve(solved[-1], con), **tip, **self._end_said(solved[-1])}, provenance)
        if self._said(con):
            made["name"] = self._said(con)
        if taken is not None:
            self._take_handle(made, armature, bones[-1], taken[0][-1])

    @classmethod
    def _in_axes_of(cls, bone: Any, twin: Any, axis: Sequence[float]) -> List[float]:
        """The *axis* of *twin*, as the axis of *bone* it lies along where both rest."""
        from mathutils import Vector

        turn = bone.bone.matrix_local.to_3x3().normalized().inverted() @ twin.bone.matrix_local.to_3x3().normalized()
        return cls._rounded(turn @ Vector(axis))

    def _fold_ends(self, armature: Any) -> None:
        """Spend what holds a spline chain's handle at the end of its chain over what else holds
        that (``RigGraphBuilder._on_handle``): :meth:`_fold_handles` says it of the chain."""
        ends = {bone.name: self._said(con) for bone in armature.pose.bones for con in bone.constraints if con.type == "SPLINE_IK" and con.enabled}
        for obj in self._scope if ends else ():
            held = self._holds_there(obj, armature, ends)
            if held and len(held) < sum(not con.mute for con in obj.constraints) and CoreUtils.strip_dup_suffix(obj.name) == ends[self._ridden(held[-1].target)[0][1]]:
                self._spent.update((obj.name_full, "", con.name) for con in held)

    def _fold_handles(self) -> None:
        """Take what holds a spline chain's handle at its end into the chain's own record, as
        its ``handle``: Maya's solver holds it there. It is the node the chain's Spline IK is
        called after, held whole by the last bone that solves, or by the empty a builder stood on
        that (``RigGraphBuilder._end_stand``), and nothing else, or over what else holds it
        (:meth:`_fold_ends`)."""

        def on(source: str) -> Tuple[str, List[str]]:
            (stand, name), between = self._ridden(self._by_id.get(source, (None, ""))[0])
            return (self._bone_id(stand, name) if name else source), [self._id(empty) for empty in between]

        spent, stood = set(), set()
        for made in self._records:
            if made["op"] != "spline_ik" or not made.get("name"):
                continue
            last = made["target"]["chain"][-1 if made["params"].get("tip") else -2]
            armature, name = self._by_id[last]
            over = {obj: self._holds_there(obj, armature, {name}) for obj in self._scope if CoreUtils.strip_dup_suffix(obj.name) == made["name"]}
            obj = next((obj for obj, held in over.items() if held and all((obj.name_full, "", con.name) in self._spent for con in held)), None)
            if obj is not None and not any(source.get("role") == "handle" for source in made["sources"]):
                made["sources"].append({"id": self._ensure_node(obj), "role": "handle"})
                made["provenance"] = [*made["provenance"], *(f"{con.type}:{obj.name}.{con.name}" for con in over[obj])]
                for con in over[obj]:
                    self._count(con.type)
                continue
            for held in self._records:
                if held["op"] == "blend" and held["shape"] == "transform" and len(held["sources"]) == 1:
                    ridden, between = on(held["sources"][0].get("id"))
                    if ridden != last or between and held["params"].get("maintain_offset"):
                        continue
                    handle = held["target"]["id"]
                    obj, bone = self._by_id[handle]
                    called = bone or obj.name  # not the end of its id, which spells a namespace otherwise
                    if made["name"] in (called, CoreUtils.strip_dup_suffix(called)) and held["sources"][0].get("weight", 1.0) in (1.0, None):
                        made["sources"].append({"id": handle, "role": "handle"})
                        made["provenance"] = [*made["provenance"], *held["provenance"]]
                        spent.add(held["id"])
                        stood.update(between)
                        break
        self._records[:] = [record for record in self._records if record["id"] not in spent]
        read = {node_id for record in self._records for node_id in ptk.RigRecord.from_dict(record).node_ids()} if stood else ()
        for node_id in stood:  # an empty that held nothing else is no node of the rig
            if not any(other == node_id or other.startswith(f"{node_id}/") for other in read):
                self._nodes.pop(node_id, None)

    # -- programs -----------------------------------------------------------------------

    #: A carrier's channel read as the axis of its point's ``O``.
    _CARRIED = {"LOC_X": 0, "LOC_Y": 1, "LOC_Z": 2}

    def _fold_programs(self, objects: Sequence[Any]) -> None:
        """Read each program tree (``_rig_graph_programs``) as one ``channel/program``: an
        object whose Geometry Nodes tree gives points a vector ``O``, which Geometry
        Attribute constraints carry out to empties, a point's three numbers to one. Its
        inputs are its modifier's, each driven by what it reads or fed a place; a driver
        reading a carrier reads the program's output (``self._outputs``), wherever it
        sits (:meth:`_driven_holders`). The object and its carriers are spent."""
        import bpy

        carriers: Dict[str, List[Tuple[Any, int]]] = {}
        for obj in objects:
            for con in obj.constraints:
                if con.type == "GEOMETRY_ATTRIBUTE" and not con.mute and con.target is not None and con.attribute_name == "O" and con.domain == "POINT":
                    carriers.setdefault(con.target.name_full, []).append((obj, int(con.sample_index)))
        if not carriers:
            return
        points = {carrier.name_full: (host, point) for host, held in carriers.items() for carrier, point in held}
        read: Dict[str, set] = {}
        before: Dict[str, Dict[str, None]] = {}  # the programs each reads, which are told first
        for holder in self._driven_holders():
            anim = getattr(holder, "animation_data", None)
            for fc in getattr(anim, "drivers", None) or ():
                for var in fc.driver.variables:
                    target = var.targets[0]
                    held = points.get(getattr(target.id, "name_full", ""))
                    if held is not None and var.type == "TRANSFORMS" and target.transform_type in self._CARRIED:
                        read.setdefault(held[0], set()).add(3 * held[1] + self._CARRIED[target.transform_type])
                        before.setdefault(holder.name_full, {})[held[0]] = None
        ordered: Dict[str, None] = {}
        going, met = [*reversed(carriers)], set()
        while going:
            name = going.pop()
            if name in met:  # what it reads is told, or goes round to it
                ordered.setdefault(name)
                continue
            met.add(name)
            going += [name, *(other for other in before.get(name, ()) if other not in met)]

        def fold(host: Any) -> None:
            host_name, held = host.name_full, carriers[host.name_full]
            if host_name in self._unseen:
                return  # a program a mechanism took in (a character's limb)
            modifier = next((m for m in host.modifiers if m.type == "NODES" and m.node_group is not None), None)
            if modifier is None or not read.get(host_name):
                return
            try:
                self._fold_program(host, modifier, sorted(read[host_name]))
            except ptk.RigRefusal:
                return  # read as its parts
            program_id = self._id(host)
            for carrier, point in held:
                self._outputs[carrier.name_full] = (program_id, point)
                self._unseen.add(carrier.name_full)
            self._unseen.add(host.name_full)

        self._one_by_one(filter(None, map(bpy.data.objects.get, ordered)), "the program", fold)

    @staticmethod
    def _driven_holders() -> Iterator[Any]:
        """Each thing of the file a driver the rig reads may sit on: every object and
        armature, and the node tree of every material (a map's gain is set there)."""
        import bpy

        yield from bpy.data.objects
        yield from bpy.data.armatures
        for mat in bpy.data.materials:
            if mat.node_tree is not None:
                yield mat.node_tree

    def _fold_program(self, host: Any, modifier: Any, places: Sequence[int]) -> None:
        """*host*'s program, read from its tree (``_ProgramReading``) and the drivers and
        places its inputs are fed by."""
        from blendertk.rig_utils._rig_graph_program_reading import _ProgramReading

        leave = next((n for n in modifier.node_group.nodes if n.bl_idname == "NodeGroupOutput" and n.is_active_output), None)
        call = leave.inputs[0].links[0].from_node if leave is not None and leave.inputs[0].is_linked else None
        if getattr(call, "node_tree", None) is None:
            raise ptk.RigRefusal(f"{host.name} wears no program's tree")
        reading = _ProgramReading(host.data)
        text = reading.read(call.node_tree, places)
        sources: List[Dict[str, Any]] = []
        said: Dict[int, str] = {}  # what stands for an input in the program: I[k], scaled or a number
        inputs = NodeInputs(modifier)
        for socket in call.inputs:
            if not (socket.name.startswith("I") and socket.name[1:].isdigit()):
                continue
            k = int(socket.name[1:])
            if not socket.is_linked:
                said[k] = repr(float(socket.default_value))
                continue
            feed = socket.links[0].from_socket
            if feed.node.bl_idname == "NodeGroupInput":
                fc = self._driver(host, inputs.path(feed.identifier))
                worded, variables, points, _past = self._curved(fc) if fc is not None else (None, [], [], ("", ""))
                read = self._read_by(worded, variables)
                keyed = [source["keys"] for source in read.values() if source and "keys" in source]
                if keyed and not points and re.fullmatch(r"keyed\(\w+, " + _RigGraphNetworksInternal.NOW + r"\)", worded):
                    sources.append({"weight": {"keys": keyed[0]}, "role": f"I{k}"})  # a number keyed in time
                    continue
                source = next(iter(read.values())) if len(read) == 1 else None
                spoken = worded if source is not None else None
                expr = ptk.RigExpr.from_python(spoken, list(read)) if spoken else None
                expr = self._over_plugs(expr, variables) if expr is not None else None
                fit = ptk.RigExpr.affine(expr) if expr is not None else None
                if fit is None or not fit[0]:
                    raise ptk.RigRefusal(f"{host.name}'s input I{k} is fed by what no plug says")
                _role, scale, offset = fit
                if points:  # a curve the driver goes through: what the input is read by
                    if scale < 0.0:
                        raise ptk.RigRefusal(f"{host.name}'s input I{k} is read by a curve run backward")
                    source = {**source, "keyed": Fcurves.get_key_curves([fc])[0].with_times_mapped(1.0 / scale, -offset / scale).to_dict()}
                elif (scale, offset) != (1.0, 0.0):
                    said[k] = f"I[{k}] * {scale!r}" + (f" + {offset!r}" if offset else "")
            else:
                source = self._place_of(feed, host, modifier)
            sources.append({**source, "role": f"I{k}"})
        if said:
            import ast

            class Said(ast.NodeTransformer):
                def visit_Subscript(self, part: ast.Subscript) -> ast.AST:
                    if getattr(part.value, "id", None) == "I" and part.slice.value in said:
                        return ast.parse(said[part.slice.value], mode="eval").body
                    return part

            text = ast.unparse(Said().visit(ast.parse(text)))
        program_id = self._id(host)
        self._nodes[program_id] = {"id": program_id, "path": host.name, "kind": "program"}
        self._emit("channel", "program", f"{program_id}.O", sources, {"program": text, **({"tables": reading.tables} if reading.tables else {})}, [f"program:{host.name}"])

    def _place_of(self, socket: Any, host: Any, modifier: Any) -> Dict[str, Any]:
        """The ``place`` measure the binding's *socket* gives: one part of where a node
        stands in another's frame, else in the source's world."""
        from blendertk.rig_utils._rig_graph_programs import _RigGraphProgramsInternal

        made = self._tree_of(host, modifier)
        node = socket.node
        parts = node.inputs[0].links[0].from_socket
        converter = node.bl_idname if node.bl_idname != "ShaderNodeSeparateXYZ" else None
        kind = next(k for k, (output, made) in _RigGraphProgramsInternal.PLACE_PARTS.items() if output == parts.name and made == converter)
        product = parts.node.inputs[0].links[0].from_node
        frame, world = (product.inputs[i].links[0].from_socket for i in (0, 1))
        node_id, within = self._world_of(made, world)
        place = {"measure": "place", "id": node_id, **self._besides_of(within), "part": f"{kind}{socket.name.lower()}"}
        if frame.node.bl_idname == "FunctionNodeInvertMatrix":
            place["space"], beside = self._world_of(made, frame.node.inputs[0].links[0].from_socket)
            place.update(self._besides_of(None, None if beside is None else beside.inverted()))
        elif frame.node.bl_idname == "FunctionNodeCombineMatrix":
            # The constant Blender's world is read through, by rows (its inputs run column
            # by column): the measure is in that frame, and a writer whose world stands
            # another way up needs it to say the same place.
            held = [float(frame.node.inputs[column * 4 + row].default_value) for column in range(4) for row in range(4)]
            if held != [1.0 if index % 5 == 0 else 0.0 for index in range(16)]:
                place["frame"] = held
        return place

    def _besides_of(self, within: Any, frame: Any = None) -> Dict[str, List[float]]:
        """The constants a ``place`` measure is read through, as it states them: *within* the
        node's own frame, and the *frame* after the one it is measured in; none that is none."""
        held = {"within": within, "frame": frame}
        said = {name: self._constant(matrix) for name, matrix in held.items() if matrix is not None}
        return {name: numbers for name, numbers in said.items() if numbers is not None}

    def _world_of(self, made: Any, socket: Any) -> Tuple[str, Any]:
        """``(node, constant)`` whose world the matrix *socket* of the tree *made* gives, and
        the constant after it (a pointed bone is read on its joint's axes, ``_node_world``);
        ``None`` for none."""
        stood, within = made.unframed(socket)
        node_id = self._anchor_id(*stood) if stood else None
        if not node_id:
            raise ptk.RigRefusal("a place's node is read by no driver")
        return node_id, within

    def _tree_of(self, host: Any, modifier: Any) -> Any:
        """The node tree of *host*'s *modifier* as one to read (``_MatrixTree``): told what
        each input a driver feeds as it is reads of an object's matrix, or of a bone's."""
        from blendertk.rig_utils._rig_graph_matrices import _MatrixTree

        reads: Dict[str, Tuple[Any, Optional[str], int, int]] = {}
        inputs = NodeInputs(modifier)
        paths = {inputs.path(key): key for key in inputs}
        for fc in host.animation_data.drivers if host.animation_data else ():
            into, variables = paths.get(fc.data_path), list(fc.driver.variables)
            shear = Carried.driven(fc) if into is not None and not fc.mute else None
            if shear is not None:
                column, row = Carried.CELLS[shear[1]]
                reads[into] = (shear[0], None, column - 1, row - 1)
            if into is None or fc.mute or len(variables) != 1 or variables[0].type != "SINGLE_PROP" or fc.driver.expression != variables[0].name:
                continue
            target = variables[0].targets[0]
            number = self._MATRIX.match(target.data_path)
            if number is not None:
                reads[into] = (target.id, self._bone_named(number), int(number[2]), int(number[3]))
        return _MatrixTree(modifier.node_group, reads=reads)

    # ---- matrix trees ----------------------------------------------------------
    def _fold_matrices(self, objects: Sequence[Any]) -> None:
        """Each derived node a matrix tree carries (``_rig_graph_matrices``): an empty a
        Geometry Attribute constraint stands at a tree's matrix ``M``, read as the node
        (``#`` and its name) and the ``transform/matrix`` record of its world. The empty
        and the tree's object are spent; a tree on a node it places is read with that
        node's constraints (:meth:`_matrix_read`)."""
        carriers = {}
        for obj in objects:
            con = next((c for c in obj.constraints if self._is_matrix(c)), None) if obj.get("rig_graph") and not self._is_stand(obj) else None
            if con is not None and con.owner_space == "WORLD":
                self._derived_ids[obj.name_full] = self._derived_id(self._spelled(CoreUtils.strip_dup_suffix(obj.name)))
                carriers[obj] = con

        def fold(obj: Any) -> None:
            node_id, con = self._derived_ids[obj.name_full], carriers[obj]
            try:
                expr, sources, constants, provenance = self._matrix_of_host(con.target)
            except ptk.RigRefusal:
                del self._derived_ids[obj.name_full]
                return  # read as its parts
            self._nodes[node_id] = {"id": node_id, "path": CoreUtils.strip_dup_suffix(obj.name), "kind": "derived"}
            params = {"expr": expr, **({"constants": constants} if constants else {})}
            self._count(con.type)
            self._emit("transform", "matrix", {"id": node_id, "channels": ["world"]}, sources, params, [f"{con.type}:{obj.name}.{con.name}", *provenance])
            self._unseen.update((obj.name_full, con.target.name_full))

        self._one_by_one(carriers, "the matrix", fold, lambda obj: self._derived_ids.pop(obj.name_full, None))

    @staticmethod
    def _is_matrix(con: Any) -> bool:
        """Whether *con* applies a matrix tree's ``M`` (``_rig_graph_matrices``)."""
        target = getattr(con, "target", None)
        return (
            con.type == "GEOMETRY_ATTRIBUTE" and not con.mute and target is not None and bool(target.get("rig_graph"))
            and con.attribute_name == "M" and con.data_type == "FLOAT4X4" and con.domain == "POINT"
        )  # fmt: skip

    @staticmethod
    def _rest_under(owner: Any) -> Any:
        """What takes *owner*'s own channels' frame to that of the node it hangs under, as
        the file states that one (a joint's axes, which its bone's stand at times
        ``NodeUtils.joint_frame``): its rest there inverted, then that frame's. A root's own
        frame is the world."""
        from mathutils import Matrix

        if getattr(owner, "bone", None) is not None:
            above = owner.bone.parent
        else:
            above = owner.parent.data.bones[owner.parent_bone] if owner.parent is not None and owner.parent_type == "BONE" else None
        frame = NodeUtils.joint_frame(above) if above is not None else Matrix.Identity(4)
        return RigUtils.rest_under(owner).inverted() @ frame.inverted()

    @staticmethod
    def _constant(matrix: Any) -> Optional[List[float]]:
        """*matrix*, between two nodes' own frames, as a record's constant (by rows), ``None``
        where it is none: what single precision leaves of one."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_graph_matrices import _MatrixTree

        if _MatrixTree.near(matrix, Matrix.Identity(4), _MatrixTree.NOTHING):
            return None
        return [float(v) for column in matrix.col for v in column]

    def _matrix_read(self, owner: Any, con: Any, owner_id: str, provenance: List[str], said: str) -> bool:
        """A matrix tree on the node it places, before its own channels: its offset parent
        matrix, ``A @ G @ product @ K`` the tree computes, ``A`` and ``K`` what takes the frame
        of what it hangs under to its own channels' and back, with the offset between
        (``_matrix_placed``); in place of them, its own matrix. Whether it was one: a tree that
        gives no such product, as a person left it, is told of whole, and what it moves is keyed."""
        channels = {"BEFORE_FULL": ["offset_parent"], "REPLACE": list(ptk.RigGraph.OWN)}.get(con.mix_mode)
        if not self._is_matrix(con) or not RigUtils.in_own_space(owner, con) or channels is None:
            return False
        whole = con.mix_mode == "REPLACE"
        try:
            expr, sources, constants, labels = self._matrix_of_host(con.target, owner, whole, self._above_id(owner) if whole and con.owner_space == "WORLD" else None)
        except ptk.RigRefusal as error:
            self.notices.append(f"{con.target.name}, which places {self._label(owner)}, says no matrix Maya can be given{f' ({error})' if str(error) else ''}: what it moves is keyed.")
            self._opaque(con.type, f"{self._label(owner)}.{con.name}", [owner_id])
            self._unseen.add(con.target.name_full)
            return True
        params = {"expr": expr, **({"constants": constants} if constants else {})}
        record = self._emit("transform", "matrix", {"id": owner_id, "channels": channels}, sources, params, provenance + labels)
        if said:
            record["name"] = said
        self._unseen.add(con.target.name_full)
        return True

    def _matrix_of_host(self, host: Any, owner: Any = None, whole: bool = False, above: Optional[str] = None) -> Tuple[str, List[Dict[str, Any]], List[List[float]], List[str]]:
        """``(expr, sources, constants, provenance)`` of the product *host*'s tree stores as
        ``M``, after the ``G`` it is told in: a derived node's world, or on the *owner* it
        places between the two ends the builder put around it, each a constant where it is
        more than the change of frames (*whole*: the last from its own frame, not that of its
        channels). Each world is the node's as the file states it (a joint's frame its own, the
        turn ``D`` between the two a constant beside it), each constant in the file's
        units, each blend's weight what its input's driver computes. Told under the node *above*
        (a landed file's root that was moved), the whole is taken back out of that node's world."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_graph_matrices import _MatrixTree

        said: Dict[str, Dict[str, Any]] = {}
        labels: List[str] = []
        made, terms, (*before, g), after, filed, cm = self._terms_of(host, (1, 0) if owner is None else (2, 1), said, labels)
        if owner is not None:
            under = self._rest_under(owner) @ (filed if RigUtils.own_space(owner) == "WORLD" else Matrix.Identity(4))
            bone = getattr(owner, "bone", None)
            own = (NodeUtils.joint_frame(bone).inverted() if bone is not None else Matrix.Identity(4)) if whole else under
            first, last = after[0] @ own, under.inverted() @ before[0] @ g
            terms = [("const", first.transposed()), *terms, ("const", last.transposed())]
        elif made.crossed is not None:
            terms.append(("const", made.crossed.inverted().transposed()))
        terms = made.merged(terms) if owner is not None or made.crossed is not None else terms
        if above:
            terms = [*terms, ("inv", above)]
        roles: Dict[str, str] = {}
        letters = (chr(c) for c in range(ord("a"), ord("z") + 1))

        def stated(term: Tuple) -> Tuple:
            """A constant in the file's units; a node, named as it is first met."""
            if term[0] == "const":
                held = term[1].copy()
                held[3][0], held[3][1], held[3][2] = (v * cm for v in held[3][:3])  # row order: the translation is the last row
                return ("const", held)
            if term[1] not in roles:
                roles[term[1]] = next(letter for letter in letters if letter not in said)
            return term

        constants: List[List[float]] = []
        expr = _MatrixTree.text(ptk.RigMatrix.each(terms, stated, cm), roles, constants)
        sources = [{"id": node_id, "role": role} for node_id, role in roles.items()]
        sources += [dict(source, role=role) for role, source in said.items()]
        return expr, sources, constants, labels

    def _terms_of(self, host: Any, ends: Tuple[int, int], said: Dict[str, Dict[str, Any]], labels: List[str], own: bool = False) -> Tuple[Any, List[Tuple], List[Any], List[Any], Any, float]:
        """``(the tree read, the terms of the product it stores as M, the constants before them,
        those after, the file's world in the tree's units, a length of the tree's in the file's
        centimeters)`` of the matrix tree *host* wears, *ends* the constants its builder put around
        the product. What drives each number joins *said* (:meth:`_driven`), its label *labels*.
        *own*: each node stands on its own axes, a bone's its own and not its joint's."""
        from mathutils import Matrix

        modifier = next((m for m in host.modifiers if m.type == "NODES" and m.node_group is not None), None)
        if modifier is None:
            raise ptk.RigRefusal(f"{host.name} wears no tree")
        made, inputs = self._tree_of(host, modifier), NodeInputs(modifier)
        made.stood = lambda socket: float(inputs[fed.identifier] if (fed := made.from_socket(socket)) is not None else socket.default_value)
        store = next((n for n in made.tree.nodes if n.bl_idname == "GeometryNodeStoreNamedAttribute" and n.inputs["Name"].default_value == "M"), None)
        if store is None or not store.inputs["Value"].is_linked:
            raise ptk.RigRefusal(f"{host.name}'s tree stores no matrix")
        factors = made.factors(made.from_socket(store.inputs["Value"]))
        outer, inner = ends
        body = factors[outer : len(factors) - inner]
        before = [made.matrix_of(end) for end in factors[:outer]]
        after = [made.matrix_of(end) for end in factors[len(factors) - inner :]]
        if len(factors) < outer + inner or None in (*before, *after):
            raise ptk.RigRefusal(f"{host.name}'s tree has no constant ends")
        g = before[-1]
        cm = g.to_scale()[0] * Units.metres_per("internal") * 100.0

        def world(stood: Tuple[Any, str], frame: Optional[Any]) -> Tuple[str, Optional[Any]]:
            (obj, bone), node_id = self._unframed(*stood), self._anchor_id(*stood)
            if RigRoot.at_rest(obj):  # what a node at the top hangs in: the world
                return "", None
            if not node_id:
                raise ptk.RigRefusal(f"{host.name}'s tree reads {'nothing' if obj is None else f'{obj.name}, which is no node'}")
            # The bone stands at its node's place times this (``NodeUtils.joint_frame``).
            written = NodeUtils.joint_frame(obj.data.bones[bone]) if bone and not own else Matrix.Identity(4)
            turn = written @ (frame if frame is not None else Matrix.Identity(4))
            return node_id, None if made.near(turn, Matrix.Identity(4)) else turn

        def weight(socket: Any) -> str:
            if socket.node.bl_idname != "NodeGroupInput":
                raise ptk.RigRefusal(f"{host.name}'s blend weight is fed by no input")
            text, label = self._driven(host, inputs.path(socket.identifier), repr(float(inputs[socket.identifier])), said)
            labels.extend([label] if label else [])
            return text

        # The file's world, in the tree's units: the one it is told in, unless the two are up apart.
        filed = Matrix(self.world.turn).to_4x4() @ Matrix.Scale(g.to_scale()[0], 4)
        if made.near(filed, g):
            filed = g
        else:
            made.crossed = g.inverted() @ filed
        return made, made.read(body, g, world, weight), before, after, filed, cm

    def _read_mix(self, owner: Any, con: Any, copied: Collection[str], owner_id: str, provenance: List[str]) -> Dict[str, Any]:
        """The ``blend`` a stand holds by the node tree the constraint *con* stands it at
        (``RigGraphBuilder._mix_stand``), its *owner* copying *copied* off it."""
        from mathutils import Matrix

        said: Dict[str, Dict[str, Any]] = {}
        labels: List[str] = []
        _made, terms, *_ends = self._terms_of(con.target, (1, 0), said, labels, own=True)
        at = next((index for index, term in enumerate(terms) if term[0] == "mix"), None)
        if at is None:
            raise ptk.RigRefusal(f"{con.target.name}'s tree mixes nothing")
        turned, (_kind, way, spaces) = terms[:at], terms[at]  # after it, the frame it is told in
        channels = [name for name, copy in (("translate", "COPY_LOCATION"), ("rotate", "COPY_ROTATION")) if copy in copied]
        record = self._emit("transform", "blend", {"id": owner_id, "channels": channels}, [], {"compose": "matrix" if "translate" in channels else "independent"}, provenance + labels)
        for space in spaces:
            *within, (word, node_id) = space["frame"]
            if word != "world":
                raise ptk.RigRefusal(f"{con.target.name}'s tree holds a space by more than a node")
            held, spun = Matrix.Identity(4), Matrix.Identity(3)
            for _const, rows in (*turned, *space["offset"]):  # row order: the first of them first
                held, spun = rows.transposed() @ held, rows.transposed().to_3x3().normalized() @ spun
            spun = Matrix.Diagonal(space.get("sign") or (1.0, 1.0, 1.0)) @ spun  # its size's, its bound one's too, which the tree takes off
            for _const, rows in within:
                held, spun = rows.transposed() @ held, rows.transposed().to_3x3().normalized() @ spun
            obj, bone = self._by_id[node_id]
            spun = self._turn_held(owner, con, obj.pose.bones[bone] if bone else obj, spun.to_4x4()).to_3x3()
            held = Matrix.LocRotScale(held.translation, spun, None)  # the size a joint was bound at moves a place, and turns nothing
            far = {"far": space["far"]} if "far" in space else {}
            if space.get("halves"):
                self._halves[node_id] = space["halves"]
            record["sources"].append({"id": node_id, "role": "space", "weight": space["weight"], **far, "_held": held})
        record["params"].update(maintain_offset=any(self.holds(source["_held"]) for source in record["sources"]), interp=way)
        if "translate" not in channels and "aside" in spaces[0]:  # a constraint of place and turn counts in the whole
            record["params"]["aside"] = spaces[0]["aside"]
        record["_said"] = said
        return record

    def _faced_at(self, con: Any) -> Optional[Any]:
        """The object an *Aim Space* aims at, where the constraint *con* stands a stand by one."""
        if not self._is_matrix(con) or not self._is_stand(con.id_data):
            return None
        modifier, aim = self._aim_in(con.target) or (None, None)
        return None if aim is None or aim.inputs["Way"].is_linked else self._tree_of(con.target, modifier).faced(aim, repr)["Target"][0][0]

    def _ways_played(self, host: Any) -> Dict[str, Tuple[str, float]]:
        """``{the data path of an input of the object *host*: (the number of a constraint of Maya's that is, as
        the graph tells it here, times what the input takes)}`` of each number of a way that plays, by
        the node tree *host* wears, which tells an aim (``RigGraphBuilder._ways_fed``)."""
        out: Dict[str, Tuple[str, float]] = {}
        modifier, aim = self._aim_in(host) or (None, None)
        ways = {"Axis": "aimVector", "Up Axis": "upVector", "Up Vector": "worldUpVector", "Offset": "offset"}
        for name, attr in ways.items() if aim is not None else ():
            made, inputs = self._tree_of(host, modifier), NodeInputs(modifier)
            fed = made.from_socket(aim.inputs[name])
            if fed is None:
                continue
            frame = None
            if name == "Offset":
                fed = made.from_socket(fed.node.inputs[0])
            elif name == "Up Vector":  # along the scene's own axes, or what it goes by
                above = made.from_socket(aim.inputs["Up Object"])
                store = next(node for node in made.tree.nodes if node.bl_idname == "GeometryNodeStoreNamedAttribute")
                frame = made.matrix_of(made.factors(made.from_socket(store.inputs["Value"]))[0]) if above is None else made.unframed(made.factors(above)[-1])[1]
            for at, into in enumerate(fed.node.inputs):
                by = made.from_socket(into)
                if by is not None:
                    row = at if frame is None else max(range(3), key=lambda row: abs(frame[row][at]))
                    out[inputs.path(by.identifier)] = f"{attr}{'XYZ'[row]}", 1.0 if frame is None else math.copysign(1.0, frame[row][at])
        return out

    @staticmethod
    def _aim_in(obj: Any) -> Optional[Tuple[Any, Any]]:
        """``(the modifier of the object *obj*, its Aim Space)`` where a node tree of its tells an aim."""
        trees = (m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None)
        return next(((modifier, node) for modifier in trees for node in modifier.node_group.nodes if AIM_SPACE.is_node(node)), None)

    def _read_faced(self, owner: Any, con: Any, heard: Dict[str, Dict[str, Any]], labels: List[str]) -> Optional[Tuple[Any, Optional[Any], Dict[str, Any], List[Dict[str, Any]]]]:
        """``((the target, its bone), (what its up goes by, its bone), the aim's words, the shapes it
        goes by in the target's stead)`` where the
        node tree the constraint *con* stands a stand at tells the aim of *owner* in the frame that
        hangs in (``RigGraphBuilder._aim_seen``), else None. The words in *owner*'s own axes, and the
        ``up_ref`` but for the source it names: an ``object`` is a place it goes by. The weight of
        a shape, and each number of a way that plays, is an expression over *heard*, which gains what it
        reads as *labels* does where from; an axis or an offset that does is told before the turn ``past`` it."""
        from mathutils import Matrix, Vector

        _made, terms, (g, *_), *_ends = self._terms_of(con.target, (1, 0), heard, labels, own=True)
        at = next((index for index, term in enumerate(terms) if term[0] == "face"), None)
        if at is None:
            return None
        said, turn = terms[at][1], Matrix.Identity(3)
        for _const, rows in terms[:at]:  # what a pointed bone is turned from its joint, and what mirrors it
            turn = rows.transposed().to_3x3().normalized() @ turn
        turn = turn @ RigUtils.own_signs(owner).to_3x3()
        back = (turn * math.copysign(1.0, turn.determinant())).transposed()
        own = lambda way: self._rounded(back @ Vector(way))  # noqa: E731
        (target, _frame), up, kind = said["Target"], said["Up Object"], said["Up Mode"]
        played = {name for name in ("Axis", "Up Axis", "Offset", "Up Vector") if isinstance(said[name], list)}
        if played - {"Up Vector"}:
            own = list
            params: Dict[str, Any] = {"offset": {"rotate": list(said["Offset"]), "past": self._turn_of(back.transposed().to_4x4())}}
        else:
            offset = (back @ said["Offset"].to_matrix() @ back.transposed()).to_4x4()
            params = {"offset": {"rotate": self._turn_of(offset)}} if self.holds(offset, parts=("turn",)) else {}
        params["aim_axis"] = own(said["Axis"])
        if kind != "None":
            params["up_axis"] = own(said["Up Axis"])
        if kind == "Toward":
            params["up_ref"] = {"kind": "object", "role": "up"}
        elif kind == "Along" and up is not None:  # along the axes of the object itself, which hold its source's by a frame
            axis = said["Up Vector"]
            if "Up Vector" not in played:
                axis = self._rounded(Vector(axis) if up[1] is None else up[1].to_3x3() @ Vector(axis))
            elif up[1] is not None:
                axis = self._played_through(up[1], axis)
            params["up_ref"] = {"kind": "object_axis", "role": "up", "axis": axis}
        elif kind == "Along":
            params["up_ref"] = {"kind": "axis", "vector": self._played_through(g, said["Up Vector"]) if "Up Vector" in played else self._rounded((g.to_3x3() @ Vector(said["Up Vector"])).normalized())}
        aside = "aside" in said
        if aside != any(term[0] == "inverse" for term in terms[at + 1 :]):  # what the node's own channels count from
            params["aside"] = aside
        return target, up and up[0], params, said["Way"]

    @staticmethod
    def _played_through(frame: Any, way: Sequence[str]) -> List[str]:
        """The *way*, three expressions, through the turn of *frame*, which only trades axes.

        Raises:
            RigRefusal: It mixes them."""
        out = []
        for row in frame.to_3x3().normalized():
            by = [(float(round(v)), number) for v, number in zip(row, way) if abs(v) > 1e-6]
            if len(by) != 1:
                raise ptk.RigRefusal("a way that plays, along axes that are none of the scene's own")
            out.append(f"({by[0][1]}) * {by[0][0]!r}")
        return out

    @staticmethod
    def _driver(holder: Any, path: str, index: Optional[int] = None) -> Optional[Any]:
        anim = getattr(holder, "animation_data", None)
        return next(
            (fc for fc in (anim.drivers if anim else ()) if fc.data_path == path and not fc.mute and (index is None or fc.array_index == index)),
            None,
        )

    def _up_aim(
        self, armature: Any, aim: Any, twin: Any, index: int, count: int, unseen: List[Any], provenance: List[str]
    ) -> Optional[Tuple[Any, Any]]:
        """``(start frame, end frame or None)`` whose Z the bone's up axis is aimed onto:
        a helper standing at the end of the bone's twin, turned as the start frame and,
        ``i / (n - 1)`` of the way, the end one; or the ids of what its Z looks at from the
        twin's head, in their places. ``None`` where the bone has no aim."""
        if aim is None:
            return None
        if aim.track_axis != "TRACK_Y" or aim.up_axis not in ("UP_X", "UP_Z") or not aim.use_target_z or aim.target is None:
            raise ptk.RigRefusal(f"{aim.name} aims its bone some other way")
        held = [c for c in aim.target.constraints if not c.mute]
        looks = len(held) > 2 and held[1].type == "DAMPED_TRACK"
        stands = [(held.pop(0), 0.0), (held.pop(), 1.0)] if looks else [(held.pop(0), 1.0)] if held else []
        if not stands or any(
            c.type != "COPY_LOCATION" or c.target != armature or c.subtarget != twin.name or abs(c.head_tail - at) > 1e-9 for c, at in stands
        ):
            raise ptk.RigRefusal(f"{aim.target.name} stands nowhere a chain's up aim does")
        turns = [c for c in held if c.target is not None and (c.type == "DAMPED_TRACK" and c.track_axis == "TRACK_Z" if looks else c.type == "COPY_ROTATION")]
        t = index / (count - 1) if count > 1 else 0.0
        if len(turns) != len(held) or not turns or abs(turns[0].influence - 1.0) > 1e-9 or len(turns) > 2:
            raise ptk.RigRefusal(f"{aim.target.name} turns as no up aim does")
        if len(turns) == 2 and abs(turns[1].influence - t) > self._NEAR:
            raise ptk.RigRefusal(f"{aim.target.name} blends its end frame off its joint's place on the chain")
        unseen.append(aim.target)
        provenance += [f"{c.type}:{aim.target.name}.{c.name}" for c in [*(c for c, _at in stands), *turns]]
        frames = [self._anchor_id(c.target, c.subtarget) if looks else c.target for c in turns]
        return frames[0], frames[1] if len(frames) == 2 else None

    def _roll(
        self, armature: Any, bone: Any, roll: Any, drivers: List[str], provenance: List[str]
    ) -> Tuple[Dict[str, float], float]:
        """``({plug: degrees per unit}, degrees)``: what a roll about the bone's own Y
        turns it by, a constant or a driver's sum of plugs. A roll is a Transformation
        constraint of no range, or from a still target at the origin, onto the Y turn, after the rest."""
        if roll is None:
            return {}, 0.0
        target = roll.target
        still = roll.from_min_x == roll.from_max_x or (  # it maps no range: the least it turns by, wherever its target is
            target is not None
            and RigRoot.above(target) is None
            and not target.constraints
            and getattr(target, "animation_data", None) is None
            and all(abs(a - b) < 1e-9 for row, ident in zip(target.matrix_world, ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))) for a, b in zip(row, ident))
        )
        if not (
            still
            and roll.map_from == "LOCATION"
            and roll.map_to == "ROTATION"
            and roll.map_to_y_from == "X"
            and roll.mix_mode_rot == "AFTER"
            and roll.owner_space == "LOCAL"
            and roll.from_min_x == 0.0
            and roll.to_min_x_rot == roll.to_min_z_rot == 0.0
        ):
            raise ptk.RigRefusal(f"{roll.name} turns its bone as no roll does")
        fc = self._driver(armature, roll.path_from_id("to_min_y_rot"))
        if fc is None:
            return {}, math.degrees(roll.to_min_y_rot)
        text, variables, points, _past = self._curved(fc)
        if points:
            raise ptk.RigRefusal(f"{roll.name}'s roll is remapped")
        sources = {var.name: self._var_source(var) for var in variables}
        expr = ptk.RigExpr.from_python(text, list(sources)) if text and None not in sources.values() else None
        line = ptk.RigExpr.linear(expr) if expr else None
        if line is None or any("plug" not in sources[name] for name in line[0]):
            raise ptk.RigRefusal(f"{roll.name}'s roll is no sum of plugs")
        drivers.append(fc.data_path)
        provenance.append(f"driver:{armature.name}.{fc.data_path}[{fc.array_index}]")
        factors: Dict[str, float] = {}
        for name, factor in line[0].items():
            plug = sources[name]["plug"]
            factors[plug] = factors.get(plug, 0.0) + math.degrees(factor)
        return factors, math.degrees(line[1])

    def _spline_twist(
        self, aims: Sequence[Tuple[Any, Any]], rolls: Sequence[Tuple[Dict[str, float], float]], count: int
    ) -> Dict[str, Any]:
        """The record's ``twist`` and axes. The first joint of ``n`` rolls by ``roll``, joint
        ``i`` by ``end * t`` more, ``t = i / (n - 1)``: ``linear``; or by ``start * (1 - t)`` too,
        ``start_end``; or by its own of ``turns`` times ``scale``, ``ramp``. Each is a number or a
        plug. Where its up axis was the negative one, each rolls a half turn more."""
        ts = [i / (count - 1) if count > 1 else 0.0 for i in range(count)]
        ups = {aim.up_axis for aim, _frames in aims if aim is not None}
        if len(ups) > 1 or (ups and any(aim is None for aim, _frames in aims)):
            raise ptk.RigRefusal("a chain's joints aim their up axes apart")

        def fit(values: Sequence[float], near: float) -> Optional[Dict[str, float]]:
            """The ``roll``, ``start`` and ``end`` that give *values*; None where they lie on no
            line past the first."""
            base, more = values[0], [value - values[0] for value in values]
            if all(abs(more[-1] * t - value) <= near for t, value in zip(ts, more)):
                return {"roll": base, "start": 0.0, "end": more[-1]}
            slope = (more[-1] - more[1]) / (1.0 - ts[1])
            start = more[-1] - slope
            if any(abs(start + slope * t - value) > near for t, value in zip(ts[1:], more[1:])):
                return None
            return {"roll": base, "start": start, "end": more[-1]}

        twist: Dict[str, Any] = {"distribution": "linear", "roll": 0.0, "start": 0.0, "end": 0.0}
        parts = {plug: [factors.get(plug, 0.0) for factors, _offset in rolls] for plug in sorted({plug for factors, _offset in rolls for plug in factors})}
        offsets = [offset for _factors, offset in rolls]
        flip = bool(ups) and abs(math.remainder(offsets[0] - 180.0, 360.0)) < self._NEAR * 180.0
        base = math.remainder(offsets[0] - (180.0 if flip else 0.0), 360.0)
        parts[""] = [value - offsets[0] + base for value in offsets]  # what no plug sets
        for plug, values in parts.items():
            near = self._NEAR if plug else self._NEAR * 180.0
            fitted = fit(values, near)
            if fitted is None:  # each joint by a share of its own
                if "turns" in twist:
                    raise ptk.RigRefusal("a chain's rolls are two ramps along it")
                more = [value - values[0] for value in values]
                scale = 1.0 if plug else max(more, key=abs)
                twist.update(distribution="ramp", turns=[round(value / scale, 9) + 0.0 for value in more], scale={"plug": plug} if plug else round(scale, 6))
                fitted = {"roll": values[0]}
            for key, value in fitted.items():
                if abs(value) <= near:
                    continue
                if twist[key] != 0.0:
                    raise ptk.RigRefusal(f"a chain's {key} is set by more than one thing")
                if plug and abs(value - 1.0) > near:
                    raise ptk.RigRefusal(f"a chain's {key} reads {plug} by {value:.6g}")
                twist[key] = {"plug": plug} if plug else round(value, 6) + 0.0  # a constant roll is held in single precision
        if twist["start"] != 0.0:
            twist["distribution"] = "start_end" if "turns" not in twist else ""
        if "turns" in twist and (twist["start"], twist["end"]) != (0.0, 0.0):
            raise ptk.RigRefusal("a chain's rolls are a ramp and a line along it")
        params: Dict[str, Any] = {"twist": twist}
        if ups:
            up = [1.0, 0.0, 0.0] if ups == {"UP_X"} else [0.0, 0.0, 1.0]
            params["aim_axis"], params["up_axis"] = [0.0, 1.0, 0.0], [-v if flip and v else v for v in up]
        return params

    def _up_ref(
        self, start: Any, end: Any, sources: List[Dict[str, Any]], unseen: List[Any], provenance: List[str]
    ) -> Dict[str, Any]:
        """What a chain's up faces, read off its frames: a world vector where a frame rides
        nothing (``axis``), else the axis of what it rides that its Z stands along
        (``object_axis``); an end frame turned onto a point riding its object, that
        point's way from the object."""
        from mathutils import Matrix, Vector

        def rides(frame: Any) -> Optional[Tuple[str, Any]]:
            """``(id, world)`` of what *frame* rides, a builder's frame folded to its bone."""
            if RigRoot.above(frame) is None:
                return None
            target, bone = self._unframed(*RigUtils.hangs_on(frame))
            return self._anchor_id(target, bone), RigUtils.world_of(target, bone)

        def axis(world: Any, direction: Any) -> List[float]:
            return self._rounded((world.to_3x3().inverted_safe() @ direction).normalized())

        frames = [start] + ([end] if end is not None else [])
        held = [rides(frame) for frame in frames]
        if any(ride is None for ride in held) and any(ride is not None for ride in held):
            raise ptk.RigRefusal("a chain's up frames ride apart")
        if held[0] is None:
            if any(frame.constraints for frame in frames):
                raise ptk.RigRefusal("a chain's world up frame turns")
            vectors = [axis(Matrix.Identity(4), frame.matrix_world.to_3x3() @ Vector((0, 0, 1))) for frame in frames]
            ref: Dict[str, Any] = {"kind": "axis", "vector": vectors[0]}
            if end is not None:
                ref["end"] = {"vector": vectors[1]}
            unseen.extend(frames)
            return ref
        start_id, start_world = held[0]
        ref = {"kind": "object_axis", "role": "up_start", "axis": axis(start_world, start.matrix_world.to_3x3() @ Vector((0, 0, 1)))}
        sources.append({"id": start_id, "role": "up_start"})
        unseen.append(start)
        if end is not None:
            turns = [c for c in end.constraints if not c.mute]
            if (
                len(turns) != 2
                or turns[0].type != "COPY_ROTATION"
                or turns[0].target != start
                or turns[1].type != "DAMPED_TRACK"
                or turns[1].track_axis != "TRACK_Z"
                or turns[1].target is None
                or turns[1].target.parent != end.parent
            ):
                raise ptk.RigRefusal(f"{end.name} turns as no end frame does")
            end_id, end_world = held[1]
            point = turns[1].target
            ref["end"] = {"role": "up_end", "axis": axis(end_world, point.matrix_world.translation - end.matrix_world.translation)}
            sources.append({"id": end_id, "role": "up_end"})
            unseen += [end, point]
            provenance += [f"{made.type}:{end.name}.{made.name}" for made in turns]
        return ref

    # ----------------------------------------------------------- curve skins
    def _fold_curve_skin(self, curve: Any) -> None:
        """Read *curve*, where it is a skinned NURBS said as a mechanism (:meth:`curve_skin`),
        as the ``skin`` record it is."""
        skin = self.curve_skin(curve)
        if skin is None:
            hooks = [held[0] for held in self._hooked(curve)]
            if hooks:  # a cluster each, stated with the curve as a skin is
                sources = [{"id": self._anchor_id(hook.object, hook.subtarget), "role": "influence"} for hook in hooks]
                params = {"geometry": "curve", "clusters": [{"name": hook.name, "locator": False} for hook in hooks]}
                self._emit("points", "skin", {"id": self._ensure_node(curve), "points": "all"}, sources, params, [f"{hook.type}:{curve.name}.{hook.name}" for hook in hooks])
            return
        curve_id = self._ensure_node(curve)
        provenance: List[str] = []
        for part in skin["parts"]:
            if part.type == "ARMATURE":
                provenance += [f"{c.type}:{part.name}:{bone.name}.{c.name}" for bone in part.pose.bones for c in bone.constraints]
            provenance += [f"{c.type}:{part.name}.{c.name}" for c in part.constraints]
        sources = [{"id": self._anchor_id(target, bone), "role": "influence"} for target, bone in skin["influences"]]
        # As a mesh's: the file states the skin with its curve (``MaStating``), the record
        # that it is there.
        params: Dict[str, Any] = {"geometry": "curve", **({"clusters": skin["clusters"]} if skin["clusters"] else {})}
        for kind in [entry.split(":", 1)[0] for entry in provenance]:
            self._count(kind)
        self._unseen.update(part.name_full for part in skin["parts"])
        record = self._emit("points", "skin", {"id": curve_id, "points": "all"}, sources, params, provenance)
        if skin["name"]:
            record["name"] = skin["name"]

    @classmethod
    def hooks(cls, curve: Any, worn: Optional[Mapping[str, Any]] = None) -> List[List[Any]]:
        """The hooks that move the points of the Curve object *curve*, each a point whole, at
        every frame, wherever its object or its bone goes, or in part where that is a share a
        Maya ``cluster`` takes too (:meth:`shares_evenly`): those that are one cluster together,
        its shares of points apart, for each. None where one of its modifiers *worn*
        (``{the name of each that counts: how it is shown}``, equal for two shown alike; unset, each
        that is shown now or at times) is no such one. A curve has no vertex groups: a hook that
        names one takes its points alike. What takes their points on (:meth:`takes_on`) is no
        cluster."""
        if worn is None:
            shows = lambda modifier: {flag: list(map(DeformNumbers.told, curves)) for flag, curves in DeformNumbers.showing(modifier).items()}  # noqa: E731
            worn = {modifier.name: shows(modifier) for modifier in curve.modifiers if not DeformNumbers.idle(modifier)}
        shown = [modifier for modifier in curve.modifiers if modifier.name in worn and not cls.takes_on(curve, modifier)]
        if any(hook.type != "HOOK" or hook.object is None for hook in shown):
            return []
        anim = curve.animation_data
        paths = [line.data_path for line in [*CoreUtils.animating_fcurves(curve), *(anim.drivers if anim is not None else ())]] if shown else []
        paths = [path for path in paths if path.rpartition(".")[2] not in DeformNumbers.FLAGS]  # *worn* tells of those
        for hook in shown:
            near, strength = hook.falloff_type != "NONE" and hook.falloff_radius > 0.0, hook.path_from_id("strength")
            played = [path for path in paths if path.startswith(hook.path_from_id())]
            if near or not len(hook.vertex_indices) or any(path != strength for path in played) or anim is not None and any(line.data_path == strength for line in anim.drivers):
                return []
            if (played or hook.strength != 1.0) and not cls.shares_evenly(curve, hook):
                return []
        held: List[List[Any]] = []
        for hook in shown:
            alike = held and worn[held[-1][0].name] == worn[hook.name]
            if alike and cls._one_cluster(held[-1], hook) and not any(path.startswith(one.path_from_id()) for path in paths for one in (*held[-1], hook)):
                held[-1].append(hook)
            else:
                held.append([hook])
        return held

    @staticmethod
    def takes_on(curve: Any, hook: Any) -> bool:
        """Whether the modifier *hook* takes what the hooks before it take as far again as *curve* has
        gone since those were bound, as Maya counts a cluster: made with them (``Hooks``)."""
        stands = hook.object if hook.type == "HOOK" else None
        placed = stands is not None and stands.get("rig_graph") == _RigGraphNetworksInternal.PLACE
        return placed and [(con.type, con.target) for con in stands.constraints] == [("COPY_TRANSFORMS", curve), ("CHILD_OF", curve)]

    @staticmethod
    def _one_cluster(held: Sequence[Any], hook: Any) -> bool:
        """Whether *hook* takes other points another share of the way to where *held* take theirs,
        by the same name: what a cluster with weights of its own is as hooks."""
        name, first = CoreUtils.strip_dup_suffix(hook.name), held[0]
        if (name, hook.object, hook.subtarget) != (first.name, first.object, first.subtarget) or hook.matrix_inverse != first.matrix_inverse:
            return False
        return all(hook.strength != one.strength and not {*hook.vertex_indices} & {*one.vertex_indices} for one in held)

    @staticmethod
    def shares_evenly(curve: Any, hook: Any) -> bool:
        """Whether the Maya ``cluster`` *hook* is takes a point as much of the way as *hook* does in
        part: a hook goes straight there, a cluster along the arc of its handle's own turn. So
        its object stands turned as it was hooked, and neither what that hangs under nor
        *curve* moves. What a parent's inverse places it by is a pivot's translate there, of
        which a cluster takes the square of its share (measured in Maya 2025)."""
        from mathutils import Matrix

        owner = hook.object
        if hook.subtarget or owner.constraints or RigUtils.moved_above(owner) or RigUtils.moved_above(curve) or RigUtils.moves(curve):
            return False
        if owner.parent is not None and (owner.parent_type != "OBJECT" or owner.matrix_parent_inverse != Matrix.Identity(4)):
            return False
        if RigUtils.moves_itself(owner, ("rotate",)) or owner.matrix_world.determinant() == 0.0:
            return False
        own = owner.matrix_basis
        rests = own @ owner.matrix_world.inverted_safe() @ curve.matrix_world @ hook.matrix_inverse.inverted_safe()
        place, turn, size = rests.decompose()
        near = lambda one, other, by: all(abs(a - b) <= by for row, held in zip(one, other) for a, b in zip(row, held))  # noqa: E731
        if min(size) <= 0.0 or not near(Matrix.LocRotScale(place, turn, size), rests, 1e-5 * max(1.0, *map(abs, place))):
            return False
        return near(turn.to_matrix(), own.to_quaternion().to_matrix(), 1e-5)

    @classmethod
    def curve_skin(cls, curve: Any) -> Optional[Dict[str, Any]]:
        """The skinned NURBS curve *curve*, one of joined pieces, is: each of its points hooked to a
        point standing at a fixed mix of others (its CVs, the mix the B-spline's knots
        make), each CV moved by an Armature constraint over bones each placed by one
        influence (a Child Of, its inverse the bind). ``None`` for any other curve.

        Returns:
            dict: ``degree``; ``knots``, Maya's ``n + degree - 1``; ``spans``, how many pieces it
            is; ``form``, Maya's (0 open, 1 closed, 2 periodic); ``own``, how many of its points
            are its own, those after them a periodic one's repeats as Maya has them
            (``ptk.MaCurveShape.going``); ``pulls``, how hard each pulls, or None; ``points``, each CV
            where it stands bound, in the curve's own space; ``influences``, each
            ``(object, bone name or "")``; ``bind``, each influence's world as bound;
            ``weights``, each CV's, one per influence; ``method``, ``dualQuaternion``,
            ``weightBlended`` or empty; ``blends``, how much of dual quaternions each CV takes of the
            second; ``clusters``, where clusters move it and no skin, ``{"name", "locator"}`` of
            each influence's (``_influence_deforms``); ``parts``, every object the mechanism is made of;
            ``name``, the skin's, its armature's (empty where it is the made one).
        """
        from mathutils import Matrix

        data = getattr(curve, "data", None)
        if curve.type != "CURVE" or len(data.splines) != 1:
            return None
        spline = data.splines[0]  # made of joined pieces, as ``_joined`` makes one
        bezier, closed = spline.type == "BEZIER", spline.use_cyclic_u
        if bezier and closed or not bezier and not (spline.type == "NURBS" and spline.use_endpoint_u and spline.use_bezier_u):
            return None
        if not curve.modifiers or any(m.type != "HOOK" or m.object is None for m in curve.modifiers):
            return None
        rows = 3 * len(spline.bezier_points) if bezier else len(spline.points)
        hooked: Dict[int, Any] = {}
        for hook in curve.modifiers:
            for row in hook.vertex_indices:
                hooked[row] = hook.object
        if sorted(hooked) != list(range(rows)):
            return None
        controls = [hooked[row] for row in (range(1, rows - 1) if bezier else range(rows))]  # an end's outer handle stands on its point
        mixes: List[Dict[Any, float]] = []
        for control in controls:
            held = [c for c in control.constraints if not c.mute]
            if not held or RigRoot.above(control) is not None or any(c.type != "COPY_LOCATION" or c.target is None for c in held):
                return None
            influences = [c.influence for c in held]
            mix: Dict[Any, float] = {}
            for k, con in enumerate(held):  # a stack of lerps: each its share of the mean
                share = influences[k]
                for later in influences[k + 1 :]:
                    share *= 1.0 - later
                mix[con.target] = mix.get(con.target, 0.0) + share
            mixes.append(mix)
        shares = {cv: [mix.get(cv, 0.0) for mix in mixes] for cv in {cv for mix in mixes for cv in mix}}
        # In the order they have down the curve: the middle of where a CV has its part comes after that of any before it.
        cvs = sorted(shares, key=lambda cv: sum(at * share for at, share in enumerate(shares[cv])) / (sum(shares[cv]) or 1.0))
        table = [[mix.get(cv, 0.0) for cv in cvs] for mix in mixes]
        run = cls._knot_steps(table, 3 if bezier else spline.order_u - 1, closed)
        if run is None:
            return None
        degree, inner = run
        armature, bones, weights, blends, stood, halves = None, None, [], [], [], []
        for cv in cvs:
            methods = cls._methods(cv)
            if methods is None or RigRoot.above(cv) is not None:
                return None
            blend, con, more = methods
            blends.append(blend)
            stood.append(con.id_data)  # where it rests
            halves += more
            given = {(t.target, t.subtarget): t.weight for t in con.targets}
            if not given or any(target is None for target, _bone in given):
                return None
            if armature is None:
                armature = next(iter(given))[0]
                bones = [bone.name for bone in armature.data.bones]
            if any(target != armature or name not in bones for target, name in given):
                return None
            weights.append([given.get((armature, name), 0.0) for name in bones])
        if armature is None:
            return None
        if RigRoot.above(armature) is not None or any(not cls._near(m, Matrix.Identity(4)) for m in [armature.matrix_basis, *(b.matrix_local for b in armature.data.bones)]):
            return None
        influences, binds, clusters = [], [], []
        stays = armature.pose.bones[-1] if armature.pose.bones[-1].name == _RigGraphNetworksInternal.STAYS else None
        for pose_bone in armature.pose.bones:
            held = [c for c in pose_bone.constraints if not c.mute]
            if pose_bone == stays and not held:
                continue
            if stays is not None:
                clusters.append({"name": pose_bone.name, "locator": bool(pose_bone.bone.get(_RigGraphNetworksInternal.LOCATOR))})
            if len(held) != 1 or held[0].type != "CHILD_OF" or held[0].target is None or abs(held[0].influence - 1.0) > 1e-9:
                return None
            target, bone = cls._unframed(held[0].target, held[0].subtarget)
            # what the influence carries the CVs by: its world, or a frame riding it
            offset = RigUtils.world_of(target, bone).inverted_safe() @ RigUtils.world_of(held[0].target, held[0].subtarget)
            influences.append((target, bone))
            binds.append(((held[0].inverse_matrix @ pose_bone.matrix_basis).inverted_safe(), offset.inverted_safe()))
        # Each CV is given where the deform it blends starts from: the influences, as
        # bound, put it where it stands bound. That place is each bone's own channels', whatever its
        # influence does now. One that 0.33 made says none: the first's place now stands for it, from
        # which it moves the same.
        first = stays or armature.pose.bones[0]
        frame = armature.matrix_world @ (first.matrix if cls._near(first.matrix_basis, Matrix.Identity(4)) else first.matrix_basis)
        basis = [cv.matrix_basis.translation for cv in stood]
        into = curve.matrix_world.inverted_safe()
        points = [into @ (frame @ point) for point in basis]
        # Its first point is a mix of more than one where its knots go on past its ends.
        own, past = len(inner), sum(weight > 1e-6 for weight in table[0]) > 1 or degree == 1 and closed
        if len(points) < own + degree:  # its last has no part but in the end that is its first again
            twin = degree - 1 if past else 0
            points, weights, blends = [*points, points[twin]], [*weights, weights[twin]], [*blends, blends[twin]]
        told = cls._knots(table, degree, inner, points, past, closed, None if bezier else [point.co[3] for point in spline.points])
        if told is None:
            return None
        knots, pulls = told
        rounds = past and cls._comes_round(points, pulls, [row[: len(influences)] for row in weights], own)
        if closed and past and not rounds:
            return None
        return {
            "degree": degree,
            "knots": knots,
            "spans": len({*inner} - {None}),
            "form": 2 if rounds else int(closed),
            "own": own if rounds else len(points),
            "pulls": pulls,
            "points": [list(point) for point in points],
            "influences": influences,
            "bind": [frame @ unbound @ offset for unbound, offset in binds],
            "weights": [row[:len(influences)] for row in weights],
            "clusters": clusters,
            "method": {frozenset((0.0,)): "", frozenset((1.0,)): "dualQuaternion"}.get(frozenset(blends), "weightBlended"),
            "blends": blends,
            "parts": [*controls, *cvs, *halves, armature],
            "name": cls._skin_name(armature),
        }

    @staticmethod
    def _methods(cv: Any) -> Optional[Tuple[float, Any, List[Any]]]:
        """``(how much of dual quaternions the empty *cv* takes, the Armature constraint that weighs
        it, the empties it stands between)``, a CV of a skinned curve as ``_build_curve_skin`` makes one:
        moved by one method, or that share of the way from where the one has it to where the
        other has. ``None`` for any other empty."""
        held = [c for c in cv.constraints if not c.mute]
        if [c.type for c in held] == ["ARMATURE"]:
            return float(held[0].use_deform_preserve_volume), held[0], []
        if [c.type for c in held] != ["COPY_LOCATION"] * 2 or held[0].influence != 1.0 or None in (held[0].target, held[1].target):
            return None
        each = [[c for c in con.target.constraints if not c.mute] for con in held]
        if [[c.type for c in cons] for cons in each] != [["ARMATURE"]] * 2 or any(RigRoot.above(con.target) is not None for con in held):
            return None
        (linear,), (volume,) = each
        weighed = [sorted((t.target.name_full if t.target else "", t.subtarget, t.weight) for t in con.targets) for con in (linear, volume)]
        if linear.use_deform_preserve_volume or not volume.use_deform_preserve_volume or weighed[0] != weighed[1] or held[0].target.matrix_basis != held[1].target.matrix_basis:
            return None
        return held[1].influence, linear, [con.target for con in held]

    @staticmethod
    def _skin_name(armature: Any) -> str:
        """What a curve skin is called: its hidden armature's name, none where the build
        made it after the curve (``INFLUENCES``)."""
        name = CoreUtils.strip_dup_suffix(armature.name)
        return "" if name.endswith(_RigGraphNetworksInternal.INFLUENCES) else name

    @staticmethod
    def _unframed(target: Any, bone: str) -> Tuple[Any, str]:
        """The node *target* (and *bone*) stands for: a builder's frame, what it rides."""
        while target is not None and target.get("rig_graph") == _RigGraphNetworksInternal.FRAME and RigRoot.above(target) is not None:
            target, bone = RigUtils.hangs_on(target)
        return target, bone

    @classmethod
    def _way_of(cls, target: Any, bone: str, way: Sequence[float]) -> List[float]:
        """The direction *way* of *target* (and *bone*), in the axes of the node that stands for
        (:meth:`_unframed`): a builder's frame of a bone has its joint's, which the bone, where it
        points another way than Maya's, holds turned (``NodeUtils.joint_turn``)."""
        from mathutils import Matrix, Vector

        stands, name = cls._unframed(target, bone)
        if stands is target or not name:
            return cls._rounded(way)
        return cls._rounded(Matrix(NodeUtils.joint_turn(stands.data.bones[name])).to_3x3().transposed() @ Vector(way))

    @staticmethod
    def _near(a: Any, b: Any, tolerance: float = 1e-6) -> bool:
        return all(abs(x - y) <= tolerance for row_a, row_b in zip(a, b) for x, y in zip(row_a, row_b))

    @staticmethod
    def _knot_steps(table: Sequence[Sequence[float]], step: int, closed: bool) -> Optional[Tuple[int, List[Optional[int]]]]:
        """``(the degree, which span each step of the knots from the curve's start to its end is)``
        of the B-spline whose joined pieces, *step* points each, mix its CVs, in order, as *table*
        says: a piece is a mix of one CV more than its degree, the next begins as many on as knots
        stand between them (``None``: such a step of no length). A *closed* one's last end is
        its first again, no row of it. ``None`` where it is no such run."""
        spans, left = divmod(len(table) - (not closed), step)
        if left or spans < 1:
            return None
        last = [max((c for row in table[at * step : at * step + step + 1] for c, weight in enumerate(row) if weight > 1e-6), default=0) for at in range(spans)]
        degree = last[0]
        if degree != step and not 1 <= degree < step <= 3:
            return None
        if closed:  # the last CV has its first part in the end that is not told
            last[-1] = len(table[0]) - (degree != step)
        inner: List[Optional[int]] = [0]
        for at in range(1, spans):
            if last[at] <= last[at - 1]:
                return None
            inner += [*[None] * (last[at] - last[at - 1] - 1), at]
        return degree, inner

    @staticmethod
    def _comes_round(points: Sequence[Any], pulls: Optional[Sequence[float]], weights: Sequence[Sequence[float]], own: int) -> bool:
        """Whether *points*, each pulling as hard as *pulls* say and moved by *weights* of what moves
        them, are *own* ones and their repeats, as Maya has them of a curve that comes round: each
        repeat stands on its own point and goes with it, or with nothing (``ptk.MaCurveShape.going``)."""
        near = 1e-5 * max(max(abs(value) for value in point) for point in points)
        goes = ptk.MaCurveShape.going(len(points), len(points) - own, 2).tolist()
        for at, with_ in enumerate(goes):
            moved = weights[with_] if with_ >= 0 else [0.0] * len(weights[at])
            if (points[at] - points[at % own]).length > near or any(abs(a - b) > 1e-5 for a, b in zip(weights[at], moved)):
                return False
            if pulls is not None and abs(pulls[at] - pulls[at % own]) > 1e-4 * pulls[at % own]:
                return False
        return True

    @staticmethod
    def _knots(
        table: Sequence[Sequence[float]], degree: int, inner: Sequence[Optional[int]], points: Sequence[Any], past: bool = False, closed: bool = False, pull: Optional[Sequence[float]] = None
    ) -> Optional[Tuple[List[float], Optional[List[float]]]]:
        """``(Maya's knots, how hard each CV pulls or None)`` of the B-spline of *degree* whose joined
        pieces, each of their points weighing *pull* (unset, all alike), mix its CVs (*points*) as
        *table* says (``_RigGraphNetworksInternal._bezier_weights`` the other way), its spans the
        steps *inner* (:meth:`_knot_steps`): ends that hold it at its first and last point, or the
        spans again *past* them (*closed*: its last end is no row of the table), and the
        spans' lengths that give it, found by Gauss-Newton. The mix holds their ratios
        alone, so their scale is Maya's own rule for them: where they run as the chords
        between the curve's edit points (Maya's chord-length parameter, ``curve -ep``),
        those chords; else one a span (``curve -p``), which also wins where spans alike fit
        both (Maya's CV curve spaces its knots so by default)."""
        import numpy as np

        wanted, spans, count = np.asarray(table, "f8"), len({*inner} - {None}), len(points)
        wanted = np.pad(wanted, ((0, 0), (0, count - wanted.shape[1])))
        # a step on either side of it more than its degree less one has no part in it
        beyond = degree - 1
        around = [inner[at % len(inner)] for at in range(-beyond, len(inner) + beyond)]
        steps = around if past else [*[None] * beyond, *inner, *[None] * beyond]
        weighed = pull is not None and max(pull) - min(pull) > 1e-6 * max(pull)
        wanted = wanted * np.asarray(pull if weighed else np.ones(len(wanted)), "f8")[:, None]

        def knots_of(lengths: Any) -> List[float]:
            stops = np.cumsum([0.0, *(0.0 if at is None else lengths[at] for at in steps)])
            return (stops - stops[beyond]).tolist()

        def pulls(got: Any) -> Any:  # what each CV weighs that takes *got* nearest to what is wanted
            return (got * wanted).sum(0) / np.maximum((got * got).sum(0), 1e-30)

        def mixed(lengths: Any) -> Any:
            maya = knots_of(lengths)
            made = _RigGraphNetworksInternal._bezier_weights([maya[0], *maya, maya[-1]], degree)
            made = made[: len(made) - closed]
            return np.array([[row.get(c, 0.0) for c in range(count)] for row in made]) if len(made) == len(wanted) else None

        def off(lengths: Any) -> Any:
            got = mixed(lengths)
            return None if got is None else (got * (pulls(got) if weighed else 1.0) - wanted).ravel()

        logs = np.zeros(spans)
        for _step in range(50):
            lengths = np.exp(logs - logs.mean())
            miss = off(lengths)
            if miss is None:
                return None
            if np.abs(miss).max() < 1e-5 * (max(pull) if weighed else 1.0):
                stand = np.asarray([[float(v) for v in point] for point in points])
                edits = np.asarray(table, "f8")[:: max(degree, 3)] @ stand[: len(table[0])]  # each span's first point, and the last
                edits = np.vstack([edits, edits[:1]]) if closed else edits
                chords = np.linalg.norm(np.diff(edits, axis=0), axis=1)
                ratios = lengths / lengths.sum()
                if np.abs(ratios * spans - 1.0).max() < 1e-5:  # both fit where spans are alike: Maya's default
                    lengths = np.ones(spans)
                elif chords.sum() > 0.0 and np.abs(chords / chords.sum() - ratios).max() < 1e-5:
                    lengths = chords
                weights = pulls(mixed(lengths)) if weighed else None
                if closed and weighed:  # its last, which has no part in the table
                    weights[-1] = weights[degree - 1 if past else 0]
                return [round(k, 9) + 0.0 for k in knots_of(lengths)], None if weights is None else weights.tolist()
            jacobian = np.empty((miss.size, spans))
            for j in range(spans):
                nudged = logs.copy()
                nudged[j] += 1e-6
                jacobian[:, j] = (off(np.exp(nudged - nudged.mean())) - miss) / 1e-6
            logs = logs - np.linalg.lstsq(jacobian, miss, rcond=None)[0]
        return None
