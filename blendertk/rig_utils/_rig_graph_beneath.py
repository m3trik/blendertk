# !/usr/bin/python
# coding=utf-8
"""What drivers give a node beneath what it holds of its own (:class:`Beneath`): an animation layer
of Maya's over a driven key, an expression, a math node or a wire.

A driver on a channel leaves nothing of what else plays there. So it is on the same channel of a
hidden empty, and the node adds what that holds to its own channels, which stay its own: keyed,
layered and set by hand. The numbers of the empty are the node's own as Blender holds them, so
nothing is turned or measured between the two:

=================  ==================================================================================
*its place*        A Copy Location that keeps the node's own as an offset: one for each share. Where
                   that is more than an influence holds, a Transformation whose drivers do.
*its turn*         A Transformation whose three angles are the sums (Maya adds them angle by angle).
*its size*         A Copy Scale that multiplies.
=================  ==================================================================================

They stand first in the node's stack: what they leave is what its channels hold, and all else of
its rig goes on from there.
"""

from __future__ import annotations

import functools
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

import pythontk as ptk

from blendertk.core_utils.fcurves import Fcurves
from blendertk.rig_utils._rig_utils import RigUtils


class Beneath:
    """The hidden empty that holds what drivers give a node beneath its own channels, and how it is known."""

    #: Its tag (``obj["rig_graph"]``).
    KIND = "beneath"
    #: The constraint that adds each kind of channel of it.
    ADDS: Dict[str, str] = {"location": "COPY_LOCATION", "rotation_euler": "TRANSFORM", "scale": "COPY_SCALE"}
    #: What a driver of a turn calls what the empty gives, and how much of it is taken.
    GIVEN, SHARE = "beneath", "share"

    @classmethod
    def is_one(cls, node: Any) -> bool:
        return node is not None and getattr(node, "get", None) is not None and node.get("rig_graph") == cls.KIND

    @classmethod
    def adds(cls, con: Any) -> bool:
        """Whether the constraint *con* adds one to its owner's own channels."""
        return cls.is_one(getattr(RigUtils.angles_copied(con), "target", None))

    @classmethod
    def of(cls, owner: Any) -> Dict[Any, List[Any]]:
        """``{the empty: the constraints that add it}`` of *owner*, an object or a pose bone: that of
        a turn on the helper a bone copies, where it does (``RigUtils.angles_copied``)."""
        out: Dict[Any, List[Any]] = {}
        for con in map(RigUtils.angles_copied, getattr(owner, "constraints", ())):
            if cls.is_one(getattr(con, "target", None)) and not con.mute:
                out.setdefault(con.target, []).append(con)
        return out

    @classmethod
    def gives(cls, con: Any, index: int) -> Tuple[str, ...]:
        """The channels of the empty the constraint *con* adds at the axis *index*."""
        if con.type == "TRANSFORM":
            if con.map_to == "ROTATION":
                return ("rotation_euler",)
            drivers = con.id_data.animation_data.drivers if con.id_data.animation_data else ()
            return ("location",) if any(fc.data_path == con.path_from_id(f"to_min_{'xyz'[index]}") for fc in drivers) else ()
        return tuple(path for path, kind in cls.ADDS.items() if kind == con.type and getattr(con, f"use_{'xyz'[index]}"))

    @classmethod
    def share_name(cls, path: str, index: int) -> str:
        """The property of the empty that holds how much of its channel *path* at *index* is taken by a driver."""
        return f"{cls.SHARE}.{'t' if path == 'location' else ''}{'xyz'[index]}"

    @classmethod
    def share(cls, owner: Any, stand: Any, path: str, index: int) -> Any:
        """How much of the channel *path* at *index* of *stand* its node *owner* takes, as a
        record's ``blend``: a number, or its keys; ``None`` where nothing adds it."""
        cons = [con for con in cls.of(owner).get(stand, ()) if path in cls.gives(con, index)]
        if not cons:
            return None
        name = cls.share_name(path, index)
        if cons[0].type == "TRANSFORM" and name not in stand:
            return 1.0
        holder, at = (stand, f'["{name}"]') if cons[0].type == "TRANSFORM" else (cons[0].id_data, cons[0].path_from_id("influence"))
        held = [fc for fc in Fcurves.get_fcurves([holder]) if fc.data_path == at and not fc.mute]
        curves = Fcurves.get_key_curves(held)
        return {"keys": curves[0].to_dict()} if curves else float(holder.path_resolve(at))


