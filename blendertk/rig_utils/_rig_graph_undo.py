# !/usr/bin/python
# coding=utf-8
"""What each record of a rig made of the scene, and how each kind of edit is undone.

A rig is built record by record, and one that does not play as its source did is taken back
while the others stay. Blender tells nobody of a change, and its own undo knows no records, so
each edit is told as it is made (``_track``), of a kind the table :attr:`_RigGraphUndoInternal.UNDO`
says the way back of: an edit of no such kind cannot be told, and a way back that fails is
said by name. (A ``.ma`` is text, and tells of itself: pythontk's ``ma_history``.)

``import bpy`` is deferred into the call bodies.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, NamedTuple, Sequence, Set

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._rig_utils import RigUtils


class Edit(NamedTuple):
    """One edit of a build: of *owner*, *made* being what is new, or what was there before."""

    kind: str
    owner: Any  #: as it is told (:class:`HeldPart`): asked anew each time it is read
    made: Any
    thing: Any  #: what of the scene records may hold in common (``_thing``)
    at: int  #: its place among all the edits of the build
    was: Any = None  #: of a driver: what it drives stood at


class HeldPart(NamedTuple):
    """A part of a data-block (a bone, a constraint, a shape key), told so that it is found again
    or known to be gone. Blender says nothing of one that is removed, and makes each bone of an
    armature's data anew as Edit Mode ends: what was held of it then reads, and writes, memory
    that is no longer its own."""

    block: Any  #: the data-block; of a constraint, the object or the told bone it is on
    part: Any  #: the path to it; a constraint itself: it is renamed and moved among the others

    @classmethod
    def told(cls, owner: Any) -> Any:
        """*owner*, as an edit of it is told: a data-block, which says itself when it is gone, as it is."""
        from bpy.types import ID, Constraint, bpy_struct

        if not isinstance(owner, bpy_struct) or isinstance(owner, ID):
            return owner
        if isinstance(owner, Constraint):
            holder = owner.path_from_id().rpartition(".constraints[")[0]
            return cls(cls(owner.id_data, holder) if holder else owner.id_data, owner)
        return cls(owner.id_data, owner.path_from_id())

    @classmethod
    def found(cls, owner: Any) -> Any:
        """What an edit told of, as it is now.

        Raises:
            ReferenceError: There is no such part any more.
        """
        if not isinstance(owner, cls):
            return owner
        block, part = cls.found(owner.block), owner.part
        if not isinstance(part, str):
            if any(part == held for held in block.constraints):
                return part
        else:
            try:
                return block.path_resolve(part)
            except ValueError:
                pass
        raise ReferenceError(f"a part of {block.name} has been removed")


class _RigGraphUndoInternal:
    """The edits of a ``RigGraphBuilder``, by the record that made them."""

    #: How each kind of edit is undone: the method that takes its owner and what it made.
    UNDO: Dict[str, str] = {
        "object": "_undo_object",  # a helper, with the data it alone used
        "node_group": "_undo_group",
        "constraint": "_undo_constraint",  # on an object
        "bone_constraint": "_undo_constraint",
        "part": "_undo_constraint",  # a part of a solve, on either: named for what it does
        "driver": "_undo_driver",
        "action": "_undo_action",  # made to hold what it keyed, on what no action played
        "curve": "_undo_curve",  # what it keyed
        "curves": "_undo_curves",  # keys it took off a vector, or told in other axes
        "keys": "_undo_keys",  # a re-oriented bone's, relabeled
        "held": "_undo_held",  # and its locks and limits
        "attrs": "_undo_attrs",  # settings: their old values
        "size_taken": "_undo_size_taken",  # how a bone took its size from above, taken off it
        "mark": "_undo_mark",  # a custom property the build made
        "rest": "_undo_rest",  # a mesh that keeps its points as they rest, for a pin on it
        "orient": "_undo_orient",  # a chain's rest frames
        "spelled": "_undo_spelled",  # how a joint of it stood before the build, told in those
        "bones": "_undo_bones",  # a chain's hidden twin
        "shear": "_undo_shear",
        "tree_nodes": "_undo_tree_nodes",  # a gain made on a material's tree
    }

    def _edits_none(self) -> None:
        """Nothing built, so nothing to undo."""
        self._created: Dict[str, List[Edit]] = {}  # by record, as made
        self._told_edits = 0
        self._holders: Counter = Counter()  # how many records hold each thing one made (:meth:`_thing`)
        self._stuck: Dict[str, List[str]] = {}  # by record: what could not be undone
        self._in_turn: Dict[Any, Set[str]] = {}  # by owner: those of its constraints one stack solves, in its order

    def _track(self, kind: str, owner: Any, created: Any) -> Any:
        """Tell the edit *created*, of a *kind* :attr:`UNDO` holds, of the record being built."""
        if kind not in self.UNDO:
            raise KeyError(f"an edit of no kind that can be undone: {kind!r}")
        owner = HeldPart.found(owner)
        if self.UNDO[kind] == "_undo_constraint":
            RigUtils.limits_last(owner, self._in_turn.get(owner, ()))
        self._tell_built(kind, owner, created)
        if self._current is not None:
            self._told_edits += 1
            # Told as it is made: nothing has played yet, so what it drives stands as it stood.
            was = CoreUtils._get_path_value(owner, created.data_path, created.array_index) if kind == "driver" else None
            edit = Edit(kind, HeldPart.told(owner), created, self._thing(kind, created, owner), self._told_edits, was)
            self._created.setdefault(self._current, []).append(edit)
            self._holders[edit.thing] += 1
        return created

    #: The edits told of an armature's object that are of its bones, any or all of them.
    OF_BONES = frozenset({"orient", "bones", "keys", "curves"})

    def _tell_built(self, kind: str, owner: Any, created: Any) -> None:
        """Note what the edit *created* of *owner* touches: where what stands by that is, is read anew (``PlacesKnown``)."""
        from bpy.types import ID, Constraint, FCurve, PoseBone, bpy_struct

        said = isinstance(created, (FCurve, Constraint))  # it says itself what of its owner it is on
        for held in (created,) if said else (owner, created):
            if isinstance(held, FCurve):
                self._known.built_at(held.id_data, held.data_path)
            elif isinstance(held, Constraint):
                self._known.built_at(held.id_data, held.path_from_id())
            elif isinstance(held, PoseBone):
                self._known.built_on(held.id_data, held.name)
            elif isinstance(held, bpy_struct):
                block = held if isinstance(held, ID) else held.id_data
                self._known.built_on(block, self._known.BONES if kind in self.OF_BONES and getattr(block, "pose", None) is not None else "")

    def _share(self, made: Any, kind: str = "object", owner: Any = None) -> Any:
        """Have the record being built hold *made* too, which an earlier record made and
        this one reads: it is taken back with the last record holding it
        (:meth:`_held_elsewhere`), not with the one that made it."""
        thing = self._thing(kind, made, owner)
        if not any(edit.thing == thing for edit in self._created.get(self._current or "", ())):
            self._track(kind, owner, made)
        return made

    def _held_elsewhere(self, kind: str, made: Any, owner: Any = None) -> bool:
        """Whether a record still built holds *made* (:meth:`_share`), of *owner* where it is a name."""
        return self._holders[self._thing(kind, made, owner)] > 0

    @staticmethod
    def _thing(kind: str, made: Any, owner: Any) -> Any:
        """What an edit made of the scene, which records may hold in common: a thing of Blender's,
        or what a name names on its *owner*; a note of what was there is its record's own."""
        from bpy.types import bpy_struct

        return (kind, made) if isinstance(made, bpy_struct) else (kind, made, HeldPart.told(owner)) if isinstance(made, str) else object()

    def _ensure_prop(self, holder: Any, name: str, value: Any = 0.0) -> None:
        """Have *holder* hold the custom property *name*, at *value* where the import left it
        none: made by the record being built, and held by each that asks for it."""
        if name not in holder or self._held_elsewhere("mark", name, holder):
            self._share(name, "mark", holder)
        RigUtils.ensure_custom_prop(holder, name, value)

    @staticmethod
    def _channels(owner: Any) -> Dict[str, Any]:
        """How an object or a pose bone stands, as ``"attrs"`` take it: number by number, for
        a matrix gives back another spelling of a turn. The mode first: setting it respells."""
        return {"rotation_mode": owner.rotation_mode, **{name: tuple(getattr(owner, name)) for name in ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")}}

    def _undo(self, record_id: str, edits: Sequence[Edit]) -> int:
        """Undo *edits* of *record_id*, the newest first; what another built record holds too
        stays with it. One that cannot be undone stops none of the others, and is told by name
        (:attr:`_stuck`). Returns the count undone."""
        undone = 0
        self._known.built_on()
        self._holders.subtract(edit.thing for edit in edits)
        for edit in sorted(edits, key=lambda edit: -edit.at):
            if self._holders[edit.thing] > 0:
                continue
            try:
                edit = edit._replace(owner=HeldPart.found(edit.owner))
                getattr(self, self.UNDO[edit.kind])(edit)
                undone += 1
            except ReferenceError:  # it went with what held it
                continue
            except Exception as error:  # noqa: BLE001 -- what is left to undo still is
                self._stuck.setdefault(record_id, []).append(f"{self._called(edit)}: {type(error).__name__}: {error}")
        return undone

    @staticmethod
    def _called(edit: Edit) -> str:
        for thing in (edit.owner, edit.made):
            try:
                if isinstance(getattr(thing, "name", None), str):
                    return f"{edit.kind} of {thing.name}"
            except ReferenceError:
                continue
        return edit.kind

    def _say_stuck(self, report: List[Dict[str, Any]]) -> None:
        """Say in a build's *report* what each record taken back left behind."""
        for record_id, left in self._stuck.items():
            report.append(ptk.ReportEntry("failed", "not_undone", record_id, detail={"left": left}).to_dict())
        self._stuck = {}

    # -------------------------------------------------- how each kind is undone (:attr:`UNDO`)
    def _undo_object(self, edit: Edit) -> None:
        import bpy

        obj, data = edit.made, edit.made.data
        self._leave_place(obj)
        self._drivers = [held for held in self._drivers if held is not obj]  # what the build still refreshes
        self._derived = {node_id: held for node_id, held in self._derived.items() if held is not obj}  # and reads
        for kid in obj.children if NodeUtils.turned_for(obj) != obj else ():
            NodeUtils._hang_under(kid, obj.parent)  # what it held hangs on what it turned for again
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0:  # its mesh, curve or armature
            bpy.data.batch_remove([data])
        RigUtils.clear_helper_collection()

    def _leave_place(self, obj: Any) -> None:
        """Have the node *obj* was built as (``_build_curve_skin``) be what stood there before, if
        anything did."""
        leaf = self._leaf(obj.name)
        if not any(held is obj for held in self._by_leaf.get(leaf, ())):
            return
        old = next((old for made, old in self._stood.values() if made is obj), None)
        self._stood = {name: held for name, held in self._stood.items() if held[0] is not obj}
        self._evaluable = [held for held in self._evaluable if held is not obj]
        self._told = {node_id: (old if held is obj else held, bone) for node_id, (held, bone) in self._told.items() if held is not obj or old is not None}
        self._by_leaf[leaf] = [*(held for held in self._by_leaf[leaf] if held is not obj), *([old] if old is not None else [])]

    @staticmethod
    def _undo_group(edit: Edit) -> None:
        import bpy

        bpy.data.node_groups.remove(edit.made)

    @staticmethod
    def _undo_constraint(edit: Edit) -> None:
        edit.owner.constraints.remove(edit.made)

    @staticmethod
    def _undo_driver(edit: Edit) -> None:
        """Take the driver off, and stand what it drove where it stood: Blender leaves it at
        what the driver gave last."""
        take_off = edit.owner.driver_remove  # first: a node that is gone says so, and its driver is not to be read
        path, index = edit.made.data_path, edit.made.array_index
        take_off(path, index)
        if edit.was is not None:
            CoreUtils._set_path_value(edit.owner, path, index, edit.was)

    @staticmethod
    def _undo_action(edit: Edit) -> None:
        import bpy

        bpy.data.actions.remove(edit.made)

    @staticmethod
    def _undo_curve(edit: Edit) -> None:
        CoreUtils.remove_animating_fcurve(edit.owner, edit.made)

    def _undo_curves(self, edit: Edit) -> None:
        self._lay_curves(edit.owner, *edit.made)

    def _undo_keys(self, edit: Edit) -> None:
        self._relabel_keys(edit.owner, *edit.made)

    def _set_since(self, at: int, owner: Any, name: str) -> List[Edit]:
        """The edits of the records still built that set the setting *name* of *owner* since the
        edit *at*, in turn."""
        owner = HeldPart.told(owner)
        return sorted((edit for held in self._created.values() for edit in held if edit.at > at and edit.kind == "attrs" and name in edit.made and edit.owner == owner), key=lambda edit: edit.at)

    def _undo_held(self, edit: Edit) -> None:
        self._swap_held(edit.owner, *edit.made)

    def _undo_attrs(self, edit: Edit) -> None:
        """Give each setting its old value; where another record has set it since, that one's is
        kept, and the old value is what it now goes back to. Twice over: one setting may bound
        another (the ends of a slider)."""
        held = {}
        for name, value in edit.made.items():
            since = self._set_since(edit.at, edit.owner, name)
            if since:
                since[0].made[name] = value
            else:
                held[name] = value
        for name, value in (*held.items(), *held.items()):
            setattr(edit.owner, name, value)

    @staticmethod
    def _undo_size_taken(edit: Edit) -> None:
        RigUtils.take_size(edit.owner, edit.made)

    @staticmethod
    def _undo_mark(edit: Edit) -> None:
        if edit.made in edit.owner.keys():
            del edit.owner[edit.made]

    @staticmethod
    def _undo_rest(edit: Edit) -> None:
        edit.made.add_rest_position_attribute = False

    @staticmethod
    def _undo_orient(edit: Edit) -> None:
        """Give the bones of an armature their rest frames back (a bake's keys are relative to
        them): apart first, or one moves the head of the next."""
        with RigUtils._active_mode(edit.owner, "EDIT"):
            edit_bones = edit.owner.data.edit_bones
            held = [(edit_bones[name], *was) for name, *was in edit.made if edit_bones.get(name) is not None]
            for bone, *_was in held:
                bone.use_connect = False
            for bone, matrix, length, _connected in held:
                bone.matrix, bone.length = matrix, length
            for bone, _matrix, _length, connected in held:
                bone.use_connect = connected

    @staticmethod
    def _undo_spelled(edit: Edit) -> None:
        node_id, kept = edit.made
        edit.owner[node_id] = kept

    @staticmethod
    def _undo_bones(edit: Edit) -> None:
        with RigUtils._active_mode(edit.owner, "EDIT"):
            edit_bones = edit.owner.data.edit_bones
            for name in edit.made:
                if edit_bones.get(name) is not None:
                    edit_bones.remove(edit_bones[name])

    @staticmethod
    def _undo_shear(edit: Edit) -> None:
        Carried.give_back(edit.owner, edit.made)

    @staticmethod
    def _undo_tree_nodes(edit: Edit) -> None:
        """Take the nodes off the tree, and join again the links they cut."""
        nodes, (made, cut) = edit.owner.nodes, edit.made
        for name in made:
            if nodes.get(name) is not None:
                nodes.remove(nodes[name])
        for source, output, target, at in cut:
            node_from, node_to = nodes.get(source), nodes.get(target)
            socket_from = next((s for s in node_from.outputs if s.identifier == output), None) if node_from is not None else None
            socket_to = next((s for s in node_to.inputs if s.identifier == at), None) if node_to is not None else None
            if socket_from is not None and socket_to is not None:
                edit.owner.links.new(socket_from, socket_to)
