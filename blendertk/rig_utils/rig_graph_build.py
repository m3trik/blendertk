# !/usr/bin/python
# coding=utf-8
"""Build a RigGraph in Blender -- phase 3 of the rig-transfer stack.

The planner (``pythontk.RigPlanner``) decides what this target can build from
a graph and what must be baked; this module is the target. It composes the
rig primitives ``RigUtils`` already has -- a Maya ``parentConstraint`` is a
``CHILD_OF``, an ``aimConstraint`` a ``TRACK_TO``, a set-driven key a driver
whose own F-curve holds the keys, an ``ikSplineSolver`` a ``SPLINE_IK`` -- and
declares what it built as data the planner reads (:meth:`capability`).

Fidelity is EARNED (schema section 9.1). No conformance fixture vouches for
any op yet, so every entry grades ``approximate`` and the planner attaches
``verify`` to every record it builds: a built constraint is measured against
the source's sampled points (``pythontk.RigVerify``) before it is trusted,
never assumed equivalent because its name matches.

Identity is the node's path in its source. An FBX keeps only the leaf, so ids
resolve by leaf, the importer's ``.NNN`` collision suffixes stripped as the
manifest appliers strip them, and nodes sharing one by their ancestors. Joints
arrive as bones of an imported armature and resolve by bone name.

``import bpy`` is deferred into the call bodies (no import side effects), so
the surface resolves under headless ``--background`` and in plain-venv tests.
"""

from __future__ import annotations

import math
import re
from contextlib import contextmanager
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.rig_utils._rig_graph_networks import _RigGraphNetworksInternal


