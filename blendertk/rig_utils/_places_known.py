# !/usr/bin/python
# coding=utf-8
"""What stands where Blender last worked it out, while a rig is built (``RigGraphBuilder._where_now``).

Blender moves nothing until it evaluates, so a place read after something was built may be the one from before.
An evaluation costs all that what is read stands by, which of a character's armature is most of its scene, so a
read first asks whether anything built since is among that (:meth:`PlacesKnown.holds`).
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

#: A part that stands somewhere or gives a number: a data-block, or a bone of an armature's object ("": it itself;
#: :attr:`PlacesKnown.BONES`: all of them).
Part = Tuple[Any, str]


class PlacesKnown:
    """When each part of a scene was last built on, and when each object was last worked out.

    A build tells each part as it touches it, for its undo, and may set more of it after: until the next one begins
    (:meth:`next_build`) what it touched is held against how it was set when last asked, and nobody has to tell twice."""

    BONE = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]')
    BONES = "*"
    #: How an object or a bone is placed by itself; its constraints, and what drives it, are beside this.
    PLACED = ("location", "rotation_mode", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")
    HUNG = ("delta_location", "delta_rotation_euler", "delta_rotation_quaternion", "delta_scale", "parent", "parent_type", "parent_bone", "matrix_parent_inverse")

    def __init__(self, solved: Callable[[Any, Any], Iterable[Any]]) -> None:
        """*solved*: the pose bones that a solver, a constraint of the pose bone it is given with, turns."""
        self._solved = solved
        self._ends: Dict[int, Dict[str, Set[str]]] = {}  # by armature: the bones whose solvers turn each, of all it had when first asked and all told since
        self._now = 0  # counts all that is told
        self._built: Dict[Tuple[int, str], int] = {}  # by data-block and bone: when it was last built on
        self._last = self._any = 0  # when anything was, and when what it was is not known
        self._worked_out: Dict[int, int] = {}  # by object
        self._all_worked_out = 0
        self._touched: Dict[Tuple[int, str], Tuple[Part, Any]] = {}  # what this build did, each as it was last set
        self._settings: Dict[str, Tuple[List[str], List[Tuple[str, str]]]] = {}  # by the type of a constraint or a modifier

    # -- what is told ------------------------------------------------------------------
    def next_build(self) -> None:
        """What was touched so far is set as it is to be: the next to be built begins."""
        self._see()
        self._touched.clear()

    def built_on(self, block: Any = None, bone: str = "") -> None:
        """Note that *block*, or its *bone*, was made, moved or set; with none, that anything may have been."""
        self._now += 1
        self._last = self._now
        if block is None:
            self._any = self._now
            self._ends.clear()
            return
        key = block.session_uid, bone
        if bone == self.BONES:
            self._ends.pop(key[0], None)  # their chains may be others
        self._built[key] = self._now
        self._touched[key] = (block, bone), self._set_so(block, bone)
        if key[0] in self._ends:
            self._note_ends(self._owner(block, bone))

    def built_at(self, block: Any, path: str) -> None:
        """Note that what is at *path* of *block* was set: of the bone it names, else of *block* itself."""
        self.built_on(block, self._bone_at(path))

    def worked_out(self, objs: Optional[Iterable[Any]] = None) -> None:
        """Note that Blender just worked out *objs* with what they stand by, or the whole scene, which no build does midway."""
        if objs is None:
            self.next_build()
            self._now += 1
            self._all_worked_out = self._now
            return
        self._see()
        self._now += 1
        self._worked_out.update((obj.session_uid, self._now) for obj in objs)

    # -- what is asked -----------------------------------------------------------------
    def holds(self, obj: Any, bone: str = "") -> bool:
        """Whether *obj*, or its *bone*, stands where it was last worked out: nothing it stands by was built on since."""
        self._see()
        known = max(self._worked_out.get(obj.session_uid, 0), self._all_worked_out)
        if self._last <= known:
            return True
        if self._any > known:
            return False
        seen: Set[Tuple[int, str]] = set()
        drivers: Dict[int, Dict[str, List[Any]]] = {}
        left: List[Part] = [(obj, bone)]
        while left:
            block, name = left.pop()
            key = block.session_uid, name
            if key in seen:
                continue
            seen.add(key)
            if self._built.get(key, 0) > known:
                return False
            if name == self.BONES:
                continue
            if key[0] not in drivers:
                drivers[key[0]] = self._drivers(block)
            for part in self._stands_by(block, name, drivers[key[0]].get(name, ())):
                if part is None:
                    return False
                left.append(part)
        return True

    def _see(self) -> None:
        """Note each part this build touched that was set otherwise since it was last looked at."""
        for key, ((block, bone), was) in list(self._touched.items()):
            try:
                now = self._set_so(block, bone)
            except ReferenceError:  # gone since
                del self._touched[key]
                continue
            if now != was:
                self.built_on(block, bone)

    def _set_so(self, block: Any, bone: str) -> Any:
        """How *block*, or its *bone*, is set: its own place, and all that its constraints are told."""
        owner = self._owner(block, bone)
        if owner is None:
            return None
        words = (*self.PLACED, *(self.HUNG if owner == block else ()))
        return [self._plain(getattr(owner, word)) for word in words], [[con.type, *(self._plain(getattr(con, word)) for word in self._told_by(con)[0])] for con in owner.constraints]

    @staticmethod
    def _plain(value: Any) -> Any:
        """*value* as it compares by what it holds: a vector, a turn or a matrix number by number."""
        if hasattr(value, "row"):
            return [tuple(row) for row in value]
        return tuple(value) if hasattr(value, "__len__") and not isinstance(value, str) else value

    @staticmethod
    def _owner(block: Any, bone: str) -> Any:
        """The object, or the pose bone, a part is; ``None`` for any other data-block, or a bone there is none of."""
        if getattr(block, "id_type", "") != "OBJECT":
            return None
        return block if not bone else block.pose.bones.get(bone) if block.pose is not None else None

    def _stands_by(self, block: Any, bone: str, drivers: Iterable[Any]) -> Iterator[Optional[Part]]:
        """What *block*, or its *bone*, which *drivers* drive, is worked out from at first hand; ``None`` for what cannot be told."""
        owner = self._owner(block, bone)
        if owner is None:
            keys = getattr(block, "shape_keys", None)
            if keys is not None:
                yield keys, ""
        elif bone:
            yield block, ""
            yield block, self.BONES
            if owner.parent is not None:
                yield block, owner.parent.name
            for end in self._ends_of(block, bone):
                yield block, end
        else:
            if block.parent is not None:
                yield block.parent, block.parent_bone if block.parent_type == "BONE" else ""
            if block.data is not None:
                yield block.data, ""
            for modifier in block.modifiers:
                if modifier.type == "NODES" or modifier.type == "ARMATURE":
                    yield None  # it may read anything, or every bone
                yield from self._pointed(modifier)
        for con in owner.constraints if owner is not None else ():
            yield from self._pointed(con)
            for target in getattr(con, "targets", ()):
                if target.target is not None:
                    yield target.target, target.subtarget
        for driver in drivers:
            for variable in driver.variables:
                for target in variable.targets:
                    if target.id is not None:
                        yield target.id, target.bone_target or self._bone_at(target.data_path)

    def _ends_of(self, armature: Any, bone: str) -> Iterable[str]:
        """The bones whose solvers turn *bone* of the object *armature*: one further down a chain turns those above it."""
        uid = armature.session_uid
        if uid not in self._ends:
            self._ends[uid] = {}
            for pose in armature.pose.bones:
                self._note_ends(pose)
        return self._ends[uid].get(bone, ())

    def _note_ends(self, owner: Any) -> None:
        """Note which bones the solvers of the pose bone *owner* turn."""
        for con in owner.constraints if owner is not None else ():
            if con.type in ("IK", "SPLINE_IK"):
                for bone in self._solved(owner, con):
                    self._ends[owner.id_data.session_uid].setdefault(bone.name, set()).add(owner.name)

    def _pointed(self, held: Any) -> Iterator[Part]:
        """The data-blocks, or bones, that the constraint or modifier *held* names in its settings."""
        for word, end in self._told_by(held)[1]:
            block = getattr(held, word)
            if block is not None and hasattr(block, "session_uid"):
                yield block, getattr(held, end) if end and getattr(block, "pose", None) is not None else ""

    def _told_by(self, held: Any) -> Tuple[List[str], List[Tuple[str, str]]]:
        """``(the settings of a constraint or modifier of this type, {those that name a data-block: that names a bone of it})``."""
        kind = held.bl_rna.identifier
        if kind not in self._settings:
            props = held.bl_rna.properties
            words = [prop.identifier for prop in props if prop.type != "COLLECTION" and not prop.is_readonly and prop.identifier not in ("active", "show_expanded")]
            ends = {word: "subtarget" if word == "object" else word.replace("target", "subtarget").replace("space_object", "space_subtarget") for word in words}
            self._settings[kind] = words, [(word, ends[word] if ends[word] != word and ends[word] in props else "") for word in words if props[word].type == "POINTER"]
        return self._settings[kind]

    def _drivers(self, block: Any) -> Dict[str, List[Any]]:
        """The drivers of *block* by the bone each drives a part of. Never kept: Blender says nothing of one that is removed."""
        by: Dict[str, List[Any]] = {}
        held = getattr(block, "animation_data", None)
        for curve in held.drivers if held is not None else ():
            by.setdefault(self._bone_at(curve.data_path), []).append(curve.driver)
        return by

    def _bone_at(self, path: str) -> str:
        """The bone the RNA *path* leads into, "" for none."""
        from bpy.utils import unescape_identifier

        found = self.BONE.match(path)
        return unescape_identifier(found[1]) if found else ""