class _RigGraphBeneathInternal:
    """How a ``RigGraphBuilder`` has a node add what drivers give it to its own."""

    def _beneath_none(self) -> None:
        #: ``{node id: (its empty, the edits that made it and what adds it)}`` (:meth:`_beneath_stand`).
        self._beneath_of: Dict[str, Tuple[Any, List[Any]]] = {}
        #: The nodes a constraint places or goes by, a limit of their own among them, and all they hang under, and the channels a record
        #: drives (:meth:`_least`).
        self._leaned: Optional[Set[Any]] = None
        self._channels_driven: Set[str] = set()

    def _driven_at(self, record: Any) -> Tuple[Any, str, Optional[int], float, float]:
        """Where the driver of the channel *record* goes, as :meth:`_channel_target` says it: on its
        plug, or, where its node holds more there (``blend_adds``), on the same channel of the empty
        that is added to it (:class:`Beneath`), whose numbers count from none."""
        owner, path, index, factor, rest = self._channel_target(str(record.target))
        if record.params.get("blend_adds") is None:
            return owner, path, index, factor, rest
        family = path.rpartition(".")[2]
        if family not in Beneath.ADDS:
            raise ptk.RigRefusal(f"{record.target}: what plays over it is added to no number but a place's, a turn's and a size's")
        # A size its bone was bound at is in what the node holds of its own.
        return self._beneath_stand(self._split(str(record.target))[0]), family, index, 1.0 if family == "scale" else factor, 0.0

    def _keep_off_none(self, record: Any, owner: Any, path: str, index: Optional[int], factor: float) -> None:
        """Have the driver of the channel *record*, made at *path* of *owner* where its values are *factor* times as much,
        keep a size off none where it is to be (:meth:`_least`)."""
        least = self._least(record) if record.params.get("blend_adds") is None else 0.0
        if least:
            RigUtils._keep_off_none(owner.id_data.animation_data.drivers.find(path, index=index), least * factor)

    def _least(self, record: Any) -> float:
        """What the driver of the channel *record* gives past what it says: nothing, but of a size that something
        stands or goes by, itself or under it (a constraint, a limit, a bone that takes no size), which finds no way to
        turn in a frame of exactly none: what one of 0 lands as (``ptk.MaMatrix.landed``), where all three
        of an object's may be none at once as where one is, and singles hold no more of any other."""
        import bpy

        node_id, channel = self._split(str(record.target))
        if not channel.startswith("scale."):
            return 0.0
        if self._leaned is None:
            placed = {held for other in self._rig.records if other.shape == "transform" for held in other.node_ids()}
            limited = [owner for obj in bpy.context.scene.objects for owner in (obj, *(obj.pose.bones if obj.pose is not None else ())) if owner.constraints]
            self._leaned = {above for held in placed for above in self._up_from(held)} | {above for owner in limited for above in RigUtils.over(owner)}
            self._channels_driven = {str(other.target) for other in self._rig.records if other.shape == "channel"}
        bone = self._bone(node_id)
        below = bone[0].pose.bones[bone[1]].children_recursive if bone is not None else ()
        landed = self._landed(node_id)
        if node_id not in self._leaned and landed not in self._leaned and not any(held.bone.inherit_scale.startswith("NONE") for held in below):
            return 0.0
        sizes = ptk.MaMatrix.sizes if bone is not None else ptk.MaMatrix.landed
        return sizes([0.0 if f"{node_id}.scale.{axis}" in self._channels_driven else size for size, axis in zip(landed.scale, "xyz")])["xyz".index(channel[-1])]

    @staticmethod
    def _up_from(node_id: Optional[str]) -> Iterator[str]:
        """The node *node_id*, then each it hangs under."""
        while node_id is not None:
            yield node_id
            node_id = ptk.RigGraph.parent_of(node_id)

    def _beneath_stand(self, node_id: str) -> Any:
        """The empty that holds what drivers give the node *node_id* beneath its own channels, with
        what adds it to them: one a node, made with the first of its records and held by each."""
        from bpy.types import bpy_struct

        stand, edits = self._beneath_of.get(node_id, (None, ()))
        if stand is not None and self._held_elsewhere("object", stand):
            for edit in edits:
                self._share(edit.made, edit.kind, edit.owner)
            return stand
        told = self._created.setdefault(self._current or "", [])
        first = len(told)
        stand = self._helper(f"{self._rig.leaf(node_id)}.{Beneath.KIND}", kind=Beneath.KIND)
        shares: Dict[str, Dict[int, Any]] = {}
        for record in self._rig.records:
            if record.shape == "channel" and record.params.get("blend_adds") is not None and self._split(str(record.target))[0] == node_id:
                _owner, path, index, _factor, _rest = self._channel_target(str(record.target))
                shares.setdefault(path.rpartition(".")[2], {})[index] = record.params.get("blend", 1.0)
        landed = self._landed(node_id)
        if landed is None:
            raise ptk.RigRefusal(f"{node_id}: no object or bone holds channels of its own")
        above = landed != landed.id_data or landed.parent is not None
        space = {"owner_space": "LOCAL" if above else "WORLD", "target_space": "WORLD"}
        made = self._add_beneath_places(node_id, stand, shares.get("location") or {}, space)
        if "rotation_euler" in shares:
            made.append(self._add_beneath_turn(node_id, landed, stand, shares["rotation_euler"], {"owner_space": space["owner_space"]}))
        if "scale" in shares:
            if any(share != 1.0 for share in shares["scale"].values()):
                raise ptk.RigRefusal(f"{node_id}: a part of a size, beneath what plays over it")
            axes = {f"use_{axis}": index in shares["scale"] for index, axis in enumerate("xyz")}
            made.append(self._constrain_to(node_id, "COPY_SCALE", stand, use_offset=True, **axes, **space))
        for at, con in enumerate(made):
            cons = landed.constraints
            cons.move(list(cons).index(con), at)
        self._beneath_of[node_id] = stand, [edit for edit in told[first:] if isinstance(edit.made, bpy_struct)]  # no note of what was there
        return stand

    def _add_beneath_places(self, node_id: str, stand: Any, shares: Dict[int, Any], space: Dict[str, str]) -> List[Any]:
        """Add the place *stand* holds to the node's own, each axis by its share of *shares*."""
        past = {index: functools.partial(self._part_beneath, stand, "location", index, share) for index, share in shares.items() if self._weighs_past(share)}
        made, told = [self._place_by(node_id, stand, space, past)] if past else [], []
        for index, share in shares.items():
            if index in past or share in told:
                continue
            told.append(share)
            axes = {f"use_{axis}": shares.get(at) == share for at, axis in enumerate("xyz")}
            con = self._constrain_to(node_id, "COPY_LOCATION", stand, use_offset=True, **axes, **space)
            if ptk.RigGraph.is_keyed(share):
                self._key(con.id_data, con.path_from_id("influence"), share)
            else:
                con.influence = float(share)
            made.append(con)
        return made

    def _add_beneath_turn(self, node_id: str, landed: Any, stand: Any, shares: Dict[int, Any], space: Dict[str, Any]) -> Any:
        """Turn the node by its own angles and those *stand* holds, each by its share of *shares*: in
        what they count from, past the turn a root stands up by (its delta)."""
        if landed == landed.id_data and any(landed.delta_rotation_euler):
            space = {"owner_space": "CUSTOM", "space_object": self._counted_from(node_id, None, None)}
        if len(landed.rotation_mode) != 3:
            raise ptk.RigRefusal(f"{node_id}: its turn is no three angles to add to")
        told = self._tells_own(landed, node_id, True)

        def summed(fc: Any, index: int) -> str:
            text = self._own_angle(fc, node_id, index)
            if index not in shares:
                return text
            return f"{text}+{self._part_beneath(stand, 'rotation_euler', index, shares[index], fc)}"

        return self._turn_by(node_id, stand, space, summed, told)

    def _part_beneath(self, stand: Any, path: str, index: int, share: Any, fc: Any) -> str:
        """What the driver *fc* reads so much (*share*) of the channel *path* of *stand* at *index* by."""
        RigUtils.add_prop_var(fc, Beneath.GIVEN, stand, f"{path}[{index}]")
        if share == 1.0:
            return Beneath.GIVEN
        name = Beneath.share_name(path, index)
        stand[name] = 1.0 if ptk.RigGraph.is_keyed(share) else float(share)
        if ptk.RigGraph.is_keyed(share):
            self._key(stand, f'["{name}"]', share)
        RigUtils.add_prop_var(fc, Beneath.SHARE, stand, f'["{name}"]')
        return f"{Beneath.GIVEN}*{Beneath.SHARE}"