class _RigGraphBuilderInternal(_RigGraphNetworksInternal):
    """Resolution and the per-op builders (utility-node networks: the mixin)."""

    #: Maya axis vector -> Blender TRACK_TO axis enums.
    _TRACK_AXIS: Dict[Tuple[int, int, int], str] = {
        (1, 0, 0): "TRACK_X",
        (0, 1, 0): "TRACK_Y",
        (0, 0, 1): "TRACK_Z",
        (-1, 0, 0): "TRACK_NEGATIVE_X",
        (0, -1, 0): "TRACK_NEGATIVE_Y",
        (0, 0, -1): "TRACK_NEGATIVE_Z",
    }
    _CHANNEL_PATH: Dict[str, Tuple[str, Optional[int]]] = {
        "translate.x": ("location", 0),
        "translate.y": ("location", 1),
        "translate.z": ("location", 2),
        "rotate.x": ("rotation_euler", 0),
        "rotate.y": ("rotation_euler", 1),
        "rotate.z": ("rotation_euler", 2),
        "scale.x": ("scale", 0),
        "scale.y": ("scale", 1),
        "scale.z": ("scale", 2),
    }
    _TRANSFORM_VAR: Dict[str, str] = {
        "translate.x": "LOC_X",
        "translate.y": "LOC_Y",
        "translate.z": "LOC_Z",
        "rotate.x": "ROT_X",
        "rotate.y": "ROT_Y",
        "rotate.z": "ROT_Z",
        "scale.x": "SCALE_X",
        "scale.y": "SCALE_Y",
        "scale.z": "SCALE_Z",
    }

    def __init__(self, made: Optional[Mapping[str, Tuple[str, str]]] = None) -> None:
        """
        Parameters:
            made: ``{a node's path in the file it was read from: (object name, bone
                name or "")}``: what the scene's maker made of each node, where it
                says (``MaMaking.land``). A record's id is then met with that alone;
                a carrier whose importer says nothing is met by name.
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
        self._drivers: List[Any] = []
        #: What each record's build created, so a verify miss can take it back
        #: (schema 9.4): ``{record id: [("constraint", owner, con) | ("driver", owner, fcurve)]}``.
        self._created: Dict[str, List[Tuple[str, Any, Any]]] = {}
        #: The payload's own baked keys on channels a built record now drives,
        #: MUTED for the verify step: the carrier bakes constrained motion too,
        #: and a fresh constraint composed on top of those keys is a double
        #: transform (217/217 production blends diverged before this). A pass
        #: deletes them (:meth:`commit`); a miss unmutes them (:meth:`remove`).
        self._muted: Dict[str, List[Any]] = {}
        #: Bones a built record targets that arrived CONNECTED (head glued to the
        #: parent's tail -- no constraint can place such a head), unglued by
        #: :meth:`_free_bones` for the build: ``(armature, bone) -> record ids``.
        #: :meth:`remove` re-glues one once no built record needs it.
        self._freed: Dict[Tuple[Any, str], set] = {}
        #: Every object a built record touches (targets, spaces, their
        #: armatures), for :meth:`evaluable`.
        self._evaluable: List[Any] = []
        self._current: Optional[str] = None
        #: Objects an object-level cycle put on a TWIN (:meth:`_break_cycles`):
        #: ``{object name: twin}``, and ``{record id: object name}`` for the
        #: records built on it.
        self._twins: Dict[str, Any] = {}
        self._twinned: Dict[str, str] = {}
        #: Records in an object-level cycle no twin breaks, with the reason
        #: they go to the bake: built, they would read a step late.
        self._cyclic: Dict[str, str] = {}
        #: Records touching a node that landed turned off its source's axes,
        #: with the reason they go to the bake (:meth:`_turn_back`).
        self._refused: Dict[str, str] = {}
        #: Bones turned back to their source's axes, the armatures whose glue a turn
        #: lifted, and the edit that states the turns (:meth:`_turn_back`, :meth:`settle`).
        self._turned: Dict[Tuple[Any, str], Tuple[Any, List[str]]] = {}
        self._unglued: Dict[Any, Set[str]] = {}
        self._turn_edit = ""
        #: Names of the objects made or placed since the scene was last
        #: evaluated: their world matrix is not read yet (:meth:`_world`).
        self._unread: Set[str] = set()
        #: What a build made in a node's place, by its name: ``(it, the node)``.
        self._stood: Dict[str, Tuple[Any, Any]] = {}

    # ------------------------------------------------------------ resolution
    def _index(self, imported: Sequence[Any]) -> None:
        """One lookup for the run: leaf name -> its objects, and bone name ->
        (armature, bone) for every imported armature."""
        self._by_leaf.clear()
        self._bones.clear()
        for obj in imported:
            try:
                name = obj.name
            except ReferenceError:
                continue
            self._by_leaf.setdefault(re.sub(r"\.\d+$", "", name), []).append(obj)
            if getattr(getattr(obj, "data", None), "bones", None) is not None:
                for bone in obj.data.bones:
                    self._bones.setdefault(
                        re.sub(r"\.\d+$", "", bone.name), (obj, bone.name)
                    )

    def _tell(self, rig: Any) -> None:
        """Which object, or bone, each node of *rig* is, where the scene's maker said
        what it made of the node's path (:attr:`_made`)."""
        import bpy

        self._told = {}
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
                name = re.sub(r"\.\d+$", "", cur.name)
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

    def _anchor(self, node_id: str, position: bool = False) -> Tuple[Any, Optional[str]]:
        """``(target, subtarget)`` for a constraint source: an object, or the
        armature + bone name when the id names a joint (joints arrive as bones),
        or the helper holding a re-oriented bone's source frame. An object on a
        twin (:meth:`_break_cycles`) is read through its twin, unless the
        reader wants only where it stands (*position*): the object itself."""
        obj = self._own_object(node_id)
        if obj is not None:
            twin = None if position else self._twins.get(obj.name)
            return (twin or obj), None
        bone = self._bone(node_id)
        if bone is not None:
            frame = self._source_frame(bone)
            return (frame, None) if frame is not None else bone
        raise LookupError(f"no imported object or bone for {node_id!r}")

    def _constrain_to(
        self,
        node_id: str,
        ctype: str,
        target: Any,
        subtarget: Optional[str] = None,
        **props: Any,
    ) -> Any:
        """One constraint on the object OR pose bone *node_id* names, bound to
        *target* (+ *subtarget* bone); tracked for :meth:`remove`."""
        from blendertk.rig_utils._rig_utils import RigUtils

        if subtarget is not None:
            props["subtarget"] = subtarget
        owner = self._own_object(node_id)
        if owner is not None and self._twinned.get(self._current or "") == owner.name:
            owner = self._twins[owner.name]
        if owner is not None:
            return self._track(
                "constraint", owner, RigUtils._constraint(owner, ctype, target, **props)
            )
        bone = self._bone(node_id)
        if bone is None:
            raise LookupError(f"no imported object or bone for {node_id!r}")
        armature, name = bone
        con = RigUtils.add_bone_constraint(
            armature, name, ctype, target=target, **props
        )
        return self._track("bone_constraint", armature.pose.bones[name], con)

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
        against the source's own axes (``pythontk.RigLanding``; schema 15.14),
        so every record builds on the joint as the source holds it. The import
        points a bone at its children by swapping its axes. One whose records
        can take that turn stays pointed (:attr:`_pointed`); any other is
        turned back onto its joint's axes (:meth:`_needs_axes`), which a swap
        lets be exact: the rest turns, and each pose channel and key is
        relabeled. A node that landed turned any other way refuses every record
        touching it: built on a guess, it would be wrong. Returns the bones
        turned back."""
        from mathutils import Matrix
        from pythontk import RigLanding

        from blendertk.core_utils._core_utils import CoreUtils

        self._refused: Dict[str, str] = {}
        self._turned: Dict[Tuple[Any, str], Tuple[Any, List[str]]] = {}
        self._unglued: Dict[Any, Set[str]] = {}
        if landing is None:
            return 0
        records = [record for record in map(rig.record, record_ids) if record is not None]
        touched = {record.id: record.framed_ids() for record in records}
        nodes = {node_id for ids in touched.values() for node_id in ids}
        with CoreUtils.preserved_frame():
            corrections = landing.measure(self.sample_axes, nodes)
        needs_axes = self._needs_axes(records)
        turned: Dict[Any, Dict[str, Any]] = {}
        refused: Dict[str, str] = {}
        for node_id, correction in corrections.items():
            if RigLanding.is_identity(correction):
                continue
            bone = self._bone(node_id) if self._own_object(node_id) is None else None
            if bone is not None and RigLanding.swap(correction) is not None:
                if node_id not in needs_axes:
                    self._pointed[bone] = Matrix(RigLanding.frame(correction)).to_4x4()
                    continue
                turned.setdefault(bone[0], {})[bone[1]] = correction
                self._turned[bone] = (correction, [r for r, ids in touched.items() if node_id in ids])
            else:
                refused[node_id] = (
                    f"{node_id.rsplit('/', 1)[-1]} landed turned off its source's axes "
                    "(no swap of them), so no record can read it as the source holds it"
                )
        for record_id, ids in touched.items():
            reasons = [refused[n] for n in ids if n in refused]
            if reasons:
                self._refused[record_id] = reasons[0]
        for armature, bones in turned.items():
            self._swap_back(armature, bones)
        return sum(len(bones) for bones in turned.values())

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

    @classmethod
    def _needs_axes(cls, records: Sequence[Any]) -> Set[str]:
        """The nodes *records* need standing on their own axes: each one a
        record turns by an axis of its own, or reads a plug of. What a matrix
        record re-homes needs none (its channels, and whatever reads or drives
        them, move to a helper: :meth:`_build_matrix`), and neither does one
        that is only read whole (:meth:`_source_frame`), placed whole
        (:meth:`_placed_whole`), or driven channel by channel (each is one of
        the bone's: :meth:`_landed_axis`)."""
        homed = {
            node_id
            for record in records
            if record.key == "transform/matrix"
            for node_id in record.target_ids()
        }
        needs: Set[str] = set()
        for record in records:
            if (
                record.shape == "transform"
                and record.key != "transform/matrix"
                and not cls._placed_whole(record)
            ):
                needs.update(record.target_ids())
            plugs = {cls._split(plug)[0] for _path, plug in record.plug_paths()}
            plugs.update(cls._split(s["plug"])[0] for s in record.sources if s.get("plug"))
            needs |= plugs - homed
        return needs

    @staticmethod
    def _placed_whole(record: Any) -> bool:
        """Whether *record* gives its target a place and a turn as a whole (a
        parent, point or orient constraint), whatever way its axes point. A
        scale is given axis by axis."""
        return record.key == "transform/blend" and "scale" not in (
            record.target.get("channels") or ()
        )

    def _source_frame(self, bone: Tuple[Any, str]) -> Any:
        """The helper standing as the joint *bone* (``(armature, name)``) does
        in the source, where the bone points another way; None where it does
        not. A bone left pointed gets one riding it when a record first reads
        it."""
        frame = self._frames.get(bone)
        turn = self._pointed.get(bone) if frame is None else None
        if turn is None:
            return frame
        armature, name = bone
        frame = self._helper(f"{name}.frame", parent=armature)
        frame["rig_graph"] = "frame"  # the extractor reads the bone it rides
        frame.parent_type, frame.parent_bone = "BONE", name
        frame.matrix_parent_inverse = self._hold(armature, name).inverted_safe()
        frame.matrix_basis = armature.matrix_world @ armature.pose.bones[name].matrix @ turn
        self._frames[bone] = frame
        return frame

    def settle(self, result: Dict[str, Any]) -> int:
        """Point each bone again that was turned back for records none of which
        is left in *result*'s ``built``: it plays its bake, and nothing reads
        its joint's axes. Returns the bones pointed."""
        from blendertk.rig_utils._rig_utils import RigUtils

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
        edits = result.get("edits") or []
        for index, edit in enumerate(edits):
            if edit == self._turn_edit and again:
                self._turn_edit = self._turns_stated(len(self._turned))
                edits[index : index + 1] = [self._turn_edit] if self._turned else []
                break
        return sum(map(len, again.values()))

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
        object riding it keeps its world place."""
        import bpy
        from mathutils import Matrix

        from pythontk import RigLanding

        from blendertk.rig_utils._rig_utils import RigUtils

        # index map per bone: new component i <- old component k, signed
        moves = {}
        for name, correction in bones.items():
            swap = RigLanding.swap(correction)
            moves[name] = [("xyz".index(swap[a][0]), swap[a][1]) for a in "xyz"]
        riders = [
            (o, o.matrix_world.copy(), o.matrix_basis.copy(), o.matrix_parent_inverse.copy())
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
            for name, correction in bones.items():
                edit[name].matrix = edit[name].matrix @ Matrix(RigLanding.frame(correction)).to_4x4()
        for name, move in moves.items():
            pose = armature.pose.bones[name]
            old = {path: list(getattr(pose, path)) for path in self._AXIS_CHANNELS}
            if len(pose.rotation_mode) == 3:  # an Euler order: each letter follows its axis
                # first: setting the mode converts the values it finds
                letter = {"xyz"[k]: "xyz"[i] for i, (k, _) in enumerate(move)}
                pose.rotation_mode = "".join(letter[c] for c in pose.rotation_mode.lower()).upper()
            for path, (slots, signed) in self._AXIS_CHANNELS.items():
                new = list(old[path])
                for i, (k, sign) in enumerate(move):
                    new[slots[i]] = old[path][slots[k]] * (sign if signed else 1.0)
                setattr(pose, path, new)
        self._relabel_keys(armature, moves)
        bpy.context.view_layer.update()
        for obj, world, basis, inverse in riders:
            parent = obj.matrix_world @ basis.inverted() @ inverse.inverted()
            obj.matrix_parent_inverse = parent.inverted() @ world @ basis.inverted()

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
        from blendertk.anim_utils._anim_utils import AnimUtils

        prefix = {f'pose.bones["{name}"].': name for name in moves}
        retarget = []
        for fc in AnimUtils.get_fcurves(armature):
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
                for kp in fc.keyframe_points:
                    kp.co[1], kp.handle_left[1], kp.handle_right[1] = (
                        -kp.co[1],
                        -kp.handle_left[1],
                        -kp.handle_right[1],
                    )
            fc.update()

    def _free_bones(self, rig: Any, record_ids: Sequence[str]) -> int:
        """Unglue every connected bone a transform record in *record_ids*
        targets (chains included), one edit-mode session per armature; returns
        the count. A Maya joint translates on its own, so a freed bone is the
        faithful shape; a connected one has no head of its own to place, and
        every bone-owner blend on the production module diverged by exactly its
        parent's motion until this pre-pass existed."""
        from blendertk.rig_utils._rig_utils import RigUtils

        wanted: Dict[Any, Dict[str, set]] = {}
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None or record.shape != "transform":
                continue
            target = record.target
            for node_id in target.get("chain") or [target.get("id")]:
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

    #: Records a twin can carry: they turn or scale their owner and never
    #: move it, so a reader of the owner's POSITION may still read the owner.
    _TWINNABLE = ("transform/aim", "transform/blend")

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
        bone's parent bone or its armature)."""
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
            if parent is not None:
                edges.append((parent, key))
                todo.append(parent)
        return edges

    def _object_edges(
        self, rig: Any, record_ids: Sequence[str], twinned: Dict[str, str]
    ) -> List[Tuple[Tuple[str, bool], Tuple[str, bool]]]:
        """The object-level dependencies ``(source, owner)`` the build would
        make, each vertex ``(object name, on its twin)``: the records in
        *twinned* (``{record id: object name}``) built on their owner's twin,
        the twin reading its owner whole, and what reads a twinned object's
        position still reading the object."""
        twins = set(twinned.values())
        edges: List[Tuple[Tuple[str, bool], Tuple[str, bool]]] = []
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None:
                continue
            if record_id in twinned:
                owners = {(twinned[record_id], True)}
            else:
                owners = {(key, False) for key in map(self._node_key, record.target_ids()) if key}
            # A point constraint stands on its spaces (:meth:`_point_helpers`).
            point = record.key == "transform/blend" and set(
                record.target.get("channels") or ()
            ) == {"translate"}
            for node_id, channels in record.reads().items():
                key = self._node_key(node_id)
                if key is None:
                    continue
                vertex = (key, key in twins and not point and channels != {"translate"})
                edges.extend((vertex, owner) for owner in owners if owner != vertex)
        edges.extend(((key, False), (key, True)) for key in twins)
        keys = {key for edge in edges for key, _twin in edge}
        edges.extend(((a, False), (b, False)) for a, b in self._hierarchy_edges(keys))
        return edges

    def _twinnable(
        self, rig: Any, record_ids: Sequence[str], key: str, loop: set
    ) -> List[str]:
        """The records a twin of object *key* would carry to break *loop*
        (object names): every record driving *key* that reads the loop, when
        each of them is :attr:`_TWINNABLE` and writes no translate, and *key*
        is a plain object with no children (they would ride the untwinned
        object). Empty when a twin cannot break it there."""
        import bpy

        obj = bpy.data.objects.get(key)
        if obj is None or self._is_armature(obj) or obj.children:
            return []
        carried = []
        for record_id in record_ids:
            record = rig.record(record_id)
            if record is None or key not in map(self._node_key, record.target_ids()):
                continue
            if not any(self._node_key(n) in loop for n in record.reads()):
                continue
            writes = record.writes()
            if (
                record.key not in self._TWINNABLE
                or "translate" in writes
                or ptk.RigGraph.ALL in writes
            ):
                return []
            carried.append(record_id)
        return carried

    def _break_cycles(self, rig: Any, record_ids: Sequence[str]) -> List[str]:
        """Put an object that closes an OBJECT-level cycle on a twin, and name
        the objects put there.

        Blender evaluates an object whole, so two objects aiming at each other
        (a piston's ends, a telescope's) are a dependency cycle Blender reads
        a step late (measured: every pose but the first off), although no
        channel loops (the planner's test). A twin (a helper copying the
        object, then carrying its turning records) breaks it: what reads the
        object's position reads the object, which no longer depends on the
        loop; what reads its turn reads the twin. The object keeps its own
        rotation. Records in a loop no twin breaks fail (:attr:`_cyclic`) and
        go to the bake."""
        import bpy

        twinned: Dict[str, str] = {}
        while True:
            edges = self._object_edges(rig, record_ids, twinned)
            loops = [
                {key for key, _twin in component}
                for component in ptk.MathUtils.strongly_connected(edges)
                if len(component) > 1
            ]
            if not loops:
                break
            carried = next(
                (
                    (key, records)
                    for loop in loops
                    for key in sorted(loop)
                    if key not in twinned.values()
                    for records in [self._twinnable(rig, record_ids, key, loop)]
                    if records
                ),
                None,
            )
            if carried is None:
                for loop in loops:
                    names = sorted(key.replace(self._BONE_KEY, ":") for key in loop)
                    reason = (
                        f"{', '.join(names)} read each other whole, which "
                        "Blender evaluates a step late, and no twin breaks it"
                    )
                    for record_id in record_ids:
                        record = rig.record(record_id)
                        if record and loop & set(map(self._node_key, record.target_ids())):
                            self._cyclic[record_id] = reason
                break
            key, records = carried
            twinned.update({record_id: key for record_id in records})
        for key in sorted(set(twinned.values())):
            owner = bpy.data.objects[key]
            twin = self._helper(f"{owner.name}.twin")
            twin.constraints.new("COPY_TRANSFORMS").target = owner
            self._twins[key] = twin
        self._twinned = twinned
        return sorted(self._twins)

    def _reglue_bones(self, record_id: str) -> int:
        """Re-connect the bones only *record_id* had freed (its demotion)."""
        from blendertk.rig_utils._rig_utils import RigUtils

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
        frame (``AnimUtils.evaluable_override``): a hidden object is not
        evaluated, and rig internals are routinely hidden with keyed visibility
        -- measured: 210 production records "diverged" by exactly their own
        travel, on three runs, whatever the constraint was. Wraps the build
        (offsets are read at the build frame) and the engine's verify. It mutes
        the hide keys itself and gives them back at the end, so the ones a
        record silenced meanwhile (:meth:`_mute_target_keys`) are muted again;
        what a build put in a node's place is then hidden as that node is."""
        from blendertk.anim_utils._anim_utils import AnimUtils
        from blendertk.core_utils._core_utils import CoreUtils

        try:
            with AnimUtils.evaluable_override(self._evaluable):
                yield
        finally:
            for silenced in self._muted.values():
                for _owner, fc in silenced:
                    try:
                        fc.mute = True
                    except ReferenceError:
                        continue
            layer = CoreUtils.active_view_layer() if self._stood else None
            for obj, old in self._stood.values():
                try:
                    for flag in self.HIDE_FLAGS:
                        setattr(obj, flag, getattr(old, flag))
                    obj.hide_set(old.hide_get(view_layer=layer), view_layer=layer)
                except (ReferenceError, RuntimeError):  # taken back, gone, or in no view layer
                    continue

    def _evaluate(self) -> None:
        """Evaluate the scene: what was made since the last time has a world."""
        import bpy

        bpy.context.view_layer.update()
        self._unread.clear()

    def _world(self, obj: Any) -> Any:
        """The world matrix of *obj*. One made since the scene was last
        evaluated has none yet: it is read off what it hangs from, and the
        scene evaluated only where a constraint or a driver places it too. An
        evaluation per record was most of a large rig's build."""
        if obj.name not in self._unread:
            return obj.matrix_world.copy()
        if len(obj.constraints) or obj.animation_data is not None:
            self._evaluate()
            return obj.matrix_world.copy()
        if obj.parent is None:
            return obj.matrix_basis.copy()
        bone = obj.parent_bone if obj.parent_type == "BONE" else None
        return self._hold(obj.parent, bone) @ obj.matrix_parent_inverse @ obj.matrix_basis

    def _hold(self, obj: Any, bone: Optional[str] = None) -> Any:
        """The frame a child of *obj* hangs in: its own, or at the tail of its
        *bone*."""
        from mathutils import Matrix

        world = self._world(obj)
        if not bone:
            return world
        tail = Matrix.Translation((0.0, obj.data.bones[bone].length, 0.0))
        return world @ obj.pose.bones[bone].matrix @ tail

    def _world_matrix(self, node_id: str) -> Any:
        """The world matrix of what *node_id* names: an object's, a joint's
        pose-bone head frame (a re-oriented one's source frame), or a derived
        node's helper."""
        derived = getattr(self, "_derived", {}).get(node_id)
        if derived is not None:
            return self._world(derived)
        obj = self._own_object(node_id)
        if obj is not None:
            return self._world(obj)
        bone = self._bone(node_id)
        if bone is not None:
            frame = self._source_frame(bone)
            if frame is not None:
                return self._world(frame)
            armature, name = bone
            return (armature.matrix_world @ armature.pose.bones[name].matrix).copy()
        raise LookupError(f"no imported object or bone for {node_id!r}")

    def _space_helpers(
        self, node_id: str, spaces: Sequence[Tuple[str, Any]]
    ) -> List[Any]:
        """One SPACE HELPER per ``(source_id, frame)`` in *spaces*: an empty
        parented to the space (object, or armature + bone) that holds *frame*
        as a constant offset, so its world matrix is the space's world matrix
        carried through that offset -- Maya's constraint-target semantics."""
        import bpy

        owner = self._object(node_id) or (self._bone(node_id) or (None,))[0]
        collections = getattr(owner, "users_collection", None) or ()
        collection = collections[0] if collections else bpy.context.scene.collection
        helpers = []
        for source_id, frame in spaces:
            helper = bpy.data.objects.new(f"{node_id.rsplit('/', 1)[-1]}.space", None)
            self._undrawn(helper)
            helper["rig_graph"] = "space"  # the extractor folds it back into its space
            helper.hide_select = True
            collection.objects.link(helper)
            self._track("object", None, helper)
            helpers.append((helper, source_id, frame))
        self._ride(helpers)
        return [h for h, _source, _frame in helpers]

    def _point_helpers(
        self, node_id: str, source_ids: Sequence[str], maintain: bool
    ) -> Optional[List[Any]]:
        """One POINT HELPER per source of a point constraint: an empty that
        stands where the source stands plus a constant offset in the driven's
        parent space (the world at the top), Maya's pointConstraint. A rider
        (:meth:`_space_helpers`) carries its offset through the source's turn,
        so a segment hung between two aiming ends swung off their line as they
        turned (2.3 cm on a telescope at rest). ``None`` where the driven is not
        an object under an object (or the world) with a plain parent frame:
        the riders then."""
        import bpy
        from mathutils import Matrix, Vector

        obj = self._own_object(node_id)
        if obj is None:
            return None
        parent = obj.parent
        if parent is not None and (
            obj.parent_type != "OBJECT" or not self._is_identity(obj.matrix_parent_inverse)
        ):
            return None
        frame = (self._world(parent) if parent is not None else Matrix.Identity(4)).to_3x3()
        here = self._world_matrix(node_id).translation
        collections = obj.users_collection or (bpy.context.scene.collection,)
        helpers = []
        for source_id in source_ids:
            target, bone = self._anchor(source_id, position=True)
            helper = bpy.data.objects.new(f"{node_id.rsplit('/', 1)[-1]}.space", None)
            self._undrawn(helper)
            helper["rig_graph"] = "space"  # the extractor folds it back into its source
            helper.hide_select = True
            collections[0].objects.link(helper)
            self._track("object", None, helper)
            helper.parent = parent
            there = self._world_matrix(source_id).translation
            helper.location = (
                frame.inverted_safe() @ (here - there) if maintain else Vector((0.0, 0.0, 0.0))
            )
            stand = helper.constraints.new("COPY_LOCATION")
            stand.target, stand.use_offset = target, True
            if bone:
                stand.subtarget = bone
            if parent is not None:
                stand.owner_space = stand.target_space = "CUSTOM"
                stand.space_object = parent
            self._unread.add(helper.name)
            helpers.append(helper)
        return helpers

    def _ride(self, riders: Sequence[Tuple[Any, str, Any]]) -> None:
        """Parent each ``(helper, source_id, world)`` to what *source_id* names
        (an object, a bone, or a re-oriented bone's frame), holding *world* as
        its world matrix now, so it rides the source rigidly from here on."""
        for helper, source_id, world in riders:
            target, subtarget = self._anchor(source_id)
            helper.parent = target
            if subtarget is not None:
                helper.parent_type, helper.parent_bone = "BONE", subtarget
            helper.matrix_parent_inverse = self._hold(target, subtarget).inverted_safe()
            helper.matrix_basis = world
            self._unread.add(helper.name)

    # ------------------------------------------------------------ drivers
    def _track(self, kind: str, owner: Any, created: Any) -> Any:
        if self._current is not None:
            self._created.setdefault(self._current, []).append((kind, owner, created))
        return created

    @staticmethod
    def _split(plug: str) -> Tuple[str, str]:
        return ptk.RigGraph.split_plug(plug)

    # ------------------------------------------------------------ builders
    def _build_blend(self, record: Any, params: Dict[str, Any]) -> None:
        """parent/point/orient/scale constraint -> the driven REPLACES its
        transform with each space's world matrix carried through a constant
        offset (Maya's semantics), on an object or a pose bone alike.

        Not a CHILD_OF: that composes the space onto the owner's WORLD matrix,
        animated ancestors included, so a driven node under a moving group rode
        the motion twice (measured on the production module: every blend
        diverged by exactly its ancestor's travel). Each space gets a helper
        holding the offset (:meth:`_space_helpers`) and the driven copies the
        helper's world transform; N spaces stack by influence (1.0, then
        w_k / sum(w_1..w_k)) -- a sequential lerp is the weighted mean.

        A turn blends as ``params.interp`` says (absent: ``average``, Maya's
        default): ``average`` is the normalized weighted sum of the spaces'
        quaternions, which a stacked influence (a slerp) misses by up to a
        degree, so for two spaces the second rotation's influence is bent to
        land where the sum does (:meth:`_weight_driver`); ``shortest`` is the
        slerp itself."""
        target_id = record.target["id"]
        channels = frozenset(record.target.get("channels") or ("translate", "rotate"))
        # A parent constraint writes translate and rotate, never scale: a
        # COPY_TRANSFORMS carried a stretched space's scale onto what it drove.
        ctypes = {
            frozenset({"translate"}): ("COPY_LOCATION",),
            frozenset({"rotate"}): ("COPY_ROTATION",),
            frozenset({"scale"}): ("COPY_SCALE",),
            frozenset({"translate", "rotate"}): ("COPY_LOCATION", "COPY_ROTATION"),
        }.get(channels, ("COPY_TRANSFORMS",))
        maintain = params.get("maintain_offset", True)
        # A bone pointed another way than its joint is held as it points.
        bone = self._bone(target_id) if self._own_object(target_id) is None else None
        turn = self._pointed.get(bone)
        if turn is None:
            driven = self._world_matrix(target_id)
        else:
            driven = bone[0].matrix_world @ bone[0].pose.bones[bone[1]].matrix
            turn = turn.inverted()
        spaces = []
        for source in record.sources:
            frame = driven if maintain else self._world_matrix(source["id"])
            spaces.append((source["id"], frame if maintain or turn is None else frame @ turn))
        helpers = None
        if ctypes == ("COPY_LOCATION",) and params.get("compose") != "matrix":
            helpers = self._point_helpers(target_id, [s["id"] for s in record.sources], maintain)
        if helpers is None:
            helpers = self._space_helpers(target_id, spaces)
        weights = [s.get("weight", 1.0) for s in record.sources]
        plugged = any(isinstance(w, dict) for w in weights)
        average = (params.get("interp") or "average") == "average"
        bent = average and "COPY_ROTATION" in ctypes and len(helpers) == 2
        total = 0.0
        for index, (weight, helper) in enumerate(zip(weights, helpers)):
            total += 0.0 if isinstance(weight, dict) else float(weight)
            for ctype in ctypes:
                con = self._constrain_to(
                    target_id,
                    ctype,
                    helper,
                    influence=(float(weight) / total) if total and not plugged else 1.0,
                )
                if bent and index == 1 and ctype == "COPY_ROTATION":
                    self._weight_driver(con, record, index, turn=helpers)
                elif plugged:
                    self._weight_driver(con, record, index)
        if len(helpers) == 1 and not plugged:
            self._hand_moves(target_id, ctypes)

    def _hand_moves(self, node_id: str, ctypes: Sequence[str]) -> bool:
        """Let a hand still move the object *node_id*, which one space holds whole by
        *ctypes*: what it drives follows, as in Maya, where a constrained control is
        moved by hand. A Blender constraint that replaces lets nothing through.

        The object's own place and turn go to none and are added to the space's, so it
        stands where the space puts it until a hand moves it, and rides the space from
        there. True where it is so; a twin, a bone, and an object whose parent is
        unevenly sized (a turn read in its frame would lean) stay held outright.
        """
        from mathutils import Matrix

        owner = self._own_object(node_id)
        own = {"COPY_LOCATION", "COPY_ROTATION"}
        if owner is None or self._twinned.get(self._current or "") == owner.name or not own.issuperset(ctypes):
            return False
        parent, bone = owner.parent, owner.parent_bone if owner.parent_type == "BONE" else ""
        ahead = Matrix.Identity(4)  # what stands between the parent's frame and the object's own channels
        if parent is not None:
            if owner.parent_type not in ("OBJECT", "BONE"):
                return False
            sizes = self._hold(parent, bone or None).to_scale()
            if max(sizes) - min(sizes) > 1e-4 * max(abs(s) for s in sizes):
                return False
            tail = Matrix.Translation((0.0, parent.data.bones[bone].length, 0.0)) if bone else ahead
            ahead = tail @ owner.matrix_parent_inverse
        held = {con.type: con for con in owner.constraints if con.type in ctypes}
        was = owner.matrix_basis.copy()
        place, turn, size = was.decompose()
        back = ahead.inverted_safe()
        if "COPY_LOCATION" in held:
            place = back.translation
        if "COPY_ROTATION" in held:
            turn = back.to_quaternion()
        for con in held.values():
            if parent is not None:
                con.owner_space = con.target_space = "CUSTOM"
                con.space_object, con.space_subtarget = parent, bone
            if con.type == "COPY_LOCATION":
                con.use_offset = True
            else:
                con.mix_mode = "BEFORE"
        owner.matrix_basis = Matrix.LocRotScale(place, turn, size)
        self._track("reparent", owner, (parent, owner.matrix_parent_inverse.copy(), was))
        return True

    def _build_aim(self, record: Any, params: Dict[str, Any]) -> None:
        """``aimConstraint`` -> TRACK_TO, on Maya's terms (measured): the aim
        axis turns onto the target, then about itself until the up axis points
        as near the world-up reference as it can. Where the aim lies along
        that reference nothing is left to point, and Maya keeps the shortest
        turn from the owner's parent frame: the TRACK_TO works in a frame of
        its own (:meth:`_aim_space`) whose +Y is that turn's up, where a
        TRACK_TO falls back to. An up OBJECT is turned toward by a LOCKED_TRACK
        about the aim; an object's AXIS is the Z of a helper standing on the
        target; no reference (worldUpType none) is the shortest turn alone."""
        targets = [s for s in record.sources if s.get("role") == "target"]
        if not targets:
            raise LookupError("aim needs a 'target' source")
        node_id = record.target["id"]
        aim = self._sign(params.get("aim_axis"))
        up = self._sign(params.get("up_axis"))
        if sum(map(abs, aim)) != 1 or sum(map(abs, up)) != 1 or any(
            a and b for a, b in zip(aim, up)
        ):
            raise ValueError(f"aim axis {aim} and up axis {up} must be two different axes")
        track = self._TRACK_AXIS[aim]
        up_index = next(i for i, v in enumerate(up) if v)
        up_sign = float(up[up_index])
        target, bone = self._aim_point(node_id, targets)
        ref = params.get("up_ref") or {}
        kind = ref.get("kind")
        weight = targets[0].get("weight", 1.0) if len(targets) == 1 else 1.0
        influence = float(weight) if not isinstance(weight, dict) else 1.0
        if kind is None:  # worldUpType none: the shortest turn, none about the aim
            self._constrain_to(
                node_id, "LIMIT_ROTATION", None, owner_space="LOCAL", **self._rest_limit(node_id)
            )
            self._constrain_to(
                node_id, "DAMPED_TRACK", target, bone, track_axis=track, influence=influence
            )
            return
        up_enum = "UP_" + "XYZ"[up_index]
        if kind == "object_axis":
            holder = self._up_holder(record, ref, target, bone, up_sign)
            self._constrain_to(
                node_id,
                "TRACK_TO",
                holder,
                track_axis=track,
                up_axis=up_enum,
                use_target_z=True,
                influence=influence,
            )
            return
        vector = ref.get("vector") if kind == "axis" else None
        reference = self._scene_vector(vector or self._scene_up())
        space = self._aim_space(node_id, aim, up, reference * up_sign, target, bone)
        self._constrain_to(
            node_id,
            "TRACK_TO",
            target,
            bone,
            track_axis=track,
            up_axis=up_enum,
            owner_space="CUSTOM",
            target_space="CUSTOM",
            space_object=space,
            influence=influence,
        )
        if kind == "object":  # then about the aim, toward where the up object stands
            source = self._role_source(record, ref.get("role") or "up")
            up_obj, up_bone = self._anchor(source["id"], position=True)
            self._constrain_to(
                node_id,
                "LOCKED_TRACK",
                up_obj,
                up_bone,
                lock_axis="LOCK_" + "XYZ"[next(i for i, v in enumerate(aim) if v)],
                track_axis=self._TRACK_AXIS[up],
                influence=influence,
            )

    @staticmethod
    def _role_source(record: Any, role: str) -> Dict[str, Any]:
        source = next((s for s in record.sources if s.get("role") == role), None)
        if source is None:
            raise LookupError(f"aim's up reference names role {role!r}, no source has it")
        return source

    def _aim_point(
        self, node_id: str, targets: Sequence[Dict[str, Any]]
    ) -> Tuple[Any, Optional[str]]:
        """What an aim points at: its one target where it stands, or a helper
        at the weighted mean of several (Maya aims at the mean), each read for
        its position alone."""
        if len(targets) == 1:
            return self._anchor(targets[0]["id"], position=True)
        weights = [t.get("weight", 1.0) for t in targets]
        if any(isinstance(w, dict) for w in weights):
            raise ValueError("a driven weight on an aim of several targets")
        mean = self._helper(f"{node_id.rsplit('/', 1)[-1]}.aim_mean")
        total = 0.0
        for source, weight in zip(targets, weights):
            total += float(weight)
            obj, bone = self._anchor(source["id"], position=True)
            con = mean.constraints.new("COPY_LOCATION")
            con.target = obj
            if bone:
                con.subtarget = bone
            con.influence = float(weight) / total if total else 1.0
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
        Maya's identity for it. Under a parent the channels stay in the
        source's terms (its parent frame); a top-level object holds the
        import's turn in its own channels (:meth:`_carried`), so zero there
        is that turn."""
        obj = self._own_object(node_id)
        if obj is not None:
            if obj.parent is None:
                return self._g().to_3x3().normalized()
            if obj.parent_type == "OBJECT":
                return (self._world(obj.parent) @ obj.matrix_parent_inverse).to_3x3().normalized()
            return (obj.matrix_world @ obj.matrix_basis.inverted_safe()).to_3x3().normalized()
        bone = self._bone(node_id)
        if bone is None:
            raise LookupError(f"no imported object or bone for {node_id!r}")
        armature, name = bone
        pose = armature.pose.bones[name]
        return (
            armature.matrix_world @ pose.matrix @ pose.matrix_basis.inverted_safe()
        ).to_3x3().normalized()

    def _rest_limit(self, node_id: str) -> Dict[str, Any]:
        """LIMIT_ROTATION settings holding an owner at its zero rotation
        (:meth:`_rest_frame`), in its own channels: the import's turn on a
        top-level object, nothing elsewhere."""
        obj = self._own_object(node_id)
        top = obj is not None and obj.parent is None
        euler = self._g().to_3x3().normalized().to_euler() if top else (0.0, 0.0, 0.0)
        out: Dict[str, Any] = {}
        for axis, angle in zip("xyz", euler):
            out[f"use_limit_{axis}"] = True
            out[f"min_{axis}"] = out[f"max_{axis}"] = float(angle)
        return out

    def _aim_space(
        self,
        node_id: str,
        aim: Tuple[int, int, int],
        up: Tuple[int, int, int],
        reference: Any,
        target: Any,
        bone: Optional[str],
    ) -> Any:
        """The frame an aim's TRACK_TO works in: Z is the up *reference*
        (signed as the up axis is), Y the direction Maya leaves the up axis
        where the aim lies along that reference (the shortest turn from the
        owner's rest frame onto it; a half turn flips it, measured), and the
        matrix held exactly (a parent inverse under the identity helper), so a
        TRACK_TO that finds nothing to point falls back to that Y and no
        rounding of a quarter turn hides the case."""
        from mathutils import Matrix, Vector

        frame = self._rest_frame(node_id)
        aim_rest = (frame @ Vector(aim)).normalized()
        up_rest = (frame @ Vector([abs(v) for v in up])).normalized()
        reference = reference.normalized()
        here = self._world_matrix(node_id).translation
        there = (
            target.matrix_world @ target.pose.bones[bone].head if bone else self._world(target).translation
        )
        along = reference if (there - here).dot(reference) >= 0.0 else -reference
        cos = aim_rest.dot(along)
        if cos > 1.0 - 1e-9:
            fallback = up_rest
        elif cos < -1.0 + 1e-9:
            fallback = -up_rest
        else:
            fallback = aim_rest.rotation_difference(along) @ up_rest
        fallback = (fallback - reference * fallback.dot(reference)).normalized()
        columns = [fallback.cross(reference), fallback, reference]

        def snap(value: float) -> float:
            for exact in (0.0, 1.0, -1.0):
                if abs(value - exact) < 1e-6:
                    return exact
            return value

        matrix = Matrix(
            [[snap(columns[c][r]) for c in range(3)] for r in range(3)]
        ).to_4x4()
        space = self._helper(f"{node_id.rsplit('/', 1)[-1]}.aim_space", parent=self._identity())
        space.matrix_parent_inverse = matrix
        return space

    def _up_holder(
        self,
        record: Any,
        ref: Dict[str, Any],
        target: Any,
        bone: Optional[str],
        up_sign: float,
    ) -> Any:
        """A helper standing on the aim's target, its Z the up object's
        ``ref.axis`` (signed as the up axis is): what a TRACK_TO with
        ``use_target_z`` reads as up (worldUpType objectrotation)."""
        from mathutils import Vector

        source = self._role_source(record, ref.get("role") or "up")
        up_obj, up_bone = self._anchor(source["id"])
        axis = Vector([float(v) for v in ref.get("axis") or (0.0, 1.0, 0.0)]) * up_sign
        holder = self._helper(f"{record.target['id'].rsplit('/', 1)[-1]}.aim_up")
        holder.rotation_mode = "QUATERNION"
        holder.rotation_quaternion = Vector((0.0, 0.0, 1.0)).rotation_difference(axis)
        turn = holder.constraints.new("COPY_ROTATION")
        turn.target, turn.mix_mode = up_obj, "BEFORE"
        if up_bone:
            turn.subtarget = up_bone
        stand = holder.constraints.new("COPY_LOCATION")
        stand.target = target
        if bone:
            stand.subtarget = bone
        return holder

    @staticmethod
    def _sign(axis: Any) -> Tuple[int, int, int]:
        """A source axis vector rounded onto its nearest signed axis."""
        if not axis:
            return (0, 1, 0)
        return tuple(int(round(v)) if abs(v) >= 0.5 else 0 for v in axis)  # type: ignore[return-value]

    def _build_skin(self, record: Any, params: Dict[str, Any]) -> None:
        """``points/skin``: nothing to build -- the carrier ships a mesh skin as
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
            raise LookupError(f"no imported object for {target_id!r}")
        armatures = [
            bone[0]
            for bone in (self._bone(s["id"]) for s in record.sources if s.get("id"))
            if bone is not None
        ]
        bound = [
            m.object
            for m in getattr(obj, "modifiers", ())
            if m.type == "ARMATURE" and m.object is not None
        ]
        if armatures and any(a == b for a in armatures for b in bound):
            return
        raise LookupError(
            f"skin binding did not travel: {obj.name} has no armature modifier "
            f"for the record's {len(armatures)} resolvable influence(s)"
        )

    def _build_linear(self, record: Any, params: Dict[str, Any]) -> None:
        """``a * scale + offset``: one driver, as an expression is built."""
        scale, offset = (
            float(params.get("scale", 1.0)),
            float(params.get("offset", 0.0)),
        )
        self._build_expr(record, {"expr": f"a * {scale!r} + {offset!r}"})

    def _build_curve(self, record: Any, params: Dict[str, Any]) -> None:
        """A set-driven key -> a driver whose OWN F-curve remaps what drives
        it: a plug or a measure (a distance, an arc length), read in source
        units (:meth:`_bind_var`, as an expression's variables are), onto the
        target's (an angle in radians). A visibility is one on each flag
        (:attr:`HIDE_FLAGS`), hidden, at 1, where the curve is under a half.

        A ``bezier`` curve keeps each point's tangents (``[x, y, in, out]``,
        degrees), as Maya defines them (measured at 24 and 30 fps): the slope
        is ``fps * tan(angle)`` in the curve's own units, its x read as
        seconds at the source's frame rate, and a handle stands a third of
        the way to the next point, where a non-weighted tangent's does."""
        if self._split(record.target)[1] == "visibility":
            owner = self._shown(record.target)
            for flag in self.HIDE_FLAGS:
                self._remap(owner, flag, None, record.sources[0], params, -1.0, 1.5)
            return
        owner, path, index, factor = self._channel_target(record.target)
        unit = factor * (math.pi / 180.0 if path.endswith("rotation_euler") else 1.0)
        self._remap(owner, path, index, record.sources[0], params, unit)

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
        *params*' points over *source*, each value times *unit* plus *offset*."""
        from blendertk.rig_utils._rig_utils import RigUtils

        fc = RigUtils._driver_add(owner, path, index)
        fc.driver.type = "SCRIPTED"
        self._drivers.append(owner)
        self._track("driver", owner, fc)
        wrap = self._bind_var(fc, "a", source)
        fc.driver.expression = wrap.get("a", "{}").format("a")
        points = params.get("points") or []
        interp = "LINEAR" if params.get("interp") == "linear" else "BEZIER"
        fc.keyframe_points.add(len(points))
        keys = list(fc.keyframe_points)
        for kp, point in zip(keys, points):
            kp.co = (float(point[0]), float(point[1]) * unit + offset)
            kp.interpolation = interp
            kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        if interp == "BEZIER" and len(points) > 1 and all(len(p) >= 4 for p in points):
            fps = float(self._source.get("fps") or 24.0)
            xs = [float(p[0]) for p in points]
            gaps = [b - a for a, b in zip(xs, xs[1:])]
            for i, (kp, point) in enumerate(zip(keys, points)):
                before = gaps[i - 1] if i else gaps[0]
                after = gaps[i] if i < len(gaps) else gaps[-1]
                slope_in, slope_out = (fps * math.tan(math.radians(float(a))) * unit for a in point[2:4])
                x, y = kp.co
                kp.handle_left_type = kp.handle_right_type = "FREE"
                kp.handle_left = (x - before / 3.0, y - slope_in * before / 3.0)
                kp.handle_right = (x + after / 3.0, y + slope_out * after / 3.0)
        fc.update()

    def _build_spline_ik(self, record: Any, params: Dict[str, Any]) -> None:
        from blendertk.rig_utils._rig_utils import RigUtils

        chain = record.target.get("chain") or []
        curve = next((s for s in record.sources if s.get("role") == "curve"), None)
        bones = [self._bone(node_id) for node_id in chain]
        curve_obj = self._object(curve["id"]) if curve else None
        if len(chain) < 2 or None in bones or curve_obj is None:
            raise LookupError(
                "spline_ik needs an imported chain of bones and its curve"
            )
        if getattr(curve_obj, "type", "") != "CURVE":
            raise LookupError(
                f"spline_ik's curve {curve['id']!r} arrived as {curve_obj.type}, "
                "not a curve (no curve skin rebuilt it)"
            )
        armature = bones[0][0]
        names = [name for _arm, name in bones]
        self._mute_target_keys(record)  # or they turn the bones on their new axes
        self._orient_chain(armature, names)
        if self._spline_turns(params):
            self._spline_mechanism(record, armature, names, curve_obj, params)
            return
        # The source chain's JOINTS lie on the curve; its last joint is the
        # effector, not a bone along it: the constraint fits the bones before it.
        con = RigUtils.add_spline_ik(
            armature,
            names[-2],
            curve_obj,
            chain_count=len(names) - 1,
            y_scale_mode="BONE_ORIGINAL",
            xz_scale_mode="NONE",
            use_curve_radius=False,
        )
        self._track("bone_constraint", armature.pose.bones[names[-2]], con)

    def _build_ik(self, record: Any, params: Dict[str, Any]) -> None:
        """``ik`` -> an IK on the bone BEFORE the chain's end joint, the chain
        pointed joint to joint first (:meth:`_orient_chain`): Maya's solver
        puts the end JOINT on the goal and Blender's the constrained bone's
        tail, which the carrier lands along the joint's own axis, a bone's
        length off. A rotate-plane arm (three joints) bends as Maya's does:
        each turned bone's X is the normal of the plane the chain rests in,
        the middle joint turns about it alone, and the pole angle is the one
        that holds the pose the chain arrived in, so the chain's plane is the
        one through the pole."""
        from blendertk.rig_utils._rig_utils import RigUtils

        chain = record.target.get("chain") or []
        goal = next((s for s in record.sources if s.get("role") == "goal"), None)
        pole = next((s for s in record.sources if s.get("role") == "pole"), None)
        bones = [self._bone(node_id) for node_id in chain]
        goal_obj = self._object(goal["id"]) if goal else None
        if len(chain) < 2 or None in bones or goal_obj is None:
            raise LookupError("ik needs an imported chain of bones and its goal")
        twist = params.get("twist", 0.0)
        if isinstance(twist, dict) or abs(float(twist or 0.0)) > 1e-9:
            raise ValueError("ik: a twist about the chain is not built yet")
        armature = bones[0][0]
        names = [name for _arm, name in bones]
        bend = None
        hinged = params.get("solver") == "rotate_plane" and len(names) == 3
        if hinged:
            heads = [armature.data.bones[n].head_local for n in names]
            bend = (heads[1] - heads[0]).cross(heads[2] - heads[1])
            if bend.length <= 1e-9 * max((heads[2] - heads[0]).length ** 2, 1e-12):
                raise ValueError("ik: a straight rotate-plane chain bends no way of its own")
            bend.normalize()
        self._mute_target_keys(record)  # or they turn the bones on their new axes
        self._orient_chain(armature, names, tip=False, bend=bend)
        props: Dict[str, Any] = {"chain_count": len(names) - 1}
        pole_obj = self._object(pole["id"]) if pole else None
        if pole_obj is not None:
            props["pole_target"] = pole_obj
            props["pole_angle"] = self._pole_angle(armature, names[0], names[-2], pole_obj)
        con = RigUtils.add_bone_constraint(
            armature, names[-2], "IK", target=goal_obj, **props
        )
        self._track("bone_constraint", armature.pose.bones[names[-2]], con)
        if hinged:
            middle = armature.pose.bones[names[1]]
            self._track("attrs", middle, {"lock_ik_y": middle.lock_ik_y, "lock_ik_z": middle.lock_ik_z})
            middle.lock_ik_y = middle.lock_ik_z = True

    @staticmethod
    def _pole_angle(armature: Any, base: str, tip: str, pole: Any) -> float:
        """The pole angle that holds the pose the chain stands in now:
        Blender turns an IK chain about its root-to-goal axis until the base
        bone's X, turned this far about the bone, points into the plane
        through the pole, toward it. Read from the pose, not the rest."""
        import bpy

        bpy.context.view_layer.update()
        world = armature.matrix_world
        base_bone, tip_bone = armature.pose.bones[base], armature.pose.bones[tip]
        head = world @ base_bone.head
        along = world @ base_bone.tail - head
        side = (world.to_3x3() @ base_bone.matrix.col[0].xyz).normalized()
        normal = (world @ tip_bone.tail - head).cross(pole.matrix_world.translation - head)
        toward = normal.cross(along)
        angle = side.angle(toward)
        return -angle if side.cross(toward).dot(along) > 0 else angle

    def _build_path(self, record: Any, params: Dict[str, Any]) -> None:
        from blendertk.rig_utils._rig_utils import RigUtils

        target = self._object(record.target["id"])
        curve = next((s for s in record.sources if s.get("role") == "curve"), None)
        curve_obj = self._object(curve["id"]) if curve else None
        if target is None or curve_obj is None:
            raise LookupError("path needs an imported target and its curve")
        u = params.get("u", 0.0)
        con = RigUtils._constraint(
            target,
            "FOLLOW_PATH",
            curve_obj,
            use_curve_follow=bool(params.get("follow", True)),
            use_fixed_location=True,
            offset_factor=float(u) if not isinstance(u, dict) else 0.0,
        )
        con.forward_axis = {"x": "FORWARD_X", "y": "FORWARD_Y", "z": "FORWARD_Z"}.get(
            str(params.get("front_axis", "x")), "FORWARD_X"
        )
        self._track("constraint", target, con)


class RigGraphBuilder(_RigGraphBuilderInternal, ptk.HelpMixin):
    """Plan a RigGraph against Blender and build what the plan allows.

    Example:
        >>> result = RigGraphBuilder().build(graph_dict, imported)
        >>> result["built"], result["baked"]
        (['rec_001', ...], ['/rig/ghost', ...])
    """

    #: ``shape/op`` -> builder. Adding an op is one method and one entry here,
    #: plus its capability row in :meth:`capability` -- nothing else changes.
    REGISTRY: Dict[str, str] = {
        "transform/blend": "_build_blend",
        "transform/aim": "_build_aim",
        "transform/ik": "_build_ik",
        "transform/spline_ik": "_build_spline_ik",
        "transform/path": "_build_path",
        "transform/matrix": "_build_matrix",
        "channel/linear": "_build_linear",
        "channel/curve": "_build_curve",
        "channel/expr": "_build_expr",
        "points/skin": "_build_skin",
    }

    @classmethod
    def capability(cls) -> Dict[str, Any]:
        """What this target can build, as data the planner reads (section 9.2).

        The SHAPE of each entry (channels, roles, params) is declared here with
        the builder; its ``fidelity`` is a conformance result. No fixture has
        run against these builders yet, so every op is ``approximate`` -- an
        op with no fixture can be built but nothing vouches for it (9.1) --
        and the planner attaches ``verify`` to every record. ``plugs`` is empty
        for the same reason: a driven weight is honestly baked rather than
        built by a driver nobody has measured.

        Returns:
            dict: A capability manifest ``RigCapability.from_dict`` accepts.
        """
        import bpy

        approx = "approximate"
        return {
            "target": "blender",
            "target_version": bpy.app.version_string,
            "schema_version": 1,
            "shapes": ["transform", "channel", "points"],
            "ops": {
                "transform/blend": {
                    "fidelity": approx,
                    "channels": ["translate", "rotate", "scale"],
                    "roles": ["space"],
                    "params": {
                        "compose": ["matrix", "independent"],
                        "maintain_offset": True,
                        "skip": True,
                        # Two spaces' average exactly; more approximately (a slerp per step).
                        "interp": ["average", "shortest"],
                    },
                    # A driven weight drives its constraint's influence.
                    "plugs": ["sources.weight"],
                },
                "transform/matrix": {
                    "fidelity": approx,
                    "channels": ["offset_parent", "world"],
                    # An expression's variables, as `_Composition` names them.
                    "roles": list("abcdefghijlmnopqrstuvwxyz"),
                    "params": {"expr": True, "constants": True},
                    "plugs": [],
                },
                "transform/aim": {
                    "fidelity": approx,
                    "channels": ["rotate"],
                    "roles": ["target", "up"],
                    "params": {
                        "aim_axis": True,
                        "up_axis": True,
                        "up_ref.kind": ["axis", "object", "object_axis"],
                        "up_ref.role": True,
                        "up_ref.vector": True,
                        "up_ref.axis": True,
                    },
                    "plugs": [],
                },
                "transform/ik": {
                    "fidelity": approx,
                    "channels": ["rotate"],
                    "roles": ["goal", "pole"],
                    "params": {
                        "solver": ["rotate_plane", "single_chain", "two_bone"],
                        "twist": True,
                    },
                    "plugs": [],
                },
                "transform/spline_ik": {
                    "fidelity": approx,
                    "channels": ["rotate"],
                    "roles": ["curve", "up_start", "up_end"],
                    # A turning chain (an up reference, a roll or a twist) is
                    # built on a hidden twin chain: `_spline_mechanism`.
                    "params": {
                        "twist.distribution": ["linear"],
                        "twist.roll": True,
                        "twist.start": True,
                        "twist.end": True,
                        "aim_axis": True,
                        "up_axis": True,
                        "up_ref.kind": ["axis", "object_axis"],
                        "up_ref.role": True,
                        "up_ref.axis": True,
                        "up_ref.vector": True,
                        "up_ref.end.role": True,
                        "up_ref.end.axis": True,
                        "up_ref.end.vector": True,
                    },
                    # Each joint's roll is one driven constraint value.
                    "plugs": ["params.twist.roll", "params.twist.start", "params.twist.end"],
                },
                "transform/path": {
                    "fidelity": approx,
                    "channels": ["translate", "rotate"],
                    "roles": ["curve", "up"],
                    "params": {
                        "u": True,
                        "follow": True,
                        "front_axis": True,
                        "up_axis": True,
                        "bank": True,
                        "up_ref.kind": ["object"],
                        "up_ref.role": True,
                    },
                    "plugs": [],
                },
                "channel/linear": {
                    "fidelity": approx,
                    "params": {"scale": True, "offset": True},
                    "plugs": [],
                },
                "points/skin": {
                    "fidelity": approx,
                    "channels": [],
                    "roles": ["influence"],
                    # A MESH skin travels natively (USD skel / FBX skin -> an
                    # ARMATURE modifier) and is only CHECKED here; a curve,
                    # surface or lattice skin does not travel, so it is refused
                    # and its component bakes rather than driving a bake
                    # (schema 15.6).
                    # A curve skin is REBUILT from the record (its weights,
                    # bind matrices, rest points and method): the carrier lands
                    # a curve as an empty.
                    "params": {
                        "geometry": ["mesh", "curve"],
                        "weights": True,
                        "bind": True,
                        "rest_points": True,
                        "geom_matrix": True,
                        "method": ["classicLinear", "dualQuaternion"],
                    },
                    "plugs": [],
                },
                "channel/curve": {
                    "fidelity": approx,
                    "params": {"points": True, "interp": ["linear", "bezier"]},
                    "plugs": [],
                },
                "channel/expr": {
                    "fidelity": approx,
                    "params": {"expr": True},
                    "plugs": [],
                },
            },
        }

    #: What a record reads must exist before it is built: a rebuilt curve
    #: before the spline chain on it and the lengths measured along it, a
    #: derived node before the distance read from it, a re-homed node before
    #: the drivers on its channels, a re-oriented chain before the constraints
    #: that hold an offset to it.
    _RANK: Dict[str, int] = {
        "points/skin": 0,
        "transform/spline_ik": 2,
        "transform/matrix": 3,
        "channel/expr": 5,
        "channel/linear": 5,
        "channel/curve": 5,
    }

    def _build_rank(self, rig: Any, record_id: str) -> int:
        record = rig.record(record_id)
        if record is None:
            return 9
        if record.key == "transform/matrix" and "world" in (
            record.target.get("channels") or ()
        ):
            return 1
        return self._RANK.get(record.key, 4)

    @contextmanager
    def scope(self):
        """Yield with every touched object evaluable AND the scene's frame
        restored afterwards -- the two things a measurement needs and must not
        leave behind (:meth:`evaluable`; schema 15.5)."""
        from blendertk.core_utils._core_utils import CoreUtils

        with CoreUtils.preserved_frame(), self.evaluable():
            yield

    @staticmethod
    def linear_unit() -> str:
        """Blender's scene unit is always meters for our purposes."""
        return "m"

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

    def _sampled_matrix(self, node_id: str, frame: int) -> Any:
        """The world matrix of what *node_id* names, evaluated at *frame*:
        an object's, or a joint's pose bone; ``None`` when it names nothing."""
        import bpy

        scene = bpy.context.scene
        if scene.frame_current != frame:
            scene.frame_set(frame)
        else:  # what build() just added has not been evaluated at this frame yet
            bpy.context.view_layer.update()
        obj = self._own_object(node_id)
        if obj is not None:
            return obj.matrix_world
        bone = self._bone(node_id)
        if bone is None:
            return None
        armature, name = bone
        return armature.matrix_world @ armature.pose.bones[name].matrix

    #: Schema channel group -> the RNA paths the payload's keys live on.
    _KEY_PATHS: Dict[str, Tuple[str, ...]] = {
        "translate": ("location",),
        "rotate": ("rotation_euler", "rotation_quaternion"),
        "scale": ("scale",),
    }

    def _mute_target_keys(self, record: Any) -> None:
        """Mute the baked keys on every channel *record* now drives."""
        from blendertk.anim_utils._anim_utils import AnimUtils

        wanted: List[Tuple[Any, str, Optional[int]]] = []
        if record.shape == "transform":
            target = record.target
            ids = target.get("chain") or [target.get("id")]
            for node_id in ids:
                owner = self._own_object(node_id)
                bone = self._bone(node_id)
                prefix = ""
                if bone is not None and owner is None:
                    owner, prefix = bone[0], f'pose.bones["{bone[1]}"].'
                if owner is None:
                    continue
                for channel in target.get("channels") or ():
                    for path in self._KEY_PATHS.get(channel, ()):
                        wanted.append((owner, prefix + path, None))
        elif record.shape == "channel":
            node_id, channel = self._split(record.target)
            owner = self._own_object(node_id)
            if owner is not None and channel == "visibility":
                wanted += [(owner, flag, None) for flag in self.HIDE_FLAGS]
            elif owner is not None and channel in self._CHANNEL_PATH:
                if node_id not in self._channel_owner:
                    # where the record drove it: a top-level object's source
                    # axis lands on another (:meth:`_carried`)
                    channel, _factor = self._carried(owner, channel, node_id)
                path, index = self._CHANNEL_PATH[channel]
                wanted.append((owner, path, index))
        for owner, path, index in wanted:
            for fc in AnimUtils.get_fcurves(owner):
                if fc.data_path == path and (index is None or fc.array_index == index):
                    # a hide key is muted already, for the build (:meth:`evaluable`)
                    if not fc.mute or path in self.HIDE_FLAGS:
                        fc.mute = True
                        self._muted.setdefault(self._current or "", []).append(
                            (owner, fc)
                        )

    def commit(self, record_id: str) -> int:
        """A verified record owns its channels: delete the payload's muted keys
        there. Returns the number of curves removed."""
        from blendertk.anim_utils._anim_utils import _AnimUtilsInternal

        removed = 0
        for owner, fc in self._muted.pop(record_id, []):
            anim = getattr(owner, "animation_data", None)
            if anim is None or anim.action is None:
                continue
            try:
                removed += bool(
                    _AnimUtilsInternal._remove_fcurve(
                        anim.action, getattr(anim, "action_slot", None), fc
                    )
                )
            except (ReferenceError, RuntimeError):
                continue
        return removed

    def remove(self, record_id: str) -> int:
        """Take back everything :meth:`build` created for *record_id* -- the
        demotion a failed verification applies (schema 9.4) -- and unmute the
        keys it had silenced, so no motion is lost. Returns the count removed."""
        for owner, fc in self._muted.pop(record_id, []):
            try:
                fc.mute = False
            except ReferenceError:
                continue
        self._reglue_bones(record_id)
        removed = 0
        created_list = self._created.pop(record_id, [])
        oriented = [(owner, c) for kind, owner, c in created_list if kind == "orient"]
        if oriented:
            removed += self._restore_orient(oriented)
        for kind, owner, created in reversed(created_list):
            try:
                if kind == "orient":
                    continue
                if kind == "reparent":
                    parent, inverse, basis = created
                    owner.parent = parent
                    owner.matrix_parent_inverse = inverse
                    owner.matrix_basis = basis
                elif kind == "keys":  # a re-oriented bone's, back on its old axes
                    self._relabel_keys(owner, created, self._PLACED_CHANNELS)
                elif kind == "driver":
                    owner.driver_remove(created.data_path, created.array_index)
                elif kind == "attrs":  # settings a build changed: their old values
                    for name, value in created.items():
                        setattr(owner, name, value)
                elif kind == "object":  # a space helper
                    import bpy

                    bpy.data.objects.remove(created, do_unlink=True)
                elif kind == "bones":  # a spline chain's hidden twin
                    from blendertk.rig_utils._rig_utils import RigUtils

                    with RigUtils._active_mode(owner, "EDIT"):
                        edit = owner.data.edit_bones
                        for name in created:
                            if edit.get(name) is not None:
                                edit.remove(edit[name])
                else:  # "constraint" on an object, or "bone_constraint" on a pose bone
                    owner.constraints.remove(created)
                removed += 1
            except (ReferenceError, RuntimeError, ValueError):
                continue
        return removed

    @staticmethod
    def _restore_orient(oriented: Sequence[Tuple[Any, Any]]) -> int:
        """Give a demoted spline chain its rest frames back (its bake's keys
        are relative to them)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        by_armature: Dict[Any, List[Any]] = {}
        for armature, entry in oriented:
            by_armature.setdefault(armature, []).append(entry)
        restored = 0
        for armature, entries in by_armature.items():
            try:
                with RigUtils._active_mode(armature, "EDIT"):
                    edit = armature.data.edit_bones
                    for name, matrix, length, connected in entries:
                        bone = edit.get(name)
                        if bone is None:
                            continue
                        bone.use_connect = False
                        bone.matrix = matrix
                        bone.length = length
                        bone.use_connect = connected
                        restored += 1
            except (ReferenceError, RuntimeError):
                continue
        return restored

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
                or a failed build left to the bake), ``verify``
                (``{record id: policy}`` for every built record the plan wants
                measured), ``report`` (plan entries plus a ``failed`` entry per
                builder that raised) and ``plan`` (the plan as data).
        """
        from pythontk import RigCapability, RigGraph, RigPlanner

        rig = RigGraph.from_dict(graph)
        plan = RigPlanner.plan(rig, RigCapability.from_dict(self.capability()))
        self._index(imported)
        self._tell(rig)
        self._networks_reset(rig)
        self._drivers = []
        self._created = {}
        self._muted = {}
        self._freed = {}
        self._twins, self._twinned, self._cyclic = {}, {}, {}
        self._unread = set()
        self._stood = {}
        self._turn_edit = ""
        self._collect_evaluable(rig, plan.build)
        built: List[str] = []
        baked: List[str] = list(plan.bake)
        report: List[Dict[str, Any]] = [e.to_dict() for e in plan.report]
        edits: List[str] = []
        with self.evaluable():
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
            twinned = self._break_cycles(rig, plan.build)
            if twinned:
                edits.append(
                    f"{len(twinned)} object(s) turn on a hidden twin "
                    f"({', '.join(twinned)}): each is read by what it reads, which "
                    "Blender evaluates a step late; the rig follows the twin, the "
                    "object keeps its own rotation"
                )
            for record_id in sorted(plan.build, key=lambda r: self._build_rank(rig, r)):
                record = rig.record(record_id)
                if record is None:
                    continue
                method = self.REGISTRY.get(f"{record.shape}/{record.op}")
                self._current = record_id
                try:
                    if method is None:
                        raise LookupError(
                            f"no builder registered for {record.shape}/{record.op}"
                        )
                    if record_id in self._cyclic:
                        raise LookupError(self._cyclic[record_id])
                    if record_id in self._refused:
                        raise LookupError(self._refused[record_id])
                    getattr(self, method)(record, dict(record.params))
                    if record_id not in self._twinned:  # its owner's keys still play
                        self._mute_target_keys(record)
                except Exception as error:  # noqa: BLE001 -- a build that fails is DATA
                    self.remove(record_id)  # a half-built record leaves nothing behind
                    nodes = list(record.target_ids())
                    baked.extend(n for n in nodes if n not in baked)
                    report.append(
                        {
                            "kind": "failed",
                            "severity": "error",
                            "record": record_id,
                            "nodes": nodes,
                            "reason": "builder_raised",
                            "detail": {"error": f"{type(error).__name__}: {error}"},
                            "recoverable": False,
                        }
                    )
                    continue
                built.append(record_id)
        if self._owned:
            # World-neutral, so it stands whatever survives verification.
            edits.append(
                f"{len(self._owned)} top-level object(s) "
                f"({', '.join(o.name for o in self._owned)}) hold the import's turn "
                "in their delta rotation, so their rotation channels are the source's own"
            )
        if self._drivers:
            from blendertk.rig_utils._rig_utils import RigUtils

            RigUtils.refresh_drivers(list(dict.fromkeys(self._drivers)))
        verify = {rid: plan.verify[rid] for rid in built if rid in plan.verify}
        return {
            "built": built,
            "baked": baked,
            "verify": verify,
            "report": report,
            "plan": plan.to_dict(),
            "edits": edits,
        }
