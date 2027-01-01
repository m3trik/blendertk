# !/usr/bin/python
# coding=utf-8
"""Build a RigGraph in Blender -- phase 3 of the rig-transfer stack.

The planner (``pythontk.RigPlanner``) decides what this target can build from
a graph and what must be baked; this module is the target. It composes the
rig primitives ``RigUtils`` already has -- a Maya ``parentConstraint`` is a
``CHILD_OF``, an ``aimConstraint`` a ``TRACK_TO``, a set-driven key a driver
whose own F-curve holds the keys, an ``ikSplineSolver`` a ``SPLINE_IK`` -- and
declares what it leaves of an op as data the planner reads (:meth:`capability`).

The planner attaches ``verify`` to every record it builds: a built constraint
is measured against the source's sampled points (``pythontk.RigVerify``) before
it is trusted, never assumed equivalent because its name matches.

Identity is the node's path in its source. An FBX keeps only the leaf, so ids
resolve by leaf, the importer's ``.NNN`` collision suffixes stripped as the
manifest appliers strip them, and nodes sharing one by their ancestors. Joints
arrive as bones of an imported armature and resolve by bone name.

``import bpy`` is deferred into the call bodies (no import side effects), so
the surface resolves under headless ``--background`` and in plain-venv tests.
"""

from __future__ import annotations

import dataclasses
import functools
import itertools
import math
import re
from contextlib import contextmanager, suppress
from typing import Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.core_utils.fcurves import Fcurves
from blendertk.core_utils.units import Units
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._aim_matrix import AIM_SPACE
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._ik_reach import IkReach
from blendertk.rig_utils._node_switches import NodeSwitches
from blendertk.rig_utils._node_tail import NodeTail
from blendertk.rig_utils._places_known import PlacesKnown
from blendertk.node_utils._node_groups import NodeInputs
from blendertk.node_utils._nurbs_surface import NurbsCage
from blendertk.rig_utils._rig_graph_beneath import _RigGraphBeneathInternal
from blendertk.rig_utils._rig_graph_character import _RigGraphCharacterInternal
from blendertk.rig_utils._rig_graph_folds import IkFold, _RigGraphFoldsInternal
from blendertk.rig_utils._rig_graph_matrices import _RigGraphMatricesInternal
from blendertk.rig_utils._rig_graph_rivets import FACES, RIVET
from blendertk.rig_utils._rig_graph_settings import SettingPlugs, _RigGraphSettingsInternal
from blendertk.rig_utils._rig_graph_stacks import StackProgram
from blendertk.rig_utils._rig_graph_splines import _RigGraphSplinesInternal
from blendertk.rig_utils._rig_graph_undo import HeldPart, _RigGraphUndoInternal
from blendertk.rig_utils._rig_root import RigRoot
from blendertk.rig_utils._rig_utils import RigUtils
from blendertk.rig_utils._shared_solves import SharedSolves, _SharedSolvesBuilding
from blendertk.rig_utils._shape_weights import ShapeWeights
from blendertk.rig_utils._stand_ins import StandIns
from blendertk.rig_utils._whole_numbers import WholeNumbers
from blendertk.xform_utils._xform_utils import XformUtils


class _RigGraphBuilderInternal(_RigGraphUndoInternal, _RigGraphBeneathInternal, _RigGraphCharacterInternal, _RigGraphMatricesInternal, _RigGraphFoldsInternal, _RigGraphSplinesInternal, _RigGraphSettingsInternal, _SharedSolvesBuilding):
    """Resolution and the per-op builders (utility-node networks: the mixin)."""

    def __init__(
        self,
        made: Optional[Mapping[str, Tuple[str, str]]] = None,
        plays: Optional[Callable[[Optional[List[str]]], Any]] = None,
        shaders: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """
        Parameters:
            made: ``{a node's path in the file it was read from: (object name, bone
                name or "")}``: what the scene's maker made of each node, where it
                says (``MaMaking.land``). A record's id is then met with that alone;
                a file whose importer says nothing (an FBX's) is met by name.
            plays: Called with what each record that is not built, or is taken back, drives
                (``RigGraph.part_of``'s parts), to key it as the rig plays it, before
                anything is measured on it again; with None, to key all of them
                (:meth:`abandon`). What lands with its keys needs none.
            shaders: ``{a shader's name in that file: the material made of it}``, as *made*
                says of the nodes: two of a file may be called one name here.
        """
        self._made: Dict[str, Tuple[str, str]] = dict(made or {})
        #: ``{node id: (object, bone name or "")}`` of the nodes the maker spoke of.
        self._told: Dict[str, Tuple[Any, str]] = {}
        #: Each of those: what the maker made of one node is no other node's.
        self._claimed: Set[Tuple[Any, str]] = set()
        #: EVERY object per leaf -- the two production configs carry
        #: identical leaves, and a first-wins lookup gave one of them both rigs.
        self._by_leaf: Dict[str, List[Any]] = {}
        self._bones: Dict[str, Tuple[Any, str]] = {}
        #: The material made of each shader, where the maker says; each the objects built on
        #: wear, by its name; and the graph's nodes that are materials, ``{id: its name in the
        #: file}`` (:meth:`_material`).
        self._shaders: Dict[str, Any] = dict(shaders or {})
        self._worn: Dict[str, Any] = {}
        self._nowhere: Dict[str, str] = {}
        self._drivers: List[Any] = []
        self._edits_none()  # what each record's build edits, so a verify miss can take it back (schema 9.4)
        #: The payload's own baked keys on channels a built record now drives,
        #: MUTED for the verify step: the file keys constrained motion too,
        #: and a fresh constraint composed on top of those keys is a double
        #: transform (217/217 production blends diverged before this). A pass
        #: deletes them (:meth:`commit`); a miss unmutes them (:meth:`remove`).
        #: No kind of ``UNDO``: a second solve (:meth:`again`) undoes the first, and what
        #: the record silenced must stay so through it.
        self._muted: Dict[str, List[Any]] = {}
        #: ``record id -> {(armature, path)}``: the angles of each bone the record turns, which it
        #: landed by for the build alone (:meth:`_turn_unkeyed`).
        self._angled: Dict[str, Set[Tuple[Any, str]]] = {}
        #: What keys the parts of the graph (``RigGraph.part_of``) it is called with, as the rig
        #: plays them, and the records that fell since it was last asked (:meth:`_play_fallen`).
        self._key_unbuilt, self._fallen = plays, []
        #: The hide keys given meanwhile, muted while what they hide is measured (:meth:`evaluable`).
        self._hushed: Optional[List[Any]] = None
        #: ``record id -> ((object, bone name), whether it is what the node draws)``: what each
        #: record of the build shows and hides (:meth:`_switch_records`).
        self._switched: Dict[str, Tuple[Tuple[Any, str], bool]] = {}
        #: ``record id -> [(owner, path, index)]``: the channels a blend leaves the
        #: driven, an axis it skips (:meth:`_skip_axes`), whose keys stay live.
        self._kept: Dict[str, List[Tuple[Any, str, int]]] = {}
        #: Bones a built record targets that arrived CONNECTED (head glued to the
        #: parent's tail -- no constraint can place such a head), unglued by
        #: :meth:`_free_bones` for the build: ``(armature, bone) -> record ids``.
        #: :meth:`remove` re-glues one once no built record needs it.
        self._freed: Dict[Tuple[Any, str], set] = {}
        #: Every object a built record touches (targets, spaces, their
        #: armatures), for :meth:`evaluable`.
        self._evaluable: List[Any] = []
        self._current: Optional[str] = None
        #: What the graph says sizes a node, by the node's name (:meth:`_size_moves`).
        self._sized: Dict[Tuple[str, str], List[Any]] = {}
        #: The same of what an IK stretches (:meth:`_size_moves`).
        self._stretched: Dict[Tuple[str, str], List[Any]] = {}
        #: Whether each node asked of is sized evenly, and whether it is at all (:meth:`_sizing`).
        self._even: Dict[Tuple[str, bool], Tuple[bool, bool]] = {}
        #: The nodes a record of the rig reads an angle of (:meth:`angles_read`).
        self._angles_read: Set[str] = set()
        #: Records in an object-level cycle nothing breaks, with the reason
        #: they go to the bake: built, they would read a step late.
        self._cyclic: Dict[str, str] = {}
        #: ``{a node read by its place alone in a loop (:meth:`_node_key`): the empty at it, once
        #: made}``, and ``{record id: such a node}`` for each that places one, built on its empty.
        self._heads: Dict[str, Any] = {}
        self._led: Dict[str, str] = {}
        #: Those of the heads that play their node's keys at most, and no hand, and whether what
        #: reads one is its own node alone (:meth:`_headed`).
        self._keyed_heads: Dict[str, bool] = {}
        #: ``{an object free in a loop: the empty beneath it that turns for it, once made}``
        #: (:meth:`_hang_turners`), an earlier build's too, and ``{record id: such an object}`` for
        #: each built on that empty.
        self._turners: Dict[str, Any] = {}
        self._borne: Dict[str, str] = {}
        #: What the source called each constraint that takes a source of its own name, by its address.
        self._source_words: Dict[int, str] = {}
        #: ``{node id: (what holds them, the path)}`` of the own angles no turn tells, read as the
        #: numbers they are: an empty that plays an object's keys, or a bone's own (:meth:`_tells_own`).
        self._own_angles: Dict[str, Tuple[Any, str]] = {}
        #: ``{node id: the empty that plays its own channels}`` (:meth:`_play_own`), and which it is read for.
        self._own_stands: Dict[str, Any] = {}
        self._own_paths: Dict[str, Set[str]] = {}
        #: The records built the other way there is (:meth:`again`), and so whenever they are built
        #: anew: an aim told by a node tree (:meth:`_tell_aims`), any other by :meth:`_way_changed`.
        self._otherwise: Set[str] = set()
        #: The frame the rig is built at.
        self._built_at = 0.0
        #: ``{record id: its node}`` for each aim that reads its own node's place: what is aimed is a
        #: stand there (:meth:`_on_stand`).
        self._own_aims: Dict[str, str] = {}
        #: ``{one of those of :attr:`_heads` a surface lays past where its empty stands: what stands
        #: where that leaves it, once made}`` (:meth:`_lay_under`).
        self._under: Dict[str, Any] = {}
        #: Records touching a node that landed turned off its source's axes,
        #: with the reason they go to the bake (:meth:`_turn_back`).
        self._refused: Dict[str, str] = {}
        #: How the source states each node the build measures (``ptk.RigLanding``), or None.
        self._landing: Any = None
        #: Bones turned back to their source's axes, the armatures whose glue a turn
        #: lifted, and the edit that states the turns (:meth:`_turn_back`, :meth:`settle`).
        self._turned: Dict[Tuple[Any, str], Tuple[Any, List[str]]] = {}
        self._unglued: Dict[Any, Set[str]] = {}
        self._turn_edit = ""
        #: Where each imported bone's joint stands in its armature, as the bone said it
        #: when the build began (:meth:`_note_joints`): a build that turns a bone's rest
        #: says its joint's axes again from this (:meth:`_say_joints`).
        self._joints: Dict[Tuple[Any, str], Any] = {}
        #: Names of the objects made or placed since the scene was last
        #: evaluated: their world matrix is not read yet (:meth:`_world`).
        self._unread: Set[str] = set()
        #: What of the scene stands where it was last worked out, by what was built since (:meth:`_where_now`).
        self._known = PlacesKnown(IkFold.solved)
        #: What a build made in a node's place, by its name: ``(it, the node)``.
        self._stood: Dict[str, Tuple[Any, Any]] = {}
        #: ``{record id: what bends its chain as Maya's does}`` of each chain that has a bend to
        #: fold by (:meth:`RigGraphBuilder.again`).
        self._folds: Dict[str, Callable[[], None]] = {}
        #: Each IK a record's own bones hold: ``record id -> (constraint, pose bone, whether it bends them
        #: alike wherever the last starts)``, the two as an edit tells them (:meth:`_plays_beside`).
        self._solvers: Dict[str, Tuple[Any, Any, bool]] = {}
        #: ``{spline record: (how many of its edits stay, and of the curves it muted, what lays its
        #: chain the other way)}`` (:meth:`again`).
        self._other_ways: Dict[str, Tuple[int, int, Callable[[], None]]] = {}
        #: ``{record id: how much of what it made came before its fold}``, of a chain bent by one.
        self._bent: Dict[str, int] = {}
        self._networks_reset(ptk.RigGraph())

    # ------------------------------------------------------------ resolution
    def _index(self, imported: Sequence[Any]) -> None:
        """One lookup for the run: leaf name -> its objects, and bone name ->
        (armature, bone) for every imported armature."""
        self._by_leaf.clear()
        self._bones.clear()
        self._worn.clear()
        for obj in imported:
            try:
                name = obj.name
            except ReferenceError:
                continue
            self._by_leaf.setdefault(self._leaf(name), []).append(obj)
            for slot in getattr(obj, "material_slots", ()):
                if slot.material is not None:
                    self._worn.setdefault(slot.material.name_full, slot.material)
            if getattr(getattr(obj, "data", None), "bones", None) is not None:
                for bone in obj.data.bones:
                    self._bones.setdefault(self._leaf(bone.name), (obj, bone.name))

    @staticmethod
    def _leaf(name: str) -> str:
        """What the id of an object or a bone called *name* ends in, its duplicate's number aside."""
        return ptk.UsdLayers.spelled(re.sub(r"\.\d+$", "", name))

    def _note_joints(self, imported: Sequence[Any]) -> None:
        """Note where each imported bone's joint stands (``NodeUtils.joint_turn``) and the
        order it turns in, before anything turns a bone: its own, which no build changes."""
        from mathutils import Matrix

        self._joints = {}
        for armature in imported:
            try:
                bones = getattr(getattr(armature, "data", None), "bones", None) or ()
            except ReferenceError:
                continue
            for bone in bones:
                if not NodeUtils.is_transform_bone(bone):  # a transform's bone turns no way
                    turn = NodeUtils.joint_turn(bone)
                    mode = armature.pose.bones[bone.name].rotation_mode
                    order = [max(range(3), key=lambda row: abs(turn[row]["XYZ".index(axis)])) for axis in mode] if len(mode) == 3 else None
                    self._joints[(armature, bone.name)] = (bone.matrix_local @ Matrix(turn).transposed(), order, bone.matrix_local.copy())

    def _say_joints(self) -> None:
        """Say on each bone the build turned which of its joint's axes it now runs along, and
        the whole turn where a solve wanted it aimed off them (``_orient_chain``)
        (``NodeUtils.say_joint_turn``), so the joint is stated back with the axes it had. Its Euler order
        follows: each letter the bone's axis its joint's now lies along, so the joint turns
        in the order it did. A bone whose rest no build turned since says what it said."""
        for (armature, name), (joint, order, rest) in list(self._joints.items()):
            try:
                bone = armature.data.bones.get(name)
            except ReferenceError:
                continue
            if bone is None or bone.matrix_local == rest:
                continue
            turn = joint.inverted_safe() @ bone.matrix_local
            NodeUtils.say_joint_turn(bone, turn)
            self._ordered(armature.pose.bones[name], turn, order)
            self._joints[armature, name] = joint, order, bone.matrix_local.copy()

    @staticmethod
    def _ordered(pose: Any, turn: Any, order: Optional[Sequence[int]]) -> None:
        """Have the pose bone *pose*, which stands *turn* off its joint, turn in the *order* that
        does (:meth:`_note_joints`): each letter the bone's axis the joint's now lies along. Its
        angles are left as they are, for Blender spells none again from one order to another."""
        if order is not None and len(pose.rotation_mode) == 3:
            mode = "".join("XYZ"[max(range(3), key=lambda column: abs(turn[row][column]))] for row in order)
            if mode != pose.rotation_mode and sorted(mode) == ["X", "Y", "Z"]:
                pose.rotation_mode = mode

    def _tell(self, rig: Any) -> None:
        """Which object, or bone, each node of *rig* is, where the scene's maker said
        what it made of the node's path (:attr:`_made`)."""
        import bpy

        self._told = {}
        self._nowhere = {node.id: node.path for node in rig.nodes if node.kind == ptk.RigNode.MATERIAL}
        for node in rig.nodes:
            name, bone = self._made.get(node.path) or ("", "")
            obj = bpy.data.objects.get(name) if name else None
            if obj is not None:
                self._told[node.id] = (obj, bone)
        self._claimed = set(self._told.values())

    def _object(self, node_id: str) -> Any:
        """The object a node id names, or None. Where the scene's maker said what it
        made of the node, that (a bone is no object). Else the one of its leaf name, and
        among several sharing it the one whose parent chain holds most of the
        id's ancestors, in their order. A parent the id does not name is passed
        over: a skinned mesh lands under its armature."""
        told = self._told.get(node_id)
        if told is not None:
            return None if told[1] else told[0]
        segments = [seg for seg in node_id.split("/") if seg]
        # What the maker made of one node is never taken for another of its name.
        candidates = [obj for obj in self._by_leaf.get(segments[-1] if segments else "", []) if (obj, "") not in self._claimed]
        if len(candidates) <= 1:
            return candidates[0] if candidates else None

        def score(obj: Any) -> int:
            wanted, cur = segments[:-1], obj.parent
            matched = 0
            while cur is not None and wanted:
                name = self._leaf(cur.name)
                if name in wanted:
                    # what stands above it, from its last mention up
                    wanted = wanted[: len(wanted) - 1 - wanted[::-1].index(name)]
                    matched += 1
                cur = cur.parent
            return matched

        return max(candidates, key=score)

    def _is_armature(self, obj: Any) -> bool:
        return getattr(getattr(obj, "data", None), "bones", None) is not None

    def _own_object(self, node_id: str) -> Any:
        """The object a node id IS, or None: a joint is a bone, whatever
        armature shares its name. A group that holds joints landed as their
        armature, which is that group's own object."""
        obj = self._object(node_id)
        if obj is not None and self._is_armature(obj) and self._bone(node_id) is not None:
            return None
        return obj

    def _own_bone(self, node_id: str) -> Optional[Tuple[Any, str]]:
        """The bone a node id IS, as :meth:`_bone` gives it, or None: of an object that shares a
        joint's name, none (:meth:`_own_object`)."""
        return self._bone(node_id) if self._own_object(node_id) is None else None

    def _anchor(self, node_id: str, position: bool = False) -> Tuple[Any, Optional[str]]:
        """``(target, subtarget)`` for a constraint source: an object, or the
        armature + bone name when the id names a joint (joints arrive as bones),
        or the helper holding a re-oriented bone's source frame, or what turns for an object
        (:meth:`_whole`). One whose reader wants
        only where it stands (*position*) is itself, or the empty at its origin where that
        breaks a loop (:meth:`_head_stand`). What a node stands for alone (:attr:`_derived`) is that."""
        if node_id in self._derived:
            return self._derived[node_id], None
        head = self._head_stand(node_id) if position else None
        if head is not None:
            return head, None
        obj = self._own_object(node_id)
        if obj is not None:
            return obj if position else self._source_frame(obj) or self._whole(obj), None
        bone = self._bone(node_id)
        if bone is not None:
            frame = None if position else self._source_frame(bone)
            return (frame, None) if frame is not None else bone
        raise ptk.RigRefusal(f"no imported object or bone for {node_id!r}")

    def _constrain_to(
        self,
        node_id: Any,
        ctype: str,
        target: Any,
        subtarget: Optional[str] = None,
        **props: Any,
    ) -> Any:
        """One constraint on the object OR pose bone *node_id* names, or on the helper it
        is, bound to *target* (+ *subtarget* bone); tracked for :meth:`remove`. A node whose
        empty the record being built places (:attr:`_led`) is that empty, but for its turn, and one an
        empty turns for (:attr:`_borne`) that one."""
        if subtarget is not None:
            props["subtarget"] = subtarget
        owner = self._own_object(node_id) if isinstance(node_id, str) else node_id
        if isinstance(node_id, str) and ctype not in ("COPY_ROTATION", "COPY_SCALE") and self._led.get(self._current or "") == self._node_key(node_id):
            owner = self._head_stand(node_id, under=True)
        if owner is not None:
            turns = self._whole(owner) if self._borne.get(self._current or "") == owner.name else owner
            con = RigUtils._constraint(turns, ctype, target, **props)
            self._in_mirror(con, *RigUtils.hangs_on(owner), rest=RigUtils.rest_under(owner))
            return self._track("constraint", turns, con)
        bone = self._bone(node_id)
        if bone is None:
            raise ptk.RigRefusal(f"no imported object or bone for {node_id!r}")
        armature, name = bone
        con = RigUtils.add_bone_constraint(
            armature, name, ctype, target=target, **props
        )
        pose = armature.pose.bones[name]
        self._in_mirror(con, armature, pose.parent.name if pose.parent is not None else "", pose.bone.inherit_scale != "FULL")
        return self._track("bone_constraint", pose, con)

    def _in_mirror(self, con: Any, above: Optional[Any], bone: str, aside: bool = False, rest: Any = None) -> None:
        """Have *con*, a turn copied in the world, copied in what its owner hangs in (*above*, or
        its *bone*, by where its channels count from there, *rest*) where that stands mirrored: a
        turn holds no mirror, so one put on in the world
        takes the owner's from it. A joint that sets the size of that *aside* leans by none of it,
        and has it copied in the world's mirror (:meth:`_mirror`). One with no target yet is
        Blender's own, put back by its settings (:meth:`_restored`)."""
        if con.type != "COPY_ROTATION" or con.target is None or con.owner_space != "WORLD" or above is None:
            return
        turned_over = rest is not None and rest.determinant() < 0.0
        if (self._hold(above, bone).determinant() < 0.0) == turned_over:
            return
        if turned_over:
            above, bone = self._riding(above, bone or None, rest), ""
        self._work_in(con, *((self._mirror(), "") if aside else (above, bone)))

    def _mirror(self) -> Any:
        """The world as what stands mirrored sees it: the file's root, one axis turned over."""
        from mathutils import Matrix

        return self._riding(self._root(), None, Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0)))

    def _work_in(self, con: Any, above: Any, bone: str) -> None:
        """Have *con* read both sides in *above*, or its *bone*. A root bone's own armature is no
        space to Blender, which turns such a constraint off (measured): an empty riding it is."""
        from mathutils import Matrix

        if above == con.id_data and not bone:
            above = self._rider(above, None, Matrix.Identity(4))
        con.owner_space = con.target_space = "CUSTOM"
        con.space_object, con.space_subtarget = above, bone

    @staticmethod
    def _handed(frame: Any, within: Any) -> Any:
        """*frame*, a turn to be copied, for what hangs in *within*: its three axes turned over
        where one of the two stands mirrored and the other not, as Maya takes a turn between
        them. Blender reads one off a matrix that mirrors as none it holds (measured), so
        both stand alike (:meth:`_in_mirror`)."""
        from mathutils import Matrix

        return frame @ Matrix.Diagonal((-1.0, -1.0, -1.0, 1.0)) if frame.determinant() * within.determinant() < 0.0 else frame

    def _handed_told(self, node_id: str, turn: Any) -> Any:
        """*turn* (:meth:`_handed`) of what a node tree tells in the frame the own channels of the
        node *node_id* count from, mirrored with that (:meth:`_counts_in`), to be copied in what the
        node landed hanging in: that is mirrored too, but where it is a bone, which rests as none a
        joint was bound mirrored as."""
        read = self._hold(*self._leans_in(node_id)) if self._hangs_leaning(node_id) else self._hangs_in(node_id)
        return self._handed(turn, read @ self._counts_in(node_id))

    def _turned_alike(self, target: Any, bone: Optional[str], helper: Any) -> Tuple[Any, Optional[str]]:
        """What the empty *helper* copies the turn of *target*, or of its *bone*, off: itself, or
        an empty riding it turned over, where one of the two hangs mirrored (:meth:`_handed`)."""
        from mathutils import Matrix

        within = Matrix.Identity(4) if helper.parent is None else self._hold(*RigUtils.hangs_on(helper))
        if self._world(target, bone).determinant() * within.determinant() >= 0.0:
            return target, bone
        return self._rider(target, bone, self._handed(Matrix.Identity(4), Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0)))), None

    @staticmethod
    def _signs(sizes: Sequence[float]) -> Any:
        """Along which axes the *sizes* mirror, as a matrix: no part of the turn Maya copies of
        a node they are the size of, or gives it."""
        from mathutils import Matrix

        return Matrix.Diagonal((*(math.copysign(1.0, v) for v in sizes), 1.0))

    def _hangs_in(self, node_id: str) -> Any:
        """The world matrix of what the node *node_id* landed hanging in, by the still frame an
        object counts its channels from there (:meth:`_still`), which a bone rests in."""
        from mathutils import Matrix

        obj = self._own_object(node_id)
        if obj is None:
            armature, name = self._bone(node_id)
            above = armature.pose.bones[name].parent
            return self._hold(armature, above.name if above is not None else None)
        return Matrix.Identity(4) if obj.parent is None else self._hold(*RigUtils.hangs_on(obj)) @ self._still(node_id)

    def _bone(self, node_id: str) -> Optional[Tuple[Any, str]]:
        """``(armature, bone name)`` where a node id names a joint: what the scene's
        maker made of it, else the bone of its leaf name that the maker made of no node."""
        told = self._told.get(node_id)
        if told is not None:
            return told if told[1] else None
        held = self._bones.get(node_id.rsplit("/", 1)[-1])
        return None if held in self._claimed else held

    def _turn_back(self, rig: Any, record_ids: Sequence[str], landing: Any) -> int:
        """Measure how each node the records in *record_ids* touch LANDED
        against the source's own axes, and where each sampled node stands against
        where its source states it (``pythontk.RigLanding``; schema 15.14),
        so every record builds on the joint as the source holds it. The import
        points a bone at its children by swapping its axes. One whose records
        can take that turn stays pointed (:attr:`_pointed`); any other is
        turned back onto its joint's axes (:meth:`_needs_axes`), which a swap
        lets be exact: the rest turns, and each pose channel and key is
        relabeled. A node landed turned any other way (its rotate axis, which
        a landing leaves undrawn: schema 15.25) is exact where its records only
        read it whole: the turn is the constant they read it through
        (:attr:`_pointed`, a bone's or an object's), or solve it from there
        (:meth:`_solved_whole`). Any other record touching
        it is refused: built on a guess, it would be wrong. Returns the bones
        turned back."""
        import bpy
        from mathutils import Matrix

        self._refused: Dict[str, str] = {}
        self._turned: Dict[Tuple[Any, str], Tuple[Any, List[str]]] = {}
        self._unglued: Dict[Any, Set[str]] = {}
        self._landing = landing
        if landing is None:
            return 0
        records = [record for record in map(rig.record, record_ids) if record is not None]
        touched = {record.id: [] if record.key in self._FRAMELESS else record.framed_ids() for record in records}
        nodes = {node_id for ids in touched.values() for node_id in ids}.union(*(record.seen_ids() for record in records))
        with CoreUtils.preserved_frame(), self._taking_all(records):
            corrections = {node_id: self._unmirrored(node_id, held) for node_id, held in landing.measure(self.sample_axes, nodes).items()}
            # One of no size there (a claw drawn in) shows no axes: its bone says how it was landed.
            for node_id in nodes.difference(corrections).intersection(landing.axes):
                bone = self._bone(node_id) if self._own_object(node_id) is None else None
                if bone is not None:
                    corrections[node_id] = [list(row[:3]) for row in NodeUtils.joint_turn(bone[0].data.bones[bone[1]])[:3]]
            # And where each stands: a node measured from the point it turns about
            # landed with its origin there, apart from where its source's matrix stands.
            landing.stand(self.sample_world)
        turned: Dict[Any, Dict[str, Any]] = {}
        refused: Dict[str, str] = {}
        swapped: Dict[str, Tuple[Any, str]] = {}
        other: Dict[str, Any] = {}
        for node_id, correction in corrections.items():
            if ptk.RigLanding.is_identity(correction):
                continue
            bone = self._own_bone(node_id)
            if bone is not None and ptk.RigLanding.swap(correction) is not None:
                swapped[node_id] = bone  # pointed, until a record needs its joint's axes
                # the swap itself, not the sampling of it: what holds it holds no error
                self._pointed[bone] = Matrix(ptk.RigLanding.frame(ptk.RigLanding.exact(correction))).to_4x4()
            else:
                other[node_id] = correction
        # (a chain runs as it landed by the swaps just held: _joint_frame)
        # A channel that is read is read on the axis of the bone it lies along (:meth:`_landed_axis`).
        needs_axes = self._needs_axes(records, {record.id for record in records if self._chain_runs(record) or self._copied_alike(record)}, plugs=False)
        driven = {node_id for record in records if not self._solved_whole(record) for node_id in record.placed_ids()}
        needs = needs_axes if not other else driven | self._needs_axes(records, {record.id for record in records if self._solved_whole(record)})
        for node_id, correction in other.items():
            obj = self._own_object(node_id)
            held = obj if obj is not None else self._bone(node_id)
            if held is not None and node_id not in needs:
                # read whole only: a turn, made a pure one (the sampling's float aside)
                self._pointed[held] = Matrix(ptk.RigLanding.frame(correction)).to_quaternion().to_matrix().to_4x4()
            else:
                refused[node_id] = (
                    f"{self._rig.leaf(node_id)} landed turned off its source's axes "
                    "(no swap of them), so no record can read it as the source holds it"
                )
        for node_id, bone in swapped.items():
            if node_id in needs_axes:
                del self._pointed[bone]
                turned.setdefault(bone[0], {})[bone[1]] = corrections[node_id]
                self._turned[bone] = (corrections[node_id], [r for r, ids in touched.items() if node_id in ids])
        for record_id, ids in touched.items():
            reasons = [refused[n] for n in ids if n in refused]
            if reasons:
                self._refused[record_id] = reasons[0]
        for armature, bones in turned.items():
            self._swap_back(armature, bones)
        if turned:
            bpy.context.view_layer.update()
            self._say_joints()  # what holds a bone is told by its joint's axes, as the records are built
        return sum(len(bones) for bones in turned.values())

    @contextmanager
    def _taking_all(self, records: Iterable[Any]) -> Iterator[None]:
        """Have each bone one of *records* places by a program take all of its parent meanwhile, turn and size, as its
        source states the channels it landed with (``ptk.RigTransfer.stacked``): where those stand it is measured so, and
        the part it takes of its parent (``RigUtils.takes_part``) is its program's to say, at any frame where that shows."""
        ids = {node_id for record in records if record.key == "transform/stack" for node_id in record.target_ids()}
        held = [(armature.data.bones[name], armature.pose.bones[name]) for armature, name in filter(None, map(self._own_bone, sorted(ids)))]
        was = [(bone, bone.inherit_scale, bone.use_inherit_rotation) for bone, pose in held if RigUtils.takes_part(pose)]
        try:
            for bone, _size, _turn in was:
                bone.inherit_scale, bone.use_inherit_rotation = "FULL", True
            yield
        finally:
            for bone, size, turn in was:
                bone.inherit_scale, bone.use_inherit_rotation = size, turn

    def _unmirrored(self, node_id: str, correction: Sequence[Sequence[float]]) -> List[List[float]]:
        """The *correction* of the node *node_id*, less the axes its bone says its node stands
        mirrored along (``NodeUtils.bound_size``), which is no turn of the bone's."""
        size = self._size_of(node_id)
        signs = [1.0] * 3 if size is None else [math.copysign(1.0, size[at][at]) for at in range(3)]
        return [[sign * float(v) for v in row] for sign, row in zip(signs, correction)]

    #: A pose channel's path -> the indices of its axis components (a
    #: quaternion's and an axis-angle's w/angle stays at 0) and whether a
    #: component turns sign with its axis (a scale never does).
    _AXIS_CHANNELS: Dict[str, Tuple[Tuple[int, int, int], bool]] = {
        "location": ((0, 1, 2), True),
        "rotation_euler": ((0, 1, 2), True),
        "rotation_quaternion": ((1, 2, 3), True),
        "rotation_axis_angle": ((1, 2, 3), True),
        "scale": ((0, 1, 2), False),
    }

    #: The ops whose build reads no node's axes: a character copies local turns, whatever
    #: frame each bone rests in, and world places (``_RigGraphCharacterInternal``); Blender's
    #: own constraints are said on its own bones' axes (:meth:`_build_stack`).
    _FRAMELESS: Set[str] = {"transform/character", "transform/stack"}

    @classmethod
    def _needs_axes(cls, records: Sequence[Any], standing: Set[str] = frozenset(), plugs: bool = True) -> Set[str]:
        """The nodes *records* need standing on their own axes: each one a
        record turns by an axis of its own, or with *plugs* reads a channel of told on them. One needs none
        that is only read whole (:meth:`_source_frame`), placed whole
        (:meth:`_placed_whole`), driven channel by channel (each is one of
        the bone's: :meth:`_landed_axis`), or solved as it stands (the records
        whose ids are *standing*: :meth:`_chain_runs`)."""
        needs: Set[str] = set()
        for record in records:
            if (
                record.shape == "transform"
                and record.key != "transform/matrix"
                and record.key not in cls._FRAMELESS
                and record.id not in standing
                and not cls._placed_whole(record)
            ):
                needs.update(record.target_ids())
            read = [plug for _path, plug in record.plug_paths()] if plugs else []
            read += [s["plug"] for s in record.sources if s.get("plug")] if plugs else []
            needs |= {node for node, attr in map(ptk.RigGraph.split_plug, read) if ptk.RigGraph.framed(attr)}
        return needs

    def _chain_runs(self, record: Any) -> bool:
        """Whether *record* is an IK whose chain runs joint to joint as it landed (one made
        in Blender, or one arrival pointed): its solve reaches with the bones as they
        stand, so none is turned onto its joint's axes and pointed again, which left a
        helper on each (``_orient_chain``) in a scene that never had one. A spline chain
        whose joints turn as its record says is built on those axes (``_spline_mechanism``),
        so it is no such chain."""
        if record.key not in ("transform/ik", "transform/spline_ik"):
            return False
        if record.key == "transform/spline_ik" and self._spline_turns(record.params.copy()):
            return False
        chain = record.target.get("chain") or []
        bones = [self._bone(node_id) for node_id in chain]
        if not bones or None in bones or any(armature != bones[0][0] for armature, _name in bones):
            return False
        armature, names = bones[0][0], [name for _armature, name in bones]
        end = self._chain_end(armature, names[-1], record.params.copy())
        return self._runs_whole(armature, names, record.key == "transform/spline_ik", end)

    @staticmethod
    def _solved_whole(record: Any) -> bool:
        """Whether *record* is an IK that turns each joint as a whole, whatever its own axes:
        one that sets a single axis of a joint whole (``whole``, a part of the solve) does
        not, nor a spline's, whose joints twist about theirs."""
        return record.key == "transform/ik" and all(axes in ("", "xyz") for axes in record.params.get("whole") or ())

    @staticmethod
    def _placed_whole(record: Any) -> bool:
        """Whether *record* gives its target a place and a turn as a whole (a
        parent, point or orient constraint), whatever way its axes point, or aims it by the
        axes it has there (:meth:`_own_way`). A scale is given axis by axis: one copied with
        them asks both to be pointed alike (:meth:`_copied_alike`)."""
        return record.key == "transform/aim" or record.key == "transform/blend" and "scale" not in (record.target.get("channels") or ())

    def _source_frame(self, bone: Any) -> Any:
        """The helper standing as the joint *bone* (``(armature, name)``) does
        in the source, where the bone points another way; None where it does
        not: one riding it, made when a record first reads it (:meth:`_riding`), said
        in the bone's own frame as the swap itself, not as a product of
        where the two stand. An object
        whose landing left a turn undrawn (:meth:`_turn_back`) is *bone* too."""
        held = self._frame_in(bone)
        return None if held is None else self._riding(*(bone if isinstance(bone, tuple) else (bone, None)), held)

    def _frame_in(self, held: Any) -> Any:
        """The frame *held* (a bone, as ``(armature, name)``, or an object) holds its source's
        node in: the turn it stays pointed by (:attr:`_pointed`), and the size a joint was
        bound at, which no bone's rest holds (``NodeUtils.bound_size``); of a bone its chain's
        solve aimed, that of its joint (:attr:`_aimed`). ``None`` where the two stand alike."""
        aimed = self._aimed.get(held)
        if aimed is not None:
            return aimed
        turn, size = self._pointed.get(held), self._sized_in(held)
        return turn if size is None else size if turn is None else turn @ size

    def _less(self, node_id: str, channels: Collection[str] = ("rotate",), bones: bool = True) -> Any:
        """What takes where the source's node *node_id* stands to where a constraint has to stand
        what it landed as: a bone's frame undone (:meth:`_frame_in`), unless *bones* is off; of an
        object that ends past its own turn (``NodeTail``), whose constraints come before that,
        that end, where they give its turn (*channels*). ``None`` where the two are one."""
        bone, obj = self._own_bone(node_id), self._own_object(node_id)
        held = None if bone is None or not bones else self._frame_in(bone)
        if bone is None and obj is not None and "rotate" in channels:
            turn = NodeTail.turn(obj)
            held = None if turn is None else turn.to_4x4()
        return None if held is None else held.inverted()

    def _off_end(self, node_id: str) -> Any:
        """What takes where the object of the node *node_id* stands to where all but what ends it
        stands it (``NodeTail``), its own turn aside (:meth:`_less`): at the point it turns about."""
        from mathutils import Matrix

        obj = self._own_object(node_id)
        about = None if obj is None else NodeTail.pivot(obj)
        if about is None or not any(about[1]):
            return Matrix.Identity(4)
        size = Matrix(obj.matrix_basis).to_scale()  # its own axes hold its size, which it turns past
        return Matrix.Translation([off / (abs(by) or 1.0) for off, by in zip(about[0], size)])

    def _size_of(self, node_id: str) -> Any:
        """The size the node *node_id* was bound at (:meth:`_sized_in`)."""
        bone = self._own_bone(node_id)
        return None if bone is None else self._sized_in(bone)

    @staticmethod
    def _sized_in(held: Any) -> Any:
        """The size the node of the bone *held* was bound at, as a matrix along the node's
        axes; ``None`` where it was bound at none, and for an object."""
        from mathutils import Matrix

        size = NodeUtils.bound_size(held[0].data.bones[held[1]]) if isinstance(held, tuple) else (1.0, 1.0, 1.0)
        return None if size == (1.0, 1.0, 1.0) else Matrix.Diagonal((*size, 1.0))

    def settle(self, result: Dict[str, Any]) -> int:
        """Point each bone again that was turned back for records none of which
        is left in *result*'s ``built``: it plays its bake, and nothing reads
        its joint's axes. Each curve is drawn as it was in Blender again (``_drawn_in``).
        What a record taken back left behind is said in *result*'s ``report``. Returns the
        bones pointed."""
        import bpy

        self._play_fallen()
        for way, steps in self._drawn_in.items():
            way.resolution_u = steps
        self._say_joints()  # a record taken back gave its bones their rests back: their order and own limits go by them
        built = set(result["built"])
        again: Dict[Any, Dict[str, Any]] = {}
        for (armature, name), (correction, record_ids) in list(self._turned.items()):
            if built.isdisjoint(record_ids):
                again.setdefault(armature, {})[name] = [list(row) for row in zip(*correction)]
                del self._turned[(armature, name)]
        for armature, bones in again.items():
            self._swap_back(armature, bones)
            glued = self._unglued.get(armature) or set()
            with RigUtils._active_mode(armature, "EDIT"):
                for name in glued:
                    bone = armature.data.edit_bones.get(name)
                    above = bone.parent if bone is not None else None
                    if above is not None and (above.tail - bone.head).length <= 1e-5 * above.length:
                        bone.use_connect = True
        edits = result.setdefault("edits", [])
        for index, edit in enumerate(edits):
            if edit == self._turn_edit and again:
                self._turn_edit = self._turns_stated(len(self._turned))
                edits[index : index + 1] = [self._turn_edit] if self._turned else []
                break
        if again:
            bpy.context.view_layer.update()
            self._say_joints()
        edits.extend(self._loops_stated())
        self._play_heads()
        self._drop_stood()
        self._hang_read()
        self._compose_switches(built)  # what a build put in a node's place too
        self._give_back(result["built"])
        self._say_stuck(result.setdefault("report", []))
        beside = self._beside_keys()
        if beside:
            what = ("holds", "its") if len(beside) == 1 else ("hold", "their")
            result.setdefault("edits", []).append(
                f"{len(beside)} object(s) ({', '.join(beside)}) {what[0]} a keyed number beside a driven one in {what[1]} location, rotation or scale: "
                "as it plays, Blender can now and then show the keyed one a frame late. Keying all three, or driving all three, is free of it."
            )
        return sum(map(len, again.values()))

    def _beside_keys(self) -> List[str]:
        """The names of the objects with a number of their location, rotation or scale that a
        driver sets and another that keys move. Blender 5.1 writes back what each driven
        number of an object holds before it works anything out (``DRIVER_UNSHARE``), the whole
        vector with it and in step with nothing, so the keyed one can stay as it was a frame ago
        (1 in 40,000 frames as measured, 1 in 500 on a busy machine; a pose bone's never). Drivers on the delta channels and
        constraints were measured free of it, and neither is where a person looks for them."""
        found: List[str] = []
        for obj in dict.fromkeys(self._drivers):
            try:
                anim = getattr(obj, "animation_data", None)
                driven = {(fc.data_path, fc.array_index) for fc in (anim.drivers if anim else ()) if fc.data_path in self._VECTORS}
                keyed = {(fc.data_path, fc.array_index) for fc in CoreUtils.animating_fcurves(obj) if not fc.mute and len({kp.co[1] for kp in fc.keyframe_points}) > 1} if driven else set()
            except ReferenceError:  # taken back with its record
                continue
            if {path for path, _index in keyed - driven} & {path for path, _index in driven}:
                found.append(obj.name)
        return found

    #: The channels of an object that hold several numbers.
    _VECTORS = frozenset(("location", "rotation_euler", "rotation_quaternion", "scale"))

    def _drop_stood(self) -> None:
        """Drop each node a built object took the place of (``_stand_for``) whose record
        stayed: the object is that node now, and the one it replaced stood hidden beside it,
        a second node of the scene. Its data's name goes to the object's own, where nothing
        else used that data. One whose record was taken back has its name and its place
        again, and stays."""
        import bpy

        layer = CoreUtils.active_view_layer() if self._stood else None
        self._read_instead()
        for obj, old in self._stood.values():
            try:
                self._hidden_as(obj, old, layer)
            except ReferenceError:  # taken back with its record
                continue
            except RuntimeError:  # in no view layer
                pass
            data = old.data
            bpy.data.objects.remove(old, do_unlink=True)
            if data is not None and data.users == 0:
                named = data.name  # the shape's own name, where a reading gave it one
                bpy.data.batch_remove([data])
                if obj.data is not None:
                    obj.data.name = named
        self._stood = {}

    def _read_instead(self) -> None:
        """Have each modifier that is given a node as an input of its node group (a ``wire`` its
        curves), and each object or bone that names one as what it hangs under in Maya
        (``NodeUtils.MAYA_PARENT_PROP``), given the object that took that one's place."""
        import bpy

        built: Dict[str, Any] = {}
        for obj, old in self._stood.values():
            with suppress(ReferenceError):  # taken back with its record
                built[old.name_full] = obj if obj.name else None
        for modifier in (held for obj in bpy.data.objects for held in obj.modifiers if held.type == "NODES") if built else ():
            inputs = NodeInputs(modifier)
            for key, given in list(inputs.items()):
                if isinstance(given, bpy.types.Object) and given.name_full in built:
                    inputs[key] = built[given.name_full]
        named = NodeUtils.MAYA_PARENT_PROP
        for held in (held for obj in bpy.data.objects for held in (obj, *(obj.pose.bones if obj.pose else ()))) if built else ():
            above = held.get(named)
            if isinstance(above, bpy.types.Object) and above.name_full in built:
                held[named] = built[above.name_full]

    def _hidden_as(self, obj: Any, old: Any, layer: Any) -> None:
        """Hide *obj* as *old*, the node it took the place of, is hidden: each of its
        ``NodeSwitches.FLAGS`` and in the view *layer*."""
        for flag in NodeSwitches.FLAGS:
            setattr(obj, flag, getattr(old, flag))
        obj.hide_set(old.hide_get(view_layer=layer), view_layer=layer)

    @staticmethod
    def _turns_stated(count: int) -> str:
        return (
            f"{count} bone(s) the import had re-pointed turned back onto their "
            "joints' axes, keys included, so each record reads them as the "
            "source holds them"
        )

    def _swap_back(self, armature: Any, bones: Dict[str, Any]) -> None:
        """Turn each of *bones* (``{name: correction}``, each a swap) back
        onto its joint's axes: its rest turns by the correction's frame, its
        pose channels and keys are relabeled (source axis ``i`` takes the
        landed axis the swap names, signed), its Euler order follows, and an
        object riding it, or a bone standing in for it, keeps its world place. Where they stand
        is for the caller to have worked out, once for all it turns."""
        import bpy
        from mathutils import Matrix

        # index map per bone: new component i <- old component k, signed
        moves = {}
        for name, correction in bones.items():
            swap = ptk.RigLanding.swap(correction)
            moves[name] = [("xyz".index(swap[a][0]), swap[a][1]) for a in "xyz"]
        turns = {name: Matrix(ptk.RigLanding.frame(correction)).to_4x4() for name, correction in bones.items()}
        riders = [
            (o, o.matrix_parent_inverse.copy(), Matrix.Translation((0.0, armature.data.bones[o.parent_bone].length, 0.0)))
            for o in bpy.data.objects
            if o.parent == armature and o.parent_type == "BONE" and o.parent_bone in bones
        ]
        with RigUtils._active_mode(armature, "EDIT"):
            edit = armature.data.edit_bones
            glued = self._unglued.setdefault(armature, set())
            for name in bones:  # a moved tail must not drag a connected head
                for bone in (edit[name], *edit[name].children):
                    if bone.use_connect:
                        glued.add(bone.name)
                        bone.use_connect = False
            for name, turn in turns.items():
                edit[name].matrix = edit[name].matrix @ turn
        # a location runs along its own bone's axes, or those of the one it hangs from
        slides = {name: move for name, move in moves.items() if armature.data.bones[name].use_local_location}
        slides.update({bone.name: moves[bone.parent.name] for bone in armature.data.bones if not bone.use_local_location and bone.parent is not None and bone.parent.name in moves})
        for name, move in slides.items():
            pose = armature.pose.bones[name]
            was = tuple(pose.location)
            pose.location = [was[k] * sign for k, sign in move]
        turned = {path: held for path, held in self._AXIS_CHANNELS.items() if path != "location"}
        for name in {**moves, **slides}:  # first: a limit is the bone's own by its Euler order as it stands
            self._swap_held(armature.pose.bones[name], moves.get(name), slides.get(name))
        for name in moves:
            pose = armature.pose.bones[name]
            counts = RigUtils.counted_from(pose)
            if counts is not None:  # seen from the rest as it stands now
                frame = Matrix(ptk.RigLanding.frame(bones[name])).to_3x3()
                RigUtils.set_counted_from(pose, frame.transposed() @ counts @ frame)
            own = {"rotation_mode": pose.rotation_mode, **{path: tuple(getattr(pose, path)) for path in turned}}
            for path, held in self.own_on(own, (bones[name], None)).items():  # the mode first: setting it converts the values it finds
                setattr(pose, path, held)
        self._relabel_keys(armature, moves, tuple(turned))
        self._relabel_keys(armature, slides, ("location",))
        for obj, inverse, tail in riders:  # at its bone's tail, on its axes: told by the swap, not by where it stands, which a sized chain squeezes
            obj.matrix_parent_inverse = tail.inverted() @ turns[obj.parent_bone].transposed() @ tail @ inverse
        for con, inverse in StandIns.turned(armature, turns):
            con.inverse_matrix = inverse

    @staticmethod
    def rested(pose: Any) -> Tuple[Any, Any]:
        """The axes the pose bone *pose* rests on, as rows: its turn's and its size's, and those its
        place runs along, which may be the ones of the bone it hangs from."""
        bone = pose.bone
        along = bone if bone.use_local_location else bone.parent
        return tuple(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)) if held is None else tuple(map(tuple, held.matrix_local.to_3x3())) for held in (bone, along))

    @classmethod
    def turned_since(cls, pose: Any, axes: Tuple[Any, Any]) -> Optional[Tuple[Any, Any]]:
        """What swaps each of the *axes* the pose bone *pose* rested on (:meth:`rested`) for those it
        rests on now (``pythontk.RigLanding``): a rig may have turned it onto its joint's
        since, or back (:meth:`_swap_back`). ``None`` where it rests as it did."""
        from mathutils import Matrix

        turned = tuple(ptk.RigLanding.exact(Matrix(now).transposed() @ Matrix(was)) for was, now in zip(axes, cls.rested(pose)))
        return None if all(map(ptk.RigLanding.is_identity, turned)) else turned

    @classmethod
    def turn_own(cls, pose: Any, axes: Tuple[Any, Any]) -> None:
        """Take the pose bone *pose*'s own channels, just given it on the *axes* it once rested on
        (:meth:`rested`), keys and all, onto those it rests on now."""
        turned = cls.turned_since(pose, axes)
        if turned is None:
            return
        for name, values in cls.own_on({name: getattr(pose, name) for name in ("rotation_mode", *cls._AXIS_CHANNELS)}, turned).items():
            setattr(pose, name, values)
        for paths, channel in ((("location",), "location"), ([path for path in cls._AXIS_CHANNELS if path != "location"], "rotation_euler")):
            now = dict((at, (was, by)) for was in range(3) for at, by in [cls.channel_on(channel, was, turned)])
            cls._relabel_keys(pose.id_data, {pose.name: [now[at] for at in range(3)]}, paths)

    @classmethod
    def channel_on(cls, name: str, index: int, turned: Tuple[Any, Any]) -> Tuple[int, float]:
        """``(index, factor)``: which number of its channel *name* a pose bone holds the one at
        *index* by, and by what, on the axes it rests on now (:meth:`turned_since`)."""
        slots, signed = cls._AXIS_CHANNELS.get(name, ((), False))
        if index not in slots:
            return index, 1.0
        landed = "xyz"[slots.index(index)]
        axis, sign = next((axis, sign) for axis, (was, sign) in ptk.RigLanding.swap(turned[name == "location"]).items() if was == landed)
        return slots["xyz".index(axis)], sign if signed else 1.0

    @classmethod
    def own_on(cls, own: Mapping[str, Any], turned: Tuple[Any, Any]) -> Dict[str, Any]:
        """The channels *own* of a pose bone, by name (``turn``: its turn whole, a quaternion), on
        the axes it rests on now (:meth:`turned_since`): each letter of its Euler order follows
        its axis."""
        out = dict(own)
        for name in own:
            path = "rotation_quaternion" if name == "turn" else name
            if path in cls._AXIS_CHANNELS:
                out[name] = list(own[name])
                for index, value in enumerate(own[name]):
                    at, by = cls.channel_on(path, index, turned)
                    out[name][at] = value * by
        if len(own.get("rotation_mode") or "") == 3:
            out["rotation_mode"] = "".join("XYZ"[cls.channel_on("scale", "XYZ".index(axis), turned)[0]] for axis in own["rotation_mode"])
        return out

    @staticmethod
    def _swap_held(
        pose: Any, move: Optional[List[Tuple[int, float]]], slide: Optional[List[Tuple[int, float]]], limits: Optional[Sequence[str]] = None
    ) -> List[str]:
        """What holds the pose bone *pose* axis by axis, on the axes its rest was turned onto
        (*move*, and *slide* for its place: as :meth:`_relabel_keys` takes them): its locks,
        its own limits, with what plays them and what reads them, and what its IK may turn it by. The names
        of the constraints that are those *limits*, which a way back is told: turned, one may read as none of its own."""
        moved: List[Tuple[Tuple[str, None, float, float], Tuple[str, None, float, float]]] = []

        def swapped(holder: Any, pairs: List[Tuple[int, float]], names: Sequence[str], ends: Sequence[str] = ()) -> None:
            """Each of *names*, and the two *ends* of a span, a pattern of its axis."""
            was = [({name: getattr(holder, name.format(axis)) for name in (*names, *ends)}) for axis in "xyz"]
            for axis, (k, sign) in zip("xyz", pairs):
                held, now = dict(was[k]), {name: name for name in was[k]}
                if ends and sign < 0.0:
                    pairs_of = [name for name in names if "min" in name or "max" in name]
                    for one, other in (tuple(ends), *([tuple(pairs_of)] if len(pairs_of) == 2 else ())):
                        held[one], held[other], now[one], now[other] = held[other], held[one], other, one
                    held.update({end: -held[end] for end in ends})
                for name, value in held.items():
                    setattr(holder, name.format(axis), value)
                if holder != pose:
                    moved.extend(((SettingPlugs.path(holder, name.format("xyz"[k])), None, 1.0, 0.0), (SettingPlugs.path(holder, now[name].format(axis)), None, -1.0 if sign < 0.0 and name in ends else 1.0, 0.0)) for name in held)

        for path, pairs in (("lock_location", slide), ("lock_rotation", move), ("lock_scale", move)):
            if pairs is not None:
                was = list(getattr(pose, path))
                setattr(pose, path, [was[k] for k, _sign in pairs])
        if move is not None:
            swapped(pose, move, ("use_ik_limit_{}", "lock_ik_{}", "ik_stiffness_{}"), ("ik_min_{}", "ik_max_{}"))
        own = [con for con in pose.constraints if (RigUtils.is_own_limit(pose, con) if limits is None else con.name in limits)]
        for con in own:  # each as they all stood
            pairs = slide if con.type == RigUtils.LIMITS["location"] else move
            if pairs is None:
                continue
            if con.type == RigUtils.LIMITS["rotation_euler"]:
                order = con.euler_order if con.euler_order != "AUTO" else pose.rotation_mode if len(pose.rotation_mode) == 3 else "XYZ"
                if con.euler_order != "AUTO" or len(pose.rotation_mode) != 3:  # one of the bone's own went with it
                    letter = {"xyz"[k]: "xyz"[i] for i, (k, _) in enumerate(pairs)}
                    con.euler_order = "".join(letter[c] for c in order.lower()).upper()
                swapped(con, pairs, ("use_limit_{}",), ("min_{}", "max_{}"))
            else:
                unsigned = [(k, 1.0) for k, _ in pairs] if con.type == RigUtils.LIMITS["scale"] else pairs
                swapped(con, unsigned, ("use_min_{}", "use_max_{}"), ("min_{}", "max_{}"))
        moved = [(was, now) for was, now in moved if now != was]
        if moved:
            SettingPlugs.move(pose.id_data, moved, Fcurves.get_fcurves(pose.id_data))
        return [con.name for con in own]

    @classmethod
    def _relabel_keys(
        cls,
        armature: Any,
        moves: Dict[str, List[Tuple[int, float]]],
        paths: Optional[Sequence[str]] = None,
    ) -> None:
        """Move the keys of each bone of *moves* to the axes its rest was
        turned onto: ``{name: [(old component, its sign), ...]}``, one pair per
        new one. *paths* narrows the channels (default: every one of
        :attr:`_AXIS_CHANNELS`)."""
        prefix = {f'pose.bones["{name}"].': name for name in moves}
        retarget = []
        for fc in Fcurves.get_fcurves(armature):
            for head, name in prefix.items():
                path = fc.data_path[len(head):] if fc.data_path.startswith(head) else None
                if path not in (paths or cls._AXIS_CHANNELS):
                    continue
                slots, signed = cls._AXIS_CHANNELS[path]
                if fc.array_index not in slots:
                    continue
                k = slots.index(fc.array_index)
                i, sign = next((i, sign) for i, (kk, sign) in enumerate(moves[name]) if kk == k)
                retarget.append((fc, slots[i], sign if signed else 1.0))
        for fc, index, sign in retarget:
            fc.array_index = index
            if sign < 0.0:
                Fcurves.map_values(fc, sign)
            fc.update()

    def _free_bones(self, rig: Any, record_ids: Sequence[str]) -> int:
        """Unglue every connected bone a record in *record_ids* places
        (``RigRecord.moved_ids``), one edit-mode session per armature; returns the
        count. A Maya joint translates on its own, so a freed bone is the faithful
        shape; a connected one has no head of its own to place, and every bone-owner
        blend on the production module diverged by exactly its parent's motion
        until this pre-pass existed. One held by what it was held by where it was
        joined stays glued, and so does the first of a chain Blender's own Spline IK
        lays along its curve, which stands a joined bone there too."""
        wanted: Dict[Any, Dict[str, set]] = {}
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None:
                continue
            if record.op == "stack" and not record.params.get("constraints"):  # how much it takes of its parent moves it off none
                continue
            if record.op == "spline_ik" and "blend" not in record.params and not self._spline_turns(record.params):
                continue
            for node_id in record.moved_ids():
                bone = self._bone(node_id)
                if bone is not None:
                    wanted.setdefault(bone[0], {}).setdefault(bone[1], set()).add(
                        record_id
                    )
        freed = 0
        for armature, names in wanted.items():
            connected = [n for n in names if armature.data.bones[n].use_connect]
            if not connected:
                continue
            with RigUtils._active_mode(armature, "EDIT"):
                ebones = armature.data.edit_bones
                for name in connected:
                    ebone = ebones.get(name)
                    if ebone is None or not ebone.use_connect:
                        continue
                    ebone.use_connect = False
                    self._freed[(armature, name)] = set(names[name])
                    freed += 1
        return freed

    #: Joins an armature's name and a bone's into one vertex: no name holds it.
    _BONE_KEY = "\x00"

    def _node_key(self, node_id: str) -> Optional[str]:
        """What *node_id* evaluates as in Blender: an object's name, or
        ``armature<NUL>bone`` for a joint (an armature evaluates bone by bone,
        so its bones are vertices of their own)."""
        obj = self._own_object(node_id)
        if obj is not None:
            return obj.name
        bone = self._bone(node_id)
        return f"{bone[0].name}{self._BONE_KEY}{bone[1]}" if bone is not None else None

    def _hierarchy_edges(self, keys: set) -> List[Tuple[str, str]]:
        """``(parent, child)`` for each of *keys* up to its root: a child is
        evaluated after its parent (an object's parent object or bone, a
        bone's parent bone or its armature), and a mesh after each bone that
        bends it."""
        import bpy

        edges: List[Tuple[str, str]] = []
        todo, seen = list(keys), set()
        while todo:
            key = todo.pop()
            if key in seen:
                continue
            seen.add(key)
            arm_name, _, bone_name = key.partition(self._BONE_KEY)
            parent: Optional[str] = None
            if bone_name:
                armature = bpy.data.objects.get(arm_name)
                bone = armature.data.bones.get(bone_name) if armature else None
                if bone is not None:
                    parent = (
                        f"{arm_name}{self._BONE_KEY}{bone.parent.name}" if bone.parent else arm_name
                    )
            else:
                obj = bpy.data.objects.get(key)
                if obj is not None and obj.parent is not None:
                    parent = obj.parent.name
                    if obj.parent_type == "BONE" and obj.parent_bone:
                        parent += self._BONE_KEY + obj.parent_bone
                for bends in self._bends(obj) if obj is not None else ():
                    edges.append((bends, key))
                    todo.append(bends)
            if parent is not None:
                edges.append((parent, key))
                todo.append(parent)
        return edges

    def _bends(self, obj: Any) -> List[str]:
        """What each armature that bends *obj* bends it by, a vertex each (:meth:`_node_key`):
        the bones *obj* has a vertex group of, which Blender waits for one by one (measured in
        5.1), so what bends it not may ride it; all of them where their envelopes bend it."""
        found, groups = [], {group.name for group in obj.vertex_groups}
        for held in obj.modifiers:
            if held.type == "ARMATURE" and held.object is not None:
                own = groups if held.use_vertex_groups else set()
                found += [f"{held.object.name}{self._BONE_KEY}{bone.name}" for bone in held.object.data.bones if held.use_bone_envelopes or bone.name in own]
        return found

    def _object_edges(self, rig: Any, record_ids: Sequence[str], among: Optional[set] = None) -> List[Tuple[Tuple[str, bool], Tuple[str, bool]]]:
        """The object-level dependencies ``(source, owner)`` the build would
        make, those that lead to one of the nodes *among* where it is told by the records that
        drive one, each vertex ``(object name, whether where it stands alone)``: what reads the
        position of one such an empty stands at (:attr:`_heads`) reads the empty, which hangs
        on what that one does and is placed by the records it leads (:attr:`_led`), as the
        node then is by it; of one that is free (:attr:`_turners`), the object, and all else the
        empty beneath it, which what it bears turns. A channel something holds is read
        off the whole node (:meth:`_held`), one that is set as it is set."""
        edges: List[Tuple[Tuple[str, bool], Tuple[str, bool]]] = []
        parted = {*self._heads, *self._turners}
        parted = parted if among is None else parted & among
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None:
                continue
            if record_id in self._led:
                owners = {(self._led[record_id], True)}
            else:
                owners = {(key, key in self._turners and record_id not in self._borne) for key in map(self._node_key, record.target_ids()) if key}
            for node_id, channels in record.reads().items():
                key = self._node_key(node_id)
                if key is None:
                    continue
                vertex = (key, (key in self._heads or key in self._turners) and key not in self._under and channels == {"translate"} and record.op != "stack")
                edges.extend((vertex, owner) for owner in owners if owner != vertex)
            plugs = [source["plug"] for source in record.sources if isinstance(source.get("plug"), str)]
            for node_id, channel in map(ptk.RigGraph.split_plug, (*plugs, *(plug for _at, plug in record.plug_paths()))):
                vertex = (self._node_key(node_id) if self._held(node_id, channel) else None, False)
                edges.extend((vertex, owner) for owner in owners if vertex[0] and owner[0] != vertex[0])
        edges.extend(((self._hung_on(key), False), (key, True)) for key in parted if self._hung_on(key))
        edges.extend(((key, True), (key, False)) for key in dict.fromkeys((*self._led.values(), *self._turners)) if key in parted)
        keys = {key for edge in edges for key, _head in edge}
        edges.extend(((a, False), (b, False)) for a, b in self._hierarchy_edges(keys))
        return edges

    def _hung_on(self, key: str) -> Optional[str]:
        """What the node *key* (:meth:`_node_key`) hangs on, as one; ``None`` for the world."""
        return next((above for above, below in self._hierarchy_edges({key}) if below == key), None)

    #: What a record writes of a node that moves its origin.
    _PLACES = frozenset({"translate", "world", "offset_parent", ptk.RigGraph.ALL})

    def _lay_under(self, rig: Any, record_ids: Sequence[str]) -> None:
        """Have what places each node a group lays (:meth:`_lays_past`) place an empty instead, whose
        place the lay reads (:meth:`_lay_by_axis`): the node stands past it. One that anything but
        a blend places has none, and its lay is not built."""
        records = [record for record in map(rig.record, record_ids) if record is not None]
        near = self._driving(records)
        for record in records:
            if not self._lays_past(record):
                continue
            key = self._node_key(record.target["id"])
            gives = [other for other in map(rig.record, near({key})) if other is not record and other.writes() & self._PLACES]
            if any(other.key != "transform/blend" for other in gives):
                continue
            self._heads[key] = None
            self._under[key] = None
            self._led.update(dict.fromkeys((other.id for other in gives), key))

    def _headed(self, rig: Any, record_ids: Sequence[str], key: str, loop: set) -> Optional[List[str]]:
        """The records an empty at the origin of *key* would lead to break *loop* there (object
        names); ``None`` where one breaks nothing. A record of the loop reads the node's place
        alone, and nothing moves that but what it hangs on, its own channels, which the empty
        follows (:meth:`_head_stand`; a bone's keys not where a driver in the loop sets another
        channel of that bone, or the angles its own aim gives it (:meth:`_goes_apart`): Blender works
        those out with its location; an object's by its keys alone: :attr:`_keyed_heads`), and one
        that gives the place alone off what is in no loop: a point constraint, or what lays it on
        a mesh, the empty's then. A *loop* of *key* alone is of what reads its own place, for its
        turn. Keys that play through tracks are followed by none."""
        import bpy

        read = driven = False
        leads: List[str] = []
        for record in filter(None, map(rig.record, record_ids)):
            drives = set(map(self._node_key, record.target_ids()))
            if key in drives and not record.stays and record.writes() & self._PLACES:
                alone = (record.key == "transform/blend" or record.key == "transform/surface" and not self._lays_past(record)) and record.writes() == {"translate"}
                if leads or not alone or loop & set(map(self._node_key, record.reads())):
                    return None
                leads.append(record.id)
            driven = driven or key in drives and (record.shape == "channel" and bool(loop & self._keys_read(record)) or self._own_aims.get(record.id) == key and self._goes_apart(record))
            read = read or bool(drives & loop) and self._reads_place(record, key)
        name, _, bone = key.partition(self._BONE_KEY)
        obj = bpy.data.objects.get(name)
        if not read or obj is None:
            return None
        owner = obj.pose.bones[bone] if bone else obj
        keyed = bool(bone) and RigUtils.own_keys(owner, {"translate"})
        tracks = () if bone or obj.animation_data is None else obj.animation_data.nla_tracks
        layered = any(len(track.strips) for track in tracks) and RigUtils.own_keys(obj, {"translate"})
        own = loop == {key}
        placed = any(map(self._gives_place, map(rig.record, leads)))
        if layered or RigUtils.rig_constraints(owner) or keyed and driven and not placed:
            return None
        if not placed and (own and not keyed or not leads and (not bone or driven)):
            self._keyed_heads.setdefault(key, own)
        return leads

    @staticmethod
    def _gives_place(record: Any) -> bool:
        """Whether *record*, which gives a place alone, gives all of it: no axis is left the node's
        own, and it does not count from what the node's own channels say, as what lays it does."""
        return record.op != "surface" and not (record.params.get("skip") or {}).get("translate")

    def _is_placed(self, key: str) -> bool:
        """Whether a record gives the empty of the node *key* (:attr:`_heads`) all of its place."""
        return any(of == key and self._gives_place(self._rig.record(record_id)) for record_id, of in self._led.items())

    def _reads_place(self, record: Any, key: str) -> bool:
        """Whether *record* reads where the node *key* (:meth:`_node_key`) stands and nothing else
        of it, its own node's too (:attr:`_own_aims`); Blender's own constraints read the node
        whole (:meth:`_restored`)."""
        if self._own_aims.get(record.id) == key:
            return True
        return record.op != "stack" and any(self._node_key(node_id) == key and what == {"translate"} for node_id, what in record.reads().items())

    def _keys_read(self, record: Any) -> Set[Optional[str]]:
        """Each node *record* reads anything of, a plug's too (:meth:`_node_key`)."""
        plugs = [source["plug"] for source in record.sources if isinstance(source.get("plug"), str)]
        return set(map(self._node_key, (*record.reads(), *(ptk.RigGraph.split_plug(plug)[0] for plug in plugs))))

    #: The objects that may be free in a loop, an empty turning for them, and how late each is
    #: taken: what draws nothing, then a control's curve, whose drawing then does not turn.
    _FREE: Dict[str, int] = {"EMPTY": 1, "CURVE": 2}

    def _bears(self, rig: Any, record_ids: Sequence[str], key: str, loop: set, users: Mapping[Any, Any]) -> Optional[List[str]]:
        """The records an empty beneath the object *key* would turn by in its stead to break
        *loop* there (object names); ``None`` where that breaks nothing. The object keeps its own
        channels and nothing turns it, so what reads its place alone reads it, moved by a hand or
        by a key; all else reads the empty, which its children hang on (:meth:`_hang_turners`).
        What sizes the object stays its own, drawing and all, but where that reads the loop too.
        None of an object that must turn itself: for what it draws (:attr:`_FREE`), or for what
        of its *users* (:meth:`_users`) reads it beside the rig (:meth:`_read_beside`)."""
        import bpy

        obj = bpy.data.objects.get(key)
        if obj is None or obj.type not in self._FREE or obj.instance_type != "NONE" or obj.empty_display_type == "IMAGE":
            return None
        if any(con.type != "LIMIT_LOCATION" for con in obj.constraints) or Carried.values(obj) is not None or self._read_beside(obj, users[obj]):
            return None
        read, bears = False, []
        for record in filter(None, map(rig.record, record_ids)):
            drives = set(map(self._node_key, record.target_ids()))
            read = read or bool(drives & loop) and self._reads_place(record, key)
            if key not in drives:
                continue
            closes = bool(loop & self._keys_read(record))
            if self._turns_alone(record) or closes and record.key == "transform/blend" and record.writes() <= {"rotate", "scale"}:
                bears.append(record.id)
            elif closes:
                return None
        return bears if read and bears else None

    @staticmethod
    def _turns_alone(record: Any) -> bool:
        """Whether *record* turns its node and does nothing else to it: what an empty can for it."""
        return record.key in ("transform/aim", "transform/blend") and record.writes() <= {"rotate"}

    @classmethod
    def _users(cls, keys: Iterable[str]) -> Dict[Any, Any]:
        """``{object: the data-blocks that use it}`` of each of the nodes *keys* (:meth:`_node_key`) that
        may be free in a loop (:attr:`_FREE`), asked at once: Blender looks through all of the file to tell."""
        import bpy

        free = {obj for obj in map(bpy.data.objects.get, keys) if obj is not None and obj.type in cls._FREE}
        return bpy.data.user_map(subset=free) if free else {}

    @classmethod
    def _read_beside(cls, obj: Any, users: Iterable[Any]) -> bool:
        """Whether anything beside the rig reads *obj* as it turns, by any of the ways one of its *users*
        reads it (:meth:`_ways_read`), or by one that has no telling: a node tree's, a physics'."""
        for user in users:
            ways = list(cls._ways_read(user, obj))
            if any(ways) or not ways and user.id_type not in ("COLLECTION", "SCENE", "SCREEN", "WORKSPACE", "WINDOWMANAGER"):
                return True
        return False

    #: The constraints that read where their target stands and nothing else of it.
    _PLACE_ALONE = frozenset(("COPY_LOCATION", "DAMPED_TRACK", "LOCKED_TRACK", "LIMIT_DISTANCE"))

    @classmethod
    def _ways_read(cls, user: Any, obj: Any) -> Iterator[bool]:
        """Of each way *user* reads the object *obj* by, whether it reads it as it turns: its
        drivers, what it hangs on, its constraints, its bones' and its modifiers."""
        played = getattr(user, "animation_data", None)
        for variable in (variable for fc in (played.drivers if played is not None else ()) for variable in fc.driver.variables):
            for slot in (slot for slot in variable.targets if slot.id == obj):
                yield (
                    variable.type == "ROTATION_DIFF"
                    or variable.type == "TRANSFORMS" and slot.transform_space != "TRANSFORM_SPACE" and not slot.transform_type.startswith("LOC")
                    or variable.type == "SINGLE_PROP" and slot.data_path.startswith(("matrix_world", "matrix_local"))
                )  # fmt: skip
        if user.id_type != "OBJECT":
            return
        if NodeUtils.hung_on(user)[0] == obj:
            yield user.parent_type != "OBJECT"
        for held in (*user.modifiers, *user.constraints, *(con for bone in (user.pose.bones if user.pose else ()) for con in bone.constraints)):
            for name in (name for name, prop in held.bl_rna.properties.items() if prop.type == "POINTER" and getattr(held, name) == obj):
                yield name != "target" or held.type not in cls._PLACE_ALONE
            given = NodeInputs(held).values() if held.type == "NODES" else (each.target for each in getattr(held, "targets", ()))
            yield from (True for each in given if each == obj)

    def _parted(self, rig: Any, record_ids: Sequence[str], loop: set, users: Mapping[Any, Any]) -> Optional[Tuple[int, str, List[str]]]:
        """``(how late it is taken, the node, its records)`` of the node of *loop* (object names; *users*
        of them as :meth:`_users` tells) best parted in two to break it, where it stands from what turns; ``None`` where none
        breaks it. First one whose empty stands where it does whatever moves it
        (:meth:`_headed`); then one that is free, an empty turning for it (:meth:`_bears`); last
        one that turns itself, a mesh, and whose empty no hand moves: Blender has no form of
        that which both follows and turns what is drawn."""
        import bpy

        found = []
        for key in sorted(loop - {*self._heads, *self._turners}):
            leads = self._headed(rig, record_ids, key, loop)
            bears = None if leads is not None and key not in self._keyed_heads else self._bears(rig, record_ids, key, loop, users)
            if bears is not None:
                found.append((self._FREE[bpy.data.objects[key].type], key, bears))
            elif leads is not None:
                found.append((3 if key in self._keyed_heads else 0, key, leads))
        return min(found, default=None)

    def _head_stand(self, node_id: str, under: bool = False) -> Optional[Any]:
        """The empty that stands at the origin of the node *node_id*, hung on what that one hangs
        on and moved as its own channels are, where reading its place off it whole would close a
        loop (:meth:`_break_cycles`): a stretch that counts how far a chain's own root is, two
        ends of a piston that face each other. What places the node by a constraint places the
        empty, whose place the node takes (:meth:`_lead`). Else a bone's is driven by
        that bone's location, and an object's plays the object's own animation: a driver that
        reads an object's location waits, in Blender, for all that turns the object too, and
        one of a bone's for what drives that bone's other channels alone (measured on 5.1).
        The record read for holds it (:meth:`_share`). ``None`` for any other node; one a surface
        lays past its empty is read as itself, but for what lays it (*under*, :meth:`_lay_under`)."""
        import bpy
        from mathutils import Matrix

        key = self._node_key(node_id) if self._heads else None
        if key not in self._heads or key in self._under and not under:
            return None
        stand = self._alive(self._heads[key])
        if stand is not None:
            return self._share(stand)
        name, _, bone = key.partition(self._BONE_KEY)
        obj = bpy.data.objects[name]
        if bone:
            rest, above, path = obj.data.bones[bone], obj.pose.bones[bone].parent, f'pose.bones["{bone}"].location'
            own = Matrix.Translation(rest.head_local) @ RigUtils.location_axes(rest).to_4x4()
            own = above.bone.matrix_local.inverted() @ own if above is not None else own
            stand = self._rider(obj, above.name if above is not None else None, own)
            stand.location = obj.pose.bones[bone].location
            for axis in range(3) if key not in self._keyed_heads and not self._is_placed(key) else ():
                fc = RigUtils._driver_add(stand, "location", axis)
                RigUtils.add_prop_var(fc, "own", obj, f"{path}[{axis}]")
                fc.driver.expression = "own"
        else:
            stand = self._helper(f"{name}.head")
            self._hang_as(stand, obj)
            stand.location = obj.location
            if RigUtils.own_keys(obj, {"translate"}):
                self._play_as(stand, obj)
        stand.name, stand["rig_graph"], stand[self.OF], stand[self.BONE] = f"{bone or name}.head", self.HEAD, obj, bone
        self._heads[key] = stand
        return stand

    def _hang_turners(self) -> None:
        """Make the empty that turns for each object of :attr:`_turners`, beneath it with nothing
        between the two, and hang that one's children on it for as long as a record holds it
        (:meth:`remove`). It stands in the object's own collections, where the scene's tree reads
        on from the object to what it holds, and is selected as any node, since what is exported
        or duplicated without it loses that; locked, no hand moves it."""
        import bpy

        for key in [key for key, turner in self._turners.items() if turner is None]:
            obj = bpy.data.objects[key]
            kids = obj.children
            turner = RigUtils.make_frame(f"{key}.turn", obj, self.TURNER, obj.users_collection)
            turner.rotation_mode = obj.rotation_mode
            for kid in kids:
                NodeUtils._hang_under(kid, turner)
            self._turners[key] = turner
            self._unread.add(turner.name)
            for record_id in [record_id for record_id, of in self._borne.items() if of == key]:
                self._current = record_id  # each holds it
                self._track("object", None, turner)
        self._current = None

    def _whole(self, obj: Any) -> Any:
        """What stands and turns as the object *obj* does: itself, or the empty that turns for
        it (:meth:`_hang_turners`), which the record it is read for then holds."""
        turner = self._alive(self._turners.get(obj.name)) if self._turners and obj is not None else None
        return obj if turner is None else self._share(turner)

    def _play_heads(self) -> None:
        """Have each object read off an empty that plays its keys (:meth:`_head_stand`) play an
        action by now, the empty's too: the first key a person gives it moves both."""
        import bpy

        for key, stand in self._heads.items():
            if self._BONE_KEY not in key and self._alive(stand) is not None and not self._is_placed(key):
                CoreUtils.bag_of(bpy.data.objects[key])
                self._play_as(stand, bpy.data.objects[key])
        for owner, stand, _paths in self._own_played():
            if owner == owner.id_data:
                CoreUtils.bag_of(owner)
                self._play_as(stand, owner)
        self._drive_own()

    def _loops_stated(self) -> List[str]:
        """What a person is told of the nodes parted to break a loop, those that still are, and of those
        an empty plays the own channels of (:meth:`_play_own`)."""
        borne = sorted({*self._borne.values()})
        turned = [turner.parent for turner in (self._alive(self._turners[key]) for key in borne) if turner is not None]
        still = [key for key in sorted(self._keyed_heads) if self._alive(self._heads.get(key)) is not None]
        keyed = [key for key in still if self._BONE_KEY not in key and not self._keyed_heads[key]]
        alone = [key.replace(self._BONE_KEY, ":") for key in still if key not in keyed]
        laid = [key for key in sorted(self._under) if self._BONE_KEY not in key and self._alive(self._under[key]) is not None and not self._is_placed(key)]
        said, aimed = [], {*self._own_aims.values()}
        for why, objs in (
            ("in a loop of aims, which Blender cannot work out between objects", [obj for obj in turned if obj.name not in aimed]),
            ("aimed from where it stands itself, a loop Blender cannot work out", [obj for obj in turned if obj.name in aimed]),
        ):
            curves = [obj.name for obj in objs if obj.type == "CURVE"]
            if objs:
                said.append(
                    f"{', '.join(obj.name for obj in objs)}: {why}. Each is "
                    "free to move, and an empty beneath it, called as it is and .turn, turns for it and holds its children"
                    + (f"; the curve {', '.join(curves)} draws does not turn" if curves else "")
                )
        if keyed:
            said.append(f"{', '.join(keyed)}: in a loop of aims, and turns itself. Moved by hand, it moves what faces it only once it is keyed")
        if laid:
            said.append(f"{', '.join(laid)}: laid by a node group, which Blender lets read its keys and no hand. Moved by hand, it goes along what it lies on only once it is keyed")
        if alone:
            said.append(f"{', '.join(alone)}: turned or driven by where it stands itself, a loop Blender cannot work out. Moved by hand, what does so still counts from where it stood")
        for turns, why in ((True, "turned by angles of its own that its turn does not tell, read off its keys. Turned by hand, it goes by that"), (False, "limited by where its own channels are set, read off its keys. Moved by hand, its limit goes by that")):
            played = sorted(owner.name for owner, stand, paths in self._own_played() if (paths == {"rotation_euler"}) == turns and not (stand.animation_data and stand.animation_data.drivers))
            if played:
                said.append(f"{', '.join(played)}: {why} once it is keyed")
        return said

    def _closing(self, rig: Any, record_ids: Sequence[str], owners: set, loop: set) -> List[str]:
        """The records by which one of *owners* reads what is in *loop* (object names both)."""
        found = [(record_id, rig.record(record_id)) for record_id in record_ids]
        keys = lambda ids: set(map(self._node_key, ids))  # noqa: E731
        return [record_id for record_id, record in found if record is not None and owners & keys(record.target_ids()) and loop & keys(record.reads())]

    def _lead(self, record: Any) -> None:
        """Stand the node *record* gives its place where the empty it is built on does
        (:attr:`_led`): the node's own constraint, among those that turn it as Maya's is."""
        node_id = record.target["id"]
        head, owner = self._head_stand(node_id, under=True), self._own_object(node_id)
        if owner is not None:
            self._track("constraint", owner, RigUtils._constraint(owner, "COPY_LOCATION", head))
        else:
            armature, name = self._bone(node_id)
            self._track("bone_constraint", armature.pose.bones[name], RigUtils.add_bone_constraint(armature, name, "COPY_LOCATION", target=head))

    def _break_cycles(self, rig: Any, record_ids: Sequence[str]) -> None:
        """Find the nodes to be read off an empty that stands at their origin (:attr:`_heads`,
        :meth:`_head_stand`) or turned by one beneath them (:attr:`_turners`), and what is built
        on it (:attr:`_led`, :attr:`_borne`), so that no OBJECT-level cycle is left.

        Blender evaluates an object whole, so two objects aiming at each other
        (a piston's ends, a telescope's) are a dependency cycle Blender reads
        a step late (measured: every pose but the first off), although no
        channel loops (the planner's test). One of them parted in two, where it stands from what
        turns, breaks it (:meth:`_parted`): what reads its place waits for no turn. The records that
        close a loop no such node breaks fail
        (:attr:`_cyclic`) and go to the bake: what bends a mesh is its own, and
        fails only where nothing else closes the loop. One that Blender's own constraints
        alone close is as Blender had it, and is left so: a piston's bones each tracking the other.
        What is aimed on a stand at its own origin (:attr:`_own_aims`) is such a loop by itself,
        and parted first.

        Loops share nothing: a node parted leaves its loop whole, broken or in smaller ones, and
        any other as it is. So each is told by the records that drive a node of it (:meth:`_loops`),
        and all there are are looked for once."""
        records = [record for record in map(rig.record, record_ids) if record is not None]
        for record in records:
            key = next(iter(map(self._node_key, record.target_ids())), None)
            if key in self._turners and self._turns_alone(record):
                self._borne[record.id] = key
            if key is not None and self._on_stand(record):
                self._own_aims[record.id] = key
        near, users = self._driving(records), self._users(self._own_aims.values())
        for record_id, key in self._own_aims.items():
            leads = self._headed(rig, near({key}), key, {key}) if key not in self._heads and self._hangs_leaning(rig.record(record_id).target["id"]) else None
            if leads is not None:  # it turns itself: one an empty turns for shows no turn, and where it hangs leaning another size too
                self._heads[key] = None
                self._led.update(dict.fromkeys(leads, key))
            if key not in self._heads and key not in self._turners and self._part(rig, near({key}), {key}, users) is None:
                self._cyclic[record_id] = f"{key.replace(self._BONE_KEY, ':')}: aimed from a place that is worked out with its turn"
        standing = lambda: self._driving([record for record in records if record.id not in self._cyclic])  # noqa: E731
        near = standing()
        going = self._loops(rig, near)
        users = self._users({key for loop in going for key, _head in loop})
        while going:
            whole = []
            while going:  # all that can be is parted before a record is given up
                loop = going.pop(0)
                keys = {key for key, _head in loop}
                parted = self._part(rig, near(keys), keys, users)
                if parted is None:
                    whole.append(loop)
                else:
                    going = self._loops(rig, near, loop | {(parted, True)}) + going
            given_up: Dict[str, str] = {}
            for keys in ({key for key, _head in loop} for loop in whole):
                names = sorted(key.replace(self._BONE_KEY, ":") for key in keys)
                reason = f"{', '.join(names)} read each other whole, which Blender evaluates a step late"
                closing = self._closing(rig, near(keys), keys, keys)
                moved = [record_id for record_id in closing if rig.record(record_id).shape != "points"]
                given_up.update(dict.fromkeys(moved or closing, reason))
            self._cyclic.update(given_up)
            near = standing()
            going = [left for loop in whole for left in self._loops(rig, near, loop)]

    def _driving(self, records: Sequence[Any]) -> Callable[..., List[str]]:
        """What tells the ids of those of *records* that drive one of the nodes (:meth:`_node_key`) it is
        given, or any node, in the order they stand in."""
        by_node: Dict[Optional[str], Dict[str, int]] = {}
        for at, record in enumerate(records):
            for key in map(self._node_key, record.target_ids()):
                by_node.setdefault(key, {})[record.id] = at

        def near(keys: Optional[Iterable[str]] = None) -> List[str]:
            held = {record_id: at for key in (by_node if keys is None else keys) for record_id, at in by_node.get(key, {}).items()}
            return sorted(held, key=held.__getitem__)

        return near

    def _loops(self, rig: Any, near: Callable[..., List[str]], within: Optional[set] = None) -> List[set]:
        """The loops of what the records build, each its vertices (:meth:`_object_edges`), but one that Blender's
        own constraints alone close: all there are, or those the loop *within* is left in. *near* tells the records
        that drive a node (:meth:`_driving`)."""
        among = None if within is None else {key for key, _head in within}
        found = []
        for loop in map(set, ptk.MathUtils.strongly_connected(self._object_edges(rig, near(among), among))):
            if len(loop) > 1 and (within is None or loop <= within):
                keys = {key for key, _head in loop}
                if any(rig.record(record_id).op != "stack" for record_id in self._closing(rig, near(keys), keys, keys)):
                    found.append(loop)
        return found

    def _part(self, rig: Any, record_ids: Sequence[str], loop: set, users: Mapping[Any, Any]) -> Optional[str]:
        """Part one node of *loop* (:meth:`_parted`), and return which; ``None`` where none breaks it."""
        late, key, held = self._parted(rig, record_ids, loop, users) or (0, None, ())
        if key is not None:
            parted, borne = (self._turners, self._borne) if late in self._FREE.values() else (self._heads, self._led)
            parted[key] = None
            borne.update(dict.fromkeys(held, key))
        return key

    def _reglue_bones(self, record_id: str) -> int:
        """Re-connect the bones only *record_id* had freed (its demotion)."""
        by_armature: Dict[Any, List[str]] = {}
        for (armature, name), owners in list(self._freed.items()):
            owners.discard(record_id)
            if not owners:
                by_armature.setdefault(armature, []).append(name)
                del self._freed[(armature, name)]
        reglued = 0
        for armature, names in by_armature.items():
            try:
                with RigUtils._active_mode(armature, "EDIT"):
                    ebones = armature.data.edit_bones
                    for name in names:
                        ebone = ebones.get(name)
                        if ebone is not None and ebone.parent is not None:
                            ebone.use_connect = True
                            reglued += 1
            except (ReferenceError, RuntimeError):
                continue
        return reglued

    def _touched(self, rig: Any, record_ids: Sequence[str]) -> Dict[str, List[str]]:
        """``{record id: node ids}``: what each record in *record_ids* sets
        and reads."""
        touched: Dict[str, List[str]] = {}
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None:
                continue
            touched[record_id] = list(record.target_ids()) + [
                (s.get("id") or self._split(s["plug"])[0])
                for s in record.sources
                if s.get("id") or s.get("plug")
            ]
        return touched

    def _collect_evaluable(self, rig: Any, record_ids: Sequence[str]) -> None:
        """Every object the records in *record_ids* touch, for :meth:`evaluable`."""
        seen: Dict[int, Any] = {}
        for ids in self._touched(rig, record_ids).values():
            for node_id in ids:
                obj = self._object(node_id)
                bone = self._bone(node_id)
                for candidate in (obj, bone[0] if bone else None):
                    if candidate is not None:
                        seen.setdefault(id(candidate), candidate)
        self._evaluable = list(seen.values())

    @contextmanager
    def evaluable(self):
        """Yield with every object a built record touches evaluable at any
        frame (``CoreUtils.evaluable_override``): a hidden object is not
        evaluated, and rig internals are routinely hidden with keyed visibility
        -- measured: 210 production records "diverged" by exactly their own
        travel, on three runs, whatever the constraint was. Wraps the build
        (offsets are read at the build frame) and the engine's verify. It mutes
        the hide keys itself and gives them back at the end, so the ones a
        record silenced meanwhile (:meth:`_mute_target_keys`) are muted again;
        what a build put in a node's place is then hidden as that node is."""
        self._hushed = []
        try:
            with CoreUtils.evaluable_override(self._evaluable):
                yield
        finally:
            hushed, self._hushed = self._hushed, None
            for fc in hushed:  # what a node that fell meanwhile is hidden by
                fc.mute = False
            for silenced in self._muted.values():
                for _owner, fc in silenced:
                    try:
                        fc.mute = True
                    except ReferenceError:
                        continue
            layer = CoreUtils.active_view_layer() if self._stood else None
            for obj, old in self._stood.values():
                try:
                    self._hidden_as(obj, old, layer)
                except (ReferenceError, RuntimeError):  # taken back, gone, or in no view layer
                    continue

    def _evaluate(self, *objs: Any) -> None:
        """Evaluate the scene: what was made since the last time has a world. Where *objs* are given, they alone
        do, with what they stand by: it costs what those do, however much is built."""
        import bpy

        if objs:
            CoreUtils.evaluate(objs)
            self._unread.difference_update(obj.name for obj in objs)
            self._known.worked_out(objs)
            return
        bpy.context.view_layer.update()
        self._all_known()

    def _all_known(self) -> None:
        """Note that the whole scene was just worked out, as each frame it is taken to is."""
        self._known.worked_out()
        self._unread.clear()

    def _where_now(self, obj: Any, bone: Optional[str] = None) -> Any:
        """*obj*, standing as it does by now, or its *bone* does: the one door to a ``matrix_world`` and to
        the ``matrix`` of a pose bone. What a record builds on is only noted (``PlacesKnown``), and what
        is read is worked out first where any of that is among what it stands by: nobody has to say
        what a build moves, and what several move between two reads is evaluated once."""
        if obj.name in self._unread or not self._known.holds(obj, bone or ""):
            self._evaluate(obj)
        return obj

    def _world(self, obj: Any, bone: Optional[str] = None) -> Any:
        """The world matrix of *obj*, or of its *bone*, by now (:meth:`_where_now`). One made since the
        scene was last evaluated has none yet: it is read off what it hangs from, where no
        constraint or driver places it too."""
        if bone:
            return self._where_now(obj, bone).matrix_world @ obj.pose.bones[bone].matrix
        if obj.name not in self._unread or len(obj.constraints) or obj.animation_data is not None:
            return self._where_now(obj).matrix_world.copy()
        if obj.parent is None:
            return obj.matrix_basis.copy()
        return self._hold(*RigUtils.hangs_on(obj)) @ obj.matrix_parent_inverse @ obj.matrix_basis

    def _hold(self, obj: Any, bone: Optional[str] = None) -> Any:
        """The frame a child of *obj* hangs in: its own, or at the tail of its
        *bone*."""
        from mathutils import Matrix

        world = self._world(obj, bone)
        return world @ Matrix.Translation((0.0, obj.data.bones[bone].length, 0.0)) if bone else world

    def _world_matrix(self, node_id: str) -> Any:
        """The world matrix of what *node_id* names: an object's, a joint's
        pose-bone head frame (a re-oriented one's source frame), or a derived
        node's helper."""
        derived = getattr(self, "_derived", {}).get(node_id)
        if derived is not None:
            return self._world(derived)
        obj = self._own_object(node_id)
        if obj is not None:
            turn, stands = self._frame_in(obj), self._world(self._whole(obj))
            return stands if turn is None else stands @ turn
        bone = self._bone(node_id)
        if bone is not None:
            stands, held = self._world(*bone), self._frame_in(bone)
            return stands if held is None else stands @ held
        raise ptk.RigRefusal(f"no imported object or bone for {node_id!r}")

    def _space_helpers(
        self, node_id: str, spaces: Sequence[Tuple[str, Any]], held: Any = None
    ) -> List[Any]:
        """One SPACE HELPER per ``(source_id, frame)`` in *spaces*: an empty
        parented to the space (object, or armature + bone) that holds *frame*
        as a constant offset, so its world matrix is the space's world matrix
        carried through that offset -- Maya's constraint-target semantics.
        *held*: the frame each holds in its space's own, where the graph says it
        (no offset: none, or a pointed bone's turn), in place of one measured."""

        name = f"{self._rig.leaf(node_id)}.space"
        helpers = [(self._helper(name, kind=self.SPACE), source_id, frame) for source_id, frame in spaces]
        self._ride(helpers, held)
        return [h for h, _source, _frame in helpers]

    def _own_frame(
        self, source_id: str, frame: Any, ctypes: Sequence[str]
    ) -> Optional[Tuple[Any, Optional[str]]]:
        """``(target, subtarget)`` where the space *source_id* names holds *frame* itself in
        what *ctypes* copy of it (its place, its turn, its size): a constraint then reads
        the space as one made in Blender does, and no helper stands between the two: a bone
        itself, where the driven is pointed off its joint as that one is."""
        head = self._head_stand(source_id) if tuple(ctypes) == ("COPY_LOCATION",) else None
        if head is not None:
            return (head, None) if self._holds_frame(head, None, frame, ctypes) else None
        bone = self._own_bone(source_id)
        if bone is not None and self._holds_frame(*bone, frame, ctypes):
            return bone
        held = self._anchor(source_id)
        return held if self._holds_frame(*held, frame, ctypes) else None

    def _holds_frame(self, target: Any, subtarget: Optional[str], frame: Any, ctypes: Sequence[str]) -> bool:
        """Whether *target* (its bone *subtarget*) stands at *frame* in what *ctypes* copy."""
        own = self._world(target, subtarget)
        if own.determinant() * frame.determinant() < 0.0 and tuple(ctypes) != ("COPY_LOCATION",):
            return False  # turned over (:meth:`_handed`)
        whole = "COPY_TRANSFORMS" in ctypes
        if whole or "COPY_LOCATION" in ctypes:
            if (own.translation - frame.translation).length > 1e-5 * max(1.0, own.translation.length):
                return False
        if whole or "COPY_ROTATION" in ctypes:
            if own.to_quaternion().rotation_difference(frame.to_quaternion()).angle > 1e-4:
                return False
        if whole or "COPY_SCALE" in ctypes:
            if (own.to_scale() - frame.to_scale()).length > 1e-5 * max(1.0, own.to_scale().length):
                return False
        return True

    def _point_helpers(
        self, node_id: str, spaces: Sequence[Tuple[str, Any]], maintain: Optional[bool], along: Any = None
    ) -> Optional[List[Any]]:
        """One POINT HELPER per ``(source_id, frame)`` of a point constraint: an empty
        that stands where the source stands plus a constant offset in the driven's
        parent space (the world at the top), Maya's pointConstraint: what is between the
        two where *frame* is held now. A rider
        (:meth:`_space_helpers`) carries its offset through the source's turn,
        so a segment hung between two aiming ends swung off their line as they
        turned (2.3 cm on a telescope at rest). A joint's parent space is its
        parent bone's head frame (its armature's at the root), and so is that of an object a
        bone carries. ``None`` where the driven is an object carried by a part of a mesh: the
        riders then. *maintain* ``None``: at no offset, each of its own channels along an axis its
        source tells one by (*along*, in those of what the node hangs in), in that one's unit
        (:meth:`_ride_offsets`)."""
        from mathutils import Matrix, Vector

        obj = self._own_object(node_id)
        above = ""  # the parent bone the driven joint hangs from
        if obj is not None:
            parent, above = RigUtils.hangs_on(obj)
            if parent is not None and obj.parent_type not in ("OBJECT", "BONE"):
                return None
        else:
            bone = self._bone(node_id)
            if bone is None:
                return None
            parent, name = bone
            up = parent.pose.bones[name].parent
            above = up.name if up is not None else ""
        if maintain is None and parent is None:
            parent = self._root()
        frame = Matrix.Identity(3) if parent is None else self._world(parent, above).to_3x3()
        axes = (frame.inverted_safe() @ self._frame_over(node_id).to_3x3()).to_4x4() @ along if maintain is None else Matrix.Identity(4)
        helpers = []
        for source_id, held in spaces:
            target, bone = self._anchor(source_id, position=True)
            helper = self._helper(f"{self._rig.leaf(node_id)}.space", parent, self.SPACE)
            if above:
                helper.parent_type, helper.parent_bone = "BONE", above
                # Blender hangs a bone's child at its tail: back to its head.
                helper.matrix_parent_inverse = Matrix.Translation(
                    (0.0, -parent.data.bones[above].length, 0.0)
                )
            helper.matrix_parent_inverse = helper.matrix_parent_inverse @ axes
            helper.location = (
                frame.inverted_safe() @ (held.translation - self._world_matrix(source_id).translation) if maintain else Vector((0.0, 0.0, 0.0))
            )
            stand = helper.constraints.new("COPY_LOCATION")
            stand.target, stand.use_offset = target, True
            if bone:
                stand.subtarget = bone
            if parent is not None:
                stand.owner_space = stand.target_space = "CUSTOM"
                stand.space_object, stand.space_subtarget = parent, above
            self._unread.add(helper.name)
            helpers.append(helper)
        return helpers

    def _ride(self, riders: Sequence[Tuple[Any, str, Any]], held: Any = None) -> None:
        """Parent each ``(helper, source_id, world)`` to what *source_id* names
        (an object, a bone, or a re-oriented bone's frame), holding *world* as
        its world matrix now, so it rides the source rigidly from here on. With
        *held*, *world* is where the source stands through that frame: the helper
        holds it exactly (no product of two measured frames stands in it), so a
        reader tells an offset from none (``RigGraphExtractor.holds``) and states
        what is held as it is."""
        from mathutils import Matrix

        for helper, source_id, world in riders:
            target, subtarget = self._anchor(source_id)
            back = target.data.bones[subtarget].length if subtarget is not None else 0.0
            stood = self._hold(target, subtarget) @ Matrix.Translation((0.0, -back, 0.0))
            if held is None:  # whole: a place, a turn and a size hold no shear, which *world* has under an uneven size
                self._set_on(helper, target, subtarget, stood.inverted_safe() @ world)
                continue
            if world is not None:  # turned over as *world* is (:meth:`_handed`), along whole axes
                over = (stood @ held).to_3x3().inverted_safe() @ world.to_3x3()
                held = held @ Matrix.Diagonal((*(math.copysign(1.0, over[at][at]) for at in range(3)), 1.0))
            self._set_on(helper, target, subtarget, held)

    def _set_on(self, helper: Any, target: Any, bone: Optional[str], held: Any) -> None:
        """Parent *helper* to *target*, or its *bone*, holding the frame *held* there exactly."""
        from mathutils import Matrix

        helper.parent = target
        if bone is not None:
            helper.parent_type, helper.parent_bone = "BONE", bone
        # Blender hangs a bone's child at its tail: back to its head, where it stands.
        # The frame goes in the parent inverse, a stored matrix: its channels would
        # spell a turn in angles.
        back = target.data.bones[bone].length if bone is not None else 0.0
        helper.matrix_parent_inverse, helper.matrix_basis = Matrix.Translation((0.0, -back, 0.0)) @ held, Matrix.Identity(4)
        self._unread.add(helper.name)

    def _name_made(self, record: Any) -> None:
        """Every constraint *record* made takes what its source calls it (its
        ``name``, or that of the source it takes: :attr:`_source_words`); Blender numbers a second on one owner. Where the source said
        nothing, Blender's own names stand, which read back as nothing said. A stack's each
        have their own already (:meth:`_restored`), a part of a solve is named for what it
        does, and what holds a joint within its limits is the joint's (``RigUtils.is_own_limit``)."""
        name = self._path_names.get(self._current or "", record.name)
        if record.op == "stack":
            return
        cons = [
            edit.made
            for edit in self._created.get(self._current or "", [])
            if edit.kind in ("constraint", "bone_constraint") and not RigUtils.is_own_limit(HeldPart.found(edit.owner), edit.made)
        ]
        named = [(con, said) for con in cons for said in [self._source_words.get(con.as_pointer(), name)] if said]
        for at, (con, said) in enumerate(named):
            for other, _said in named[at + 1 :]:
                if other.name == said:  # the number Blender made it with: its own name is next
                    other.name = "_"
            con.name = said

    # ------------------------------------------------------------ drivers
    def _split(self, plug: str) -> Tuple[str, str]:
        """``(node id, channel)`` of *plug*: what holds it here, where that is a property of
        what a constraint moves (:meth:`_homes_of`)."""
        return self._homes.get(plug) or ptk.RigGraph.split_plug(plug)

    # ------------------------------------------------------------ builders
    def _build_blend(self, record: Any, params: Dict[str, Any]) -> None:
        """parent/point/orient/scale constraint -> the driven REPLACES its
        transform with each space's world matrix carried through a constant
        offset (Maya's semantics), on an object or a pose bone alike.

        One space that holds a place and a turn is a CHILD_OF at the top
        (:meth:`_parent_held`). Under a parent that composes the space onto the owner's
        WORLD matrix, so a driven node under a moving group would ride the motion twice.
        There, and for several, each space gets a helper holding the offset (:meth:`_space_helpers`) and
        the driven copies the helper's world transform; N spaces stack by influence
        (1.0, then w_k / sum(w_1..w_k)) -- a sequential lerp is the weighted mean.

        A turn blends as ``params.interp`` says (absent: ``average``, Maya's
        default): ``average`` is the normalized weighted sum of the spaces'
        quaternions, which a stacked influence (a slerp) misses by up to a
        degree, so for two spaces the second rotation's influence is bent to
        land where the sum does (:meth:`_weight_driver`); ``shortest`` is the
        slerp itself, and so are ``no_flip`` and ``cache`` (:data:`_PLAYED`). What no two copies
        give (three turns or more, the ``longest`` way, two that may come to stand more than half a
        turn apart as their angles spell them, ``far``) is a node group's (:meth:`_mix_stand`).

        Weights keyed in time are the second constraint's influence, keyed, where that
        alone says them: two that always add up to one, on one constraint a space, mixed
        as Blender mixes. Any others are keyed properties of the driven, which the
        influences are driven by (:meth:`_keyed_weights`).

        One taken in part (``params.blend``) mixes with what the driven holds of its own by
        the influence of the constraint that gives the whole of it (:meth:`_take`). Several
        spaces are no one constraint, nor is what lets go of its driven where its weights
        reach nothing: those are held whole by a stand (:meth:`_whole_stand`), which the
        driven copies. So is one what the driven holds of its own is added to
        (``params.blend_adds``), and one whose turn is mixed with that angle by angle
        (``params.blend_interp``) or leaves it an angle (``params.skip``): the stand's angles are then taken one by one (:meth:`_turn_apart`).
        A size mixes as a product (:meth:`_build_size`). How much may be more than all or less than
        none, or another share an axis, which no influence is: drivers say that (:meth:`_place_past`)."""
        from mathutils import Matrix

        target_id = record.target["id"]
        channels = frozenset(record.target.get("channels") or ("translate", "rotate"))
        led = record.id in self._led  # its place is an empty's, its turn and its size the node's
        if "scale" in channels and len(channels) > 1 and (led or not self._one_copy(record)):  # Maya's two, each by its own
            size = {word: value for word, value in params.items() if word not in (*ptk.RigGraph.MIXING, "rest")}  # none mixes with a node's own
            for part, said in (([name for name in ("translate", "rotate") if name in channels], params), (["scale"], size)):
                self._build_blend(dataclasses.replace(record, target={**record.target, "channels": part}, params=said), said)
            return
        if any(ptk.RigOp.moving(value) for source in record.sources for value in self._offset_said(source)):
            record = self._ride_offsets(record, channels)
            params = record.params
        if channels == {"scale"} and (self._is_product(record) or self._size_leans(record)):
            self._build_size(record, params)
            return
        # A parent constraint writes translate and rotate, never scale: a
        # COPY_TRANSFORMS carried a stretched space's scale onto what it drove.
        ctypes = {
            frozenset({"translate"}): ("COPY_LOCATION",),
            frozenset({"rotate"}): ("COPY_ROTATION",),
            frozenset({"scale"}): ("COPY_SCALE",),
            frozenset({"translate", "rotate"}): ("COPY_LOCATION", "COPY_ROTATION"),
        }.get(channels, ("COPY_TRANSFORMS",))
        maintain = params.get("maintain_offset", True)
        # A bone pointed another way than its joint, or bound at a size, is held as it stands.
        bone, turn = self._own_bone(target_id), self._less(target_id, channels)
        driven = self._world_matrix(target_id) @ self._off_end(target_id) if turn is None or bone is None else self._world(*bone)
        driven = driven if turn is None or bone is not None else driven @ turn
        read = self._world_matrix  # sizes and all
        apart = "COPY_ROTATION" in ctypes and self._goes_apart(record)
        if "scale" not in channels:  # what a size mirrors is no part of a turn read or given
            turn, read = self._turn_given(target_id, turn, apart), self._turn_read
            driven = driven @ RigUtils.own_signs(self._landed(target_id)) if apart else driven
        within = self._hangs_in(target_id)
        spaces = []
        stated = self._stated_frames(record, channels) if maintain else None
        for index, source in enumerate(record.sources):
            whole = maintain and stated is None  # the driven as it stands, its bone's own turn in it
            frame = driven if whole else stated[index] if stated else read(source["id"])
            spaces.append((source["id"], self._handed(frame if whole or turn is None else frame @ turn, within)))
        weights = [s.get("weight", 1.0) for s in record.sources]
        way = "shortest" if params.get("interp") in self._PLAYED else params.get("interp") or "average"
        average = way == "average"
        lets_go = self._may_let_go(target_id, weights)
        adds = params.get("blend_adds")
        part = "blend" in params and (lets_go or adds is not None or params["blend"] != 1.0)  # what it holds of its own shows
        turned = "COPY_ROTATION" in ctypes
        # What goes to one of several is no influence where another takes less than none.
        less = len(spaces) > 1 and any(self._weighs_past(source.get("weight", 1.0), most=math.inf) for source in record.sources)
        grouped = less or self._is_mixed(record, ctypes, way) or turned and self._leans(record, spaces)
        share = None  # the second space's keyed influence, where it alone says both weights: what mixes them all reads plugs
        if any(map(ptk.RigGraph.is_keyed, weights)):
            if all(map(ptk.RigGraph.is_keyed, weights)) and len(ctypes) == 1 and not led and not grouped and not (average and "rotate" in channels):
                if ptk.RigGraph.shares([ptk.KeyCurve.from_dict(w["keys"]) for w in weights]):
                    share = weights[1]
            if share is None:
                weights = self._keyed_weights(record, record.sources)
        plugged = any(isinstance(w, dict) for w in weights)
        skip = {family: axes for family, axes in (params.get("skip") or {}).items() if axes}
        # With no offset each frame is its space's own, a pointed bone's turn from it: said, not measured.
        held = None if maintain else Matrix.Identity(4) if turn is None else turn
        if part and "scale" in channels:
            raise ptk.RigRefusal(f"{target_id}: a constraint of a size, taken in part over what it holds of its own")
        # A Child Of carries its owner's own motion along, which Maya's mixes it with.
        owner = self._own_object(target_id) if bone is None else bone[0].pose.bones[bone[1]]
        moves = "blend" in params and RigUtils.own_keys(owner, channels)
        past = self._place_past(record)
        if len(spaces) == 1 and not (plugged or skip or params.get("blend_whole") or params.get("blend_axes") or moves or led or grouped or past):
            made = self._parent_held(target_id, ctypes, *spaces[0], held=held)
            if made is not None:
                self._take(record, [made])
                return
        counts = self._counted_from(target_id, adds, turn) if adds is not None or apart or past else None
        if grouped:
            stand = self._whole_stand(target_id, params.get("rest"), turn, lets_go and "blend" in params, counts)
            self._mix_stand(record, stand, spaces, weights, way, lets_go, turn, stated is not None or held is not None, within)
            spaces = []
        # One channel copied off a space that holds the frame itself is read as it is, a
        # constraint made here: no helper stands between, and it replaces as that does.
        # (A place and a turn copied off one helper are what a reader knows a parent
        # constraint by, so those two keep theirs.)
        alone = len(ctypes) == 1
        stood = [source_id in self._derived and self._holds_frame(self._derived[source_id], None, frame, ctypes) for source_id, frame in spaces]
        own = [(self._derived[source_id], None) if here else self._own_frame(source_id, frame, ctypes) if alone else None for here, (source_id, frame) in zip(stood, spaces)]
        rest = [space for space, direct in zip(spaces, own) if direct is None]
        made_for = None
        if rest and ctypes == ("COPY_LOCATION",) and params.get("compose") != "matrix":
            made_for = self._point_helpers(target_id, rest, maintain)
        if made_for is None:
            made_for = self._space_helpers(target_id, rest, held=held) if rest else []
        made_for = iter(made_for)
        helpers = [direct if direct is not None else (next(made_for), None) for direct in own]
        if not grouped:
            whole_first = part and (len(helpers) > 1 or lets_go or adds is not None or past) or apart
            even = all(map(self._sized_evenly, self._hung_in(target_id)))
            if whole_first and counts is None and not lets_go and even and self._hangs_in(target_id).determinant() < 0.0:
                counts = self._mirror()  # it mixes turns as its node takes them
            stand = self._whole_stand(target_id, params.get("rest"), turn, lets_go, counts) if whole_first else None
        bent = average and "COPY_ROTATION" in ctypes and len(helpers) == 2
        total = 0.0
        made = []
        for index, (weight, (helper, held_bone)) in enumerate(zip(weights, helpers)):
            total += 0.0 if isinstance(weight, dict) else float(weight)
            for ctype in ctypes:
                con = self._constrain_to(
                    target_id if stand is None else stand,
                    ctype,
                    helper,
                    held_bone,
                    influence=(float(weight) / total) if total and not plugged else 1.0,
                )
                made.append(con)
                if record.sources[index].get("name"):
                    self._source_words[con.as_pointer()] = record.sources[index]["name"]
                if lets_go and not index:
                    self._let_go(con, weights)
                if bent and index == 1 and ctype == "COPY_ROTATION":
                    self._weight_driver(con, weights, index, turn=helpers)
                elif share is not None and index:
                    self._key(con.id_data, con.path_from_id("influence"), share)
                elif plugged and index:  # the first space's influence is whole
                    self._weight_driver(con, weights, index)
        leaned = turned and self._hangs_leaning(target_id)
        for con in made if apart and leaned and counts is not None else ():  # its angles are read in there
            if con.type == "COPY_ROTATION":
                self._work_in(con, counts, "")
        if stand is not None:
            helpers = [(stand, None)]
            made = [self._constrain_to(target_id, ctype, stand) for ctype in ctypes if not (apart and ctype == "COPY_ROTATION" or past and ctype == "COPY_LOCATION")]
            for con in made if grouped and lets_go and "blend" not in params else ():  # its own channels are the rest
                self._let_go(con, weights)
        self._say_played(record, params)
        self._give(record, made, helpers, counts, weights, skip, apart, leaned)
        if skip:
            self._skip_axes(target_id, skip, made)
        elif "blend" in params or apart:
            pass  # what it holds of its own is mixed in, or an angle it keeps: no place for a hand's
        elif len(helpers) == 1 and not plugged and not grouped and own[0] is None:
            self._hand_moves(target_id, ctypes)

    @staticmethod
    def _offset_said(source: Mapping[str, Any]) -> List[Any]:
        """Each number of the ``offset`` *source* states: a number, or what plays it."""
        return [value for what in ("translate", "rotate", "scale") for value in (source.get("offset") or {}).get(what) or ()]

    def _ride_offsets(self, record: Any, channels: Collection[str]) -> Any:
        """The blend *record*, one or more of whose sources hold its node off by an ``offset`` that
        plays, as one of none: such a source is an empty that stands where the node is held by it, by
        its own channels alone, which are the offset's numbers, keyed or driven (:attr:`OFFSET`). So
        whatever mixes them, takes a part of them or adds to them does as with a source that holds none.

        It hangs in the space, or copies it with its own added where that alone is exact: a size, a
        place told along what the node hangs in, a turn off what is sized unevenly.

        Raises:
            RigRefusal: A size leans the turn or the size it is told in, or one that plays is no size."""
        node_id, sources = record.target["id"], []
        leaf, sized, rides = self._rig.leaf(node_id), set(channels) == {"scale"}, record.params.get("compose") == "matrix" or "translate" not in channels
        spaces = [(source["id"], self._world_matrix(source["id"])) for source in record.sources]
        if self._size_leans(record) if sized else "rotate" in channels and self._leans(record, spaces):
            raise ptk.RigRefusal(f"{node_id}: a key or a wire plays its offset, where a size leans")
        for index, source in enumerate(record.sources):
            offset, space = source.get("offset") or {}, source["id"]
            if not any(map(ptk.RigOp.moving, self._offset_said(source))):
                sources.append(source)
                continue
            size, axes = self._size_read(space) if rides else None, self._turn_stated(offset, "axes")
            if not sized and not rides:
                (helper,) = self._point_helpers(node_id, [(space, None)], None, axes) or (None,)
                if helper is None:
                    raise ptk.RigRefusal(f"{node_id}: a key or a wire plays its offset, along what a part of a mesh carries")
            else:
                helper = self._helper(f"{leaf}.offset")
                leans = "rotate" in offset and not sized and not self._sized_evenly(space, bound=False)
                if sized:
                    held = [min(ptk.KeyCurve.from_dict(value["keys"]).reach()) if ptk.RigGraph.is_keyed(value) else value for value in offset["scale"]]
                    if min((value for value in held if not isinstance(value, dict)), default=1.0) <= 0.0:
                        raise ptk.RigRefusal(f"{node_id}: a key plays its offset, through no size at all")
                    self._constrain_to(helper, "COPY_SCALE", *self._anchor(space), use_offset=True)
                elif not leans:
                    self._set_on(helper, *self._anchor(space), axes if size is None else size.inverted() @ axes)
                elif "translate" in channels or size is not None or not self._none(axes) or self._world_matrix(space).determinant() < 0.0:
                    raise ptk.RigRefusal(f"{node_id}: a key or a wire plays its offset, off what is sized unevenly")
                else:
                    self._constrain_to(helper, "COPY_ROTATION", *self._anchor(space), mix_mode="BEFORE")
                helper.rotation_mode = str(offset.get("order") or "xyz").upper()
            helper["rig_graph"] = self.OFFSET
            for path, what, by in (("location", "translate", 1.0), ("rotation_euler", "rotate", self._angle_scale()), ("scale", "scale", 1.0)):
                for at, value in enumerate(offset.get(what) or ()):
                    times = by if size is None or path != "location" else size[at][at]
                    if not self._put_number(helper, path, value, 1.0 if ptk.RigGraph.is_plug(value) and path == "rotation_euler" else times, index=at):
                        getattr(helper, path)[at] = float(value) * times
            stands = f"{record.id}.space{index}"
            self._derived[stands] = helper
            self._unread.add(helper.name)
            sources.append({**source, "id": stands, "offset": {"rotate": offset["past"]} if offset.get("past") else {}})
        held = any(source.get("offset") != {} for source in sources)
        return dataclasses.replace(record, sources=sources, params={**record.params, "maintain_offset": held})

    def _give(self, record: Any, made: List[Any], helpers: Sequence[Tuple[Any, Optional[str]]], counts: Any, weights: Sequence[Any], skip: Dict[str, Sequence[str]], apart: bool, leaned: bool) -> None:
        """Have the target of *record* take *made*, the constraints that copy the whole of what that says
        off *helpers*, over what it holds of its own, as the record's ``RigGraph.MIXING`` says: in part
        (:meth:`_take`), or added to it (:meth:`_add_place`); its turn angle by angle where *apart*
        (:meth:`_turn_apart`), told in *counts* (:meth:`_counted_from`), and so its place where no one
        influence says how much of it (:meth:`_place_past`). What of *skip* that leaves
        its own is taken out of it. *leaned*: it hangs in what leans."""
        target_id, params = record.target["id"], record.params
        for con in made if leaned else ():  # a world its owner leans in holds no turn of its own
            if con.type == "COPY_ROTATION" and con.owner_space == "WORLD":
                self._work_in(con, *self._leans_in(target_id))
        ways = {"translate": self._place_past(record), "rotate": apart}
        held = self._shares_held(record, [share for family, by_axis in ways.items() if by_axis for share in self._shares(record, family)])
        if ways["translate"]:
            made.append(self._place_apart(record, helpers[0][0], counts, held))
        if apart:
            made.append(self._turn_apart(record, helpers[0][0], counts, weights, held))
        for family in (family for family, by_axis in ways.items() if by_axis):
            skip.pop(family, None)
        if params.get("blend_adds") is not None:
            self._add_place(counts, made)
        if "blend" in params and len(helpers) > 1:
            self._take(record, [])  # all of it: what it holds of its own plays nothing beneath
        elif "blend" in params:
            self._take(record, made, held)
            # An axis it takes whole is copied again, that axis alone, after the part of it.
            for family in (family for family, by_axis in ways.items() if not by_axis and params.get("blend_adds") is None):
                shares = self._shares(record, family)
                if 1.0 in shares and self._one_share(record, family) != 1.0:
                    over = self._constrain_to(target_id, self._COPIES[family], *helpers[0])
                    self._skip_axes(target_id, {family: [axis for axis, share in zip("xyz", shares) if share != 1.0]}, [over])

    def _ride_in_part(self, record: Any, build: Callable[[Any, Dict[str, Any]], None]) -> None:
        """Have the target of *record* take what it rides, which *build* makes of a record that mixes
        and leaves it nothing, over what it holds of its own (:meth:`_give`), or beside the axes
        ``skip`` leaves it, as it takes a constraint: a stand rides
        in its stead (:meth:`_whole_stand`, :attr:`_steads`), and the target copies that."""
        node_id, params = record.target["id"], record.params
        channels = record.target.get("channels") or ("translate", "rotate")
        apart, adds = "rotate" in channels and self._goes_apart(record), params.get("blend_adds")
        turn = self._turn_given(node_id, self._less(node_id, channels), apart)
        past = self._place_past(record)
        counts = self._counted_from(node_id, adds, turn) if apart or adds is not None or past else None
        if counts is None and self._hangs_in(node_id).determinant() < 0.0 and all(map(self._sized_evenly, self._hung_in(node_id))):
            counts = self._mirror()  # it mixes turns as its node takes them
        stand = self._whole_stand(node_id, None, turn, False, counts)
        left = {"skip", *ptk.RigGraph.MIXING} - {"rest"}  # where what it rides lets go is that one's own
        alone = dataclasses.replace(record, params={word: value for word, value in params.items() if word not in left})
        skip = {family: axes for family, axes in (params.get("skip") or {}).items() if axes}
        self._steads[node_id] = stand, turn
        try:
            build(alone, alone.params)
        finally:
            del self._steads[node_id]
        made = [self._constrain_to(node_id, self._COPIES[family], stand) for family in ("translate", "rotate") if family in channels and not (apart if family == "rotate" else past)]
        self._give(record, made, [(stand, None)], counts, (1.0,), skip, apart, "rotate" in channels and self._hangs_leaning(node_id))
        if skip:
            self._skip_axes(node_id, skip, made)

    def _leans(self, record: Any, spaces: Sequence[Tuple[str, Any]]) -> bool:
        """Whether no copy of a matrix turns what the blend *record* drives as Maya does by
        *spaces*, each ``(source id, frame)``: read off the whole of one, in what the node hangs in,
        a turn leans by an uneven size between the two, by its own under an offset's turn, or as
        several are mixed there; and where one of them sets a mirror aside, which Maya counts in its
        turn, or a target any size it is held off by, which Maya takes off its place twice. A node
        tree takes it apart then (``_SeenSpace``)."""
        node_id = record.target["id"]
        if "aside" in record.params:  # its turn is worked out in another size than its channels count in
            return True
        if any(self._sets_aside(held) and min(self._mirrors(ptk.RigGraph.parent_of(held))) < 0.0 for held in (node_id, *(space for space, _frame in spaces))):
            return True
        if self._counts_all(record) and any(self._loses_size(source["id"]) and any((source.get("offset") or {}).get("translate") or ()) for source in record.sources):
            return True
        hung = self._hung_in(node_id, self._counts_all(record))
        if len(spaces) > 1 and not all(map(self._sized_evenly, hung)):
            return True
        for space, frame in spaces:
            if not all(map(self._sized_evenly, {*hung} ^ {*self._hung_in(space)})):
                return True
            held = (self._world_matrix(space).inverted_safe() @ frame).to_3x3().normalized()
            if any(1e-4 < abs(v) < 1.0 - 1e-4 for row in held for v in row) and not self._sized_evenly(space, bound=False):
                return True
        return False

    def _hung_terms(self, node_id: str) -> List[Tuple]:
        """The terms of the frame the node *node_id* hangs in (``_MatrixTree``), the file's world
        where that is nothing there (:meth:`_root`), by its still one (:meth:`_still`)."""
        above, still = ptk.RigGraph.parent_of(node_id), self._still(node_id)
        held = [] if self._none(still) else [("const", still.transposed())]
        if above:
            return [*held, ("world", above)]
        said = f"{node_id}.world"
        self._derived[said] = self._root()
        return [*held, ("const", self._g().transposed()), ("world", said)]

    def _frame_over(self, node_id: str) -> Any:
        """The world matrix of what the node *node_id* hangs in, the file's world where that is
        nothing here, by the still frame it stands in there (:meth:`_still`)."""
        above = ptk.RigGraph.parent_of(node_id)
        try:
            over = self._world_matrix(above) if above else self._g()
        except ptk.RigRefusal:
            over = self._g()
        return over @ self._still(node_id)

    def _counts_in(self, node_id: str, aside: Optional[bool] = None) -> Any:
        """The world matrix the own channels of the node *node_id* count from: of what it hangs in
        (:meth:`_frame_over`), less that one's own size where a joint sets it aside, or as *aside* says."""
        from mathutils import Matrix

        frame = self._frame_over(node_id)
        if not (self._sets_aside(node_id) if aside is None else aside) or not ptk.RigGraph.parent_of(node_id):
            return frame
        above = ptk.RigGraph.parent_of(node_id)
        own = self._counts_in(above).inverted_safe() @ self._world_matrix(above)
        return frame @ Matrix.Diagonal((*(sign / max(column.length, 1e-9) for sign, column in zip(self._mirrors(above), own.to_3x3().col)), 1.0))

    def _mirrors(self, node_id: str) -> List[float]:
        """The signs of the size the node *node_id* holds of its own, along its source's axes:
        none of what mirrors a bone from above (``NodeUtils.mirrored_over``)."""
        size, bone = self._size_read(node_id), self._own_bone(node_id)
        over = -1.0 if bone is not None and NodeUtils.mirrored_over(bone[0].data.bones[bone[1]]) else 1.0
        return [1.0] * 3 if size is None else [math.copysign(1.0, size[at][at]) * over for at in range(3)]

    def _sets_aside(self, node_id: str) -> bool:
        """Whether the node *node_id* is a joint that takes none of its parent's size: its bone
        takes none, or the joint says so where that has none but what mirrors it (``NodeUtils.takes_size``)."""
        bone = getattr(self._landed(node_id), "bone", None)
        return bone is not None and (bone.inherit_scale != "FULL" or bool(bone.get(ptk.MaNodes.ASIDE)))

    @staticmethod
    def _counts_all(record: Any) -> bool:
        """Whether the blend *record* turns a joint in the whole of what that hangs in, the size
        it sets aside with it: Maya's parent constraint does, its orient constraint does not."""
        return record.params.get("compose") == "matrix"

    def _reads_aside(self, record: Any) -> bool:
        """Whether Maya works the turn of *record* out less the size of what its node hangs in: as
        the node, a joint, sets that aside or not, but where the record says it otherwise
        (``params.aside``), and never one that counts all of that (:meth:`_counts_all`)."""
        node_id = record.target["id"]
        return bool(ptk.RigGraph.parent_of(node_id)) and not self._counts_all(record) and record.params.get("aside", self._sets_aside(node_id))

    def _turned_over(self, record: Any) -> Any:
        """What the frame a target of the blend *record* hangs in is told times, for the turn of the
        node: its z turned over where the size set aside on the way (:meth:`_reads_aside`) mirrors.
        Maya asks whether the frame between the two is a mirror before it takes that size off
        (``MaEval._over_target``), and a turn read of a frame goes by its x, its y and that alone.
        ``None`` for nothing."""
        from mathutils import Matrix

        mirrored = self._reads_aside(record) and math.prod(self._mirrors(ptk.RigGraph.parent_of(record.target["id"]))) < 0.0
        return Matrix.Diagonal((1.0, 1.0, -1.0, 1.0)) if mirrored else None

    def _hung_in(self, node_id: str, whole: bool = False) -> List[str]:
        """The nodes whose size the node *node_id* takes, what it hangs in first; *whole*: that
        one too where it sets its size aside. A still frame (:meth:`_still`) that sizes unevenly
        what stands in it is one of them, by its plug (:attr:`STILL`)."""
        out: List[str] = []
        while node_id:
            if not self._even_turn(self._still(node_id)):
                out.append(f"{node_id}.{self.STILL}")
            above = ptk.RigGraph.parent_of(node_id)
            if above and (whole or not self._sets_aside(node_id)):
                out.append(above)
            node_id, whole = above, False
        return out

    @staticmethod
    def _even_turn(frame: Any) -> bool:
        """Whether *frame* sizes what is told in it the same along every axis, with no shear."""
        lengths = frame.to_3x3().transposed() @ frame.to_3x3()
        size = max(lengths[axis][axis] for axis in range(3))
        return all(abs(lengths[row][axis] - (row == axis) * size) <= 1e-4 * size for row in range(3) for axis in range(3))

    def _sized_evenly(self, node_id: str, bound: bool = True) -> bool:
        """Whether what hangs in the node *node_id* is sized by it the same along every axis, with
        no shear, as it stands and by all that moves its size: keys and records alike for the
        three, or nodes so sized. *bound*: with the size a joint was bound at, which no copy of
        its bone reads (:meth:`_sized_in`)."""
        return self._sizing(node_id, bound)[0]

    def _loses_size(self, node_id: str) -> bool:
        """Whether the node *node_id* sets aside a size its parent has, or one that plays: Maya
        counts that in some of what a constraint reads of it (``_SeenSpace``, ``_MixSize``), and
        where it stands shows none."""
        above = ptk.RigGraph.parent_of(node_id)
        return bool(above) and self._sets_aside(node_id) and (self._sizing(above)[1] or min(self._mirrors(above)) < 0.0)

    def _sizing(self, node_id: str, bound: bool = True) -> Tuple[bool, bool]:
        """``(whether the node *node_id* is sized evenly (:meth:`_sized_evenly`), whether it is at
        all)``, now or as it plays."""
        if node_id.endswith(f".{self.STILL}"):  # only one that is uneven is asked of (:meth:`_hung_in`)
            return False, True
        node, asked = self._landed(node_id), (node_id, bound)
        if node is None or asked in self._even:
            return self._even.get(asked, (True, False))
        self._even[asked] = True, False  # one that sizes itself in the end
        own = self._counts_in(node_id).to_3x3().inverted_safe() @ self._world_matrix(node_id).to_3x3()
        size = None if bound else self._size_of(node_id)
        own = own if size is None else own @ size.to_3x3().inverted()
        even, size = self._even_turn(own), max(column.length_squared for column in own.col)
        moved = RigUtils.size_keys(node)
        sized = bool(moved) or not even or abs(size - 1.0) > 1e-4
        for record in self._rig.records if even else ():
            if node_id not in record.target_ids():
                continue
            if isinstance(record.target, str):
                if ptk.RigGraph.split_plug(record.target)[1].startswith("scale"):
                    moved.append((record.key, record.params, record.sources))
            elif {"scale", "offset_parent", "world"} & {*(record.target.get("channels") or ())}:
                sized = True
                even = even and all(self._sized_evenly(held) for source in record.source_ids() for held in (source, *self._hung_in(source)))
        self._even[asked] = even and (not moved or len(moved) == 3 and all(held == moved[0] for held in moved)), sized or bool(moved)
        return self._even[asked]

    def _hangs_on(self, node_id: str) -> Tuple[Any, str]:
        """``(object, bone name)``: what the node *node_id* hangs in here, ``""`` for the object itself."""
        held = self._landed(node_id)
        if held != held.id_data:
            return held.id_data, held.parent.name if held.parent is not None else ""
        return RigUtils.hangs_on(held)

    def _hangs_leaning(self, node_id: str) -> bool:
        """Whether the node *node_id* takes a size that is not the same along every axis from what
        it hangs in: a turn it is given in the world is not its own there."""
        return not all(map(self._sized_evenly, self._hung_in(node_id)))

    def _aims_leaning(self, record: Any) -> bool:
        """Whether the aim *record* is told where a size leans it: in what its node hangs in
        (:meth:`_hangs_leaning`), or, by an up, in the whole of that, a size the node sets aside too,
        whose signs turn the up over from the way it aims; or goes by a shape, or a way that plays, which no
        constraint of Blender's does; or did not play as its source by one of those (:attr:`_otherwise`)."""
        node_id = record.target["id"]
        if any(map(ptk.RigOp.moving, self._ways_said(record.params))) or "aside" in record.params or record.id in self._otherwise or self._points_by(record) != "target" or self._hangs_leaning(node_id):
            return True
        up, whole = (record.params.get("up_ref") or {}).get("kind"), self._hung_in(node_id, True)
        return bool(up and whole) and self._sets_aside(node_id) and (not self._sized_evenly(whole[0]) or min(self._mirrors(whole[0])) < 0.0)

    @staticmethod
    def _ways_said(params: Mapping[str, Any]) -> List[Any]:
        """Each number of the axes an aim's *params* point, and of the way its up is: a number, or what plays it."""
        ref = params.get("up_ref") or {}
        return [value for way in (params.get("aim_axis"), params.get("up_axis"), ref.get("vector"), ref.get("axis")) for value in way or ()]

    def _leans_in(self, node_id: str) -> Tuple[Any, str]:
        """What the node *node_id* hangs in and takes the size of, as :meth:`_hangs_on` tells it: a
        turn is one in there, and none in a world that leans by an uneven size above. A joint
        that sets its parent's size aside only turns and moves in what is above that. An object in
        a still frame that leans (:meth:`_still`) hangs in an empty that stands so."""
        from blendertk.rig_utils._rig_utils import RigUtils

        held = self._landed(node_id)
        if held == held.id_data and not self._even_turn(self._still(node_id)):
            return self._riding(*self._hangs_on(node_id), RigUtils.rest_under(held)), ""
        hung = [above for above in self._hung_in(node_id) if not above.endswith(f".{self.STILL}")] if self._sets_aside(node_id) else ()
        held = self._landed(hung[0]) if hung else None
        return self._hangs_on(node_id) if held is None else (held.id_data, "" if held == held.id_data else held.name)

    #: The ways Maya mixes several turns by where the node last stood, so by how its scene was
    #: played: whichever of the *shortest* and the *longest* ends nearer. No pose says that, so
    #: each is the short way, which it is wherever no two stand more than half a turn apart.
    _PLAYED = ("no_flip", "cache")

    def _say_played(self, record: Any, params: Mapping[str, Any]) -> None:
        """Keep the word of a way :attr:`_PLAYED` on the node, by Maya's name for it
        (``<constraint>.interpType``): what mixes the turns is the *shortest*'s."""
        if params.get("interp") in self._PLAYED:
            said = self._own_name(record, self._WAY)
            holder, path, _index, _factor, _rest = self._channel_target(f"{record.target['id']}.{said}")
            stem = path.rpartition('["')[0]
            (holder.path_resolve(stem) if stem else holder)[said] = float(ptk.RigGraph.BLEND_INTERPS.index(params["interp"]))

    @staticmethod
    def _is_mixed(record: Any, ctypes: Sequence[str], way: str) -> bool:
        """Whether the turn of the blend *record*, copied by *ctypes*, takes a node group to mix by
        *way* (:meth:`_mix_stand`): two turns the short way, or two near ones' mean, are two copies."""
        several = "COPY_ROTATION" in ctypes and len(record.sources) > 1 and (len(ctypes) == 1 or record.params.get("compose") == "matrix")
        return several and (len(record.sources) > 2 or way == "longest" or way == "average" and any("far" in source for source in record.sources))

    def _mix_stand(self, record: Any, stand: Any, spaces: Sequence[Tuple[str, Any]], weights: Sequence[Any], way: str, lets_go: bool, turn: Any, stated: bool, within: Any) -> None:
        """Have *stand*, which holds the whole of a constraint whose turns no stack of copies
        mixes, stand where a node tree works it out, one *Mix Space* a space
        (``_MatrixTree.mix``), each weight an input of its own, a number or driven.

        Maya mixes the turns as the frame its node hangs in sees them, and so does the tree where
        the outcome goes by that: where a side is as its angles spell it, or a turn leans. Any
        other mean is the same seen from anywhere, and is told in the world.

        Parameters:
            spaces: Each ``(source id, frame)`` the driven is held at, in Blender's world, for
                the offset of one its record does not state (*stated*).
            turn: What a pointed bone is turned from its joint.
            within: What it drives hangs in, which it stands mirrored as (:meth:`_handed`)."""
        from mathutils import Matrix

        node_id, params = record.target["id"], record.params
        seen, spelled = self._leans(record, spaces), way == "average" and any("far" in source for source in record.sources)
        if seen and not stated:
            raise ptk.RigRefusal(f"{node_id}: held by an offset nothing states, where a turn leans")
        turn = Matrix.Identity(4) if turn is None else turn
        still = self._handed_told(node_id, turn) if seen or spelled else self._handed(turn, within)
        turn = None if still == Matrix.Identity(4) else still
        parts, fed = [], []

        hung = (self._counted(node_id, "own", fed) if seen else self._hung_terms(node_id)) if seen or spelled else []
        aside, over = self._reads_aside(record), self._turned_over(record)
        between = hung if not seen or aside == self._sets_aside(node_id) else self._counted(node_id, "seen", fed, aside)
        over = [] if over is None else [("const", over)]
        for index, (source, (space, frame), weight) in enumerate(zip(record.sources, spaces, weights)):
            if stated:
                held = self._stated_frame(source.get("offset") or {})
            else:
                held = self._world_matrix(space).inverted_safe() @ frame @ still.inverted()
            offset = [] if self._none(held) else [("const", held.transposed())]
            plugged = isinstance(weight, dict)
            part = {"frame": [("world", space)], "offset": offset, "weight": f"w{index}" if plugged else repr(float(weight))}
            if plugged:
                fed.append({"plug": weight["plug"], "role": f"w{index}"})
            if seen:
                part["seen"] = {"within": hung, "between": between, "above": [*over, *self._hung_terms(space)], "under": self._counted(space, f"s{index}", fed), "sign": self._mirrors(space)}
            else:
                part["within"] = hung
            if way == "average" and "far" in source:
                stands, apart = self._seen_turn(record, space, seen)
                part["spelled"] = self._spelled_turn(node_id, space, held, bool(source["far"]), parts[0].get("spelled") if parts else None, stands, apart, [*over, *self._hung_terms(space), ("inverse", between)])
            parts.append(part)
        con = self._stand_told(record, stand, [("mix", way, parts), *hung], turn, fed)  # what is told as its own frame sees it, out of that
        if lets_go and "blend" in params:
            self._let_go(con, weights)

    def _stand_told(self, record: Any, stand: Any, terms: List[Tuple], turn: Any, fed: Sequence[Dict[str, Any]], stands: Optional[Dict[str, Any]] = None) -> Any:
        """The constraint that has *stand* stand where a node tree of *terms* says the node of
        *record* does, for it to copy: *fed*, the plugs they read; *stands*, the objects they
        read by a name of their own (:meth:`_matrix_host`); *turn*, what a pointed bone is
        turned from its joint."""
        name = f"{self._rig.leaf(record.target['id'])}.mix.matrix"
        outer = lambda made, socket: made.product([made.constant(self._g()), socket, *([] if turn is None else [made.constant(turn)])])  # noqa: E731
        host, _made = self._matrix_host(dataclasses.replace(record, sources=list(fed)), terms, name, outer, self._framed_in, stands)
        con = stand.constraints.new("GEOMETRY_ATTRIBUTE")
        con.name = record.name or con.name
        con.target, con.attribute_name, con.domain, con.data_type = host, "M", "POINT", "FLOAT4X4"
        con.owner_space, con.mix_mode, con.apply_target_transform = "WORLD", "REPLACE", False
        return con

    def _counted(self, node_id: str, role: str, fed: List[Dict[str, Any]], aside: Optional[bool] = None) -> List[Tuple]:
        """The terms of the frame the own channels of the node *node_id* count from
        (:meth:`_counts_in`): what it hangs in, less the size a joint sets aside, or as *aside*
        says, whose plugs *fed* gains by names after *role*."""
        above = ptk.RigGraph.parent_of(node_id)
        if not above or not (self._sets_aside(node_id) if aside is None else aside):
            return self._hung_terms(node_id)
        fed.extend({"plug": f"{above}.scale.{axis}", "role": f"{role}{axis}"} for axis in "xyz")
        none = ("0.0",) * 3
        return [("inverse", [("compose", {"translate": none, "rotate": none, "scale": tuple(f"{role}{axis}" for axis in "xyz")})]), ("world", above)]

    def _framed_in(self, node_id: str) -> Any:
        """The constant that takes the world of what the node *node_id* landed as to the frame a
        constraint of its source reads it in (:meth:`_frame_in`), its pivot where it is held."""
        if node_id in self._derived:
            return None
        obj = self._own_object(node_id)
        return self._frame_in(obj if obj is not None else self._bone(node_id))

    def _spelled_turn(self, node_id: str, space: str, offset: Any, far: bool, first: Optional[Dict[str, Any]], seen: Any, apart: Any, over: List[Tuple]) -> Dict[str, Any]:
        """What spells the turn of the *space* that holds the node *node_id* by *offset*, for it to
        be on the side its angles give it (``_MatrixTree.mix``): its own three as it holds
        them, or the quaternion it turns by, and around them the rest of it as it stands now, on
        the side that has it *far* from the *first*'s or near, as its record says. *seen*, *apart*:
        the turn of that space, and the frame it hangs in, as the frame the node hangs in sees them
        (:meth:`_seen_turn`); *over*, the terms of the second."""
        spun, turned_by, held = ptk.MaMatrix.spun, ptk.MaMatrix.turned_by, self._landed(space)
        if held is None or held.rotation_mode == "AXIS_ANGLE":
            raise ptk.RigRefusal(f"{space}: its turn is no three angles")
        order, frame = None if held.rotation_mode == "QUATERNION" else held.rotation_mode.lower(), self._framed_in(space)
        before = (offset if frame is None else frame @ offset).to_quaternion()
        own = self._xyzw(held.rotation_quaternion.normalized()) if order is None else spun(list(held.rotation_euler), ptk.MaMatrix.ORDERS.index(order))
        inner = turned_by(self._xyzw(before), own)
        out: Dict[str, Any] = {"id": space, "order": order, "before": tuple(before)}
        outer, (under, above) = [0.0, 0.0, 0.0, 1.0], map(ptk.RigGraph.parent_of, (node_id, space))
        if under != above or not under:  # Maya spells the frame a target hangs in as the driven's sees it
            out["above"] = over
            outer = spun(ptk.MaMatrix.euler(ptk.MaMatrix.parts([float(v) for column in apart.to_4x4().col for v in column])[2]))
        stands = self._xyzw((seen @ offset).to_quaternion())
        if first is not None and (sum(a * b for a, b in zip(stands, first["stands"])) < 0.0) != far:
            stands = [-v for v in stands]
        after = turned_by([*(-v for v in inner[:3]), inner[3]], stands, [*(-v for v in outer[:3]), outer[3]])
        return {**out, "after": (after[3], *after[:3]), "stands": stands}

    def _seen_turn(self, record: Any, space: str, leans: bool) -> Tuple[Any, Any]:
        """``(the turn of the node *space*, the frame that hangs in)`` as the frame the node of the
        blend *record* hangs in sees them now: the turn off the whole of what lies between, or where
        that *leans* as a *Seen Space* tells it."""
        from mathutils import Matrix

        node_id, over = record.target["id"], self._turned_over(record)

        def turn(held: Any) -> Any:
            rows = ptk.MaMatrix.parts([float(v) for column in held.col for v in column])[2]
            return Matrix([rows[at : at + 4] for at in range(0, 16, 4)]).transposed()

        into = (self._counts_in(node_id, self._reads_aside(record)) if leans else self._frame_over(node_id)).inverted_safe()
        apart = into @ self._frame_over(space) if over is None else into @ self._frame_over(space) @ over
        if not leans:
            return turn(into @ self._world_matrix(space)), apart
        own = self._counts_in(space).inverted_safe() @ self._world_matrix(space) @ Matrix.Diagonal((*self._mirrors(space), 1.0))
        return turn(apart) @ turn(own), apart

    @staticmethod
    def _xyzw(turn: Any) -> List[float]:
        return [turn.x, turn.y, turn.z, turn.w]

    def _whole_stand(self, node_id: str, rest: Optional[Mapping[str, Any]], turn: Any, lets_go: bool, within: Any = None) -> Any:
        """What holds the whole of a constraint the node *node_id* takes in part, for one
        copy of it to be how much: an empty the constraint is built on in the node's stead.
        Where its weights may all reach nothing (*lets_go*) it stands at *rest* beneath them,
        where the record says the constraint leaves its node then (``params.rest``, in the
        frame the node hangs in), for the node's own channels hold what it mixes with;
        *turn*: what a pointed bone is turned from its joint. It hangs *within* what the
        node's own channels count from (:meth:`_counted_from`) where they are read beside its own."""
        from mathutils import Matrix

        if lets_go and rest is None:
            raise ptk.RigRefusal(f"{node_id}: a constraint taken in part whose weights all reach nothing, and no rest said")
        stand = self._helper(f"{self._rig.leaf(node_id)}.mix", parent=None if lets_go else within, kind=self.MIX)  # the extractor reads what it holds as the node's
        if lets_go:
            self._hang(stand, node_id, rest, turn)
        if lets_go and within is not None:  # there, under the same
            stands = self._world(stand)
            if within.constraints:  # its turn takes none of the size of what it hangs in
                if any(rest.get("translate") or ()):
                    raise ptk.RigRefusal(f"{node_id}: let go of to a place and a turn told in two sizes")
                stands = self._frame_over(node_id).to_quaternion().to_matrix().to_4x4() @ self._stated_frame(rest)
                stands = stands if turn is None else stands @ turn
            stands = self._world(within).inverted_safe() @ stands
            stand.parent_type, stand.parent = "OBJECT", within
            stand.matrix_parent_inverse, stand.matrix_basis = Matrix.Identity(4), stands
        return stand

    def _hang(self, helper: Any, node_id: str, held: Mapping[str, Any], turn: Any) -> None:
        """Have *helper* ride what the node *node_id* hangs in, where the offset *held* states
        that node there; *turn*: what a pointed bone is turned from its joint."""
        frame, above = self._still(node_id) @ self._stated_frame(held), ptk.RigGraph.parent_of(node_id)
        frame = frame if turn is None else frame @ turn
        if above:
            self._ride([(helper, above, self._handed(self._world_matrix(above) @ frame, self._hangs_in(node_id)))], held=frame)
        else:
            self._set_on(helper, self._root(), None, self._stated_world(frame))

    def _stated_world(self, frame: Any) -> Any:
        """Where *frame*, stated in the source's world, stands here, at no size."""
        from mathutils import Matrix

        place, turned, _size = (self._g() @ frame).decompose()
        return Matrix.LocRotScale(place, turned, None)

    def _counted_from(self, node_id: str, none: Optional[Mapping[str, Any]], turn: Any) -> Any:
        """The empty that stands where the own channels of the node *node_id* count from, for what
        is added to them or mixed with them one by one to be read there: riding what it hangs in,
        at *none*, as ``rest`` is said, or where they count from here. *turn*: what a pointed bone is
        turned from its joint."""
        from mathutils import Matrix

        owner, above = self._landed(node_id), ptk.RigGraph.parent_of(node_id)
        if none is None:
            delta = Matrix.Identity(4) if owner != owner.id_data else owner.delta_rotation_euler.to_matrix().to_4x4()
            frame = (RigUtils.rest_under if above else RigUtils.root_under)(owner) @ delta
            frame = RigUtils.own_frame(owner) @ delta if not above and owner == owner.id_data else frame
        else:
            frame = self._stated_frame(none) if turn is None else self._stated_frame(none) @ turn
        world = None if above else self._root()
        if world is not None and none is not None:
            frame = self._stated_world(self._still(node_id) @ frame)
        if world is not None and self._none(frame):
            return world
        space = self._helper(f"{self._rig.leaf(node_id)}.from", kind=self.FRAME)
        if self._sets_aside(node_id) and not all(map(self._sized_evenly, self._hung_in(node_id, True))):
            over, bone = self._hangs_on(node_id)  # a joint that takes none of its parent's size counts its turn in none
            held = None if none is None else self._framed_in(above)
            frame = frame if held is None else held.to_quaternion().to_matrix().to_4x4() @ frame
            sizes = {f"use_scale_{axis}": False for axis in "xyz"}
            self._constrain_to(space, "CHILD_OF", over, bone, **sizes).inverse_matrix = Matrix.Identity(4)
            space.matrix_basis = frame
            self._unread.add(space.name)
        elif world is not None:
            self._set_on(space, world, None, frame)
        elif none is not None:
            self._hang(space, node_id, none, turn)
        else:
            over, bone = self._hangs_on(node_id)
            self._set_on(space, over, bone or None, frame)
        return space

    @staticmethod
    def _add_place(within: Any, cons: Sequence[Any]) -> None:
        """Have the copy among *cons* of a place add to its node's own channels as an app's
        animation layers add to what is under them: read *within* what those count
        from (:meth:`_counted_from`)."""
        for con in (con for con in cons if con.type == "COPY_LOCATION"):
            con.use_offset = True
            if within is not None:
                con.owner_space = con.target_space = "CUSTOM"
                con.space_object = within

    def _leave_own(self, node_id: str, con: Any, family: str, skip: Mapping[str, Sequence[str]]) -> None:
        """Have the copy *con* leave the node *node_id* each axis of *family* that *skip* names, keys and all."""
        for letter in skip.get(family) or ():
            holder, path, index, _factor, _rest = self._channel_target(f"{node_id}.{family}.{letter}")
            setattr(con, f"use_{'xyz'[index]}", False)
            self._kept.setdefault(self._current or "", []).append((holder, path, index))

    def _is_product(self, record: Any) -> bool:
        """Whether the size the blend *record* gives is more than one space's own, as it stands in the
        world: the mean of several, one an offset multiplies or layers do, or a joint's that
        takes none of what it hangs in (:meth:`_build_size`)."""
        held = [(source.get("offset") or {}).get("scale") for source in record.sources]
        if record.params.get("maintain_offset", True) and any(source.get("offset") is None for source in record.sources):
            return False  # an offset no source says is measured
        return len(held) > 1 or any(held) or record.params.get("blend_adds") is not None or self._sets_aside(record.target["id"])

    def _build_size(self, record: Any, params: Mapping[str, Any]) -> None:
        """The size a scale constraint gives, which no one copy does: Maya multiplies each space's
        by the power of its weight, and an offset once a space, takes the root all the weights
        say, and has it over the size of what the node hangs in, but of a joint that sets that
        aside. So does a Copy Scale, by its *power* and its *offset*: a stand holds the product,
        a copy a space, its own size the offset's; the node copies the root of that, or, where
        animation layers multiply it (``params.blend_adds``), multiplies its own by it.

        An object copies the size in the world, what it hangs in with it. A bone copies its
        own, as what is multiplied does: what that is told over (:meth:`_size_over`) is then one
        more of the stand's, by all the weights below nothing.

        Where one of those leans (:meth:`_size_leans`), the stand holds what a node tree makes of
        them (:meth:`_size_seen`), and the node copies the root of that as its own."""
        target_id, sources, share = record.target["id"], record.sources, params.get("blend", 1.0)
        owner, layered = self._landed(target_id), params.get("blend_adds") is not None
        bone, bound = owner != owner.id_data, self._size_of(target_id)
        leans = self._size_leans(record)
        if leans and layered:
            raise ptk.RigRefusal(f"{target_id}: a size under an animation layer, over one that leans")
        weights = self._keyed_weights(record, sources)
        told = [{"plug": weight["plug"], "role": f"w{index}"} for index, weight in enumerate(weights) if isinstance(weight, dict)]
        lets_go = self._may_let_go(target_id, weights)
        rest = (params.get("rest") or {}).get("scale") if layered and lets_go else None
        terms = [f"w{index}" if isinstance(weight, dict) else f"{weight:.7g}" for index, weight in enumerate(weights)]  # as its power holds it
        whole = " + ".join(terms)
        total = math.nan if told else ptk.RigExpr.value(whole, {})
        if total <= 0.0:
            raise ptk.RigRefusal(f"{target_id}: a size no space has a weight in")
        if isinstance(share, dict) or told and share not in (0.0, 1.0):
            raise ptk.RigRefusal(f"{target_id}: a size taken by a share that is keyed, or whose weights are")
        # An offset below nothing is kept so on the stand: a copy takes lengths, and the node's own axes stay turned over.
        size = [math.copysign(math.prod(map(abs, axis)), axis[0]) for axis in zip(*((source.get("offset") or {}).get("scale") or (1.0, 1.0, 1.0) for source in sources))]
        if bound is not None:  # which the bone's rest leaves out
            size = [v / abs(bound[at][at]) ** total for at, v in enumerate(size)]
        offset = size != [1.0, 1.0, 1.0]
        if 0.0 in size or rest is not None and any(v != 1.0 for v in rest):  # one Maya keeps in no file it saves
            raise ptk.RigRefusal(f"{target_id}: a size no power of its spaces' gives")
        stand = self._helper(f"{self._rig.leaf(target_id)}.mix", parent=None, kind=self.MIX)  # the extractor reads what it holds as the node's
        stand.scale = size

        def raised(con: Any, power: str) -> None:
            read = [source for source in told if source["role"] in ptk.RigExpr.names(power)]
            if read:
                self._scalar_driver(con, "power", None, power, read)
            else:
                con.power = ptk.RigExpr.value(power, {})

        if leans:
            self._size_seen(record, stand, size, terms, told)
        copies = [] if leans else [(self._anchor(source["id"]), term) for source, term in zip(sources, terms)]
        if not leans and (layered or bone):
            copies.append((self._size_over(target_id), f"-({whole})"))
        for index, ((space, held), power) in enumerate(copies):
            raised(self._constrain_to(stand, "COPY_SCALE", space, held, use_offset=offset or bool(index)), power)
        con = self._constrain_to(target_id, "COPY_SCALE", stand, use_offset=layered)
        raised(con, f"select({whole} > 0, 1 / ({whole}), 0)" if told and share else f"{share} / ({whole if share else 1.0})")
        if not layered:
            con.owner_space = RigUtils.own_space(owner) if bone or leans else "WORLD"
            if leans and not bone and self._hangs_on(target_id)[1]:  # an object's local space is told from its armature, whatever bone it hangs on
                con.owner_space, (con.space_object, con.space_subtarget) = "CUSTOM", self._leans_in(target_id)
            if lets_go:  # its own channels are the rest
                self._let_go(con, weights)
        self._leave_own(target_id, con, "scale", params.get("skip") or {})

    def _size_leans(self, record: Any) -> bool:
        """Whether no length read in the world is what the scale *record* goes by: Maya parts the
        size of what each of its nodes hangs in from the rest, and that is no length there of what
        is turned in an uneven one, nor of a space that sets one aside, which its constraint counts.
        What a joint sets aside of its own, that does too."""
        target_id = record.target["id"]
        if any(map(self._loses_size, record.source_ids())):
            return True
        hung = [above for source in record.source_ids() for above in self._hung_in(source, True)]
        return not all(map(self._sized_evenly, (*(() if self._sets_aside(target_id) else self._hung_in(target_id)), *hung)))

    def _size_seen(self, record: Any, stand: Any, start: Sequence[float], weights: Sequence[str], fed: Sequence[Dict[str, Any]]) -> None:
        """Have *stand* hold the size the spaces of *record* give its node by *weights*, times
        *start*, as Maya works it out where one leans: a *Mix Size* each (``_MatrixTree.size``)."""
        from mathutils import Matrix

        node_id, fed, spaces = record.target["id"], list(fed), []
        owner, above = self._landed(node_id), ptk.RigGraph.parent_of(node_id)
        if above or owner != owner.id_data:  # its own size: the same wherever the file's root is put
            world = f"{node_id}.world"
            self._derived[world], away = self._root(), [("inverse", [("const", self._g().transposed()), ("world", world)])]
            within = [("world", above), *away] if above and not self._sets_aside(node_id) else []
        else:  # a root's holds the file's unit too, and copies the size it has in the world
            away, within = [], [("const", Matrix.Scale(1.0 / self._g_scale(), 4))]
        for index, (source, weight) in enumerate(zip(record.source_ids(), weights)):
            over = ptk.RigGraph.parent_of(source)
            spaces.append({
                "space": [("world", source)], "under": self._counted(source, f"s{index}", fed) if over or away else [], "above": [("world", over), *away] if over else [],
                "within": within, "weight": weight,
            })  # fmt: skip
        turn = self._pointed.get(self._bone(node_id)) if owner != owner.id_data else None
        terms = [("size", tuple(start), spaces), ("const", self._g().inverted().transposed())]
        self._stand_told(record, stand, terms, None if turn is None else turn.inverted(), fed)

    def _size_over(self, node_id: str) -> Tuple[Any, Optional[str]]:
        """``(object, bone)`` of the size the own size of the node *node_id* is told over: of what it
        hangs in, or, at the top or set aside, of the file's unit, which a free armature holds."""
        above = None if self._sets_aside(node_id) else ptk.RigGraph.parent_of(node_id)
        if above:
            bone = self._bone(above) if self._own_object(above) is None and self._size_of(above) is None else None
            return bone or self._anchor(above)
        owner = self._landed(node_id)
        if owner != owner.id_data and owner.id_data.parent is None:
            return owner.id_data, None
        unit = self._helper(f"{self._rig.leaf(node_id)}.from", parent=None, kind=self.FRAME)
        unit.scale = [self._g_scale()] * 3
        self._unread.add(unit.name)
        return unit, None

    def _turn_apart(self, record: Any, stand: Any, within: Any, weights: Sequence[Any], held: Sequence[Tuple[Any, Any]]) -> Any:
        """Have each angle of the node the blend *record* turns be so much of the one *stand*
        holds and its own, all of it or the rest: how Maya's animation layers add to a
        constraint, and its mix of one with keys goes angle by angle, each by a share of its own. No
        influence says that, a slerp: one Transformation gives the three, a driver each.

        Which angles spell a turn counts here: Maya's (``MaEval._turned``). The node's own are
        read off its own channels: a variable of its own object is no loop to Blender. The numbers
        of a bone's, where no turn tells them (:meth:`_tells_own`), are one to what is on that bone:
        the three are worked out on a stand it copies.

        Parameters:
            within: What both are read in (:meth:`_counted_from`).
            weights: Those of its targets, each a number or a plug.
            held: How a driver reads how much of the stand's (:meth:`_shares_held`)."""
        node_id, adds = record.target["id"], record.params.get("blend_adds") is not None
        ends, shares = self._turn_ends(node_id), dict(zip("xyz", ptk.RigGraph.taken(record.params, "rotate")))
        owner = self._landed(node_id)
        mode, bone = owner.rotation_mode, "" if owner == owner.id_data else owner.name
        if len(mode) != 3:
            raise ptk.RigRefusal(f"{node_id}: its turn is no three angles to add to")
        left = [index for index, (letter, _factor) in ends.items() if shares[letter] is None]
        if not adds and all(share in (None, 1.0) for share in shares.values()):  # its own others play nothing, and which set tells those left is not theirs to say
            self._turn_none(node_id, left)
            told = self._tells_own(owner, node_id, True, left)
        else:
            told = self._tells_own(owner, node_id, adds)
        near = self._angles_near(record, stand, within, mode, ends, weights)
        space = {"owner_space": "LOCAL"} if bone else {"owner_space": "CUSTOM", "space_object": within} if within is not None else {}
        kept = self._kept.setdefault(self._current or "", [])

        def mixed(fc: Any, index: int) -> str:
            """The angle about the axis *index*, whole turns and all, as the driver *fc* reads it."""
            share = shares[ends[index][0]]
            if share is None:
                return self._own_angle(fc, node_id, index)
            much = self._much(fc, share, held)
            angle = self._angle_told(fc, stand, "LOCAL_SPACE" if stand.parent is not None else "WORLD_SPACE", mode, "XYZ"[index], ends, near, record)
            if not much and not adds:
                return angle
            text = self._own_angle(fc, node_id, index)
            if not much:
                return f"{angle}+{text}"
            return f"{angle}*{much}+{text if adds else f'{text}*(1-{much})'}"

        con = self._turn_by(node_id, stand, space, mixed, told)
        kept.extend((owner.id_data, f"{owner.path_from_id()}.rotation_euler" if bone else "rotation_euler", index) for index in left)
        self._mixed_angles[node_id] = stand, mixed
        return con

    def _turn_by(self, node_id: str, stand: Any, space: Mapping[str, Any], said: Callable[[Any, int], str], told: bool) -> Any:
        """A constraint that replaces the turn of the node *node_id*, in *space*, by three angles, a
        driver each: what *said* tells that driver to give for the axis, whole turns and all, over
        what the node's size mirrors (``RigUtils.angles_over_mirror``). They are given by one
        Transformation that reads *stand*, on the node where *told*, else on a helper the
        node copies: what reads a bone's own numbers is a loop on that bone (:meth:`_tells_own`)."""
        owner = self._landed(node_id)
        mode, turns = owner.rotation_mode, node_id if told else self._helper(f"{self._rig.leaf(node_id)}.sum", kind=self.MIX)
        con = self._constrain_to(turns, "TRANSFORM", stand, mix_mode_rot="REPLACE", **{**IkFold.TURN, "to_euler_order": mode}, **(space if told else {}))
        for index, (times, half) in enumerate(RigUtils.angles_over_mirror(owner, mode)):
            fc = RigUtils._driver_add(con, f"to_min_{'xyz'[index]}_rot")
            self._drivers.append(con.id_data)
            self._track("driver", con.id_data, fc)
            text = said(fc, index)
            text = text if times > 0.0 else f"-({text})"
            self._express(fc, f"fmod({text}+{1002 if half else 1001}*pi,2*pi)-pi")  # what it gives holds a half turn either way
        return con if told else self._constrain_to(node_id, "COPY_ROTATION", turns, target_space="WORLD", **space)

    @staticmethod
    def _shares(record: Any, family: str) -> List[Any]:
        """How much of each axis of *family* the node of *record* takes (``RigGraph.taken``): none
        where the record does not give that."""
        return ptk.RigGraph.taken(record.params, family) if family in (record.target.get("channels") or ("translate", "rotate")) else [None] * 3

    def _one_share(self, record: Any, family: str) -> Any:
        """The share of every axis of *family* its node takes no whole of (:meth:`_shares`), or, where its
        own is added to that, of all three, which one influence says: ``None`` where none does."""
        adds = record.params.get("blend_adds") is not None
        parts = [share for share in self._shares(record, family) if adds or share not in (None, 1.0)] or [1.0]
        return parts[0] if all(share == parts[0] for share in parts) else None

    def _place_past(self, record: Any) -> bool:
        """Whether no influence says how much of a place the blend *record* has its node take, which its
        own is mixed with or added to (:meth:`_place_apart`): several shares, one below none, or
        one above all of it."""
        given = "blend" in record.params and "translate" in (record.target.get("channels") or ("translate",))
        share = self._one_share(record, "translate") if given else 1.0
        return share is None or self._weighs_past(share)

    def _place_apart(self, record: Any, stand: Any, within: Any, held: Sequence[Tuple[Any, Any]]) -> Any:
        """Have the place of the node the blend *record* moves take so much of what *stand* holds, over
        its own or added to it, where that is no influence's (:meth:`_place_past`):
        one Transformation adds so much of that, or of how far it stands from its own, a driver an axis.
        Its own are read off its own channels, no loop to Blender (:meth:`_turn_apart`). Along an axis
        of *within* that is where one share says them all or each channel moves its node along one, else
        along the channels' own (:meth:`_channel_stand`).

        Parameters:
            within: What both are read in (:meth:`_counted_from`).
            held: How a driver reads how much (:meth:`_shares_held`)."""
        from mathutils import Matrix

        node_id, mixes = record.target["id"], record.params.get("blend_adds") is None
        owner, axes = self._landed(node_id), self._own_axes(node_id, within)
        kept, shares = self._kept.setdefault(self._current or "", []), {}
        for letter, share in zip("xyz", self._shares(record, "translate")):
            holder, path, index, _factor, _rest = self._channel_target(f"{node_id}.translate.{letter}")
            shares[index] = share
            if share is None:
                kept.append((holder, path, index))
        rows = [max(range(3), key=lambda index: abs(axes[row][index])) for row in range(3)]
        along, space = Matrix.Identity(3), within
        if any(share != shares[0] for share in shares.values()) and any(abs(axes[row][index]) < 1.0 - 1e-6 for row, index in enumerate(rows)):
            along, rows, space = axes, range(3), self._channel_stand(node_id, *self._hangs_from(owner), RigUtils.channel_axes(owner, "translate"))
        if within.constraints and (mixes or space != within):
            raise ptk.RigRefusal(f"{node_id}: a place taken axis by axis, told in two sizes")

        def told(fc: Any, index: int) -> str:
            text, bone = "", "" if owner == owner.id_data else owner.name
            read = [("place", along.col[index], stand, "LOCAL_SPACE", ""), ("own", -(axes.transposed() @ along.col[index]) if mixes else (), owner.id_data, "TRANSFORM_SPACE", bone)]
            for what, parts, holder, seen, part in read:
                for at, by in ((at, by) for at, by in enumerate(parts) if abs(by) > 1e-6):
                    name = f"{what}_{'xyz'[at]}"
                    RigUtils.add_transform_var(fc, name, holder, f"LOC_{'XYZ'[at]}", seen).targets[0].bone_target = part
                    text += f"{'-' if by < 0.0 else '+' if text else ''}{name if abs(by) > 1.0 - 1e-6 else f'{abs(by)!r}*{name}'}"
            much = self._much(fc, shares[rows[index]], held)
            return f"({text})*{much}" if much else text

        spaces = {"owner_space": "CUSTOM", "target_space": "CUSTOM", "space_object": space}
        return self._place_by(node_id, stand, spaces, {row: functools.partial(told, index=row) for row, index in enumerate(rows) if shares[index] is not None})

    @staticmethod
    def _hangs_from(owner: Any) -> Tuple[Any, str]:
        """``(object, bone)`` of what *owner*, an object or a pose bone, hangs on (``RigUtils.hangs_on``):
        its armature where a bone has none over it."""
        return RigUtils.hangs_on(owner) if owner == owner.id_data else (owner.id_data, owner.parent.name if owner.parent else "")

    def _own_axes(self, node_id: str, within: Any) -> Any:
        """The directions the translate channels of the node *node_id* move it along
        (``RigUtils.channel_axes``), as *within* counts: the columns of a 3 x 3."""
        from mathutils import Matrix

        owner = self._landed(node_id)
        above, bone = self._hangs_from(owner)
        hangs = Matrix.Identity(3) if above is None else self._world(above, bone or None).to_3x3()
        return (self._world(within).to_3x3().inverted_safe() @ hangs @ RigUtils.channel_axes(owner, "translate")).normalized()

    def _place_by(self, node_id: str, stand: Any, space: Mapping[str, Any], said: Mapping[int, Callable[[Any], str]]) -> Any:
        """A constraint that adds to the place of the node *node_id*, in *space*, along each axis of
        *said* what that tells its driver to give: :meth:`_turn_by`'s of a place."""
        con = self._constrain_to(node_id, "TRANSFORM", stand, **{**NodeTail.STAND, **space})
        for index, tell in said.items():
            fc = RigUtils._driver_add(con, f"to_min_{'xyz'[index]}")
            self._drivers.append(con.id_data)
            self._track("driver", con.id_data, fc)
            self._express(fc, tell(fc))
        return con

    def _turn_ends(self, node_id: str) -> Dict[int, Tuple[str, float]]:
        """``{axis: (letter, factor)}``: which rotate of the node *node_id* the angle about each
        axis of what it landed as is, and by what."""
        ends = {}
        for letter in "xyz":
            _holder, _path, index, factor, _rest = self._channel_target(f"{node_id}.rotate.{letter}")
            ends[index] = letter, factor
        return ends

    def _angle_told(self, fc: Any, stand: Any, space: str, mode: str, axis: str, ends: Mapping[int, Tuple[str, float]], near: Optional[Mapping[int, Any]], record: Any = None) -> str:
        """The angle about *axis* of the turn *stand* holds in *space*, as the driver *fc* reads it
        in the order *mode* and Maya spells it: nearest *near* (:meth:`_angles_near`), or picked, a half
        turn as *record*, what turns it so, says, or, where there is none of it, with the middle one
        within a quarter turn."""
        for name, turns in zip("ijk", mode):
            RigUtils.add_transform_var(fc, name, stand, f"ROT_{turns}", space).targets[0].rotation_mode = mode
        if near:
            return self._angle_nearest(fc, mode, axis, ends, near)
        return self._angle_picked(mode, axis, ends, record, near is not None)

    @staticmethod
    def _angle_picked(mode: str, axis: str, ends: Mapping[int, Tuple[str, float]], record: Any = None, within: bool = False) -> str:
        """The angle about *axis* of three (``i``, ``j``, ``k``, in the order *mode*), as Maya
        picks them of the two sets that spell a turn (``ptk.RigExpr.turn_picked``), a half turn told as the
        *record* of what turns it so says; or the set whose middle one is *within* a quarter turn:
        by the angles of its own axes, each one of *ends* or that turned back."""
        turned = {name: ends["XYZ".index(letter)][1] < 0.0 for name, letter in zip("ijk", mode)}
        name, order = "ijk"[mode.index(axis)], "".join(ends["XYZ".index(turns)][0] for turns in mode)  # the node's own
        words = (ptk.RigExpr.turn_within if within else ptk.RigExpr.turn_picked)(order, record.params.get("half_turns") if record is not None else None)
        text = words["ijk".index(name)]
        for one in (one for one, back in turned.items() if back):
            text = re.sub(rf"\b{one}\b", f"(-{one})", text)
        return f"-({text})" if turned[name] else f"({text})"

    def _angle_nearest(self, fc: Any, mode: str, axis: str, ends: Mapping[int, Tuple[str, float]], near: Mapping[int, Dict[str, Any]]) -> str:
        """The angle about *axis* of three (``i``, ``j``, ``k``, in the order *mode*) of the set
        that stands nearest *near*, a source by axis (:meth:`_angles_near`), each bound to the
        driver *fc* (``ptk.RigExpr.TURN_NEAREST``), by which of *ends* its own axes are."""
        text = ptk.RigExpr.TURN_NEAREST[mode.index(axis)]
        if ends["XYZ".index(axis)][1] < 0.0:
            text = text.replace("1e-5", "(-1e-5)")
        for name, letter in zip("lmn", mode):
            read = self._read_near(fc, name, near["XYZ".index(letter)])
            text = text if read == name else re.sub(rf"\b{name}\b", read, text)
        return f"({text})"

    def _read_as(self, fc: Any, expr: str, sources: Sequence[Dict[str, Any]]) -> str:
        """*expr* over *sources* (:meth:`_inlined`), each bound to the driver *fc*, as that says it."""
        expr, sources = self._timed(fc.id_data, fc.data_path, fc.array_index, expr, sources)
        expr, sources, _curve = self._keys_apart(fc.id_data, expr, sources, False)
        wrap: Dict[str, str] = {}
        for source in sources:
            wrap.update(self._bind_var(fc, source["role"], source))
        said = ptk.RigExpr.to_python(ptk.RigExpr.reduce(expr), wrap)
        return said if said.isidentifier() else f"({said})"

    def _read_near(self, fc: Any, name: str, near: Tuple[Any, Any]) -> str:
        """The variable *name* of the driver *fc* bound to one of :meth:`_angles_near`, as it reads."""
        source, factor, *back = near
        if not isinstance(source, dict):  # an angle a stand of the build's holds
            RigUtils.add_prop_var(fc, name, source, factor)
            return name if back in ([], [1.0]) else f"(-{name})"
        _role, scale, _rest = ptk.RigExpr.affine(self._bind_var(fc, name, source).get(name, "{}").format(name))
        return name if scale * factor > 0.0 else f"(-{name})"

    def _rest_angles(self, record: Any, ends: Mapping[int, Tuple[str, float]]) -> List[float]:
        """The angles what *record* turns rests at (its rest's ``angles``), as its node's own
        channels hold them: by the axes *ends* tells (:meth:`_turn_ends`)."""
        angles = record.params["rest"]["angles"]
        return [factor * angles["xyz".index(letter)] * self._angle_scale() for _index, (letter, factor) in sorted(ends.items())]

    def _angles_near(self, record: Any, stand: Any, within: Any, mode: str, ends: Mapping[int, Tuple[str, float]], weights: Sequence[Any]) -> Optional[Dict[int, Tuple[Any, Any]]]:
        """``{axis: (source, factor)}``: the angles Maya spells the turn *record* gives
        nearest to (``MaEval._turned``), by the axes of what it turns, turned in the order *mode*:
        those of its one target, or ``None`` where it picks them by themselves: of an aim, of
        several targets, one that turns in another order, or an orient constraint that skips an axis;
        none of any for a follicle's, whose middle one is within a quarter turn (measured, 300 of 300).
        With an orient constraint's offset, or that of what rides a mesh, they are those of the turn without it, spelled so, and the offset's added; where its weights let go
        of its node, those that leaves. Those are worked out beside *stand* (:meth:`_angles_worked`),
        for what is read off it is part of the math."""
        rides, alone = record.op == "rivet", record.op != "blend"
        if rides and record.params["kind"] == "follicle":
            return {}
        if alone and not rides and "angles" not in (record.params.get("rest") or {}):  # its rest is spelled as it picks them
            return None
        (source, *others), params = record.sources, record.params
        picks = alone or others or params.get("compose") != "matrix" and (params.get("skip") or {}).get("rotate")
        near = None if picks or self._order_of(source["id"]) != self._order_of(record.target["id"]) else self._angles_of(source["id"], ends, stand)
        held = ((params if rides else source).get("offset") or {}).get("rotate") if params.get("compose") != "matrix" else None
        held = self._told_in(held, mode, ends, self._less(record.target["id"], bones=False)) if held and any(held) else None
        held = None if held is None or self._none(held.to_matrix().to_4x4()) else held
        rest, stated = None, params.get("rest") or {}  # what its node holds of its own is the rest, else
        weighs = self._inlined("+".join(f"w{at}" if isinstance(weight, dict) else repr(float(weight)) for at, weight in enumerate(weights)), [dict(weight, role=f"w{at}") for at, weight in enumerate(weights) if isinstance(weight, dict)])
        off, node = self._may_let_go(record.target["id"], weights) or rides and (held is not None or "angles" in stated), self._landed(record.target["id"])
        if off and (rides or "rest" in params):
            rest = list(self._told_in(stated.get("rotate") or (0.0, 0.0, 0.0), mode, ends, self._less(record.target["id"], bones=False)))
            if "angles" in stated:
                rest = self._rest_angles(record, ends)
                if not rides:
                    stand[self.RESTS] = rest
        if held is None and not off:
            return near
        if held is not None or near is None:
            bare = self._helper(f"{stand.name.rpartition('.')[0]}.bare", parent=within, kind=self.MIX)
            bare.rotation_mode = mode
            self._constrain_to(bare, "COPY_ROTATION", stand)
            if rides and off:  # what it rides says itself whether it rests: by its weights, or off its map
                self._constrain_to(bare, "GEOMETRY_ATTRIBUTE", None, **{**RIVET.held(), "attribute_name": RIVET.RESTS, "data_type": "VECTOR", "owner_space": "LOCAL"}, mix_rot=False, mix_scl=False)
                self._rests_told.append((bare, record.id))
        if held is not None:
            self._turn_aimed(bare, held.to_matrix().inverted(), stand, None, 1.0)
        space = "LOCAL_SPACE" if within is not None else "WORLD_SPACE"
        drivers = self._angles_worked(stand, self.NEAREST)
        for index, (axis, fc) in enumerate(zip("xyz", drivers)):
            if held is None and near is not None:
                text = self._read_near(fc, "a", near[index])
            else:
                text = self._angle_told(fc, bare, space, mode, axis.upper(), ends, near, record)
                text = text if held is None else f"{text}+{held[index]!r}"
            if off:
                if rest is None:
                    RigUtils.add_prop_var(fc, "own", node.id_data, f"{'' if node == node.id_data else node.path_from_id() + '.'}rotation_euler[{index}]")
                if rides:
                    RigUtils.add_transform_var(fc, "rests", bare, "LOC_Z", "LOCAL_SPACE")
                stays = "rests<0.5" if rides else f"{self._read_as(fc, *weighs)}>0"
                text = f"({text} if {stays} else {'own' if rest is None else repr(rest[index])})"
            self._express(fc, text)
        return {fc.array_index: (fc.id_data, f"{fc.data_path}[{fc.array_index}]") for fc in drivers}

    def _turning(self, node_id: str, letter: str) -> List[Any]:
        """The constraints that set the rotate *letter* of the node *node_id*, which it holds none of its own of."""
        return [
            record
            for record in self._rig.records
            if record.shape == "transform" and node_id in record.target_ids() and "rotate" in (record.target.get("channels") or ())
            and letter not in ((record.params.get("skip") or {}).get("rotate") or ())
        ]  # fmt: skip

    def _angle_held(self, node_id: str, index: int, turned: Sequence[Any]) -> Tuple[Any, str]:
        """``(empty, path)`` of the number that holds the angle about the axis *index* of what
        the node *node_id* landed as, an object or a bone, as the constraints *turned* leave it, where its own channel
        holds what it was left at: Maya's rotate then. Told in what that hangs under, less
        what its own angles count from (its rest, its delta), and spelled as Maya spells what turns it
        (:meth:`_angles_near`), all three at once and for all who read them; mixed angle by angle
        (:meth:`_turn_apart`), or left its own by a constraint that skips them, as they are."""
        owner, (over, bone) = self._landed(node_id), self._hangs_on(node_id)
        leaf, mode, path = self._rig.leaf(node_id), owner.rotation_mode, f'["{self.ANGLES}"][{index}]'
        record = turned[0] if len(turned) == 1 and "blend" not in turned[0].params else None
        mixed = self._mixed_angles.get(node_id) if len(turned) == 1 else None
        mixed = mixed[1] if mixed is not None and self._held_elsewhere("object", mixed[0]) else None
        counts, stands = RigUtils.rest_under(owner), (owner.id_data, owner.name)
        if owner == owner.id_data:
            counts, stands = counts @ owner.delta_rotation_euler.to_matrix().to_4x4(), (self._whole(owner), None)
        first = len(self._created.get(self._current or "", ()))
        holder = self._again(self._held_angles.get(node_id))
        if holder is not None:
            return holder, path
        holder = self._helper(f"{leaf}.{self.ANGLES}", kind=self.PLACE)
        holder[self.OF] = NodeUtils.link_to(owner)
        signs = RigUtils.own_signs(owner)
        ends, near = self._turn_ends(node_id), None
        if mixed is None:
            stands = stands if self._none(signs) else (self._riding(*stands, signs), None)  # a mirror of its own is none of its turn
            beside = (self._root(), None) if over is None else (over, bone)
            if bone and self._sets_aside(node_id) and not self._sized_evenly(ptk.RigGraph.parent_of(node_id)):
                beside = (self._unsized(over, bone), None)  # it turns there at none of that size, which bends an angle told in it
            stand = self._stand_copying(f"{leaf}.angles", stands, beside if self._none(counts) else (self._riding(*beside, counts), None))
        if mixed is None and record is not None:
            weights = [source.get("weight", 1.0) for source in record.sources]
            off = self._may_let_go(node_id, weights)  # a weight that keys play is on, else, for which of its angles are meant
            weights = [
                weight if not ptk.RigGraph.is_keyed(weight) else {"plug": self._weight_plug(record, source, at)} if off else 1.0
                for at, (source, weight) in enumerate(zip(record.sources, weights))
            ]
            near = self._angles_near(record, stand, stand.parent, mode, ends, weights)
        for at, (axis, fc) in enumerate(zip("XYZ", self._angles_worked(holder, self.ANGLES))):
            self._express(fc, mixed(fc, at) if mixed is not None else self._angle_told(fc, stand, "LOCAL_SPACE", mode, axis, ends, near, record))
        made = [(edit.kind, edit.owner, edit.made) for edit in self._created.get(self._current or "", ())[first:]]
        self._held_angles[node_id] = [("object", None, holder), *(one for one in made if one[2] != holder)]
        return holder, path

    def _angles_worked(self, stand: Any, name: str) -> List[Any]:
        """The drivers of three angles a property called *name* holds for other drivers to read, each of which
        reads all three, so that written into those they are past what one takes: on *stand*, or, where more
        of that is driven, how much of a constraint say, on what it hangs in, else on one empty for all
        (:meth:`_unit`). Beside such a driver Blender may play a custom property a frame late
        (``upstream_patches.DRIVEN_APART``); one that reads the place of the object it is on it plays not at all."""
        place = stand
        if self._waits(stand):
            above = stand.parent  # what its node's own channels count from (:meth:`_counted_from`); a file's root is a person's
            ours = above is not None and above.get("rig_graph") == self.FRAME and not RigRoot.is_root(above)
            place = above if ours and not self._waits(above) else self._unit()
        name = next(said for said in itertools.chain([name], (f"{name}.{at}" for at in itertools.count(1))) if said not in place)
        self._ensure_prop(place, name, [0.0] * 3)
        out = []
        for index in range(3):
            fc = RigUtils._driver_add(place, f'["{name}"]', index)
            self._drivers.append(place)
            out.append(self._track("driver", place, fc))
        return out

    @staticmethod
    def _waits(obj: Any) -> bool:
        """Whether something of the object *obj* is driven that Blender waits for its held values with, which
        may put back what a driver just gave a custom property of it."""
        anim = obj.animation_data
        return anim is not None and any(CoreUtils._evaluations(fc.data_path) == 1 for fc in anim.drivers)

    def _order_of(self, node_id: str) -> str:
        """The rotates of the node *node_id* in the order it turns by them; ``""`` where it turns by none."""
        held = self._landed(node_id)
        if held is None or len(held.rotation_mode) != 3:
            return ""
        ends = self._turn_ends(node_id)
        return "".join(ends["XYZ".index(axis)][0] for axis in held.rotation_mode)

    def _angles_of(self, node_id: str, ends: Mapping[int, Tuple[str, float]], stand: Any) -> Dict[int, Tuple[Any, Any]]:
        """``{axis: (source, factor)}``: the angles of the node *node_id* as Maya spells them, by the
        axes that hold each of *ends*: its channels, or where a constraint turns it, those of that
        turn as Maya spells it (:meth:`_angles_near`), worked out on *stand*."""
        out = {index: ({"plug": f"{node_id}.rotate.{letter}"}, factor) for index, (letter, factor) in ends.items()}
        turned = [record for record in self._rig.records if record.shape == "transform" and node_id in record.target_ids() and "rotate" in (record.target.get("channels") or ())]
        obj = self._own_object(node_id)
        if self._whole(obj) != obj:  # its own channels turn nothing: read as any driver reads them (:meth:`_angle_held`)
            return out
        if len(turned) != 1 or turned[0].op != "blend" or "blend" in turned[0].params:
            return out
        (source, *others), params, own = turned[0].sources, turned[0].params, self._turn_ends(node_id)
        apart = params.get("compose") != "matrix"
        if source.get("weight", 1.0) != 1.0 or apart and any((source.get("offset") or {}).get("rotate") or ()):
            return out
        held, name = self._landed(node_id), f"{self.NEAREST}.{self._rig.leaf(node_id)}"
        picks = others or apart and (params.get("skip") or {}).get("rotate") or self._order_of(source["id"]) != self._order_of(node_id)
        near, mode = None if picks else self._angles_of(source["id"], own, stand), held.rotation_mode
        drivers = self._angles_worked(stand, name)
        for axis, fc in zip("XYZ", drivers):
            text = self._angle_picked(mode, axis, own, turned[0]) if near is None else self._angle_nearest(fc, mode, axis, own, near)
            read = {name: self._own_angle(fc, node_id, "XYZ".index(axis), True) for name, axis in zip("ijk", mode)}
            self._express(fc, re.sub(r"\b[ijk]\b", lambda said: read[said[0]], text))
        at = {letter: (index, factor) for index, (letter, factor) in own.items()}
        return {index: (drivers[0].id_data, f"{drivers[0].data_path}[{at[letter][0]}]", at[letter][1] * factor) for index, (letter, factor) in ends.items()}

    def _told_in(self, angles: Sequence[float], mode: str, ends: Mapping[int, Tuple[str, float]], less: Any = None) -> Any:
        """The turn the graph tells by its *angles* (XYZ) of a node, by those about the axes of
        what it landed as, which turns in the order *mode* and holds each of *ends*. *less*: what
        that object ends turned by past those (:meth:`_less`)."""
        from mathutils import Euler

        order = "".join(ends["XYZ".index(axis)][0] for axis in mode).upper()
        told = Euler([angle * self._angle_scale() for angle in angles], "XYZ")
        told = told if order == "XYZ" and less is None else (told.to_matrix() if less is None else told.to_matrix() @ less.to_3x3()).to_euler(order)
        return Euler([factor * told["xyz".index(letter)] for _index, (letter, factor) in sorted(ends.items())], mode)

    def _tells_own(self, owner: Any, node_id: str, around: bool, alone: Sequence[int] = (0, 1, 2)) -> bool:
        """Have what reads the own angles of the node *node_id*, landed as *owner*, one by one
        (:meth:`_own_angle`) read those it has; whether what is on that node may. A variable tells
        them off the turn they give: of the two sets that spell one Blender takes that which adds
        up to less, or, of a node that stands up by a turn or is mirrored, the one whose middle angle
        is within a quarter turn; and with that angle at one, where two axes are the same, the other
        two are one number (:attr:`LOCKED`). Those it does not tell, at a key or on a whole frame
        between, or that something drives (:meth:`_angles_driven`), are read as the numbers they are (:attr:`_own_angles`), which on the node itself is
        a loop to Blender: an object's off an empty that plays its keys and its drivers, a bone's off its own
        channels, by anything but that bone. *around*: a whole turn more says the same; *alone*: the
        axes it holds any angle about.

        Raises:
            RigRefusal: They are an object's, played through tracks, which no empty can play."""
        if self._alive(self._own_angles.get(node_id, (None, ""))[0]) is None and self._tells_turn(owner, node_id, around, alone):
            return True
        if owner != owner.id_data:
            self._own_angles[node_id] = owner.id_data, f"{owner.path_from_id()}.rotation_euler"
            return False
        self._own_angles[node_id] = self._play_own(node_id, owner, "rotation_euler"), "rotation_euler"
        return True

    @staticmethod
    def _layered(owner: Any) -> bool:
        """Whether tracks play what *owner* is of: what they add up to is on no one curve."""
        anim = owner.id_data.animation_data
        return any(len(track.strips) for track in (anim.nla_tracks if anim is not None else ()))

    def _tells_turn(self, owner: Any, node_id: str, around: bool, alone: Sequence[int] = (0, 1, 2)) -> bool:
        """Whether a variable tells the own angles of the node *node_id*, landed as *owner*, off the turn
        they give (:meth:`_tells_own`)."""
        path = "rotation_euler" if owner == owner.id_data else f"{owner.path_from_id()}.rotation_euler"
        curves = {fc.array_index: fc for fc in Fcurves.get_fcurves([owner.id_data]) if fc.data_path == path and not fc.mute}
        times = sorted({key.co[0] for fc in curves.values() for key in fc.keyframe_points}) or [0.0]
        apart = owner == owner.id_data and not self._none(owner.delta_rotation_euler.to_matrix().to_4x4()) or not self._none(RigUtils.own_signs(owner))
        middle = "XYZ".index(owner.rotation_mode[1])

        def tells(time: float, lock: float = 0.0) -> bool:
            told = [0.0 if index not in alone else curves[index].evaluate(time) if index in curves else owner.rotation_euler[index] for index in range(3)]
            if not abs(math.cos(told[middle])) >= lock:
                return False
            if apart:
                return abs(told[middle]) < math.pi / 2 and (around or max(map(abs, told)) < math.pi)
            return sum(abs(math.remainder(angle, 2 * math.pi)) for angle in told) < 1.5 * math.pi

        layered = bool(curves) and self._layered(owner)
        frames = () if layered else map(float, range(math.ceil(times[0]), math.floor(times[-1]) + 1))
        return not self._angles_driven(node_id, alone) and all(tells(time, 0.0 if layered else self.LOCKED) for time in {*times, *frames})

    #: How near a quarter turn the middle one of three angles is where Blender reads the other two
    #: off their turn as one: by its cosine (sixteen times what single precision tells apart).
    LOCKED = 2e-6

    def _angles_driven(self, node_id: str, alone: Collection[int]) -> bool:
        """Whether a record drives an angle the node *node_id* holds of its own about one of the axes
        *alone*: Blender works out what reads that on the node itself before the driver, by where it last
        stood (measured), and says nothing."""
        letters = {letter for index, (letter, _factor) in self._turn_ends(node_id).items() if index in alone}
        channels = (self._split(str(record.target)) for record in self._rig.records if record.shape == "channel" and record.params.get("blend_adds") is None)
        return any(held == node_id and channel.partition(".")[0] == "rotate" and channel[-1:] in letters for held, channel in channels)

    def _play_own(self, node_id: str, owner: Any, path: str) -> Any:
        """The empty that holds the own channels *path* of *owner*, the node *node_id*, held by each record that
        reads them: an object's by playing its keys and its drivers, a bone's, whose keys no empty can
        play, by its drivers alone (:meth:`_drive_own`).

        Raises:
            RigRefusal: They are an object's, played through tracks, which no empty can play."""
        obj, bone = owner.id_data, "" if owner == owner.id_data else owner.name
        if not bone and self._layered(obj) and any(fc.data_path == path for fc in Fcurves.get_fcurves([obj])):
            raise ptk.RigRefusal(f"{node_id}: tracks play its own {path}, which no empty can")
        self._own_paths.setdefault(node_id, set()).add(path)
        stand = self._alive(self._own_stands.get(node_id))
        if stand is not None:
            return self._share(stand)
        stand = self._own_stands[node_id] = self._helper(f"{bone or obj.name}.own", kind=self.HEAD)
        stand[self.OF], stand[self.BONE] = obj, bone
        stand.rotation_mode = owner.rotation_mode
        for own in ("location", "rotation_euler", "scale"):
            setattr(stand, own, getattr(owner, own))
        if not bone:
            self._play_as(stand, obj)
        return stand

    def _drive_own(self) -> None:
        """Have each empty that plays a node's own channels (:meth:`_play_own`) hold the drivers those have by now."""
        for owner, stand, paths in self._own_played():
            stem = "" if owner == owner.id_data else f"{owner.path_from_id()}."
            for fc in [fc for fc in (stand.animation_data.drivers if stand.animation_data else ()) if fc.data_path in paths]:
                stand.animation_data.drivers.remove(fc)
            for fc in [fc for fc in (owner.id_data.animation_data.drivers if owner.id_data.animation_data else ()) if fc.data_path in {f"{stem}{path}" for path in paths}]:
                held = stand.animation_data_create().drivers.from_existing(src_driver=fc)
                held.data_path = fc.data_path[len(stem) :]

    def _own_played(self) -> List[Tuple[Any, Any, Set[str]]]:
        """``[(the object or the pose bone, the empty that plays its own channels, the paths of those it is read
        for)]`` of each that :meth:`_play_own` made that is left."""
        held = ((self._landed(node_id), self._alive(stand), self._own_paths[node_id]) for node_id, stand in self._own_stands.items())
        return [each for each in held if None not in each[:2]]

    def _tell_rests(self) -> None:
        """Have each empty that says whether what rides a mesh rests (:meth:`_angles_near`) read that
        off what places it by now: what reads its turn may be built before the ride is. One with
        none to read says it rides."""
        for bare, record_id in self._rests_told:
            for con in bare.constraints if self._alive(bare) is not None else ():
                if con.type == "GEOMETRY_ATTRIBUTE":
                    con.target = self._alive(self._hosts.get(record_id))

    def _own_angle(self, fc: Any, node_id: str, index: int, stood: bool = False) -> str:
        """What the driver *fc* reads the own angle of the node *node_id* about the axis *index*
        by: a variable of its own channels, spelled as they are, nothing that moves it after.
        They hold the turn a root stands up by too (its delta), and each axis its size mirrors is
        turned over in them: where either is, each angle is told by the parts of the matrix that
        spell it, each a part of the one that is read. Those no turn tells are read as numbers, off
        what holds them (:meth:`_tells_own`). *stood*: the turn of it as its constraints
        leave it is read."""
        from mathutils import Matrix

        holder, path = (None, "") if stood else self._own_angles.get(node_id, (None, ""))
        if self._alive(holder) is not None:
            RigUtils.add_prop_var(fc, "own", holder, f"{path}[{index}]")
            return "own"
        owner = self._landed(node_id)
        obj, mode = owner.id_data, owner.rotation_mode

        def read(name: str, axis: str, order: str) -> str:
            if name not in fc.driver.variables:
                space = self._own_space(owner, fc, name) if stood else "TRANSFORM_SPACE"
                slot = RigUtils.add_transform_var(fc, name, obj, f"ROT_{axis}", space).targets[0]
                slot.bone_target, slot.rotation_mode = "" if owner == obj else owner.name, order
            return name

        delta = Matrix.Identity(3) if owner != obj else owner.delta_rotation_euler.to_matrix()
        signs = [RigUtils.own_signs(owner)[at][at] for at in range(3)]
        if self._none(delta.to_4x4()) and min(signs) > 0.0:
            return read(f"own_{'xyz'[index]}" if stood else "own", "XYZ"[index], "AUTO")
        lies = [max(range(3), key=lambda one: abs(delta[one][row])) for row in range(3)]  # the row of what is read that each of its own is
        if any(abs(abs(delta[at][row]) - 1.0) > 1e-6 for row, at in enumerate(lies)):
            raise ptk.RigRefusal(f"{node_id}: it stands up by no quarter turn")
        first, middle, last = ("XYZ".index(letter) for letter in mode)
        ends = lies[last] if index == first or lies[last] != first else last
        starts = first if ends != first else middle
        order = "".join("XYZ"[at] for at in (starts, 3 - starts - ends, ends))
        turns, reads = (1.0 if one in "XYZXY" else -1.0 for one in (mode, order))  # an order that runs on, or back
        p, q, r = "pqr" if starts == first else "uvw"

        def part(row: int, col: int, over: float = 1.0) -> str:
            """The part of its own turn's matrix at *row* and *col*, times *over*."""
            at, over = lies[row], over * delta[lies[row]][row] * signs[col]
            if at == col:
                text = f"cos({read(q, order[1], order)})*cos({read(p if at == ends else r, order[0 if at == ends else 2], order)})"
            elif at == ends and col == starts:
                over, text = -over * reads, f"sin({read(q, order[1], order)})"
            else:
                over, text = over * reads, f"cos({read(q, order[1], order)})*sin({read(p if at == ends else r, order[0 if at == ends else 2], order)})"
            return text if over > 0.0 else f"-{text}"

        if index == middle:
            return f"asin({part(last, first, -turns)})"
        if index == first:
            return f"atan2({part(last, middle, turns)},{part(last, last)})"
        return f"atan2({part(middle, first, turns)},{part(first, first)})"

    def _stated_frame(self, offset: Mapping[str, Any]) -> Any:
        """The frame an ``offset`` states (``translate``, ``rotate``, and what is said beside them), in
        what it is told from."""
        from mathutils import Matrix

        place = Matrix.Translation([float(v) for v in offset.get("translate") or (0.0, 0.0, 0.0)])
        return self._turn_stated(offset, "axes") @ place @ self._turn_stated(offset, "rotate") @ self._turn_stated(offset, "past")

    def _turn_stated(self, offset: Mapping[str, Any], word: str) -> Any:
        """The turn an ``offset`` states by *word* (``rotate``, ``axes``, ``past``), which none plays."""
        from mathutils import Matrix

        angles = [float(v) * self._angle_scale() for v in offset.get(word) or (0.0, 0.0, 0.0)]
        rows = ptk.MaMatrix.rotation(angles, ptk.MaMatrix.ORDERS.index(offset.get("order") or "xyz") if word == "rotate" else 0)
        return Matrix([rows[at : at + 4] for at in range(0, 16, 4)]).transposed()

    def _stated_frames(self, record: Any, channels: Collection[str]) -> Optional[List[Any]]:
        """The frame each space of the blend *record* holds its driven at now, by the
        ``offset`` each states, never by where the driven stands: that is the mean of
        several spaces, a place of its own where it takes one in part, and off by what the
        scene's own numbers round away where one holds it whole, which a trip after a trip
        adds up. The size a space was bound at stands the place held in it and no more (one
        apart along the parent's axes is in no space's size): the driven takes none. ``None`` where a space states none or holds a size: those are
        measured."""
        from mathutils import Matrix

        offsets = [source.get("offset") for source in record.sources]
        if not set(channels) <= {"translate", "rotate"} or not all(isinstance(offset, dict) for offset in offsets):
            return None
        above = None
        if record.params.get("compose") != "matrix" and "translate" in channels:  # a place apart along the parent's axes
            parent = ptk.RigGraph.parent_of(record.target["id"])
            try:
                above = ((self._world_matrix(parent) if parent else self._g()) @ self._still(record.target["id"])).to_3x3()
            except ptk.RigRefusal:
                return None
        frames = []
        for source, offset in zip(record.sources, offsets):
            frame, held = self._world_matrix(source["id"]), self._stated_frame(offset)  # each frame holds the source's unit
            size = self._size_read(source["id"])
            if size is not None:
                frame = frame @ size.inverted()
                if above is None:
                    held = Matrix.Translation(size @ held.translation) @ held.to_3x3().to_4x4()
            if above is None:
                frames.append(frame @ held)
            else:
                frames.append(Matrix.Translation(above @ held.translation) @ frame @ held.to_3x3().to_4x4())
        return frames

    def _size_read(self, node_id: str) -> Any:
        """What of the frame the source *node_id* stands at (:meth:`_world_matrix`) is no part of
        the turn a constraint of Maya's takes of it: the size it was bound at (:meth:`_size_of`)
        and what its own size mirrors now. ``None`` for none."""
        size, held = self._size_of(node_id), None if node_id in self._derived else self._landed(node_id)
        if held is None or min(held.scale) >= 0.0:
            return size
        signs, turn = RigUtils.own_signs(held), self._pointed.get(self._bone(node_id)) if getattr(held, "bone", None) is not None else None
        signs = signs if turn is None else turn.inverted() @ signs @ turn
        return signs if size is None else size @ signs

    def _turn_read(self, node_id: str) -> Any:
        """The frame the source *node_id* stands at, less :meth:`_size_read`."""
        frame, size = self._world_matrix(node_id), self._size_read(node_id)
        return frame if size is None else frame @ size.inverted()

    def _turn_given(self, node_id: str, turn: Any, apart: bool = False) -> Any:
        """*turn*, what takes the frame a constraint gives the node *node_id* to that of what it
        landed as (``None``: nothing), for one that gives no size: with none of the axes its
        bound size mirrors, which its bone is not, and those its own size does now, which a
        copied turn leaves it, but one taken angle by angle (*apart*, :meth:`_turn_by`) does not."""
        size, signs = self._size_of(node_id), None if apart else self._turn_mirrored(node_id)
        if size is not None:
            turn = self._signs([size[at][at] for at in range(3)]) @ turn
        return turn if signs is None else signs if turn is None else turn @ signs

    def _turn_mirrored(self, node_id: str) -> Any:
        """Along which axes its own size mirrors what the node *node_id* landed as
        (``RigUtils.own_signs``), which no turn given it is told by; ``None`` along none."""
        held = self._landed(node_id)
        return None if held is None or min(held.scale) >= 0.0 else RigUtils.own_signs(held)

    def _build_stack(self, record: Any, params: Dict[str, Any]) -> None:
        """Blender's own constraints again (:meth:`_restored`), in the order they are solved: a limit
        among them holds what those before it make, and stays there (:attr:`_in_turn`)."""
        made = [self._restored(record, held) for held in params["constraints"]]
        owners = {HeldPart.found(edit.owner) for edit in self._created.get(self._current or "", ()) if edit.made in made}
        ends = [getattr(con, "targets", None) or [con] for con in made]
        read = [(one.target, getattr(one, "subtarget", "")) for held in ends for one in held if getattr(one, "target", None) is not None]
        for owner in {**dict.fromkeys(owners), **dict.fromkeys(obj.pose.bones[name] if obj.pose is not None and name in obj.pose.bones else obj for obj, name in read)}:
            for held in RigUtils.over(owner):  # they solve otherwise by the least size there is than by none
                RigUtils.flatten(held, self._carried(held, "scale.x")[1] if held == held.id_data else 1.0)
        for con in made:
            among = RigUtils.constraints_beside(con)
            among.move(among.find(con.name), len(among) - 1)
        for owner in owners:
            self._in_turn[owner] = {con.name for con in made if owner.constraints.get(con.name) == con}
            RigUtils.limits_last(owner, self._in_turn[owner])

    def _build_idle(self, record: Any, params: Dict[str, Any]) -> None:
        """Blender's own constraints that move nothing, each again as it was
        (:meth:`_restored`), switched off where it was, at its place among all its owner has:
        what acts is built first (:attr:`_RANK`)."""
        for held in params["constraints"]:
            con = self._restored(record, held)
            among = RigUtils.constraints_beside(con)
            con.mute = bool(held.get("mute"))
            among.move(among.find(con.name), min(int(held.get("at", len(among))), len(among) - 1))

    def _restored(self, record: Any, held: Mapping[str, Any], owner: Optional[str] = None) -> Any:
        """The constraint *held* of ``params.constraints`` of *record*, on its target or the
        node *owner*, by its settings (:class:`StackProgram`), how strongly it acts keyed or
        driven as its source is, or as the record takes it (``params.blend``) where it names
        none. What it reads is the object or the bone itself, as it landed, or what turns for
        that object (:meth:`_whole`): its settings are said on Blender's axes, never the source's."""
        sources = {str(source.get("role")): source for source in record.sources}

        def anchor(role: Any) -> Tuple[Any, Optional[str]]:
            if not role:
                return None, None
            read = sources[role]["id"]
            obj = self._own_object(read)
            held = self._bone(read) if obj is None else (self._whole(obj), None)
            if held is None:
                raise ptk.RigRefusal(f"no imported object or bone for {read!r}")
            return held

        con = self._constrain_to(owner or record.target["id"], held["type"], None, name=str(held.get("name") or held["type"]))
        for word, (end, part) in StackProgram.ENDS.items():
            if held.get(word):
                obj, bone = anchor(held[word])
                setattr(con, end, obj)
                setattr(con, part, bone or (held.get("parts") or {}).get(word, ""))
        StackProgram.restore(con, held.get("settings") or {})  # after what it reads, which says the spaces it may
        for name, at, role in ptk.RigGraph.settings_said(held):
            self._put_setting(con, name, at, sources[role].get("weight", 0.0))
        if held.get("path"):
            self._follow_again(con, self._ways[sources[held["path"]]["id"]])
        for role, weight, *part in held.get("targets", ()):
            one = con.targets.new()
            one.target, name = anchor(role)
            one.subtarget, one.weight = name or "".join(part), float(weight)
        weight = sources[held["influence"]].get("weight", 1.0) if held.get("influence") else record.params.get("blend", 1.0)
        if not self._put_number(con.id_data, con.path_from_id("influence"), weight):
            con.influence = float(weight)
        return con

    def _put_setting(self, con: Any, name: str, at: Optional[int], said: Any) -> None:
        """Key, drive or set the number *name* of *con* (of a vector, the one at *at*) as a source
        *said* it, a length in meters; one this Blender has no such setting of is left."""
        if not hasattr(con, name):
            return
        by = 1.0 / StackProgram.metres(con, name)
        if self._put_number(con.id_data, con.path_from_id(name), said, by, index=at):
            return
        if at is None:
            setattr(con, name, type(getattr(con, name))(float(said) * by))
        else:
            getattr(con, name)[at] = float(said) * by

    def _shares_held(self, record: Any, shares: Iterable[Any]) -> List[Tuple[Any, Any]]:
        """``[(share, its plug)]`` of each of *shares*, how much of the blend *record* its node takes, for a
        driver to read (:meth:`_much`): the plug that sets it, or that of a property of the node, called as
        Maya calls it (``ptk.MaEval.MIXES``), or the constraint's own where its owner's channels are
        added to it, which holds the number, its keys with it. A second one is the constraint's own,
        numbered. None of all of it, which takes no reading."""
        params, node_id, out = record.params, record.target["id"], []
        adds = params.get("blend_adds") is not None  # what Maya's layers say, and no attribute of its
        plug = f"{node_id}.{self._own_name(record, self._ADDED if adds else self._TAKEN)}"
        first = plug if adds else self._share_plug(node_id, record.op, record.target.get("channels") or (), self._points_by(record))
        numbered = [params.get("blend", 1.0)]
        for share in (share for axes in (params.get("blend_axes") or {}).values() for share in axes.values()):
            numbered += [share] if share not in numbered and not ptk.RigGraph.is_plug(share) else []
        for share in shares:
            if share in (None, 1.0) or any(share == one for one, _plug in out):
                continue
            if ptk.RigGraph.is_plug(share):
                out.append((share, share))
                continue
            at = numbered.index(share)
            held = {"plug": f"{plug}{at + 1}" if at else first}
            out.append((share, held))
            holder, path, _index, _factor, _rest = self._channel_target(held["plug"])
            if ptk.RigGraph.is_keyed(share):
                self._key(holder, path, share)
            else:
                stem, _bracket, said = path[: -len('"]')].rpartition('["')
                (holder.path_resolve(stem) if stem else holder)[said] = float(share)
        return out

    def _much(self, fc: Any, share: Any, held: Sequence[Tuple[Any, Any]]) -> str:
        """What the driver *fc* reads *share* by, one of *held* (:meth:`_shares_held`); ``""`` for all of it."""
        plug = next((plug for one, plug in held if one == share), None)
        return "" if plug is None else self._read_as(fc, *self._inlined(self.SHARE, [dict(plug, role=self.SHARE)]))

    def _take(self, record: Any, cons: Sequence[Any], held: Sequence[Tuple[Any, Any]] = ()) -> None:
        """Have what *record* drives take *cons*, the constraints built of it, by the share it
        takes of each (:meth:`_one_share`) alone, over what it holds of its own, keys and all: their
        influence. One keyed in time is that influence's own keys where one constraint
        takes it, else what holds it drives each (:meth:`_shares_held`; *held*, those held by
        now). Turns Maya mixes angle by angle, of an aim, say so on
        the node (``<constraint>.rotInterpolation``): Blender's slerp is the same at none
        and at all of it."""
        params, apart = record.params, self._goes_apart(record)
        if params.get("blend") is None:
            return
        taken = []
        for con in cons:
            if con.type == "TRANSFORM" or apart and con.type == "COPY_ROTATION":
                continue  # its drivers say how much
            family = self._COPIED.get(con.type, "rotate" if record.op == "aim" else None)
            share = params["blend"] if family is None else self._one_share(record, family)
            if share is None:
                raise ptk.RigRefusal(f"{record.target['id']}: a turn mixed the shortest way, by more than one share")
            if self._weighs_past(share):
                raise ptk.RigRefusal(f"{record.target['id']}: less than none of a turn, or more than all, the shortest way")
            taken.append((con, share))
        keyed = [share for _con, share in taken if ptk.RigGraph.is_keyed(share) and not any(share == one for one, _plug in held)]
        held = [*held, *self._shares_held(record, [share for share in keyed if keyed.count(share) > 1 or record.id in self._led])]  # an empty plays its node's keys, not its own
        for con, share in taken:
            plug = share if ptk.RigGraph.is_plug(share) else next((plug for one, plug in held if one == share), None)
            if plug is not None:
                self._scalar_driver(con, "influence", None, "w0", [{"plug": plug["plug"], "role": "w0"}])
            elif ptk.RigGraph.is_keyed(share):
                self._key(con.id_data, con.path_from_id("influence"), share)
            else:
                con.influence = float(share)
        if params.get("blend_interp") == "euler" and params.get("blend_adds") is None and not apart:
            self._channel_target(f"{record.target['id']}.{self._own_name(record, self._TURNS)}")

    def _parent_held(self, node_id: str, ctypes: Sequence[str], source_id: str, frame: Any, held: Any = None) -> Any:
        """A parent constraint of the unparented object *node_id* to one space, as Blender's
        own CHILD_OF: the space's frame through an inverse that leaves the object at
        *frame* (with *held*, that frame in the space's own: said exactly, as :meth:`_ride`
        says one). It takes no size, as Maya's sizes nothing. Its own channels stay its own beneath
        it, Maya's rest, and a hand still moves it by them, as in Maya. The constraint, or
        ``None`` where it is not so: a bone; a space whose size moves, which holds
        the offset of Maya's constraint and none of a CHILD_OF that takes no size; and under
        a parent, whose motion a CHILD_OF composes a second time, or read in the owner's own
        space, whose size it leaves out (the 0.01 a file's centimeters land by, measured).
        Those keep the helper's copies."""
        from mathutils import Matrix

        owner = self._own_object(node_id)
        if (
            tuple(ctypes) != ("COPY_LOCATION", "COPY_ROTATION")
            or owner is None
            or owner.parent is not None
        ):
            return None
        joint = self._own_bone(source_id)  # itself: its axes are a turn held
        target, bone = joint or self._anchor(source_id)
        rides = target.pose.bones[bone] if bone is not None else target
        if self._size_moves(rides) or self._stands(rides).determinant() < 0.0:  # a turn read off a mirrored matrix is none
            return None

        def unsized(matrix: Any) -> Any:
            return Matrix.LocRotScale(*matrix.decompose()[:2], None)

        turned = self._pointed.get(joint) if joint else None
        if held is None:
            inner = unsized(self._stands(rides)).inverted() @ unsized(frame)
        else:
            held = self._handed(held, Matrix.Identity(4))
            inner = held if turned is None else turned @ held
        con = self._constrain_to(node_id, "CHILD_OF", target, bone, **{f"use_scale_{axis}": False for axis in "xyz"})
        ends = self._less(node_id)  # what it turns by past its own turn comes after
        con.inverse_matrix = inner @ unsized(self._world(owner) @ self._off_end(node_id) @ (Matrix.Identity(4) if ends is None else ends)).inverted()
        return con

    def _landed(self, node_id: str) -> Any:
        """The object, or the pose bone, the node *node_id* landed as; ``None`` for no such."""
        bone = self._own_bone(node_id)
        return self._own_object(node_id) if bone is None else bone[0].pose.bones[bone[1]]

    def _stands(self, node: Any) -> Any:
        """The world matrix of *node*, an object or a pose bone (:meth:`_world`)."""
        return self._world(node) if node == node.id_data else self._world(node.id_data) @ node.matrix

    def _sizes_told(self, records: Iterable[Any]) -> Dict[Tuple[str, str], List[Any]]:
        """``{(its object's name, its own): what sizes it}`` of each node one of *records*
        sizes: the nodes a constraint takes that size of, else itself."""
        out: Dict[Tuple[str, str], List[Any]] = {}
        for record in records:
            target = record.target
            sized = ptk.RigGraph.split_plug(target)[1].startswith("scale") if isinstance(target, str) else "scale" in ((target or {}).get("channels") or ())
            for node in map(self._landed, record.target_ids() if sized else ()):
                if node is not None:
                    of = [self._landed(source["id"]) for source in record.sources] if record.key == "transform/blend" else [node]
                    out.setdefault((node.id_data.name, node.name), []).extend(node if source is None else source for source in of)
        return out

    def _size_moves(self, node: Any, shears: bool = False, over: Sequence[Any] = ()) -> bool:
        """Whether the size *node* (an object, a pose bone) stands at may change in time: by
        what the scene holds, or a record says that is still to build (``RigUtils.size_moves``).
        *shears*: as may shear what turns under it, so by more than how far an IK stretches its
        bones, each the same along every axis (``bend.sizes``). *over*: what it hangs under, and
        so does what it is held against, whose size is no difference between the two."""
        def told(held: Any) -> Optional[List[Any]]:
            name = (held.id_data.name, held.name)
            stretched = self._stretched.get(name)
            sized = self._sized.get(name)
            return sized if stretched is None else (sized or []) if shears else [*(sized or ()), *stretched]

        return RigUtils.size_moves(node, told, tuple(over))

    def _copied_alike(self, record: Any) -> bool:
        """Whether *record* copies a place or a turn, its size with it, off nodes that landed pointed
        as its own is: each axis of theirs lies along that one of its, turned back or not."""
        if record.key != "transform/blend" or not {"rotate", "scale"} <= set(record.target.get("channels") or ()):
            return False
        from mathutils import Matrix

        frames = []
        for node_id in (record.target["id"], *(source["id"] for source in record.sources)):
            owner = self._own_object(node_id)
            frame = self._frame_in(owner if owner is not None else self._bone(node_id))
            frames.append(Matrix.Identity(4) if frame is None else frame)
        return all(self._none(frames[0].inverted_safe() @ frame) for frame in frames[1:])

    def _one_copy(self, record: Any) -> bool:
        """Whether one Copy Transforms a space says *record*, a whole place copied, or all but
        where it stands onto a bone joined to its parent, which keeps that: held
        apart by nothing, off nodes pointed alike (:meth:`_copied_alike`), and where Blender's
        stands its owner as Maya's two constraints do (``RigUtils.copies_as_maya``)."""
        said = record.params
        if said.get("maintain_offset", True) or said.get("skip") or len(record.sources) > 1 and said.get("interp") != "shortest":
            return False
        if "blend" in said and (said["blend"] != 1.0 or self._may_let_go(record.target["id"], [source.get("weight", 1.0) for source in record.sources])):
            return False  # taken in part, over what its owner holds of its own
        nodes = [self._landed(node_id) for node_id in (record.target["id"], *(source["id"] for source in record.sources))]
        if "translate" not in (record.target.get("channels") or ("translate",)) and not RigUtils.joined(nodes[0]):
            return False
        return None not in nodes and self._copied_alike(record) and RigUtils.copies_as_maya(nodes[0], nodes[1:], lambda node: self._size_moves(node, shears=True), self._stands)

    def _skip_axes(self, node_id: str, skip: Dict[str, Sequence[str]], cons: Sequence[Any]) -> None:
        """Leave each channel *skip* names (``{"translate": ["y"]}``: the driven's own, as
        the graph names them) to the node *node_id*, as a Maya constraint that skips an axis
        does: its copy constraints *cons* work in the space its channels move along (its
        parent's, or at the top the world, or what that hangs in later where they copy a helper
        already: :meth:`_root`), the axis each skipped channel moves along off, so that
        channel, keys and all, still moves it; those keys stay live
        (:meth:`_mute_target_keys`). Only the space's axes matter: what an axis copies is
        the same in any space with them. Where the channel moves along none of that space's, or
        turns about others than its own (a turn is copied axis by axis as an euler), the space
        is an empty's that rides there with the axes it takes (:meth:`_channel_stand`). A joint
        that sets its parent's uneven size aside turns in what is left of that
        (:meth:`_unsized`): one angle of a turn seen in the size is another."""
        owner = self._own_object(node_id)
        if owner is not None:
            space, bone = RigUtils.hangs_on(owner)
        else:
            armature, name = self._bone(node_id)
            owner = armature.pose.bones[name]
            space, bone = armature, owner.parent.name if owner.parent else ""
            if skip.get("rotate") and len(owner.rotation_mode) != 3:  # a quaternion holds no angle to leave alone
                self._turn_in_order(node_id, (armature, name))
        if space is None and any(self.is_helper(con.target) for con in cons if getattr(con, "target", None) is not None):
            space = self._root()
        mode = owner.rotation_mode
        kept = self._kept.setdefault(self._current or "", [])
        within = {}
        if bone and skip.get("rotate") and self._sets_aside(node_id) and not self._sized_evenly(ptk.RigGraph.parent_of(node_id)):
            within[self._COPIES["rotate"]] = self._unsized(space, bone), ""
        for family, letters in skip.items():
            axes = RigUtils.channel_axes(owner, family)
            along = RigUtils.channels_along(axes, family)
            left = [self._channel_target(f"{node_id}.{family}.{letter}")[:3] for letter in letters]
            if any(index not in along for _holder, _path, index in left):
                rides = within.get(self._COPIES.get(family), (space or self._root(), bone))
                within[self._COPIES.get(family)] = self._channel_stand(node_id, *rides, axes), ""
                along = {index: index for index in range(3)}
            for con in cons:
                if con.type == self._COPIES.get(family):
                    for _holder, _path, index in left:
                        setattr(con, f"use_{'xyz'[along[index]]}", False)
            kept.extend(left)
        for con in (con for con in cons if con.type in self._COPIES.values()):
            stand, held = within.get(con.type, (space, bone))
            if stand is not None:
                self._work_in(con, stand, held)
            if con.type == "COPY_ROTATION" and len(mode) == 3:  # an euler, copied axis by axis in its order
                con.euler_order = mode

    def _unsized(self, armature: Any, bone: str) -> Any:
        """An empty that rides the *bone* of *armature* by its place and turn, at no size of its
        there, a mirror it holds of its own with it: one for all that turn there. What the armature
        itself hangs in stays, a skew too (``MaMaking._skews``)."""
        key = (armature, bone, "unsized")
        rider = self._again(self._place_stands.get(key))
        if rider is None:
            rider = self._rider(armature, bone, RigUtils.own_signs(armature.pose.bones[bone]))  # a limit put on a mirror turns it by half
            one = {f"{end}_{axis}": 1.0 for end in ("min", "max") for axis in "xyz"}
            RigUtils._constraint(rider, "LIMIT_SCALE", None, owner_space="CUSTOM", space_object=armature, **one, **{f"use_{name}": True for name in one})
            self._place_stands[key] = [("object", None, rider)]
        return rider

    def _channel_stand(self, node_id: str, above: Any, bone: str, axes: Any) -> Any:
        """An empty that rides what the node *node_id* hangs under (*above*, or its *bone*), turned
        as *axes* there: a 3 x 3 whose columns its channels move along (``RigUtils.channel_axes``)."""
        stand = self._helper(f"{self._rig.leaf(node_id)}.axes", above, kind=self.FRAME)
        if bone:
            stand.parent_type, stand.parent_bone = "BONE", bone
        stand.matrix_basis = axes.to_4x4()
        return stand

    def _hand_moves(self, node_id: str, ctypes: Sequence[str]) -> bool:
        """Let a hand still move the object *node_id*, which one space holds whole by
        *ctypes*: what it drives follows, as in Maya, where a constrained control is
        moved by hand. A Blender constraint that replaces lets nothing through.

        The object's own place and turn go to none and are added to the space's, so it
        stands where the space puts it until a hand moves it, and rides the space from
        there. True where it is so; one an empty leads (:attr:`_led`) or turns for (:attr:`_borne`), a bone, and an object whose parent is
        unevenly sized (a turn read in its frame would lean) stay held outright.
        """
        from mathutils import Matrix

        owner = self._own_object(node_id)
        own = {"COPY_LOCATION", "COPY_ROTATION"}
        if owner is None or self._current in self._led or self._current in self._borne or not own.issuperset(ctypes):
            return False
        parent, bone = RigUtils.hangs_on(owner)
        ahead = Matrix.Identity(4)  # what stands between the parent's frame and the object's own channels
        if parent is not None:
            if owner.parent_type not in ("OBJECT", "BONE"):
                return False
            sizes = (self._hold(parent, bone) @ owner.matrix_parent_inverse).to_scale()
            if max(sizes) - min(sizes) > 1e-4 * max(abs(s) for s in sizes):
                return False
            tail = Matrix.Translation((0.0, parent.data.bones[bone].length, 0.0)) if bone else ahead
            ahead = tail @ owner.matrix_parent_inverse
        held = {con.type: con for con in owner.constraints if con.type in ctypes}
        if ahead.determinant() < 0.0:  # no turn of its own takes a mirror back: read where its channels count from
            copied = held.get("COPY_ROTATION")
            # But where the turn it copies is mirrored there and is none in what it hangs in: a mirrored turn reads as another.
            if copied is None or (self._hold(copied.target, copied.subtarget or None).determinant() < 0.0) != (self._hold(parent, bone).determinant() < 0.0):
                parent, bone, ahead = self._riding(parent, bone or None, ahead), "", Matrix.Identity(4)
        size, signs = owner.scale.copy(), RigUtils.own_signs(owner)
        place, turn, _size = (owner.matrix_basis @ signs).decompose()
        back = ahead.inverted_safe()
        if "COPY_LOCATION" in held:
            place = back.translation
        if "COPY_ROTATION" in held:
            turn = back.to_quaternion()
            if min(owner.scale) < 0.0:  # its own channels, mixed in, mirror it: no more the turn it copies (:meth:`_turn_given`)
                ridden = held["COPY_ROTATION"].target
                holds = ridden.matrix_parent_inverse @ ridden.matrix_basis @ self._handed(signs, Matrix.Identity(4))
                ridden.matrix_parent_inverse, ridden.matrix_basis = holds, Matrix.Identity(4)
        for con in held.values():
            if parent is not None:
                con.owner_space = con.target_space = "CUSTOM"
                con.space_object, con.space_subtarget = parent, bone
            if con.type == "COPY_LOCATION":
                con.use_offset = True
            else:
                con.mix_mode = "BEFORE"
        self._track("attrs", owner, self._channels(owner))
        owner.matrix_basis = Matrix.LocRotScale(place, turn, None)
        owner.scale = size
        return True

    def _build_aim(self, record: Any, params: Dict[str, Any], on: Any = None, apart: bool = False) -> None:
        """``aimConstraint`` -> TRACK_TO, on Maya's terms (measured): the aim
        axis turns onto the target, then about itself until the up axis points
        as near the world-up reference as it can. Where the aim lies along
        that reference nothing is left to point, and Maya keeps the shortest
        turn from the owner's parent frame: the TRACK_TO works in a frame of
        its own (:meth:`_aim_space`) whose +Y is that turn's up, where a
        TRACK_TO falls back to. An up OBJECT is turned toward by a LOCKED_TRACK
        about the aim; an object's AXIS is the Z of a helper standing on the
        target; no reference (worldUpType none) is the shortest turn alone. What
        it is turned by once aimed (an offset, or axes that are none of the
        node's own six) is a constraint after them (:meth:`_turn_aimed`).

        One taken in part, or let go where its weights reach nothing, is so by one
        influence: the TRACK_TO alone gives the whole of it. An up object is then the way
        the Z of a helper on the target looks (:meth:`_up_holder`), and what turns the node
        once it is aimed is taken back before, whole both, so that the node's own turn comes
        out as it was where none of the aim is taken. What no influence says is built *on* a
        stand (:meth:`_aim_on_stand`)."""
        from mathutils import Matrix

        if on is None and self._on_stand(record):
            self._aim_on_stand(record, params)
            return
        targets = [s for s in record.sources if s.get("role") == "target"]
        if not targets:
            raise ptk.RigRefusal("aim needs a 'target' source")
        node_id = record.target["id"]
        ref = params.get("up_ref") or {}
        kind = ref.get("kind")
        aim, up, turn, back = self._aim_axes(node_id, params, kind, apart)
        track = self._TRACK_AXIS[aim]
        given = [source.get("weight", 1.0) for source in targets]
        lets_go = self._may_let_go(node_id, given)
        if "blend" in params and self._worked_out(node_id, given):
            lets_go = False  # nothing lets go of a part: they are the shares they mostly are, or its check says otherwise
        weights = self._keyed_weights(record, targets)
        target, bone = self._aim_point(node_id, targets, weights)
        weight = targets[0].get("weight", 1.0) if len(targets) == 1 else 1.0
        node = node_id if on is None else on
        influence = 1.0 if isinstance(weight, dict) else float(float(weight) > 0.0)  # Maya's shares: one alone is whole
        part = lets_go or params.get("blend", 1.0) != 1.0  # what it holds of its own shows
        hung = self._hangs_in(node_id) @ RigUtils.own_signs(self._landed(node_id)) if on is None else Matrix.Identity(4) if on.parent is None else self._world(on.parent)
        mirrored = hung.determinant() < 0.0
        if kind is None:  # worldUpType none: the shortest turn, none about the aim
            if on is None:
                self._turn_none(node_id)
            beside = {}
            if mirrored and turn is not None:
                space = self._helper(f"{self._rig.leaf(node_id)}.aim_space", parent=self._identity())
                space.matrix_parent_inverse = Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
                beside = {"owner_space": "CUSTOM", "target_space": "CUSTOM", "space_object": space}
            self._turn_aimed(node, back, target, bone, influence, **beside)
            self._constrain_to(
                node, "DAMPED_TRACK", target, bone, track_axis=track, influence=influence
            )
            self._turn_past(node_id, node, params, turn, target, bone, influence, **beside)
            return
        up_index = next(i for i, v in enumerate(up) if v)
        up_sign = float(up[up_index])
        up_enum = "UP_" + "XYZ"[up_index]
        toward = kind in ("object", "point")
        held = kind == "object_axis" or toward and part
        within = {}
        if mirrored or not held:
            vector = ref.get("vector") if kind == "axis" else None
            reference = self._scene_vector(vector or self._scene_up())
            space = self._aim_space(node_id, aim, up, reference * up_sign, target, bone, ref.get("along") if kind == "axis" else None, mirrored)
            within = {} if space is None else {"owner_space": "CUSTOM", "target_space": "CUSTOM", "space_object": space}
        beside = within if mirrored else {}  # each turns it as one hanging in a mirror (:meth:`_aim_space`)
        at = self._up_holder(record, ref, target, bone, up_sign) if held else (target, bone)
        if part and turn is not None:
            self._turn_aimed(node, turn.transposed(), target, bone, influence, **beside)
        made = self._constrain_to(node, "TRACK_TO", *at, track_axis=track, up_axis=up_enum, influence=influence, use_target_z=held, **within)
        if lets_go:
            self._let_go(made, weights)
        self._take(record, [made])
        if toward and not part:  # then about the aim, toward where the up object stands
            up_obj, up_bone = self._up_at(record, ref)
            self._constrain_to(
                node,
                "LOCKED_TRACK",
                up_obj,
                up_bone,
                lock_axis="LOCK_" + "XYZ"[next(i for i, v in enumerate(aim) if v)],
                track_axis=self._TRACK_AXIS[up],
                influence=influence,
                **beside,
            )
        self._turn_past(node_id, node, params, turn, target, bone, influence, **beside)

    def _turn_past(self, node_id: str, node: Any, params: Mapping[str, Any], turn: Any, target: Any, bone: Optional[str], influence: float, **within: Any) -> None:
        """Turn *node*, which stands for the node *node_id*, past its aim: by *turn* (:meth:`_aim_axes`),
        and, where the aim's ``offset`` plays, which that has none of, by the angles it plays, in the
        node's own axes, and back to those of what stands for it."""
        from mathutils import Euler, Matrix

        offset = params.get("offset") or {}
        if not any(map(ptk.RigOp.moving, self._offset_said(params))):
            self._turn_aimed(node, turn, target, bone, influence, **within)
            return
        none, order = Matrix.Identity(3), str(offset.get("order") or "xyz").upper()
        axes = Matrix([self._own_way(node_id, axis, True) for axis in none]).transposed()
        before, after = axes if turn is None else turn @ axes, self._turn_stated(offset, "past").to_3x3() @ axes.transposed()
        self._turn_aimed(node, None if self._none(before.to_4x4()) else before, target, bone, influence, **within)
        by = self._angle_scale()
        still = Euler([0.0 if ptk.RigOp.moving(value) else float(value) * by for value in offset["rotate"]], order)
        con = self._turn_aimed(node, still, target, bone, influence, **within)
        for axis, value in zip("xyz", offset["rotate"]):
            self._put_number(con.id_data, con.path_from_id(f"to_min_{axis}_rot"), value, by)
        self._turn_aimed(node, None if self._none(after.to_4x4()) else after, target, bone, influence, **within)

    def _on_stand(self, record: Any) -> bool:
        """Whether *record* is an aim its node takes as no one influence says: angle by angle
        (:meth:`_goes_apart`); in part, or till its weights let go, with no up, whose
        turn goes from none; both in part and till then; or with no up from a joint's orient,
        which its bone rests in and Maya's turn does not start from; or in part with an offset that plays. And one of a node that hangs
        in what is sized unevenly, or goes by a shape, where no constraint of Blender's turns as Maya's (:meth:`_aim_seen`)."""
        if record.key != "transform/aim":
            return False
        node_id, params = record.target["id"], record.params
        given = [source.get("weight", 1.0) for source in record.sources if source.get("role") == self._points_by(record)]
        part, bare = "blend" in params, not (params.get("up_ref") or {}).get("kind")
        lets_go = self._may_let_go(node_id, given) and not (part and self._worked_out(node_id, given))
        plays = any(map(ptk.RigOp.moving, self._offset_said(params)))
        return self._aims_leaning(record) or self._goes_apart(record) or (part and (bare or lets_go or plays)) or lets_go and (bare or plays) or bare and self._rests_turned(node_id)

    def _rests_turned(self, node_id: str) -> bool:
        """Whether the node *node_id* landed as a bone that rests turned from where an aim with
        no up turns it from (:meth:`_unturned`)."""
        owner = self._landed(node_id)
        if owner is None or owner == owner.id_data:
            return False
        rest = RigUtils.rest_under(owner)
        rest = self._where_now(owner.id_data, owner.name).matrix_world @ (rest if owner.parent is None else owner.parent.matrix @ rest)
        return not self._none((self._unturned(node_id).inverted() @ rest.to_quaternion()).to_matrix().to_4x4())

    def _unturned(self, node_id: str) -> Any:
        """The turn, in the world, of what the node *node_id* landed as where an aim with no up
        turns it from: at none in what the node hangs in, a joint's orient no part of that, but the
        turn beneath its own (:meth:`_beneath`)."""
        turn = self._less(node_id)
        none = self._frame_over(node_id).to_quaternion() @ self._beneath(node_id).to_quaternion()
        return none if turn is None else none @ turn.to_quaternion()

    def _beneath(self, node_id: str) -> Any:
        """The turn the node *node_id* has beneath its own, which nothing that turns it has a part
        in (``rest.rotate_axis``)."""
        from mathutils import Euler

        rest = getattr(self._rig.node(node_id), "rest", None) or {}
        return Euler([math.radians(float(v)) for v in rest.get("rotate_axis") or (0.0, 0.0, 0.0)], "XYZ").to_matrix().to_4x4()

    @staticmethod
    def _goes_apart(record: Any) -> bool:
        """Whether the turn *record* gives is added to what its node holds of its own, or mixed
        with it, angle by angle (:meth:`_turn_apart`), or leaves it some of the three: a copy that
        leaves an axis goes by which set of angles stands nearer what lies beneath it."""
        params = record.params
        part = params.get("blend_interp") == "euler" and any(share not in (None, 1.0) for share in ptk.RigGraph.taken(params, "rotate"))
        return bool((params.get("skip") or {}).get("rotate")) or params.get("blend_adds") is not None or part

    def _aim_on_stand(self, record: Any, params: Dict[str, Any]) -> None:
        """Aim a stand in the stead of the node of *record* (:meth:`_on_stand`), whole, for the
        node to take its turn from: at the node itself where an empty turns for it
        (:attr:`_borne`), else at what stands where a group lays it (:attr:`_under`), or at the
        empty at its origin (:meth:`_head_stand`: its own place would wait for its turn), hung in
        what the node's own channels count from, which is where an aim with no up turns from none.

        Raises:
            RigRefusal: The node's place is worked out with its turn, or an aim with no up lets
                go to a turn of its own."""
        node_id, adds = record.target["id"], params.get("blend_adds")
        targets = [source for source in record.sources if source.get("role") == self._points_by(record)]
        given = [source.get("weight", 1.0) for source in targets]
        lets_go = self._may_let_go(node_id, given) and not ("blend" in params and self._worked_out(node_id, given))
        if lets_go and "blend" in params and not (params.get("up_ref") or {}).get("kind"):
            raise ptk.RigRefusal(f"{node_id}: an aim with no up whose weights all reach nothing, taken in part")
        head = self._own_object(node_id) if record.id in self._borne else self._alive(self._under.get(self._node_key(node_id))) or self._head_stand(node_id)
        if head is None:
            raise ptk.RigRefusal(f"{node_id}: aimed from a place that is worked out with its turn")
        weights, turn = self._keyed_weights(record, targets), self._less(node_id)
        apart, leans = self._goes_apart(record), self._aims_leaning(record) or any(map(ptk.RigOp.moving, self._offset_said(params)))
        within = self._counted_from(node_id, adds, turn) if apart or not leans else None
        stand = self._whole_stand(node_id, params.get("rest"), turn, lets_go and "blend" in params, within)
        if leans:
            made = self._aim_seen(record, stand, head, weights, self._turn_given(node_id, turn, apart))
            if lets_go and "blend" in params:
                self._let_go(made, weights)
        elif not (params.get("up_ref") or {}).get("kind"):
            none = self._unturned(node_id).to_matrix()
            stand.matrix_basis = (none if within is None else self._world(within).to_3x3().normalized().inverted() @ none).to_4x4()
            self._unread.add(stand.name)
        if not leans:
            self._constrain_to(stand, "COPY_LOCATION", head)
            whole = {word: value for word, value in params.items() if word not in (*ptk.RigGraph.MIXING, "rest")}
            aimed = [*({**source, "weight": weight} for source, weight in zip(targets, weights)), *(source for source in record.sources if source not in targets)]
            self._build_aim(dataclasses.replace(record, sources=aimed, params=whole), whole, on=stand, apart=apart)
        held = self._shares_held(record, ptk.RigGraph.taken(params, "rotate")) if apart else ()
        con = self._turn_apart(record, stand, within, weights, held) if apart else self._constrain_to(node_id, "COPY_ROTATION", stand)
        if not apart and self._hangs_leaning(node_id):
            self._work_in(con, *self._leans_in(node_id))
        if "blend" in params:
            self._take(record, [con], held)
        elif lets_go:
            self._let_go(con, weights)

    def _aim_seen(self, record: Any, stand: Any, head: Any, weights: Sequence[Any], turn: Any) -> Any:
        """The constraint that has *stand* turn as the aim *record* turns its node, which a size
        leans or a shape points (:meth:`_aims_leaning`): a node tree tells the aim in what the node hangs in, as Maya
        does, from where *head* stands (``_AimSpace``). Each word goes in as the source turns by it: the
        record's, in the node's own axes, told in those the turn beneath its own (:meth:`_beneath`)
        turns, or where one of them plays before that, which its ``offset`` says then. *weights*: its targets'; *turn*: what a pointed bone is turned from its joint. What an
        up says of a node that points ``along`` it is left unread: so a Track To turns there, and
        what is told here plays as the source does."""
        from mathutils import Matrix, Vector

        node_id, params, fed = record.target["id"], record.params, []
        ref = params.get("up_ref") or {}
        kind, toward = ref.get("kind"), ref.get("kind") in ("object", "point")
        by = self._points_by(record)
        targets = [source for source in record.sources if source.get("role") == by]
        read = {"place": (head, None), **({"target": self._aim_point(node_id, targets, weights)} if by == "target" else {}), **({"up": self._up_at(record, ref)} if toward else {})}
        stands = {name: self._riding(obj, bone, Matrix.Identity(4)) if bone else obj for name, (obj, bone) in read.items()}
        above = [("world", "up")] if toward else [("world", self._role_source(record, ref.get("role") or "up")["id"])] if kind == "object_axis" else None
        axes, offset = [params.get(name) or (0.0, 1.0, 0.0) for name in ("aim_axis", "up_axis")], params.get("offset") or {}
        angles, beneath = offset.get("rotate") or (0.0, 0.0, 0.0), self._beneath(node_id)
        if any(map(ptk.RigOp.moving, (*axes[0], *axes[1], *angles))):
            beneath = self._turn_stated(offset, "past")
            if (offset.get("order") or "xyz") != "xyz" and sum(ptk.RigOp.moving(angle) or float(angle) != 0.0 for angle in angles) > 1:
                raise ptk.RigRefusal(f"{node_id}: a key or a wire plays its aim, past it a turn in another order than XYZ")
            axes = [self._ways_fed(record, name, way, fed) for name, way in zip(("aimVector", "upVector"), axes)]
            angles = self._ways_fed(record, "offset", angles, fed, self._angle_scale())
        else:
            axes = [tuple(beneath.to_3x3() @ Vector([float(v) for v in way])) for way in axes]
            angles = (beneath @ self._stated_frame(offset).to_3x3().to_4x4() @ beneath.transposed()).to_euler("XYZ")
        hung, aside = self._counted(node_id, "own", fed), self._reads_aside(record)
        within = hung if aside == self._sets_aside(node_id) else self._counted(node_id, "seen", fed, aside)
        said = {
            "Within": within, "Above": self._hung_terms(node_id), "Place": [("world", "place")],
            "Target": [("world", "target" if by == "target" else "place")], "Way": [self._shape_way(source, weight, fed) for source, weight in zip(targets, weights) if by != "target"],
            "Axis": axes[0], "Up Axis": axes[1], "Up Mode": AIM_SPACE.ITEMS[kind], "Up Object": above, "Offset": angles,
            "Up Vector": self._ways_fed(record, "worldUpVector", (ref.get("axis") or (0.0, 1.0, 0.0)) if above else ref.get("vector") or self._scene_up(), fed),
        }  # fmt: skip
        still = self._handed_told(node_id, beneath if turn is None else beneath @ turn)
        con = self._stand_told(record, stand, [("face", said), *hung], None if still == Matrix.Identity(4) else still, fed, stands)
        con.influence = 1.0 if any(isinstance(weight, dict) for weight in weights) else float(sum(map(float, weights)) > 0.0)
        return con

    def _ways_fed(self, record: Any, name: str, way: Sequence[Any], fed: List[Dict[str, Any]], by: float = 1.0) -> Sequence[Any]:
        """The three numbers *way* of the constraint of *record*, its setting *name*, each *by* times
        it: as they are, or where one plays, as a node tree takes them, by expressions over what
        *fed* gains: the plug that plays it, its own where keys do (:meth:`_own_name`)."""
        if not any(map(ptk.RigOp.moving, way)):
            return tuple(float(value) * by for value in way)
        out = []
        for axis, value in zip("XYZ", way):
            if ptk.RigGraph.is_keyed(value):
                plug = f"{record.target['id']}.{self._own_name(record, f'{name}{axis}')}"
                self._key(*self._channel_target(plug)[:2], value)
                value = {"plug": plug}
            if ptk.RigGraph.is_plug(value):
                fed.append({"plug": value["plug"], "role": f"{name}{axis}"})
            said = f"{name}{axis}" if ptk.RigOp.moving(value) else repr(float(value))
            out.append(said if by == 1.0 else f"{said} * {by!r}")
        return out

    def _shape_way(self, source: Dict[str, Any], weight: Any, fed: List[Dict[str, Any]]) -> Dict[str, Any]:
        """The shape an aim goes by, its *source*, as a node tree takes one (``_MatrixTree.face``),
        by its *weight*, a number or what *fed* gains.

        Raises:
            RigRefusal: It is no such shape here."""
        shape, frame, role = self._own_object(source["id"]), self._framed_in(source["id"]), f"w{len(fed)}"
        if shape is None or shape.type != self.SHAPES[source["role"]]:
            raise ptk.RigRefusal(f"an aim by a {source['role']} needs that imported, and {source['id']!r} is none")
        if isinstance(weight, dict):
            fed.append({"plug": weight["plug"], "role": role})
        # The shape's own points, which its node's frame here took them to, out in the world.
        world = [*([] if frame is None else [("const", frame.inverted().transposed())]), ("world", source["id"])]
        words = {word: type(usual)(source.get(word, usual)) for word, (_name, _kind, usual) in FACES.items()} if shape.type == "MESH" and NurbsCage.of(shape) is None else {}
        return {"role": source["role"], "shape": shape, "world": world, "weight": role if isinstance(weight, dict) else repr(float(weight)), **words}

    def _aim_axes(self, node_id: str, params: Mapping[str, Any], kind: Optional[str], apart: bool = False) -> Tuple[Any, Any, Any, Any]:
        """``(aim, up, turn, back)``: the two signed axes of what stands for *node_id* a
        TRACK_TO points, and what it is turned by after, in its own axes, for the aim's
        ``aim_axis``, ``up_axis`` and ``offset``; None for a turn there is none of, and for the
        up where no reference points one (whichever is said is not read). An aim or an up along
        none of its six axes is the nearest one's, turned; with no up, which turns the node
        from where it stands, turned there before it too (*back*). *apart*: the node takes that
        turn angle by angle (:meth:`_turn_by`)."""
        from mathutils import Matrix, Vector

        given = self._own_way(node_id, params.get("aim_axis") or (0.0, 1.0, 0.0), True, apart).normalized()
        aim = self._nearest_axis(given)
        turn, up, back = Matrix.Identity(3), None, None
        if kind is not None:
            above = self._own_way(node_id, params.get("up_axis") or (0.0, 1.0, 0.0), True, apart)
            above -= given * above.dot(given)
            if above.length < 1e-6:
                raise ptk.RigRefusal(f"{node_id}: an aim whose up axis is the axis it aims")
            above.normalize()
            up = self._nearest_axis(above, aim)
            made, said = (Matrix((a, u, a.cross(u))).transposed() for a, u in ((Vector(aim), Vector(up)), (given, above)))
            turn = made @ said.transposed()
        elif (given - Vector(aim)).length > self.AN_AXIS:
            turn = given.rotation_difference(Vector(aim)).to_matrix()
            back = turn.transposed()
        angles = (params.get("offset") or {}).get("rotate")
        if angles and not any(map(ptk.RigOp.moving, angles)):  # one that plays is a turn of its own (:meth:`_turn_past`)
            axes = Matrix([self._own_way(node_id, axis, True, apart) for axis in Matrix.Identity(3)]).transposed()
            turn = turn @ axes @ self._stated_frame(params["offset"]).to_3x3() @ axes.transposed()
        off = max(abs(turn[row][col] - float(row == col)) for row in range(3) for col in range(3))
        return aim, up, turn if off > self.AN_AXIS else None, back

    #: How far, on an axis one long, two turns or directions may part and be one: single precision.
    AN_AXIS = 1e-6

    @staticmethod
    def _nearest_axis(way: Any, but: Sequence[int] = (0, 0, 0)) -> Tuple[int, int, int]:
        """The signed axis nearest the direction *way*, none along *but*."""
        index = max((at for at in range(3) if not but[at]), key=lambda at: (round(abs(way[at]), 6), -at))
        return tuple((1 if way[index] >= 0.0 else -1) if at == index else 0 for at in range(3))

    def _turn_aimed(self, node_id: str, turn: Any, target: Any, bone: Optional[str], influence: float, **within: Any) -> Any:
        """Turn *node_id* by *turn*, a matrix or the three angles of one, in the axes it has by then: once
        its aim at *target* gave it them, Maya's offset of an aim; before, what that takes back. A
        TRANSFORM that maps nothing to one turn, over all it reads
        (``RigGraphExtractor._turns_beside`` reads it back)."""
        if turn is None:
            return None
        spelled = turn if hasattr(turn, "order") else turn.to_euler("XYZ")
        angles = {f"to_{end}_{axis}_rot": angle for axis, angle in zip("xyz", spelled) for end in ("min", "max")}
        return self._constrain_to(
            node_id, "TRANSFORM", target, bone, map_to="ROTATION", mix_mode_rot="AFTER", to_euler_order=spelled.order, influence=influence, **angles, **within
        )

    def _build_surface(self, record: Any, params: Dict[str, Any]) -> None:
        """What lays a node on a mesh or a curve, over the node's own channels, keys and all: a
        Shrinkwrap to the nearest point of the mesh's surface, found in the mesh's own space as
        Maya's geometry constraint finds it (measured in both apps), or a group that finds it along
        each axis in turn, or on a curve or a NURBS surface (:meth:`_lay_by_axis`). Its influence is all or nothing,
        as that works or does not. A place its source has wander, set by no channel, says so on the
        node (``<constraint>.walks``)."""
        source = next((s for s in record.sources if s.get("role") in self.SHAPES), {})
        target = self._own_object(source["id"]) if source else None
        if target is None or target.type != self.SHAPES[source["role"]] or target.type == "MESH" and not len(target.data.polygons):
            raise ptk.RigRefusal("a node is laid on a 'surface' source, a mesh with a face, or on a 'curve'")
        node_id, weight = record.target["id"], source.get("weight", 1.0)
        if not ptk.RigGraph.switches(weight):
            raise ptk.RigRefusal("it lies on the surface in part, which Maya's does not")
        con = self._lay_by_axis(record, params.get("by_axis") or (), target) if self._lays_past(record) else self._constrain_to(node_id, "SHRINKWRAP", target, **RigUtils.LAID)
        if ptk.RigGraph.is_keyed(weight):
            self._key(con.id_data, con.path_from_id("influence"), weight)
        else:
            con.influence = float(weight)
        if params.get("walks"):
            said = self._own_name(record, self._WALKS)
            self._channel_target(f"{node_id}.{said}")

    @staticmethod
    def _role_source(record: Any, role: str) -> Dict[str, Any]:
        source = next((s for s in record.sources if s.get("role") == role), None)
        if source is None:
            raise ptk.RigRefusal(f"aim's up reference names role {role!r}, no source has it")
        return source

    def _aim_point(
        self, node_id: str, targets: Sequence[Dict[str, Any]], weights: Sequence[Any]
    ) -> Tuple[Any, Optional[str]]:
        """What an aim points at: its one target where it stands, or a helper
        at the weighted mean of several (Maya aims at the mean), each read for
        its position alone. One of *weights* that a plug holds (:meth:`_keyed_weights`)
        drives its share."""
        if len(targets) == 1:
            return self._anchor(targets[0]["id"], position=True)
        plugged = any(isinstance(w, dict) for w in weights)
        mean = self._helper(f"{self._rig.leaf(node_id)}.aim_mean")
        total = 0.0
        for index, (source, weight) in enumerate(zip(targets, weights)):
            total += 0.0 if isinstance(weight, dict) else float(weight)
            obj, bone = self._anchor(source["id"], position=True)
            con = mean.constraints.new("COPY_LOCATION")
            con.target = obj
            if bone:
                con.subtarget = bone
            con.influence = float(weight) / total if total and not plugged else 1.0
            if plugged and index:
                self._weight_driver(con, weights, index)
        return mean, None

    def _scene_up(self) -> List[float]:
        """The source's world up, in its own axes (Maya's scene up)."""
        up = str(self._source.get("up_axis", "y")).lower()
        return [1.0 if axis == up else 0.0 for axis in "xyz"]

    def _scene_vector(self, vector: Sequence[float]) -> Any:
        """A source-world direction in Blender's world (unit length)."""
        from mathutils import Vector

        return (self._g().to_3x3().normalized() @ Vector([float(v) for v in vector])).normalized()

    def _rest_frame(self, node_id: str) -> Any:
        """The owner's frame at zero rotation, in Blender's world (3x3):
        Maya's identity for it. That is its parent's frame turned by its Delta
        Rotation, where it has one (the up axis, on a top-level node from Maya;
        Blender applies a delta in the rotation mode's own terms)."""
        obj = self._own_object(node_id)
        if obj is not None:
            delta = (
                obj.delta_rotation_euler.to_matrix()
                if len(obj.rotation_mode) == 3
                else obj.delta_rotation_quaternion.to_matrix()
            )
            if obj.parent is None:
                return delta
            if obj.parent_type == "OBJECT":
                return (self._world(obj.parent) @ obj.matrix_parent_inverse).to_3x3().normalized() @ delta
            return (self._world(obj) @ obj.matrix_basis.inverted_safe()).to_3x3().normalized() @ delta
        bone = self._bone(node_id)
        if bone is None:
            raise ptk.RigRefusal(f"no imported object or bone for {node_id!r}")
        armature, name = bone
        pose = armature.pose.bones[name]
        return (
            self._world(armature, pose.name) @ pose.matrix_basis.inverted_safe()
        ).to_3x3().normalized()

    def _turn_none(self, node_id: str, but: Sequence[int] = ()) -> None:
        """Leave the owner at no rotation of its own, *but* about those axes, where Maya's aim with no up turns
        from: a DAMPED_TRACK is the least turn from wherever its owner's own rotation
        leaves it, and the file's is only the pose it was saved in. What its Delta
        Rotation turns it (the up axis, on a top-level node from Maya) still stands, as
        Maya's ``rotateAxis`` does there. No LIMIT_ROTATION holds it: in an unparented
        object's LOCAL space that works from the object's own rotation, Delta Rotation
        included, and leaves a node with one a half turn off."""
        owner = self._own_object(node_id)
        if owner is None:
            armature, name = self._bone(node_id)
            owner = armature.pose.bones[name]
        attr, none = {
            "QUATERNION": ("rotation_quaternion", (1.0, 0.0, 0.0, 0.0)),
            "AXIS_ANGLE": ("rotation_axis_angle", (0.0, 0.0, 1.0, 0.0)),
        }.get(owner.rotation_mode, ("rotation_euler", (0.0, 0.0, 0.0)))
        held = tuple(getattr(owner, attr))
        self._track("attrs", owner, {attr: held})
        setattr(owner, attr, [held[index] if index in but else value for index, value in enumerate(none)])

    def _aim_space(
        self,
        node_id: str,
        aim: Tuple[int, int, int],
        up: Tuple[int, int, int],
        reference: Any,
        target: Any,
        bone: Optional[str],
        falls: Optional[Sequence[float]] = None,
        mirrored: bool = False,
    ) -> Any:
        """The frame an aim's TRACK_TO works in, None where that is the world's: Z is the up
        *reference* (signed as the up axis is), Y the direction the up axis is left in
        where the aim lies along that reference (*falls*, a direction of the source's world,
        where the source says one, else Maya's: the shortest turn from the
        owner's rest frame onto it; a half turn flips it, measured), and the
        matrix held exactly (a parent inverse under the identity helper), so a
        TRACK_TO that finds nothing to point falls back to that Y and no
        rounding of a quarter turn hides the case. Of an owner that hangs *mirrored* it is a
        mirror too: a constraint that turns gives a pure turn in the space it works in, and
        what hangs mirrored stands as one only there."""
        from mathutils import Matrix, Vector

        frame = self._rest_frame(node_id)
        aim_rest = (frame @ Vector(aim)).normalized()
        up_rest = (frame @ Vector([abs(v) for v in up])).normalized()
        reference = reference.normalized()
        here = self._world_matrix(node_id).translation
        there = (
            self._where_now(target, bone).matrix_world @ target.pose.bones[bone].head if bone else self._world(target).translation
        )
        along = reference if (there - here).dot(reference) >= 0.0 else -reference
        cos = aim_rest.dot(along)
        if falls is not None:
            fallback = self._scene_vector(falls)
        elif cos > 1.0 - 1e-9:
            fallback = up_rest
        elif cos < -1.0 + 1e-9:
            fallback = -up_rest
        else:
            fallback = aim_rest.rotation_difference(along) @ up_rest
        fallback = (fallback - reference * fallback.dot(reference)).normalized()
        columns = [fallback.cross(reference) * (-1.0 if mirrored else 1.0), fallback, reference]

        def snap(value: float) -> float:
            for exact in (0.0, 1.0, -1.0):
                if abs(value - exact) < 1e-6:
                    return exact
            return value

        matrix = Matrix(
            [[snap(columns[c][r]) for c in range(3)] for r in range(3)]
        ).to_4x4()
        if falls is not None and matrix == Matrix.Identity(4):
            return None
        space = self._helper(f"{self._rig.leaf(node_id)}.aim_space", parent=self._identity())
        space.matrix_parent_inverse = matrix
        return space

    def _up_at(self, record: Any, ref: Mapping[str, Any]) -> Tuple[Any, Optional[str]]:
        """``(object, bone)`` an up is turned toward: the up object, where it stands; or for a
        still place of the world (kind ``point``: the object it went by is gone) a helper there,
        which the reader takes back into the place (``RigGraphExtractor._up_said``)."""
        from mathutils import Vector

        if ref.get("kind") != "point":
            return self._anchor(self._role_source(record, ref.get("role") or "up")["id"], position=True)
        stands = self._helper(f"{self._rig.leaf(record.target['id'])}.up_point", kind=self.POINT)
        stands.location = self._g() @ Vector([float(v) for v in ref["at"]])
        return stands, None

    def _up_holder(
        self,
        record: Any,
        ref: Dict[str, Any],
        target: Any,
        bone: Optional[str],
        up_sign: float,
    ) -> Tuple[Any, Optional[str]]:
        """``(object, bone)`` a TRACK_TO with ``use_target_z`` aims at: a helper standing on
        the aim's target, its Z the up object's ``ref.axis`` (signed as the up axis is,
        worldUpType objectrotation), or with none the way to that object (worldUpType
        object); the target itself where that axis is its own Z. An up counts only in the
        plane the aim lies in, and the way there from the target lies in the one the way from
        the aimed node does."""
        from mathutils import Vector

        toward = ref.get("kind") != "object_axis"
        above = None if toward else self._role_source(record, ref.get("role") or "up")["id"]
        if above is not None and self._anchor(above, position=True) == (target, bone) and (bone or self._anchor(above) == (target, bone)):
            if self._own_way(above, ref.get("axis") or (0.0, 1.0, 0.0)).normalized().z * up_sign > 1.0 - 1e-9:
                return target, bone  # its own Z is the one it goes by
        up_obj, up_bone = self._up_at(record, ref) if above is None else self._anchor(above)
        holder = self._helper(f"{self._rig.leaf(record.target['id'])}.aim_up")
        if not toward:
            axis = Vector([float(v) for v in ref.get("axis") or (0.0, 1.0, 0.0)]) * up_sign
            holder.rotation_mode = "QUATERNION"
            holder.rotation_quaternion = Vector((0.0, 0.0, 1.0)).rotation_difference(axis)
            stands, (up_obj, up_bone) = (up_obj, up_bone), self._turned_alike(up_obj, up_bone, holder)
            if (up_obj, up_bone) != stands:  # it copies the turn of one turned over
                holder.rotation_quaternion = Vector((0.0, 0.0, 1.0)).rotation_difference(-axis)
            turn = holder.constraints.new("COPY_ROTATION")
            turn.target, turn.mix_mode = up_obj, "BEFORE"
            turn.subtarget = up_bone or ""
        stand = holder.constraints.new("COPY_LOCATION")
        stand.target = target
        if bone:
            stand.subtarget = bone
        if toward:  # from where it stands by now
            turn = holder.constraints.new("DAMPED_TRACK")
            turn.target, turn.track_axis = up_obj, "TRACK_Z" if up_sign > 0.0 else "TRACK_NEGATIVE_Z"
            turn.subtarget = up_bone or ""
        return holder, None

    def _own_way(self, node_id: str, way: Any, given: bool = False, apart: bool = False) -> Any:
        """The direction *way* of *node_id* in the axes of what stands for it here: a bone
        pointed another way than its joint has it along others, and one of a node that stands
        mirrored the other way along those. One a constraint is *given* to turn the node by is
        no matter of what the node's own size mirrors, which the turn put on it takes off
        again, or, *apart*, never held (:meth:`_turn_by`); nor of what the node ends turned by past
        what a constraint gives (:meth:`_less`)."""
        from mathutils import Matrix, Vector

        way = Vector([float(v) for v in way])
        own = RigUtils.own_signs(self._landed(node_id)).to_3x3() if given and not apart else Matrix.Identity(3)
        bone = self._own_bone(node_id)
        if bone is None:
            ends = self._less(node_id) if given else None
            return own @ (way if ends is None else ends.to_3x3().transposed() @ way)
        held = bone[0].data.bones[bone[1]]
        for sizes in (NodeUtils.bound_size(held), NodeUtils.own_bound_size(held) if given else ()):
            for at, size in enumerate(sizes):
                way[at] *= math.copysign(1.0, size)
        turn = self._pointed.get(bone)
        return own @ (way if turn is None else turn.to_3x3() @ way)

    @staticmethod
    def _sign(axis: Any) -> Tuple[int, int, int]:
        """A source axis vector rounded onto its nearest signed axis."""
        if not axis:
            return (0, 1, 0)
        return tuple(int(round(v)) if abs(v) >= 0.5 else 0 for v in axis)  # type: ignore[return-value]

    def _build_skin(self, record: Any, params: Dict[str, Any]) -> None:
        """``points/skin``: nothing to build -- a file's landing makes a mesh skin
        an ARMATURE modifier -- but the binding must be THERE: the object needs
        a modifier on the armature the record's influences belong to, else the
        deformer edge did not travel and the record fails (its whole component
        goes with it)."""
        if params.get("geometry") == "curve":
            self._build_curve_skin(record, params)
            return
        target_id = record.target["id"]
        obj = self._object(target_id)
        if obj is None:
            raise ptk.RigRefusal(f"no imported object for {target_id!r}")
        armatures = [
            bone[0]
            for bone in (self._bone(s["id"]) for s in record.sources if s.get("id"))
            if bone is not None
        ]
        bound = {
            StandIns.joint(m.object, bone.name)[0]
            for m in getattr(obj, "modifiers", ())
            if m.type == "ARMATURE" and m.object is not None
            for bone in m.object.data.bones
        }
        if not bound.isdisjoint(armatures):
            return
        raise ptk.RigRefusal(
            f"skin binding did not travel: {obj.name} has no armature modifier "
            f"for the record's {len(armatures)} resolvable influence(s)"
        )

    def _build_linear(self, record: Any, params: Dict[str, Any]) -> None:
        """``a * scale + offset``: one driver, as an expression is built, or what Blender has of
        its own for it (:meth:`_focus_on`)."""
        scale, offset = (
            float(params.get("scale", 1.0)),
            float(params.get("offset", 0.0)),
        )
        if not offset and self._focus_on(record, scale):
            return
        self._build_expr(record, {"expr": f"a * {scale!r} + {offset!r}"})

    def _focus_on(self, record: Any, scale: float) -> bool:
        """Whether *record* focuses a camera at how far something stands down its own view
        (``RigGraphExtractor._read_focus``), *scale* times which is the distance: the camera
        is then focused on that object, or on that bone."""
        (source,), (node_id, channel) = record.sources, self._split(str(record.target))
        obj = self._own_object(node_id)
        asked = {"measure": "place", "space": node_id, "part": "tz"}
        if channel != f"{ptk.RigNode.STATED}.focusDistance" or obj is None or RigUtils.size_moves(obj) or {k: v for k, v in source.items() if k not in ("id", "role", "within")} != asked:
            return False
        if any(abs(v) > 1e-9 for v in (source.get("within") or [0.0] * 16)[12:15]):  # beside it; which way its axes lie is nothing here
            return False
        times = self.numbers_of(obj)[obj.data]["dof.focus_distance"][1]
        size, held, bone = self._world(obj).to_scale().z * times, self._own_object(source["id"]), self._bone(source["id"])
        if abs(scale + size) > 1e-5 * size or held is None and bone is None:
            return False
        dof = obj.data.dof
        self._track("attrs", dof, {"focus_object": None, "focus_subtarget": ""})
        self._unkey(obj.data, "dof.focus_distance", -1)
        dof.focus_object, dof.focus_subtarget = (held, "") if held is not None else bone
        return True

    def _build_curve(self, record: Any, params: Dict[str, Any]) -> None:
        """A set-driven key -> a driver whose OWN F-curve remaps what drives
        it: a plug or a measure (a distance, an arc length), read in source
        units (:meth:`_bind_var`, as an expression's variables are), onto the
        target's (an angle in radians). A switch is one on each flag that says it
        (:meth:`_switch_slot`), hidden, at 1, where the curve is under a half.

        A ``bezier`` curve keeps each point's tangents (``[x, y, in, out]``,
        degrees), as Maya defines them (measured at 24 and 30 fps): the slope
        is ``fps * tan(angle)`` in the curve's own units, its x read as
        seconds at the source's frame rate, and a handle stands a third of
        the way to the next point, where a non-weighted tangent's does."""
        past = self._past(str(record.target))
        if past is not None:  # a number of its own: each place that holds it, in its own unit
            for path, index, *unit in past[1]:
                held = ptk.RigExpr.in_unit("curve", params, unit)
                if getattr(past[0], "id_type", "") == "KEY" and path.endswith("].value"):  # its slider holds nothing the curve gives
                    self._set_slider(past[0].path_resolve(path.rpartition(".")[0]), *ShapeWeights.opened(*ptk.RigCurve.reach(held, float(self._source.get("fps") or 24.0))))
                self._remap(past[0], path, index, record.sources[0], held, 1.0)
            return
        switch = self._switch_slot(str(record.target))
        if switch is not None:
            for path in switch[1]:
                self._remap(switch[0], path, None, record.sources[0], params, 1.0)
            return
        owner, path, index, factor, rest = self._driven_at(record)
        unit = factor * (math.pi / 180.0 if path.endswith("rotation_euler") else 1.0)
        self._remap(owner, path, index, record.sources[0], params, unit, -rest * unit)
        self._keep_off_none(record, owner, path, index, factor)

    def _remap(
        self,
        owner: Any,
        path: str,
        index: Optional[int],
        source: Dict[str, Any],
        params: Dict[str, Any],
        unit: float,
        offset: float = 0.0,
    ) -> None:
        """The driver :meth:`_build_curve` makes on ``owner.<path>[index]``:
        *params*' points over *source*, each value times *unit* plus *offset*, and as a
        property that holds no fractions takes it (:class:`WholeNumbers`): what no one curve
        gives there, in words over what the curve does."""
        points, fps = params.get("points") or [], float(self._source.get("fps") or 24.0)
        kind, reach = WholeNumbers.kind(owner, path, index), sorted(end * unit + offset for end in ptk.RigCurve.reach(params, fps))
        cut = WholeNumbers.driven_keys(kind, [float(point[1]) * unit + offset for point in points], reach)
        if cut is None:
            curve = ptk.RigCurve.curve(params, fps).with_values_mapped(unit, offset)
            for key in curve.keys if params.get("interp") == "linear" else ():
                key.interpolation = "linear"
            self._scalar_driver(owner, path, index, "keyed(k, a)", [dict(source, role="a"), {"role": "k", "keys": curve.to_dict()}])
            return
        fc = RigUtils._driver_add(owner, path, index)
        fc.driver.type = "SCRIPTED"
        self._drivers.append(owner)
        self._track("driver", owner, fc)
        wrap = self._bind_var(fc, "a", source).get("a", "{}")
        # What drives it is read as it is, and the keys stand where its own value puts
        # them (as a rigger keys a driver): ``x = blender * by + plus`` in the graph's units.
        held = ptk.RigExpr.affine(wrap.format("a"))
        plain = bool(held) and held[0] in ("a", self.NOW)
        by, plus = (held[1], held[2]) if plain else (1.0, 0.0)
        # Keys closer than Blender keeps apart (a control that slides a centimeter) stand
        # ten times as far, or a hundred, and the driver reads as many times as much.
        near = min((abs((b[0] - a[0]) / by) for a, b in zip(points, points[1:])), default=1.0)
        times = 1.0
        while plain and 0.0 < near * times < 2.0 * RigUtils.KEYS_APART:
            times *= 10.0
        by /= times
        fc.driver.expression = wrap.format("a") if not plain else held[0] if times == 1.0 else f"{held[0]} * {times!r}"
        place = lambda x: (x - plus) / by  # noqa: E731 -- a graph x where the variable reads it
        interp = "LINEAR" if params.get("interp") == "linear" else "BEZIER"
        fc.keyframe_points.add(len(points))
        keys = list(fc.keyframe_points)
        values, unit = cut[0], unit * cut[1]
        for kp, point, value in zip(keys, points, values):
            kp.co = (place(float(point[0])), value)
            kp.interpolation = interp
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        if interp == "BEZIER" and len(points) > 1 and all(len(p) >= 4 for p in points):
            xs = [float(p[0]) for p in points]
            gaps = [b - a for a, b in zip(xs, xs[1:])]
            for i, (kp, point) in enumerate(zip(keys, points)):
                before = gaps[i - 1] if i else gaps[0]
                after = gaps[i] if i < len(gaps) else gaps[-1]
                slope_in, slope_out = (fps * math.tan(math.radians(float(a))) * unit for a in point[2:4])
                x, y = float(point[0]), kp.co[1]
                left = (place(x - before / 3.0), y - slope_in * before / 3.0)
                right = (place(x + after / 3.0), y + slope_out * after / 3.0)
                if by < 0.0:  # read the other way: what stood before it stands after
                    left, right = right, left
                kp.handle_left_type = kp.handle_right_type = "FREE"
                kp.handle_left, kp.handle_right = left, right
        self._go_on(fc, params, by, fps * unit)
        fc.update()

    @staticmethod
    def _go_on(fc: Any, params: Dict[str, Any], by: float, rate: float) -> None:
        """How *fc* goes on past its keys, as *params*' ``pre`` and ``post`` say. Blender
        carries both ends on one way, along each end key's outer handle (a straight key's:
        its end span), so where one end holds and the other goes on, the one that holds does
        by a flat handle; *rate* turns a tangent's angle into a slope over the graph's x. An
        end that repeats does by a Cycles modifier."""
        points = params.get("points") or []
        past = [params.get("pre", "constant"), params.get("post", "constant")]
        if by < 0.0:  # read the other way: what goes on before goes on after
            past.reverse()
        repeats = [Fcurves._CYCLES_OF_INFINITY.get(end, "NONE") for end in past]
        if repeats != ["NONE", "NONE"]:
            cycles = fc.modifiers.new("CYCLES")
            cycles.mode_before, cycles.mode_after = repeats
        fc.extrapolation = "LINEAR" if "linear" in past and len(fc.keyframe_points) > 1 else "CONSTANT"
        if fc.extrapolation == "CONSTANT":
            return
        # Taken after: setting the extrapolation remakes the keys, and a key held from before
        # it is written nowhere.
        keys = sorted(fc.keyframe_points, key=lambda kp: kp.co[0])
        stated = [points[0], points[-1]] if by > 0.0 else [points[-1], points[0]]
        for end, key, near, handle, at, point in (
            (past[0], keys[0], keys[1], "handle_left", 2 if by > 0.0 else 3, stated[0]),
            (past[1], keys[-1], keys[-2], "handle_right", 3 if by > 0.0 else 2, stated[1]),
        ):
            x, y = key.co
            if end not in ("constant", "linear"):
                continue
            if key.interpolation == "BEZIER":
                if end == "constant":
                    setattr(key, f"{handle}_type", "FREE")
                    setattr(key, handle, (getattr(key, handle)[0], y))
                continue
            span = (near.co[1] - y) / (near.co[0] - x)
            wanted = 0.0 if end == "constant" else span if len(point) < 4 else rate * math.tan(math.radians(float(point[at]))) * by
            if abs(wanted - span) <= 1e-9 * max(1.0, abs(span)):
                continue  # a straight key goes on along its end span
            if key is keys[0]:  # its own way: the first key's sets its first span
                raise ptk.RigRefusal("a straight curve's first key goes on in Blender only along its first span")
            reach = (x - near.co[0]) / 3.0
            key.interpolation = "BEZIER"
            key.handle_left_type = key.handle_right_type = "FREE"
            key.handle_right = (x + reach, y + wanted * reach)

    def _build_spline_ik(self, record: Any, params: Dict[str, Any]) -> None:
        """A chain laid along its curve, and its handle, where that landed as a node, held
        at the chain's end, as Maya's solver holds one: it turns with the last bone solved,
        that of the hidden chain where the joints take a part of the solve (:meth:`_hold_end`)."""
        solver = self._lay_along(record, params)
        if solver is not None:
            self._hold_handle(record, params, solver)

    def _hold_handle(self, record: Any, params: Dict[str, Any], solver: Tuple[Any, str]) -> None:
        """Hold the handle of the spline chain of *record*, where it landed as a node, at the
        chain's end; *solver*: the last bone that takes the solve whole."""
        handle = next((s for s in record.sources if s.get("role") == "handle"), None)
        if handle is None:
            return
        chain = record.target["chain"]
        last = chain[-1 if params.get("tip") else -2]
        if params.get("blend") is not None:
            self._hold_end(handle["id"], last, chain[-1], params, solver)
            return
        held = dataclasses.replace(record, target={"id": handle["id"], "channels": ["translate", "rotate"]}, sources=[{"id": last, "role": "space"}])
        if all(map(self._sized_evenly, (last, *self._hung_in(handle["id"])))):
            node = self._object(handle["id"])
            if next(self._on_handle(record), None) or any(self._driven_or_keyed(node, path) for path in XformUtils.MOVING_CHANNELS):
                self._hold_end(handle["id"], last, chain[-1], {**params, "blend": 1.0}, solver)  # it landed where that sets it, not at the chain's end
            else:
                self._build_blend(held, {"maintain_offset": True})
            return
        # Maya turns it as what it hangs in sees the whole of the chain's end: that is a node of its own there.
        held.sources[0]["id"] = end = f"{last}/{handle['id'].rsplit('/', 1)[-1]}.end"
        self._derived[end] = self._end_stand(handle["id"], last, chain[-1], params, self._bone(last))
        self._build_blend(held, {"maintain_offset": False})

    def _on_handle(self, record: Any) -> Iterator[Any]:
        """The records of the rig that hold the handle the solve of *record* stands: Maya's solver
        has the last word (measured in Maya 2025), so it is held to the chain's end over them."""
        stood = {*record.stood_ids()}
        return (other for other in self._rig.records if other.shape == "transform" and not stood.isdisjoint(other.target_ids()))

    def _hold_end(self, node_id: str, last: str, end_id: str, params: Dict[str, Any], solver: Tuple[Any, str]) -> None:
        """Hold the handle *node_id* of a spline chain taken in part where Maya stands it
        (measured in Maya 2025): at the end of the whole solve (that of *solver*, the last
        bone of its hidden chain) while any of it is taken, else at the end of the joints'
        own (*last* the last that turns, *end_id* the chain's last), turned as that joint. The keys a
        person set on it stay beneath, as Maya's solver leaves them."""
        blend, joint = params["blend"], self._bone(last)
        driven = isinstance(blend, Mapping)
        for bone in [*([joint] if driven or blend <= 0.0 else []), *([solver] if driven or blend > 0.0 else [])]:
            space = self._end_stand(node_id, last, end_id, params, bone)
            for ctype in ("COPY_LOCATION", "COPY_ROTATION"):
                con = self._constrain_to(node_id, ctype, space)
                if driven and bone == solver:
                    self._scalar_driver(con, "influence", None, RigUtils.SWITCH_TAKEN.format("b"), [{"plug": blend["plug"], "role": "b"}])

    def _end_stand(self, node_id: str, last: str, end_id: str, params: Dict[str, Any], bone: Tuple[Any, str]) -> Any:
        """The empty that stands at the end of a spline chain for its handle *node_id*, turned as
        *bone*, which plays its *last* joint that turns; *end_id*: the chain's last."""
        from mathutils import Matrix

        joint, told = self._bone(last), self._told.get(last)
        end = self._chain_end(joint[0], joint[1], params) or joint[0].data.bones[self._bone(end_id)[1]].head_local
        self._told[last] = bone
        try:
            return self._space_helpers(node_id, [(last, None)], Matrix.Translation(self._joint_frame(*bone).inverted() @ end))[0]
        finally:
            if told is None:
                del self._told[last]
            else:
                self._told[last] = told

    def _lay_along(self, record: Any, params: Dict[str, Any]) -> Optional[Tuple[Any, str]]:
        """Lay the chain of *record* along its curve: itself, or, where its joints take a
        part of the solve (``blend``), a hidden twin of it, which they turn by
        (:meth:`_switch`). Returns ``(armature, bone)``, the last bone that takes it whole;
        ``None`` where its handle is held already."""

        chain = record.target.get("chain") or []
        curve = next((s for s in record.sources if s.get("role") == "curve"), None)
        bones = [self._bone(node_id) for node_id in chain]
        curve_obj = self._object(curve["id"]) if curve else None
        if len(chain) < 2 or None in bones or curve_obj is None:
            raise ptk.RigRefusal(
                "spline_ik needs an imported chain of bones and its curve"
            )
        if getattr(curve_obj, "type", "") != "CURVE":
            raise ptk.RigRefusal(
                f"spline_ik's curve {curve['id']!r} arrived as {curve_obj.type}, "
                "not a curve (no curve skin rebuilt it)"
            )
        armature = self._one_armature(bones)
        names = [name for _arm, name in bones]
        end = self._chain_end(armature, names[-1], params)
        runs = self._chain_tails(armature, names, False, end)
        self._sizes_none(record, armature, runs, None if (params.get("stretch") or {}).get("side") else runs)
        blend, joints = params.get("blend"), names
        if blend is None and (self._solved_after(record) or self._grouped(armature, names if end is not None else names[:-1])):  # each joint takes another's where that is on
            blend, params = 1.0, {**params, "blend": 1.0, "whole": ["xyz"] * len(names)}
        if blend is None:
            self._mute_target_keys(record)  # or they turn the bones on their new axes
        else:
            names = self._twin_chain(armature, names)
        self._spelled_again(chain, joints, self._orient_chain(armature, names, end=end))
        # The source chain's JOINTS lie on the curve; its last joint is the effector, not
        # a bone along it: the constraint fits the bones before it. A chain that says its
        # end (``tip``) is fitted whole.
        solved = names if end is not None else names[:-1]
        last = armature, solved[-1]
        on_curve = self._roots(params)
        modes = self._fit_modes((params.get("stretch") or {}).copy(), [armature.data.bones[name].length for name in solved])
        if blend is not None:
            taken = joints[: len(solved)]
            self._follow(armature, chain, taken, solved)
            if on_curve:  # Maya stands the first joint on the curve however little of the solve is taken
                self._copy_solved(armature, taken[0], solved[0], "COPY_LOCATION", blend, RigUtils.SWITCH_TAKEN, self._taken_after(record, chain[0], True))
            for name, twin in zip(taken, solved) if modes["y_scale_mode"] == "FIT_CURVE" else ():  # and sizes each by the curve
                self._copy_solved(armature, name, twin, "COPY_SCALE", 1.0)
            self._switch(armature, taken, solved, blend, chain, params.get("whole") or (), [self._taken_after(record, node_id) for node_id in chain])

        def by_handle() -> None:
            host = self._lay_by_handle(record, params, armature, solved, curve_obj)
            if not self._hold_there(record, params, host, len(solved)):
                self._hold_handle(record, params, last)

        if not self._turned_by_constraints(armature, chain, solved, params):
            by_handle()
            return None
        self._other_ways[record.id] = len(self._created.get(record.id, ())), len(self._muted.get(record.id, ())), by_handle
        if self._spline_turns(params):
            if modes["y_scale_mode"] != "BONE_ORIGINAL":
                raise ptk.RigRefusal("a chain that fits its curve and is turned along it is one no mechanism here builds")
            self._spline_mechanism(record, armature, solved, curve_obj, params)
            if blend is None:  # its bones take the mechanism's whole, over what the source's solver left of them
                self._prefer(armature, chain, solved)
            return last
        self._hold_way(curve_obj.data)
        con = RigUtils.add_spline_ik(
            armature,
            solved[-1],
            curve_obj,
            chain_count=len(solved),
            # Maya's solver keeps each bone the length its joint's own size draws it, and a
            # chain that fits its curve says so (``stretch``). A curve from Maya has no radii,
            # and one landed holds Blender's (1): Curve Radius stays as Blender makes a Spline IK.
            **modes,
            use_chain_offset=not on_curve,
        )
        self._track("bone_constraint", armature.pose.bones[solved[-1]], con)
        self._root_told(armature.pose.bones[solved[-1]], params)
        words = self._path_words(params)
        StackProgram.restore(con, words.get("settings") or {})
        self._drawn_as(curve_obj.data, words)
        self._end_named(armature.pose.bones[solved[-1]], params)
        if modes["y_scale_mode"] == "FIT_CURVE":
            # The solver sizes each bone alone. Maya's form has each joint set its parent's
            # size aside, which lands as Inherit Scale None and what takes the size that
            # reaches that one: the bone is Blender's own again, with neither.
            for pose in map(armature.pose.bones.get, solved[1:]):
                for con in [con for con in pose.constraints if RigUtils.takes_size_by(pose, con)]:
                    self._track("size_taken", pose, con.subtarget)
                    pose.constraints.remove(con)
            for name in solved[1:]:
                bone = armature.data.bones[name]
                if bone.inherit_scale != "FULL":
                    self._track("attrs", bone, {"inherit_scale": bone.inherit_scale})
                    bone.inherit_scale = "FULL"
        # Blender's solver turns each bone from the pose its own channels hold, Maya's from
        # none: what a joint arrived holding is what Maya's solver left of it.
        self._prefer(armature, chain, solved)
        if on_curve:  # the solver stands it: it rests where it arrived
            first = armature.pose.bones[solved[0]]
            self._track("attrs", first, {"location": tuple(first.location)})
            first.location = (0.0, 0.0, 0.0)
        return last

    @staticmethod
    def _roots(params: Mapping[str, Any]) -> bool:
        """Whether a ``spline_ik`` of *params* stands its first joint on its curve, whatever that
        joint's own place is: Chain Offset, off."""
        return bool(params.get("root_on_curve", True)) and not params.get("carried")

    def _root_told(self, bone: Any, params: Mapping[str, Any]) -> None:
        """Tell on the pose bone *bone*, which holds a Spline IK of *params*, that its Chain
        Offset is Maya's *Root on curve*, off (``NodeUtils.MAYA_ROOT_PROP``)."""
        if not params.get("root_on_curve", True):
            bone[NodeUtils.MAYA_ROOT_PROP] = True
            self._track("mark", bone, NodeUtils.MAYA_ROOT_PROP)

    #: How far a share of the curve may stand from the one a mode gives and be it.
    SHARED = 1e-6

    @classmethod
    def _fit_modes(cls, stretch: Dict[str, Any], lengths: Sequence[float]) -> Dict[str, Any]:
        """The Spline IK settings that say *stretch* for a chain of bones of *lengths*: Bone
        Original where the chain does not fit its curve, else Fit Curve, Even Divisions where
        its ``shares`` are even and not its bones' own, and the X/Z mode its ``side`` is the
        power of (-1: Inverse Scale; any other below zero: Volume Preservation of twice that
        bulge).

        Raises:
            RigRefusal: Shares no mode stands a chain at, a side no mode gives, or a way
                of fitting other than by the curve's length.
        """
        if not stretch.get("enabled"):
            return {"y_scale_mode": "BONE_ORIGINAL", "xz_scale_mode": "NONE"}
        if str(stretch.get("mode") or "arc_length") != "arc_length":
            raise ptk.RigRefusal(f"Blender's Spline IK fits a chain by its curve's length, not by {stretch.get('mode')!r}")
        modes: Dict[str, Any] = {"y_scale_mode": "FIT_CURVE", "xz_scale_mode": "NONE"}
        side = float(stretch.get("side") or 0.0)
        if side > 0.0:
            raise ptk.RigRefusal(f"no Spline IK mode widens a bone as it lengthens (side {side:g})")
        if side:
            modes.update({"xz_scale_mode": "INVERSE_PRESERVE"} if abs(side + 1.0) <= cls.SHARED else {"xz_scale_mode": "VOLUME_PRESERVE", "bulge": -2.0 * side})
        shares = [float(v) for v in stretch.get("shares") or ()]
        if shares:
            count = len(lengths)
            near = lambda wanted: len(shares) == count + 1 and all(abs(a - b) <= cls.SHARED for a, b in zip(shares, wanted))  # noqa: E731
            if near([at / count for at in range(count + 1)]):
                modes["use_even_divisions"] = True
            elif not near(ptk.RigGraph.fit_shares(lengths)):
                raise ptk.RigRefusal("Blender's Spline IK stands a chain's joints by its bones' own lengths or evenly, and these shares are neither")
        return modes

    def _spelled_again(self, node_ids: Sequence[str], names: Sequence[str], turns: Mapping[str, Any]) -> None:
        """Each of *node_ids*, whose bones are *names*, is spelled on new axes where its solver has it
        pointed, *turns* by bone (:meth:`_orient_chain`): so is how the landing kept it
        (``RigLanding.axes_before``), by which a turn its record makes at every frame is told."""
        from mathutils import Matrix

        for node_id, name in zip(node_ids, names) if self._landing is not None else ():
            kept = self._landing.before.get(node_id)
            if kept is not None and name in turns:
                now = Matrix(kept[1]).transposed() @ turns[name].to_3x3()
                self._track("spelled", self._landing.before, (node_id, kept))
                self._landing.before[node_id] = kept[0], [list(axis) for axis in now.col]

    def _chain_end(self, armature: Any, last: str, params: Dict[str, Any]) -> Optional[Any]:
        """Where a chain that says its end (``tip``: a point in its last joint's own frame) ends,
        in *armature*'s rest space; ``None`` where its last joint (the bone *last*) stands at the
        end. Read off where that joint rests (:meth:`_joint_frame`), whichever way its bone runs,
        by the size it rests at there (``NodeUtils.bound_size``), as a joint's own translate is
        told (:meth:`_bound_over`): no size it plays at, one its solve gives it (``stretch``)
        among them, is part of where it ends. What a file landed holds its lengths in the source's unit
        (:meth:`_carried`); an armature that stood here before, in the one its own size makes of them."""
        from mathutils import Vector

        tip = params.get("tip")
        if not tip:
            return None
        unit, rests = 1.0, NodeUtils.bound_size(armature.data.bones[last])
        if self._landing is None:
            unit = self._g_scale() / (abs(self._world(armature).to_3x3().determinant()) ** (1.0 / 3.0) or 1.0)
        return self._joint_frame(armature, last) @ Vector([float(v) * size * unit for v, size in zip(tip, rests)])

    def _build_ik(self, record: Any, params: Dict[str, Any]) -> None:
        """``ik`` -> an IK that bends its chain as Maya's handle does (:meth:`_build_handle`), or as Blender's
        own did (:meth:`_build_reach`), measured with none solved after it at work."""
        with self._set_aside(record):
            (self._build_reach if params.get("bend") else self._build_handle)(record, params)

    def _build_handle(self, record: Any, params: Dict[str, Any]) -> None:
        """``ik`` -> an IK on the bone BEFORE the chain's end joint, the chain
        pointed joint to joint first (:meth:`_orient_chain`): Maya's solver
        puts the end JOINT on the goal and Blender's the constrained bone's
        tail, which a file's landing puts along the joint's own axis, a bone's
        length off. A chain that says its end off its last joint (``tip``: Blender's
        own IK, or a Maya effector no joint places) is built on that last bone, its
        tail there. A pole that is only a direction is a helper's place (:meth:`_pole_held`).
        A chain with a pole bends as Maya's does: the pole angle is the
        one that holds the pose the chain arrived in, so the chain's plane is the one
        through the pole; and each bone starts from the pose its joint prefers
        (:meth:`_prefer`), as Maya's solver does. No bone is locked or rolled for the
        solve: a chain made in Blender comes back as it was made (measured: a Maya arm
        holds its plane to 1e-5 without). A chain is solved on a twin and taken whole where its
        own bones must stay as they are: one pointed at the next joint would play the keys of
        its place along other axes, or be limited about others (:meth:`_aims_off`), and a first
        one with limits is turned past them by Blender's solver, so it is held after the solve. One whose end is
        moved off its last bone by a place of its own is, too, but where it is Blender's own: Blender's solver
        has that bone reach the goal, and a twin of it is as long as the end stands off (:meth:`_runs_on`). One bone whose plane its
        goal's own turn holds needs no solver, nor that twin for its limits (:meth:`_point_lone`). Of
        chains that share bones, a twin takes each that Blender would not solve beside the rest as Maya
        does (:meth:`_plays_beside`)."""
        chain = record.target.get("chain") or []
        goal = next((s for s in record.sources if s.get("role") == "goal"), None)
        pole, ref = next((s for s in record.sources if s.get("role") == "pole"), None), params.get("pole_ref")
        held = pole is not None or bool(ref)  # its plane, by a node, by a direction or by the goal's turn
        bones = [self._bone(node_id) for node_id in chain]
        armature = self._one_armature(bones)
        end = self._chain_end(armature, bones[-1][1], params) if armature is not None else None
        if len(chain) < (1 if end is not None else 2) or None in bones or goal is None:
            raise ptk.RigRefusal("ik needs an imported chain of bones, where it ends, and its goal")
        # Each a node of the scene or a bone of a rig: the solver reads where it stands.
        goal_obj, goal_bone = self._anchor(goal["id"], position=True)
        # A twist stands the chain off its pole's plane; with no pole, nothing holds it.
        twist = params.get("twist") or 0.0
        moves = isinstance(twist, dict)
        if not held and (moves or abs(float(twist)) > 1e-9):
            raise ptk.RigRefusal("ik: a twist about the chain needs a pole to turn it off")
        names = [name for _arm, name in bones]
        solved = names if end is not None else names[:-1]  # the bones the solver turns
        self._sizes_none(record, armature, solved)
        blend, whole = params.get("blend"), params.get("whole") or ()
        switched = solved
        rolled = bool(ref) and ref.get("kind") == "goal"
        lone = rolled and len(solved) == 1
        limited = held and self._turn_limited(armature.pose.bones[solved[0]])
        off = self._aims_off(armature, chain, names, end)
        # One Blender's own IK took in part, by its words: it takes the same part again, as it is
        # (all of it, whichever turns another app's holds no part of). One whose goal turns its end
        # too is that app's alone, and starts from its bones' own keys.
        own = blend is not None and bool(params.get("constraints")) and not (limited or off or moves or blend != 1.0 and any(whole))
        own = own and (bool(params.get("turns_end")) or self._starts_so(armature, chain, solved))
        on = self._bone(params["on"]) if params.get("on") else None
        holder = solved[-1] if on is None else on[1]
        shared = bool(self._solved_after(record))
        apart = shared and (lone or blend is not None and not own or not self._plays_beside(record, armature.pose.bones[holder], solved))
        own = own and not apart
        longer = len(names) > len(solved) > 1 and not params.get("constraints") and self._moved_or_may(chain[len(solved)], armature, names[len(solved)])
        parted = self._grouped(armature, names)
        if blend is None and (off or apart or longer or parted or limited and not lone):
            blend, whole = 1.0, ["xyz"] * len(solved)
        if blend is None:
            self._mute_target_keys(record)  # or they turn the bones on their new axes
        elif not own:  # a twin chain takes the solve, each bone part of its twin's turn (:meth:`_switch`)
            names = self._twin_chain(armature, names)
            solved = names if end is not None else names[:-1]
        stood = names if parted else [name for _armature, name in bones]  # those whose place is told from the one before
        for name, axes in zip(solved, whole) if own else ():
            if len(axes) == 3:  # nothing keys it beneath: what the landing did is the solve as it played
                self._mute_turn((armature, name), {0, 1, 2})
        self._spelled_again(chain, [name for _armature, name in bones], self._orient_chain(armature, names, tip=False, end=end))
        first = {}
        for name in dict.fromkeys((solved[0], switched[0])) if limited else ():  # its own last, about the axes it has now
            first = self._free_of_limits(armature.pose.bones[name])
        if blend is not None and not own:
            self._follow(armature, chain, [name for _armature, name in bones], solved)
            self._switch(armature, switched, solved, blend, chain, whole, [self._taken_after(record, node_id) for node_id in chain])
            for bone in map(armature.pose.bones.get, switched):  # its limits hold what it takes of its twin, and once more its channels if that is taken back
                if any(con.type == RigUtils.LIMITS["rotation_euler"] for con in bone.constraints):
                    RigUtils.limits_last(bone)
        if lone:
            self._point_lone(armature, solved[0], goal["id"], chain[0])
            self._end_named(armature.pose.bones[solved[0]], params)
            self._prefer(armature, chain, solved)
        if first:
            self._held_within(armature.pose.bones[switched[0]], first)
        if lone:
            return
        props: Dict[str, Any] = {"chain_count": len(solved)}
        if goal_bone:
            props["subtarget"] = goal_bone
        stops = armature.data.bones[solved[-1]].tail_local if end is None else end
        if parted:
            self._evaluate(armature)  # its lengths are read off the twins, which drivers place
        long = self._lengths_of(armature, stood, solved, stops)
        fold = self._fold_of(armature, chain, solved, stops, long.now, float(params.get("fold_scale", 1.0))) if held and not params.get("hinged") else None
        if rolled and fold is None:
            raise ptk.RigRefusal("a chain its goal's turn holds bends by the angles its joints prefer, and these rest straight")
        size = 100.0 * Units.metres_per("internal") * max(map(abs, self._world(armature).to_scale()))
        posed = blend is None and not rolled and not shared  # it stands as its pole has it, where it landed: no twin does, nor one each app turns its own way
        if held:
            if rolled:
                pole_obj, pole_bone = self._roll_pole(armature, fold, solved, goal["id"], chain[0], long), None
            else:
                pole_obj, pole_bone = (self._pole_held(record, ref, pole, armature), None) if ref else self._anchor(pole["id"], position=True)
            props["pole_target"] = pole_obj
            if pole_bone:
                props["pole_subtarget"] = pole_bone
            if posed:
                props["pole_angle"] = self._pole_angle(armature, names[0], solved[-1], pole_obj, pole_bone)
        kept, holder = dict((params.get("constraints") or [{}])[0].get("settings") or {}), solved[-1]
        if params.get("on") and (blend is None or own):  # which held it, past those it turns
            holder = (self._bone(params["on"]) or (armature, holder))[1]
        else:
            kept.pop("use_tail", None)
        con = RigUtils.add_bone_constraint(
            armature, holder, "IK", target=goal_obj, **props
        )
        self._track("bone_constraint", armature.pose.bones[holder], con)
        StackProgram.restore(con, kept)
        self._end_named(armature.pose.bones[solved[-1]], params)
        if blend is None or own:
            self._solvers[record.id] = *map(HeldPart.told, (con, armature.pose.bones[holder])), held and not moves and len(solved) == 2 and (fold is None or fold.plain(size))
        if own:
            if held:
                self._still_twisted(con, armature.pose.bones[solved[-1]], len(solved), float(twist), pole_obj, pole_bone)
            if not self._put_number(armature, con.path_from_id("influence"), blend):
                con.influence = float(blend)
            return
        self._prefer(armature, chain, solved)
        if held and not posed:
            con.pole_angle = self._knee_pole_angle(armature, con, names[0], solved[-1])
        start = pole_obj.parent.parent if rolled else pole_obj.parent if ref else None
        if moves:  # its pole goes round with it: the chain stands no turn off that, whatever pose it arrived in
            start, off = self._twist_pole(con, twist, chain[0]), 0.0
            pole_obj, pole_bone = con.pole_target, None
        else:
            off = float(twist)
        if held and (moves or len(solved) == 1 or abs(off) > 1e-9):  # no pose says what a lone bone's joint is held by
            self._hold_twist(con, armature.pose.bones[solved[-1]], len(solved), off, pole_obj, pole_bone)
        if fold is None or blend is None and self._never_plays(record, armature.pose.bones[holder]):
            return

        def bend() -> None:
            self._bent[record.id] = len(self._created[record.id])
            beside = start if moves or rolled else self._twist_pole(con, twist, chain[0])
            self._fold_ik(con, fold, solved, switched, beside, long)

        self._folds[record.id] = bend
        if not (params.get("constraints") and fold.plain(size)):  # Blender's own IK, whose solver bends the chain so, is left to it
            bend()

    def _build_reach(self, record: Any, params: Dict[str, Any]) -> None:
        """The IK of a chain Blender's own solver bends (``bend``, schema 15.64) as itself again
        (:meth:`_restored`), on the bone that held it, each bone it turns where its solve starts
        from (:meth:`_prefer`): what the record says of its bend is for an app with no such
        solver. Two, of which one has no pole, take the chain in turn, each switched off as the
        other works, by how the record's pole holds it."""
        chain, words = list(record.target["chain"]), list(params.get("constraints") or ())
        bones = [self._bone(node_id) for node_id in chain]
        if None in bones or len(words) not in (1, 2) or len(words) == 2 and sum(bool(held.get("pole")) for held in words) != 1:
            raise ptk.RigRefusal("a bend is an imported chain of bones and the one IK that bends it")
        self._mute_target_keys(record)
        made = [self._restored(record, held, params.get("on") or chain[-1]) for held in words]
        con = next((one for one, held in zip(made, words) if held.get("pole")), made[0])
        if len(made) == 2:
            holds = next(source for source in record.sources if source.get("role") == "pole").get("weight", 1.0)
            for one in made:
                self._switched_off(one, holds, one == con)
        turned = params.get("pole_angle")
        if turned is not None:
            if not self._put_number(con.id_data, con.path_from_id("pole_angle"), turned, self._angle_scale()):
                con.pole_angle = float(turned) * self._angle_scale()
        if "blend" not in params:
            self._prefer(bones[0][0], chain, [name for _armature, name in bones])
        self._sizes_none(record, bones[0][0], [name for _armature, name in bones])

    def _sizes_none(self, record: Any, armature: Any, names: Iterable[str], tails: Optional[Mapping[str, Any]] = None) -> None:
        """Have the bones *names*, which the solve *record* turns, hold no size of their own where the
        solve gives them one (``target.channels``): what each landed at is what the solve made of it at
        the frame its scene is measured at, as its turn is (:meth:`_prefer`), and Blender's solver
        starts from it. *tails*: where each ends (:meth:`_chain_tails`), of a chain sized down its bones
        alone: what each holds across is its own."""
        if "scale" not in (record.target.get("channels") or ()):
            return
        for name in names:
            pose = armature.pose.bones[name]
            way = None if tails is None else pose.bone.matrix_local.inverted() @ tails[name]
            along = range(3) if way is None else [max(range(3), key=lambda axis: abs(way[axis]))]
            self._track("attrs", pose, {"scale": tuple(pose.scale)})
            pose.scale = [1.0 if axis in along else size for axis, size in enumerate(pose.scale)]

    def _switched_off(self, con: Any, by: Any, turned: bool) -> None:
        """Mute *con* as *by*, a switch (a number, its keys, or a plug that sets it), is on, or
        where it is *turned*, as it is off."""
        path, scale, plus = con.path_from_id("mute"), -1.0 if turned else 1.0, float(turned)
        if ptk.RigGraph.is_keyed(by):
            self._key(con.id_data, path, {"keys": ptk.KeyCurve.from_dict(by["keys"]).with_values_mapped(scale, plus).to_dict()})
        elif isinstance(by, Mapping):
            self._scalar_driver(con, "mute", None, "1.0 - p" if turned else "p", [{"plug": by["plug"], "role": "p"}])
        else:
            con.mute = bool(float(by) * scale + plus)

    @staticmethod
    def _turn_limited(bone: Any) -> bool:
        """Whether the turn of the pose bone *bone* is held within limits: its IK's, or a
        constraint's of its own."""
        return any(getattr(bone, f"use_ik_limit_{axis}") for axis in "xyz") or any(path == "rotation_euler" for path, _index in RigUtils.limits_of(bone))

    def _free_of_limits(self, bone: Any) -> Dict[int, Tuple[Optional[float], Optional[float]]]:
        """Take the limits its IK holds the turn of the pose bone *bone* within off it; returns
        them, ``{axis: (least, most)}``."""
        held = {}
        for index, axis in enumerate("xyz"):
            names = f"use_ik_limit_{axis}", f"ik_min_{axis}", f"ik_max_{axis}"
            if getattr(bone, names[0]):
                said = {name: getattr(bone, name) for name in names}
                self._track("attrs", bone, said)
                held[index] = said[names[1]], said[names[2]]
                for name, free in zip(names, (False, -math.pi, math.pi)):
                    setattr(bone, name, free)
        return held

    def _held_within(self, bone: Any, sides: Mapping[int, Tuple[Optional[float], Optional[float]]]) -> None:
        """Hold the own turn of the pose bone *bone* within *sides* (:meth:`_free_of_limits`), after
        all else that turns it."""
        order = bone.rotation_mode if len(bone.rotation_mode) == 3 else "XYZ"
        self._track("bone_constraint", bone, RigUtils.limit(bone, "rotation_euler", sides, order))

    def _end_named(self, bone: Any, params: Mapping[str, Any]) -> None:
        """Keep what the source called the end of the chain the pose bone *bone* solves, and what
        holds that to its pole, on that bone (``NodeUtils.IK_NAMES``)."""
        for word, prop in NodeUtils.IK_NAMES.items():
            if params.get(word):
                bone[prop] = str(params[word])
                self._track("mark", bone, prop)

    @staticmethod
    def _one_armature(bones: Sequence[Optional[Tuple[Any, str]]]) -> Any:
        """The armature of a chain of *bones*, ``(armature, name)`` each; ``None`` where one of them is none.

        Raises:
            RigRefusal: They are those of two, which no solver of Blender's goes from one to the other of.
        """
        if not bones or None in bones:
            return None
        if any(armature != bones[0][0] for armature, _name in bones):
            raise ptk.RigRefusal("its joints are bones of two armatures: a group of an uneven size stands between them")
        return bones[0][0]

    @staticmethod
    def _grouped(armature: Any, names: Sequence[str]) -> bool:
        """Whether a group hangs between two of the bones *names* of a chain, which Blender's solvers, going
        from bone to bone, would turn: twins of its joints alone are solved then (:meth:`_twin_chain`)."""
        rest = armature.data.bones
        return any(rest[after].parent != rest[name] for name, after in zip(names, names[1:]))

    def _twin_chain(self, armature: Any, names: Sequence[str]) -> List[str]:
        """The twins (:meth:`_twin_bones`) an IK solves in the stead of *names*, ``<bone>.ik``: each
        posed as its bone stands from the one before it, whatever group hangs between the two, with its
        frames (:meth:`_joint_frame`) and what holds its solve."""
        rest, posed = armature.data.bones, []
        for name, over in zip(names, (None, *names)):
            (stood, above), bone, between = self._posed(armature, name), armature.pose.bones[name], [name]
            stands = bone.matrix_basis.copy()
            if over is not None and bone.parent.name != over:
                above = posed[-1][1][0]
                stands = bone.bone.convert_local_to_pose(stood, rest[name].matrix_local, parent_matrix=above, parent_matrix_local=rest[over].matrix_local, invert=True)
                between += itertools.takewhile(lambda held: held != over, (held.name for held in bone.parent_recursive))
            posed.append((stands, (stood, above), between))
        twins = self._twin_bones(armature, names, ".ik")
        for name, twin, (stands, stood, between) in zip(names, twins, posed):
            armature.pose.bones[twin].rotation_mode = armature.pose.bones[name].rotation_mode
            for axis in "xyz":  # what a solve of it is held within
                for held in (f"use_ik_limit_{axis}", f"ik_min_{axis}", f"ik_max_{axis}"):
                    setattr(armature.pose.bones[twin], held, getattr(armature.pose.bones[name], held))
            self._pose_by(armature.pose.bones[twin], stands, map(armature.pose.bones.get, between))
            self._twins_pose[(armature, twin)] = stood
            for kept in (self._pointed, self._joint_rest):
                if (armature, name) in kept:
                    kept[(armature, twin)] = kept[(armature, name)].copy()
            if (armature, name) in self._joints:  # what its solve is read back by
                self._joints[(armature, twin)] = self._joints[(armature, name)][0], None, None
        return twins

    def _follow(self, armature: Any, chain: Sequence[str], bones: Sequence[str], twins: Sequence[str]) -> None:
        """Have each of *twins* moved and sized as its bone of *bones* is by its own channels, whether
        a key or a record plays them (a chain that stretches) or a person's hand alone, and held where that
        bone is held: a solver reads its own chain's. A property, never the bone's result, which
        reads the twin. One past a group, which has no twin, counts in how that one stands (:meth:`_over_group`).
        The last of them runs as far as the joint past it does: Blender's solver counts one by its size, and
        no place of what hangs from it."""
        for node_id, over, name, twin in zip(chain, (None, *bones), bones, twins):
            stands, bone = armature.pose.bones[twin], armature.pose.bones[name]
            self._follows[(armature, twin)] = name
            self._placed_as(stands, bone)
            past = self._over_group(armature, over, name)
            bones_held = armature.data.bones[twin], armature.data.bones[name]
            near = self._STANDS * max(bones_held[0].length, 1e-9)
            sizes = [held.matrix_local.to_3x3().normalized() for held in bones_held]
            places = [RigUtils.location_axes(held) for held in bones_held]
            for path, channel, axes in (("location", "translate", places), ("scale", "scale", sizes)):
                turn = axes[0].inverted() @ (axes[1] if past is None or path == "scale" else past @ axes[1])
                source = f'pose.bones["{name}"].{path}'
                if path == "location" and armature.data.bones[name].use_connect and not self._plays(node_id, armature, name, channel):
                    continue  # no hand moves it
                if path == "location" and armature.data.bones[twin].use_connect:  # or Blender moves it by none
                    with RigUtils._active_mode(armature, "EDIT"):
                        armature.data.edit_bones[twin].use_connect = False
                for axis in range(3):
                    parts = [(at, turn[axis][at]) for at in range(3) if abs(turn[axis][at]) > 1e-6]
                    held, own, said = getattr(stands, path)[axis], getattr(bone, path), []
                    if path == "scale":  # a size has no sign of its axis
                        at = max(parts, key=lambda part: abs(part[1]))[0]
                        parts = [(at, 1.0 if past is None or not own[at] else held / own[at])]
                    elif past is not None:  # and as far off as the group stands it
                        beside = held - sum(by * own[at] for at, by in parts)
                        said = [repr(beside)] if abs(beside) > near else []
                    fc = RigUtils._driver_add(stands, path, axis)
                    fc.driver.type = "SCRIPTED"
                    fc.driver.expression = " + ".join([*("xyz"[at] if abs(by - 1.0) < 1e-6 else f"{by!r} * {'xyz'[at]}" for at, by in parts), *said])
                    for at, _by in parts:
                        RigUtils.add_prop_var(fc, "xyz"[at], armature, f"{source}[{at}]")
                    self._track("driver", armature, fc)
        if len(bones) > len(twins) and not armature.data.bones[bones[len(twins)]].use_connect:
            self._runs_on(armature, bones[len(twins) - 1], bones[len(twins)], twins[-1])

    def _over_group(self, armature: Any, over: Optional[str], name: str) -> Any:
        """How what hangs between the bones *over* and *name* of a chain turns and sizes a step of that one, in
        *armature*'s rest space (3x3); ``None`` where nothing does."""
        rest = armature.data.bones
        if over is None or rest[name].parent == rest[over]:
            return None
        above = self._where_now(armature, name).pose.bones[over]
        ways = [(bone.matrix @ bone.bone.matrix_local.inverted()).to_3x3() for bone in (above, armature.pose.bones[name].parent)]
        return ways[0].inverted_safe() @ ways[1]

    def _runs_on(self, armature: Any, name: str, end: str, twin: str) -> None:
        """Have the bone *twin* run as far as the bone *end*, which hangs from *name*, comes to stand from
        that one by its own location, whatever size it has besides; past a group (:meth:`_over_group`), as far as
        the twin of *end* stood off by it too."""
        rest, held, past, beside = armature.data.bones, armature.pose.bones[twin], self._over_group(armature, name, end), 0.0
        anim, moves = armature.animation_data, self._run_moves(armature, name, end)
        run = rest[end].head_local - rest[name].head_local
        if past is not None:
            stands, own = held.children[0], armature.pose.bones[end]
            moves = {axis: by for axis, by in enumerate(run.normalized() @ (past @ RigUtils.location_axes(own.bone))) if abs(by) > 1e-6}
            beside = run.normalized().dot(RigUtils.location_axes(stands.bone) @ stands.location) - sum(by * own.location[axis] for axis, by in moves.items())
        size = anim.drivers.find(held.path_from_id("scale"), index=1) if anim is not None else None
        told = f"({size.driver.expression})" if size is not None else repr(held.scale[1])
        fc = size or RigUtils._driver_add(held, "scale", 1)
        fc.driver.type = "SCRIPTED"
        whole = f"{1.0 + beside / run.length:.9g}" if abs(beside) > self._STANDS * run.length else "1"
        fc.driver.expression = f"{told}*({whole}{''.join(f'{by / run.length:+.9g}*{chr(97 + axis)}' for axis, by in moves.items())})"
        for axis in moves:
            RigUtils.add_prop_var(fc, chr(97 + axis), armature, f"{armature.pose.bones[end].path_from_id('location')}[{axis}]")
        if size is None:
            self._track("driver", armature, fc)

    def _copy_solved(self, armature: Any, name: str, twin: str, ctype: str, blend: Any, share: str = "{0}", after: Sequence[Any] = (), **props: Any) -> None:
        """Have the bone *name* of *armature* copy its *twin* by a *ctype* constraint, as
        strong as *share* says of *blend* (a number, or a plug that sets it), where none of the solves
        *after* it, told by how much of each the bone takes, is on: muted where one always is."""
        con = RigUtils.add_bone_constraint(armature, name, ctype, target=armature, subtarget=twin, **props)
        self._track("bone_constraint", armature.pose.bones[name], con)
        con.mute = any(not isinstance(taken, Mapping) and taken > 0.0 for taken in after)
        others = {f"o{at}": taken for at, taken in enumerate(() if con.mute else after) if isinstance(taken, Mapping)}
        driven = isinstance(blend, Mapping)
        if driven or others:
            own = share.format("b") if driven else repr(float(blend) if share == "{0}" else float(blend > 0.0))
            plugs = {**({"b": blend} if driven else {}), **others}
            self._scalar_driver(con, "influence", None, SharedSolves.waiting(own, list(others)), [{**({"plug": held["plug"]} if "plug" in held else {"weight": held}), "role": role} for role, held in plugs.items()])
        else:
            con.influence = float(blend) if share == "{0}" else float(blend > 0.0)

    def _switch(self, armature: Any, bones: Sequence[str], twins: Sequence[str], blend: Any, chain: Sequence[str], whole: Sequence[str] = (), after: Sequence[Sequence[Any]] = ()) -> None:
        """Turn each of *bones* by its twin's turn in *twins*, in its own axes, *blend* of
        it (``ikBlend``: a number, or a plug that sets it), its own keys live under it.
        Blender mixes a constraint's result with what it was given in the pose's space; a
        bone and its twin's turn hang under one parent, so that mix is the slerp of the two
        turns Maya's ``ikBlend`` is (measured exact).

        *whole* says the axes of each joint nothing sets, which hold the solve's own turn
        wherever any of it is taken, as Maya's do (measured exact): a copy of those alone
        comes first, at its whole strength there, and what the landing keyed them by, the
        solve as it played, goes. *after*: for each joint, how much of the solves after this one it
        takes (:meth:`_taken_after`)."""
        def copy(name: str, twin: str, share: str, axes: Collection[int] = (0, 1, 2)) -> None:
            self._copy_solved(
                armature, name, twin, "COPY_ROTATION", blend, share, after[at] if after else (),
                target_space="LOCAL_OWNER_ORIENT", owner_space="LOCAL", mix_mode="REPLACE",
                **{f"use_{axis}": at in axes for at, axis in enumerate("xyz")},
            )  # fmt: skip

        for at, (name, twin) in enumerate(zip(bones, twins)):
            bone = (armature, name)
            axes = {self._landed_axis(bone, "xyz".index(axis))[0] for axis in (whole[at] if at < len(whole) else "")}
            if axes:
                if 0 < len(axes) < 3:
                    self._turn_in_order(chain[at], bone)
                self._mute_turn(bone, axes)
                copy(name, twin, RigUtils.SWITCH_TAKEN, axes)
            copy(name, twin, "{0}")

    def _mute_turn(self, bone: Tuple[Any, str], axes: Collection[int]) -> None:
        """Mute the keys on *axes* of the turn of *bone*, for the record being built."""
        armature, name = bone
        root = f'pose.bones["{name}"].'
        for fc in Fcurves.get_fcurves(armature):
            alone = fc.data_path == f"{root}rotation_euler" and fc.array_index in axes
            if not fc.mute and (alone or len(axes) == 3 and fc.data_path == f"{root}rotation_quaternion"):
                fc.mute = True
                self._muted.setdefault(self._current or "", []).append((armature, fc))
                self._angled.setdefault(self._current or "", set()).add((armature, f"{root}rotation_euler"))

    def _knee_pole_angle(self, armature: Any, con: Any, base: str, tip: str) -> float:
        """The pole angle of the IK *con* on a chain whose solve no pose shows (a twin
        chain's, :meth:`_switch`): Maya's solver bends the chain's first joint toward the
        pole, so it is the angle that holds the chain's own pose before the solve (the one
        its joints prefer) against a pole on that bend's side. A chain that stands straight
        says no side: none."""
        world = armature.matrix_world
        con.mute = True
        try:
            self._evaluate(armature)
            first, last = armature.pose.bones[base], armature.pose.bones[tip]
            head = world @ first.head
            line = (world @ last.tail - head).normalized()
            bend = world @ first.tail - head
            bend -= line * bend.dot(line)
            return self._pole_angle(armature, base, tip, None, at=head + bend) if bend.length > 1e-6 else 0.0
        finally:
            con.mute = False
            self._evaluate(armature)

    def _pole_held(self, record: Any, ref: Mapping[str, Any], pole: Optional[Mapping[str, Any]], armature: Any) -> Any:
        """The pole of an IK whose plane a direction alone holds (``pole_ref``: Maya's own
        handle, its Pole Vector): Blender's IK reaches for a place, so a helper stands that
        way from another where the chain starts (:meth:`_chain_start`), which turns as what
        the direction is told in the axes of, or the world. A direction that moves is
        the helper's own location, keyed or driven number by number: a pole to pick and to
        key, and the one place that says it. The reader takes this form back into the
        direction (``RigGraphExtractor._pole_ref``)."""
        from mathutils import Matrix

        first = record.target["chain"][0]
        start = self._chain_start(first)
        target, bone = self._anchor(pole["id"]) if pole is not None else (self._root(), None)
        target, bone = self._turned_alike(target, bone, start)
        uneven = not RigUtils.hangs_even(start)
        if uneven:  # a way told along sizes that differ leans off it
            self._track("part", start, RigUtils._constraint(start, "COPY_SCALE", armature, use_make_uniform=True))
        turns = start.constraints.new("COPY_ROTATION")
        turns.target = target
        if bone:
            turns.subtarget = bone
        self._in_mirror(turns, *RigUtils.hangs_on(start), aside=uneven)
        turn = (self._world_matrix(pole["id"]) if pole is not None else self._g_turn()).to_3x3()
        space = self._world(target, bone)
        vector = ref.get("axis" if pole is not None else "vector") or (0.0, 1.0, 0.0)
        stood = Matrix(space.to_3x3().normalized())  # the way it is held, the copied turn its own
        said = ptk.RigGraph.turned(vector, stood.inverted() @ turn)
        if not any(isinstance(value, dict) for value, _by in said):  # a way has no length, and a place needs one: Maya's own is 1e-12 where its handle was parented in a size of 0
            long = math.hypot(*(value * by for value, by in said))
            said = [(value, by / long) for value, by in said] if 0.0 < long < 1.0 else said
        stands = self._helper(f"{self._rig.leaf(first)}.pole", parent=start)
        for index, (value, by) in enumerate(said):
            if not self._put_number(stands, "location", value, by, index):
                stands.location[index] = value * by
                continue
            stands.lock_location, stands.empty_display_size = (False, False, False), armature.data.bones[self._bone(first)[1]].length / 10.0
        handle = next(s["id"] for s in record.sources if s.get("role") == "goal")
        told = {held.target for held in self._rig.records if held.shape == "channel"}
        # One the handle's own attribute holds, and no record says what moves, is that attribute's to say.
        own = {f"{handle}.poleVector{axis}" for axis in "XYZ"} - told
        self._mute_given(handle, "poleVector", [at for at, value in enumerate(vector) if isinstance(value, dict) and value.get("plug") not in own])
        return stands

    def _prefer(self, armature: Any, chain: Sequence[str], solved: Sequence[str]) -> None:
        """Stand each bone an IK turns in the pose its joint prefers (``rest.preferred_angle``).
        Blender's solver starts from a bone's own channels and Maya's from that angle: the
        two are one fact, and the joint arrived holding what Maya's solver left of it
        (``rest.rotate``). The bone's channels for it are read off its joint
        (:meth:`_joint_turn`), so no key or frame the bone arrived with counts.
        Last in a build: the pole angle is read from the pose the chain arrived in."""
        from mathutils import Matrix

        for node_id, name in zip(chain, solved):
            rest = getattr(self._rig.node(node_id), "rest", None) or {}
            if not rest.get("preferred_angle"):
                continue
            wanted = [math.radians(float(angle)) for angle in rest["preferred_angle"]]
            basis = Matrix(self._joint_turn(armature, node_id, name)(wanted).tolist()).to_quaternion()
            pose = armature.pose.bones[name]
            if (armature, name) in self._joints:  # the order it is left in: these angles are told in it
                joint, order, _rest = self._joints[(armature, name)]
                self._track("attrs", pose, {"rotation_mode": pose.rotation_mode})
                self._ordered(pose, joint.inverted_safe() @ pose.bone.matrix_local, order)
            if pose.rotation_mode == "QUATERNION":
                attr, value = "rotation_quaternion", basis
            elif pose.rotation_mode == "AXIS_ANGLE":
                axis, angle = basis.to_axis_angle()
                attr, value = "rotation_axis_angle", (angle, *axis)
            else:
                attr, value = "rotation_euler", basis.to_euler(pose.rotation_mode)
            self._track("attrs", pose, {attr: tuple(getattr(pose, attr))})
            setattr(pose, attr, value)

    def _starts_so(self, armature: Any, chain: Sequence[str], solved: Sequence[str]) -> bool:
        """Whether the bones *solved* of *chain*, at what their own channels hold, start Blender's
        solve where the angles their joints prefer start Maya's (``IkReach.hinged``): two that
        bend at one hinge, to the one side."""
        from mathutils import Matrix

        rest = getattr(self._rig.node(chain[len(solved) - 1]), "rest", None) or {}
        angles = [math.radians(float(angle)) for angle in rest.get("preferred_angle") or ()]
        prefers = Matrix(self._joint_turn(armature, chain[len(solved) - 1], solved[-1])(angles).tolist()).to_quaternion() if angles else None
        return IkReach.hinged([armature.pose.bones[name] for name in solved], None, prefers)

    def _hold_twist(self, con: Any, owner: Any, count: int, twist: float, pole: Any, pole_bone: Optional[str]) -> None:
        """Turn the IK *con*'s pole angle until its chain (*count* bones ending at the pose
        bone *owner*) stands *twist* degrees off its pole's plane, as Maya's handle stands
        it (:meth:`_ik_twist`), from the pose its solver starts from. Blender turns the root
        bone about itself by the pole angle and Maya the chain about the line to its goal,
        so a degree of the one is not a degree of the other; held where the build stands,
        a pole angle keeps its twist as the goal moves (measured: within 0.004 degrees over
        five goals, the chain near straight to sharply bent); what that leaves is taken out
        where the twist is read back (``IkReach.twist``)."""
        self._where_now(owner.id_data, owner.name)
        way = self._hung_way([owner, *owner.parent_recursive][count - 1], world=False)
        joint = owner.bone.matrix_local.to_3x3().normalized().transposed() @ self._joint_frame(owner.id_data, owner.name).to_3x3().normalized()
        with CoreUtils.scene_apart([owner.id_data, pole], written=True) as scene:
            for _ in range(16):
                scene.view_layers[0].update()
                off = (twist - self._ik_twist(owner, count, self._pole_at(pole, pole_bone), joint) + 180.0) % 360.0 - 180.0
                if abs(off) < 1e-6:
                    break
                con.pole_angle = con.pole_angle + way * math.radians(off)
        left = (twist - IkReach.twist(owner, con) + 180.0) % 360.0 - 180.0
        if abs(left) < self.A_TWIST:  # what the goal's own place leaves of it: held where it is read, it is the same trip after trip
            con.pole_angle = con.pole_angle + way * math.radians(left)

    #: How far, in degrees, two twists of one chain part and are one: what a pole angle leaves of
    #: its twist as the goal moves, and to spare.
    A_TWIST = 0.05

    def _still_twisted(self, con: Any, owner: Any, count: int, twist: float, pole: Any, pole_bone: Optional[str]) -> None:
        """Hold the IK *con*, back at the pole angle it had, at *twist* where that is another than
        its angle stands it at (:meth:`_hold_twist`): one a person gave its handle since."""
        if abs((twist - IkReach.twist(owner, con) + 180.0) % 360.0 - 180.0) > self.A_TWIST:
            self._hold_twist(con, owner, count, twist, pole, pole_bone)

    @classmethod
    def _pole_angle(cls, armature: Any, base: str, tip: str, pole: Any, pole_bone: Optional[str] = None, at: Any = None) -> float:
        """The pole angle that holds the pose the chain stands in now:
        Blender turns an IK chain about its root-to-goal axis until the base
        bone's X, turned this far about the bone, points into the plane
        through the pole (the object *pole*, or its bone *pole_bone*, or the place *at*),
        toward it. Read from the pose, not the rest, and in the armature, where it solves:
        one sized unevenly keeps every plane and no angle."""
        CoreUtils.evaluate([armature, *([] if pole is None else [pole])])
        base_bone, tip_bone = armature.pose.bones[base], armature.pose.bones[tip]
        if at is None:
            at = pole.matrix_world @ pole.pose.bones[pole_bone].head if pole_bone else pole.matrix_world.translation
        head = base_bone.head
        along, side = base_bone.tail - head, base_bone.matrix.col[0].xyz.normalized()
        normal = (tip_bone.tail - head).cross(armature.matrix_world.inverted_safe() @ at - head)
        toward = normal.cross(along)
        angle = side.angle(toward)
        return -angle if side.cross(toward).dot(along) * cls._hung_way(base_bone, world=False) > 0 else angle


class RigGraphBuilder(_RigGraphBuilderInternal, ptk.HelpMixin):
    """Plan a RigGraph against Blender and build what the plan allows.

    Example:
        >>> result = RigGraphBuilder().build(graph_dict, imported)
        >>> result["built"], result["baked"]
        (['rec_001', ...], ['/rig/ghost', ...])
    """

    #: ``shape/op`` -> builder. Adding an op is its row (``ptk.RigGraph.OPS``), one method
    #: and one entry here -- nothing else changes.
    REGISTRY: Dict[str, str] = {
        "transform/blend": "_build_blend",
        "transform/surface": "_build_surface",
        "transform/rivet": "_build_rivet",
        "transform/aim": "_build_aim",
        "transform/ik": "_build_ik",
        "transform/spline_ik": "_build_spline_ik",
        "transform/path": "_build_path",
        "transform/matrix": "_build_matrix",
        "transform/stack": "_build_stack",
        "transform/character": "_build_character",
        "channel/linear": "_build_linear",
        "channel/curve": "_build_curve",
        "channel/expr": "_build_expr",
        "channel/program": "_build_program",
        "points/skin": "_build_skin",
        "idle/stack": "_build_idle",
    }

    #: What of an op it does not build, and why (``RigCapability.refuses``); all else of its
    #: row (``ptk.RigGraph.OPS``) it does.
    REFUSES: Dict[str, Dict[str, str]] = {
        "transform/spline_ik": {
            "translate": "a chain the solver of its source moved off its bones",
            "twist.distribution=texture": "a twist by a texture that is no ramp",
            "up_ref.kind=relative": "an up by where each joint stood when it was bound",
            "up_ref.kind=matrix": "an up by a matrix that is no node's",
        },
    }

    @classmethod
    def capability(cls) -> Dict[str, Any]:
        """What this target can build, as the data the planner reads (``ptk.RigCapability``)."""
        return {"target": "blender", "builds": list(cls.REGISTRY), "refuses": cls.REFUSES}

    #: What a record reads must exist before it is built: a rebuilt curve
    #: before the spline chain on it and the lengths measured along it, a
    #: derived node before the distance read from it, a node placed whole before what
    #: stands beneath it (:meth:`_build_rank`), a program before the strength and the weights
    #: its outputs are, a re-oriented chain before the constraints that hold an
    #: offset to it, and what acts before what is kept at its place beside it.
    _RANK: Dict[str, int] = {
        "points/skin": 0,
        "transform/spline_ik": 2,
        "transform/surface": 3,
        "transform/matrix": 3,
        "channel/program": 4,
        "transform/ik": 5,
        "channel/expr": 7,
        "channel/linear": 7,
        "channel/curve": 7,
        "idle/stack": 8,
    }

    def _build_rank(self, record: Any, solved: Set[str]) -> Tuple[int, bool, int]:
        """When *record* is built, among all: by its op
        (:attr:`_RANK`), and one that holds a joint an IK turns (*solved*) before that IK, which is
        solved on another chain where something holds its own (:meth:`_build_ik`). Of those,
        an aim last: Blender solves a node's constraints in their order, and an aim turns the
        node by where it stands, which those that place it say (Maya's have no order). Of solves
        that share joints the last first (``rank``): Blender solves a bone by the first of its IKs."""
        late = -int(record.params.get("rank", 1) or 1) if record.op in ("ik", "spline_ik") else 0
        if record.key == "transform/path" and record.target.get("channels") == ["world"]:
            return 1, False, late
        if record.key == "transform/matrix" and "offset_parent" not in (record.target.get("channels") or ("offset_parent",)):
            return (1 if record.target["channels"] == ["world"] else 2), False, late  # what hangs under a node placed whole counts from it so
        rank = self._RANK.get(record.key, 6)
        if rank == 6 and record.shape == "transform":
            rank = rank if solved.isdisjoint(record.target_ids()) else 4
        return rank, record.op == "aim", late

    def _build_order(self, rig: Any, record_ids: Iterable[str]) -> List[Any]:
        """The records of *rig* that *record_ids* name, as they are built: by
        :meth:`_build_rank`, and each after those that make what it reads and nothing else
        holds, a program's outputs or a derived node, read through channel records too, whose
        math it takes into its own (:meth:`_feeding`), and after those that hold the handle its
        solve stands (:meth:`_on_handle`)."""
        makers: Dict[str, Any] = {}  # by the node each makes
        feeders: Dict[str, Any] = {}  # by the plug each feeds
        for record in rig.records:
            if record.shape == "channel" and record.op != "program":
                feeders[record.target] = record
            else:
                makers.update((node_id, record) for node_id in record.target_ids() if record.op == "program" or node_id.startswith("#"))

        def made_of(record: Any, through: Set[str]) -> Iterator[Any]:
            yield from (makers[node_id] for node_id in record.source_ids() if node_id in makers)
            yield from self._on_handle(record) if record.stood_ids() else ()  # its solve stands its handle over what else would
            plugs = [source["plug"] for source in record.sources if "plug" in source] + [plug for _path, plug in record.plug_paths()]
            for feeder in (feeders[plug] for plug in plugs if plug in feeders):
                if feeder.id not in through:
                    through.add(feeder.id)
                    yield from made_of(feeder, through)

        records = [record for record in map(rig.record, record_ids) if record is not None]
        solved = {node_id for record in rig.records if record.key == "transform/ik" for node_id in record.turned_ids()}
        ranked = sorted(records, key=lambda record: self._build_rank(record, solved))
        return ptk.RigGraph.in_turn(ranked, lambda record: made_of(record, set()))

    @contextmanager
    def scope(self):
        """Yield with every touched object evaluable AND the scene's frame
        restored afterwards -- the two things a measurement needs and must not
        leave behind (:meth:`evaluable`; schema 15.5) --, and what runs past an end of its
        curve where Blender will have it once the curve is drawn as it was
        (:meth:`RigGraphExtractor.gone_on`)."""
        import bpy

        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        with CoreUtils.preserved_frame(), self.evaluable(), RigGraphExtractor.gone_on(bpy.context.scene.objects, self._drawn_in) as self._stand:
            try:
                yield
            finally:
                self._stand = None

    @contextmanager
    def playing(self):
        """A run of frames read of the rig as it stands (:meth:`sample_world`): what has to be settled at each is
        so apart from the scene (``CoreUtils.frames_played``)."""
        self._play_fallen()
        with CoreUtils.frames_played() as go:
            self._played = None, go
            try:
                yield
            finally:
                self._played = None

    @staticmethod
    def linear_unit() -> float:
        """The meters in one Blender unit of the scene."""
        return Units.metres_per("internal")

    @staticmethod
    def up_axis() -> str:
        """Blender is Z-up."""
        return "z"

    def sample_world(
        self, node_id: str, frame: int
    ) -> Optional[Tuple[float, float, float]]:
        """The world position of what *node_id* names at *frame* -- an object's
        origin, or a joint's pose-bone head -- or ``None`` when the id resolves to
        nothing measurable. The sampler ``pythontk.RigVerify.verify_plan`` reads;
        bones are half the production module's targets, and a sampler that could
        not see them passed every one of them vacuously."""
        matrix = self._sampled_matrix(node_id, frame)
        return None if matrix is None else tuple(matrix.translation)

    def sample_axes(self, node_id: str, frame: int) -> Optional[List[Tuple[float, ...]]]:
        """The world axes of what :meth:`sample_world` measures, at *frame*
        (``[x axis, y axis, z axis]``), or ``None``: what
        ``pythontk.RigVerify.verify_plan`` measures a node's turn by."""
        matrix = self._sampled_matrix(node_id, frame)
        return None if matrix is None else [tuple(matrix.col[i][:3]) for i in range(3)]

    #: The frame the rig was last taken to for a measure, as it stands now, and what takes it to one; None once built on.
    _played: Optional[Tuple[Optional[float], Callable[..., None]]] = None

    #: What stands the rig as it is measured once it is at a frame (:meth:`scope`).
    _stand: Optional[Any] = None

    def _sampled_matrix(self, node_id: str, frame: float) -> Any:
        """The world matrix of what *node_id* names, evaluated at *frame*:
        an object's, or a joint's pose bone; ``None`` when it names nothing."""
        import bpy

        self._play_fallen()
        scene = bpy.context.scene
        at, go = self._played or (None, None)
        if (at, scene.frame_current_final) != (frame, frame):
            go = go or CoreUtils.frame_player(scene)
            go(math.floor(frame), frame - math.floor(frame))
            self._played = frame, go
        else:  # what was edited since has not been evaluated at this frame yet
            bpy.context.view_layer.update()
        self._all_known()
        if self._stand is not None:
            self._stand()
        obj = self._own_object(node_id)
        if obj is not None:
            return Carried.world(self._whole(obj))
        bone = self._bone(node_id)
        if bone is None:
            return None
        return self._world(*bone)

    #: Schema channel group -> the RNA paths the payload's keys live on.
    _KEY_PATHS: Dict[str, Tuple[str, ...]] = {
        "translate": ("location",),
        "rotate": ("rotation_euler", "rotation_quaternion"),
        "scale": ("scale",),
        "shear": tuple(f'["{name}"]' for name in ptk.MaNodes.CARRIED),
    }

    def _mute_given(self, node_id: str, name: str, axes: Collection[int]) -> None:
        """Mute the keys on *axes* of the vector *name* the node *node_id* arrived with, for
        the record being built, which holds them another way."""
        owner = self._own_object(node_id)
        for fc in Fcurves.get_fcurves(owner) if owner is not None else ():
            if fc.data_path == f'["{name}"]' and fc.array_index in axes and not fc.mute:
                fc.mute = True
                self._muted.setdefault(self._current or "", []).append((owner, fc))

    def _mute_target_keys(self, record: Any) -> None:
        """Mute the baked keys on every channel *record* now drives; of one its owner takes
        over what it holds of its own (``blend``), on its size alone, which nothing mixes but
        layers (``blend_adds``): the keys on the others are its owner's, and still play."""
        if record.shape == "channel" and record.params.get("blend_adds") is not None:
            return  # its node's own are added to what it gives, and still play
        wanted: List[Tuple[Any, str, Optional[int]]] = []
        channels = record.target.get("channels") if record.shape == "transform" else None
        if record.op in ("stack", "surface") or record.op == "matrix" and set(channels or ()) != set(ptk.RigGraph.OWN):
            return  # its owner's own channels play beneath it, keys and all
        if record.shape == "transform":
            target, moved = record.target, record.moved_ids()
            ids, turned = target.get("chain") or [target.get("id")], record.turned_ids()
            for node_id in ids:
                owner = self._own_object(node_id)
                bone = self._bone(node_id)
                prefix = ""
                if bone is not None and owner is None:
                    owner, prefix = bone[0], f'pose.bones["{bone[1]}"].'
                if owner is None:
                    continue
                part = "blend" in record.params
                sizes = (record.op != "ik" or node_id in turned) and (not part or "blend_adds" not in record.params)
                channels = [channel for channel in target.get("channels") or () if (sizes if channel == "scale" else not part and (channel != "rotate" or node_id in turned))]
                if record.op == "spline_ik" and node_id in moved and not part:
                    channels.append("translate")  # its solver stands the first joint on the curve
                for channel in dict.fromkeys(channels):
                    for path in self._KEY_PATHS.get(channel, ()):
                        wanted.append((owner, prefix + path, None))
        elif record.shape == "channel":
            node_id, channel = self._split(record.target)
            owner, switch = self._own_object(node_id), self._switch_slot(str(record.target))
            if switch is not None:
                wanted += [(switch[0], path, None) for path in switch[1]]
            elif owner is not None and channel in self._CHANNEL_PATH:
                # where the record drove it: a top-level object's source
                # axis lands on another (:meth:`_carried`)
                channel, _factor = self._carried(owner, channel, node_id)
                path, index = self._CHANNEL_PATH[channel]
                wanted.append((owner, path, index))
            elif owner is None and channel in self._CHANNEL_PATH:  # on the axis of its bone the build found its joint's along
                made = [edit.made for edit in self._created.get(self._current or "", ()) if edit.kind == "driver"]
                wanted += [(held.id_data, held.data_path, held.array_index) for held in made]
            elif owner is None and channel in RigUtils.bends():
                path, index = RigUtils.bends()[channel]
                wanted.append((self._bone(node_id)[0], f'pose.bones["{self._bone(node_id)[1]}"].{path}', index))
            elif not self._drawn_attr(channel):  # a property of its own, the node's or its bone's
                bone = self._bone(node_id) if owner is None else None
                holder = owner if bone is None else bone[0].pose.bones[bone[1]]
                name, at = (self._slot(holder, node_id, channel) or (channel, None)) if holder is not None else ("", None)
                if name:
                    wanted.append((owner or bone[0], f'["{name}"]' if bone is None else f'pose.bones["{bone[1]}"]["{name}"]', at))
        # An axis the record leaves the driven keeps its keys (:meth:`_skip_axes`).
        kept = set(self._kept.get(self._current or "", ()))
        self._angled.setdefault(self._current or "", set()).update((owner, path) for owner, path, _index in wanted if path.endswith('"].rotation_euler'))
        curves: Dict[Any, Dict[str, List[Any]]] = {}
        for owner, path, index in wanted:
            if owner not in curves:
                curves[owner] = {}
                for fc in Fcurves.get_fcurves(owner):
                    curves[owner].setdefault(fc.data_path, []).append(fc)
            for fc in curves[owner].get(path, ()):
                if index not in (None, fc.array_index) or (owner, path, fc.array_index) in kept:
                    continue
                # a hide key is muted already, for the build (:meth:`evaluable`)
                if not fc.mute or path in NodeSwitches.FLAGS:
                    fc.mute = True
                    self._muted.setdefault(self._current or "", []).append((owner, fc))

    def _switch_records(self, rig: Any, record_ids: Iterable[str]) -> Dict[str, Tuple[Tuple[Any, str], bool]]:
        """``{record id: ((object, bone name), whether it is that of what the node draws)}``:
        the switch each record of *record_ids* plays (:meth:`_switch_node`)."""
        out: Dict[str, Tuple[Tuple[Any, str], bool]] = {}
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None or record.shape != "channel":
                continue
            try:
                node = self._switch_node(str(record.target))
            except ptk.RigRefusal:  # its build says so
                continue
            if node is not None:
                out[record_id] = node, bool(self._drawn_attr(self._split(record.target)[1]))
        return out

    def _compose_switches(self, record_ids: Iterable[str]) -> None:
        """Have each node a record of *record_ids* shows and hides, and all it holds, hide
        with whatever else hides it (``NodeSwitches.compose``)."""
        played = [self._switched[record_id] for record_id in record_ids if record_id in self._switched]
        NodeSwitches.compose([node for node, drawn in played if not drawn], [node for node, drawn in played if drawn])

    def stands_for(self, record_id: str) -> Any:
        """The one thing the record *record_id* stands as here: the first constraint it
        made, else the object that wears a node tree it made (a program's host), else its
        first driver; ``None`` of a record that made none of these, or was taken back
        (:meth:`remove`). Each is what the extractor reads the record from again, and names
        in its provenance (``RigGraphExtractor.said_of``). What a link to something the
        record took in points at (``NodeUtils.link_to``)."""
        made = self._created.get(record_id, ())
        trees = [edit.made for edit in made if edit.kind == "node_group"]
        for kinds in (("constraint", "bone_constraint"), ("object",), ("driver",)):
            for edit in made:
                try:
                    wears = edit.kind != "object" or any(getattr(worn, "node_group", None) in trees for worn in edit.made.modifiers)
                except ReferenceError:  # gone since
                    continue
                if edit.kind in kinds and wears:
                    return edit.made
        return None

    def commit(self, record_id: str) -> int:
        """A verified record owns its channels: delete the payload's muted keys
        there, and leave what it turns as if no key had touched it: a bone
        turning as its joint does unkeyed (:meth:`_turn_unkeyed`), one that stands
        still by angles a quaternion is not read back as too, and no action
        on what holds no curve now. Returns the number of curves removed."""
        removed, turned, owners = 0, self._angled.pop(record_id, set()), []
        for owner, fc in self._muted.pop(record_id, []):
            anim = getattr(owner, "animation_data", None)
            if anim is None or anim.action is None:
                continue
            try:
                removed += bool(
                    CoreUtils._remove_fcurve(anim.action, anim.action_slot, fc)
                )
            except (ReferenceError, RuntimeError):
                continue
            if not any(owner == other for other in owners):
                owners.append(owner)
        record = self._rig.record(record_id)
        for node_id in self.turned_whole(record) if record is not None else ():
            bone = self._bone(node_id)
            if bone is not None:
                turned.add((bone[0], f'pose.bones["{bone[1]}"].rotation_euler'))
        for node_id in self._angles_read if turned else ():
            bone = self._bone(node_id)
            if bone is not None:
                turned.discard((bone[0], f'pose.bones["{bone[1]}"].rotation_euler'))
        for owner, path in turned:
            self._turn_unkeyed(owner, path)
        for owner in owners:
            action, slot = CoreUtils._animating(getattr(owner, "animation_data", None))
            if action is not None and not CoreUtils._slot_fcurves(action, slot):
                Fcurves._release_emptied([owner], [(action, slot)])
        return removed

    #: The records that give a node's turn whole, whatever its own channels hold.
    _TURNS_WHOLE = ("blend", "aim", "ik", "spline_ik", "path", "rivet", "character")

    @classmethod
    def turned_whole(cls, record: Any) -> List[str]:
        """The nodes whose turn *record* gives whole: a build leaves such a bone turned as one
        no key ever touched (:meth:`_turn_unkeyed`)."""
        return record.turned_ids() if record.op in cls._TURNS_WHOLE and (record.params or {}).get("blend", 1.0) == 1.0 else []

    @staticmethod
    def angles_read(records: Iterable[Any]) -> Set[str]:
        """The nodes a record of *records* reads an angle of, or the side those spell (``far``): a build leaves
        such a bone the angles it landed with, for a quaternion holds none to read."""
        records = list(records)
        plugs = (plug for record in records for plug in (*(plug for _path, plug in record.plug_paths()), *(source.get("plug") for source in record.sources)) if plug)
        sided = {source["id"] for record in records for source in record.sources if "far" in source}
        return sided | {node_id for node_id, channel in map(ptk.RigGraph.split_plug, plugs) if channel.startswith("rotate.")}

    def _turn_unkeyed(self, armature: Any, path: str) -> None:
        """Have the bone whose ``rotation_euler`` is *path* turn as one no key ever touched,
        now that no key or driver is left on it: by a quaternion, where its joint turns in
        Maya's own order (as arrival leaves such a joint, ``_NodeLanding._set``). The rig
        landed it in that order's Euler spelling, which it is built on, and which its limits go on reading it in.
        One a constraint leaves an angle of its own (:meth:`_skip_axes`) keeps the angles."""
        name = path.split('"')[1]
        joint = self._joints.get((armature, name))
        pose = armature.pose.bones.get(name)
        drivers = getattr(getattr(armature, "animation_data", None), "drivers", None) or ()
        if (
            pose is None
            or joint is None
            or joint[1] != [0, 1, 2]
            or len(pose.rotation_mode) != 3
            or any(fc.data_path == path for fc in (*Fcurves.get_fcurves(armature), *drivers))
            or any(holder == armature and own == path for left in self._kept.values() for holder, own, _index in left)
        ):
            return
        for con in pose.constraints:
            if con.type == RigUtils.LIMITS["rotation_euler"] and con.euler_order == "AUTO" and pose.rotation_mode != "XYZ":  # what it would read a quaternion in
                con.euler_order = pose.rotation_mode
        pose.rotation_mode = "QUATERNION"  # the same turn: setting the mode spells it again

    def again(self, record_ids: Sequence[str]) -> Dict[str, Optional[Exception]]:
        """Build each of *record_ids*, which did not play as its source, the other way there is: an
        IK's chain bent by Maya's own fold or by Blender's solver, a spline's laid by Maya's own
        stride (:meth:`_way_changed`), an aim told by a node tree (:meth:`_tell_aims`). Where a
        node stands is read as the rig was built, at the frame it was: the scene goes there once.

        Returns:
            dict: Each built again, one built anew beside those too, the way it stood, with the
                error of one that could not be; none that has no other way."""
        drivers = len(self._drivers)
        with self._far_ready(filter(None, map(self._rig.record, self._created))), CoreUtils.preserved_frame():
            CoreUtils.frame_player()(math.floor(self._built_at), self._built_at % 1.0)
            aims = [record for record in map(self._rig.record, record_ids) if self._aims_plainly(record)]
            told = {record.id for record in aims}  # built anew whole, by whatever other way there is for a part of it too
            made: Dict[str, Optional[Exception]] = {record_id: None for record_id in record_ids if record_id not in told and self._way_changed(record_id)}
            self._otherwise ^= made.keys()
            made.update(self._tell_aims(aims) if aims else {})
            self._tell_late()
            self._played = None
            if len(self._drivers) > drivers:
                RigUtils.refresh_drivers(list(dict.fromkeys(self._drivers[drivers:])))
            return made

    def _aims_plainly(self, record: Any) -> bool:
        """Whether *record* is an aim built as Blender's own constraint, which a node tree tells
        exactly where that is off (:meth:`_tell_aims`)."""
        return record.key == "transform/aim" and record.id in self._created and not self._aims_leaning(record)

    def _tell_aims(self, aims: Sequence[Any]) -> Dict[str, Optional[Exception]]:
        """Build the *aims* anew, each told by a node tree as Maya tells it (:meth:`_aim_seen`): where one
        points as its up says nothing of how the node stands, each constraint of Blender's turns
        by a rule of its own, which is Maya's in some such poses alone. A node so aimed is parted
        as it would have been from the start (:meth:`_break_cycles`), and what drives or reads it
        built anew with it, which reads its parts then. As :meth:`again` returns."""
        rig, held = self._rig, list(self._created)
        self._otherwise.update(record.id for record in aims)
        parted = lambda: {*self._heads, *self._turners}  # noqa: E731
        whole = {self._node_key(record.target["id"]) for record in aims} - parted()

        def beside(keys: Set[Optional[str]]) -> Set[str]:
            """The records that drive or read one of the nodes *keys*, or tell what they do in it."""
            named = lambda record: {*map(self._node_key, (*record.node_ids(), *record.hung_ids(), *record.seen_ids())), *self._keys_read(record)}  # noqa: E731
            return {record.id for record in rig.records if record.id in self._created and keys & named(record)}

        anew: Set[str] = set()
        for more in ({record.id for record in aims} | beside(whole), None):
            if more is None:  # what else is parted for what those are now
                before = parted()
                self._break_cycles(rig, held)
                more = (beside(parted() - before - whole) | self._cyclic.keys() & self._created.keys()) - anew
            for record_id in sorted(more, key=held.index, reverse=True):
                self._unbuild(record_id)
            anew |= more
        self._turners.update({key: None for key, turner in self._turners.items() if self._alive(turner) is None})
        self._hang_turners()
        self._evaluate()
        made = {record.id: self._built(record) for record in self._build_order(rig, [record_id for record_id in held if record_id in anew])}
        self._current = None
        return made

    def _way_changed(self, record_id: str) -> bool:
        """Bend the chain of the IK *record_id* the other way there is: by Maya's own fold where
        Blender's solver bent it, by that solver where the fold did; lay a spline's by Maya's own
        stride (:meth:`_lay_by_handle`). Whether it now is: a chain that rests straight has no fold."""
        if record_id in self._other_ways and record_id in self._created:
            (stays, still, lay), made = self._other_ways.pop(record_id), self._created[record_id]
            self._played, self._created[record_id] = None, made[:stays]
            self._undo(record_id, made[stays:])
            muted = self._muted.get(record_id, [])
            for _owner, fc in muted[still:]:
                fc.mute = False
            del muted[still:]
            self._current = record_id
            try:
                lay()
            except ptk.RigRefusal:  # what the group has no word for: the record goes
                return False
            finally:
                self._current = self._played = None
            return True
        fold, made = self._folds.get(record_id), self._created.get(record_id)
        if fold is None or made is None:
            return False
        begins = self._bent.pop(record_id, None)
        if begins is not None:
            self._played, self._created[record_id] = None, made[:begins]
            self._undo(record_id, made[begins:])
            return True
        self._current = record_id
        fold()
        self._current = self._played = None
        return True

    def _build_record(self, record: Any, method: str) -> None:
        """Build *record* by *method*, and set what stood in its place aside."""
        self._known.next_build()
        getattr(self, method)(record, record.params.copy())
        if record.id in self._led:
            self._lead(record)
        self._mute_target_keys(record)
        for node_id in record.target_ids():
            landed = self._landed(node_id)
            if landed is not None:
                self._known.built_on(landed.id_data, "" if landed == landed.id_data else landed.name)
        self._name_made(record)

    def _tell_late(self) -> None:
        """Have what reads what another record made read it as it is by now, whichever was built
        first: the drivers of a node's own channels (:meth:`_drive_own`), whether a ride rests
        (:meth:`_tell_rests`). It is no record's."""
        self._known.next_build()
        self._current = None
        self._drive_own()
        self._tell_rests()

    def _built(self, record: Any) -> Optional[Exception]:
        """Build *record*. Returns what stopped it, all it had made taken back (:meth:`remove`)."""
        method = self.REGISTRY.get(f"{record.shape}/{record.op}")
        self._current = record.id
        try:
            if method is None:
                raise ptk.RigRefusal(f"no builder registered for {record.shape}/{record.op}")
            for refused in (self._cyclic, self._refused):
                if record.id in refused:
                    raise ptk.RigRefusal(refused[record.id])
            for obj in filter(None, map(self._own_object, record.target_ids()) if self._turners else ()):
                self._whole(NodeUtils.held_by(obj))  # what a target hangs on stays while it is built on
            stays, still = len(self._created.get(record.id, ())), len(self._muted.get(record.id, ()))
            self._build_record(record, method)
            if record.id in self._parts_read:  # it tells a place's parts: Blender's own first
                self._other_ways.setdefault(record.id, (stays, still, functools.partial(self._build_apart, record, method)))
            if record.id in self._otherwise:  # it stood so before it was built anew
                self._way_changed(record.id)
        except Exception as error:  # noqa: BLE001 -- a build that fails is DATA
            self.remove(record.id)  # a half-built record leaves nothing behind
            return error
        return None

    def _build_apart(self, record: Any, method: str) -> None:
        """Build *record* reading each place's parts as Maya takes it apart (:meth:`_place_told`)."""
        self._parts_split.add(record.id)
        self._build_record(record, method)

    def remove(self, record_id: str) -> int:
        """Take back everything :meth:`build` created for *record_id* -- the
        demotion a failed verification applies (schema 9.4) -- and unmute the
        keys it had silenced, so no motion is lost. A helper, a tree or a driver
        another built record holds too stays with it (:meth:`_share`); an object
        taken back takes the data it alone used. Returns the count removed."""
        self._reglue_bones(record_id)
        self._fallen.append(record_id)
        return self._unbuild(record_id)

    def _unbuild(self, record_id: str) -> int:
        """Undo all that was made for *record_id*, which starts as if it never was built. Returns
        the count undone."""
        self._played = None
        self._angled.pop(record_id, None)
        for owner, fc in self._muted.pop(record_id, []):
            try:
                fc.mute = False
            except ReferenceError:
                continue
        for ways in (self._folds, self._bent, self._other_ways, self._solvers):
            ways.pop(record_id, None)
        self._parts_split.discard(record_id)
        self._hosts.pop(record_id, None)
        return self._undo(record_id, self._created.pop(record_id, []))

    def abandon(self) -> None:
        """Take back all of a build that could not be finished: each node its rig drives plays as
        the rig plays it, by its keys."""
        for record_id in {**self._muted, **self._created}:
            self.remove(record_id)
        self._fallen = []
        if self._key_unbuilt is not None:
            self._key_unbuilt(None)

    def _play_fallen(self) -> None:
        """Have what each record that fell since the last time drives, or stands, play as the rig
        plays it, and what it reads that no record does: those that fell together at once, before
        anything is measured on them again."""
        fallen, self._fallen = set(self._fallen), []
        if not fallen or self._key_unbuilt is None:
            return
        driven = {node_id for record in self._rig.records for node_id in (*record.target_ids(), *record.stood_ids())}
        parts = [part for record in self._rig.records if record.id in fallen for part in (*record.driven_parts(), *record.stood_ids(), *(node_id for node_id in record.source_ids() if node_id not in driven))]
        self._key_unbuilt(list(dict.fromkeys(parts)))
        self._played = None
        for obj in self._evaluable if self._hushed is not None else ():
            for fc in CoreUtils.animating_fcurves(obj):
                if fc.data_path in NodeSwitches.FLAGS and not fc.mute:
                    fc.mute = True
                    self._hushed.append(fc)

    def build(
        self,
        graph: Dict[str, Any],
        imported: Sequence[Any],
        landing: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Plan *graph* against :meth:`capability` and build what it allows.

        Parameters:
            graph: A RigGraph document (plain dict, the extractor's output).
            imported: The objects the payload import created -- what ids
                resolve against.
            landing: A ``pythontk.RigLanding``: how each node landed is
                measured against the source's axes first, and a bone the
                import re-pointed is turned back (:meth:`_turn_back`). None
                takes every node as landed as described.

        Returns:
            dict: ``built`` (record ids built), ``baked`` (node ids the plan
                or a failed build left to the bake), ``verify`` (the id of
                every built record the plan wants measured), ``exact`` (those of them :meth:`again` tells exactly
                another way), ``report`` (plan entries plus a ``failed`` entry per
                builder that raised) and ``plan`` (the plan as data).
        """
        import bpy

        rig = ptk.RigGraph.from_dict(ptk.RigGraph.solves_stated(graph))  # no HumanIK here: each part's solve is built
        plan = ptk.RigPlanner.plan(rig, ptk.RigCapability.from_dict(self.capability()))
        self._index(imported)
        self._note_joints(imported)
        self._tell(rig)
        self._networks_reset(rig)
        self._current = None  # what is made before the records is no record's
        self._drivers = []
        self._edits_none()
        self._muted, self._angled = {}, {}
        self._kept = {}
        self._freed = {}
        self._cyclic, self._heads, self._led, self._under = {}, {}, {}, {}
        self._turners = {obj.name: turner for obj, turner in NodeUtils.turners().items()}
        self._holders.update(self._thing("object", turner, None) for turner in self._turners.values())  # by the build that made each
        self._borne, self._keyed_heads, self._own_aims, self._own_angles, self._own_stands, self._own_paths, self._source_words = {}, {}, {}, {}, {}, {}, {}
        self._otherwise, self._built_at = set(), bpy.context.scene.frame_current_final
        self._beneath_none()
        self._settings_none()
        self._unread = set()
        self._known.built_on()
        self._stood = {}
        self._played = None
        self._turn_edit = ""
        self._collect_evaluable(rig, plan.build)
        self._feeds = self._feeding(rig, plan.build)
        self._homes = self._homes_of(rig, plan.build)
        live = [record for record in rig.records if record.id in plan.build]
        self._looped = self._come_back(rig, live)
        self._sized, self._stretched = (self._sizes_told(record for record in live if (record.key == "transform/ik") == bent) for bent in (False, True))
        self._even, self._angles_read = {}, self.angles_read(rig.records)
        self._switched = self._switch_records(rig, plan.build)
        self._compose_switches(self._switched)  # each stands where its record finds it
        self._fallen = [record.id for record in rig.records if record.id not in plan.build]
        self._play_fallen()  # what the plan leaves plays from here on, as what is keyed does
        built: List[str] = []
        baked: List[str] = list(plan.bake)
        report: List[Dict[str, Any]] = [e.to_dict() for e in plan.report]
        edits: List[str] = []
        with self.evaluable(), self._far_ready(live):
            turned = self._turn_back(rig, plan.build, landing)
            if turned:
                # World-neutral and kept whatever survives, so it is stated.
                self._turn_edit = self._turns_stated(turned)
                edits.append(self._turn_edit)
            freed = self._free_bones(rig, plan.build)
            if freed:
                # Outlives the build for every record that survives, so it is
                # stated rather than left for the user to discover.
                edits.append(
                    f"{freed} connected bone(s) unglued from their parent's tail "
                    "so a constraint can place their heads"
                )
            self._lay_under(rig, plan.build)
            self._break_cycles(rig, plan.build)
            self._hang_turners()
            if landing is not None:
                # How each sampled node stands now, spelled as its records need it and
                # before one drives it: the check measures its turn from here, so a
                # record that turns its node at this frame too is a miss.
                with CoreUtils.preserved_frame(), self._taking_all(live):
                    landing.axes_before(self.sample_axes, landing.axes)
            self._played = None
            for record in self._build_order(rig, plan.build):
                error = self._built(record)
                if error is not None:
                    baked.extend(n for n in record.baked_ids() if n not in baked)
                    report.append(ptk.RigVerify.unbuilt(record, error))
                    continue
                built.append(record.id)
            self._tell_late()
        if self._owned:
            # World-neutral, so it stands whatever survives verification.
            edits.append(
                f"{len(self._owned)} top-level object(s) "
                f"({', '.join(o.name for o in self._owned)}) hold the import's turn "
                "in their delta rotation, so their rotation channels are the source's own"
            )
        self._evaluate()  # who asked for it finds each thing where it stands, and each driver told anew: one that divides by nothing yet is not tried
        if self._drivers:
            RigUtils.refresh_drivers(list(dict.fromkeys(self._drivers)))
        self._say_joints()
        verify = [record_id for record_id in built if record_id in plan.verify]
        return {
            "built": built,
            "baked": baked,
            "verify": verify,
            "exact": [record_id for record_id in verify if self._aims_plainly(rig.record(record_id))],
            "report": report,
            "plan": plan.to_dict(),
            "edits": edits,
        }
