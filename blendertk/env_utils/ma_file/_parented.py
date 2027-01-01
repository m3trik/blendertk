# !/usr/bin/python
# coding=utf-8
"""A mesh bent by its parenting alone, both ways: the parent types *Armature* and *Lattice*,
which bend it as a modifier of that kind before all its others would, and are in no list of them.

Told as that modifier while a file is made, so whatever reads a modifier reads one. Maya's node
says which it was, and a landing takes the modifier for the parenting again.
"""

import contextlib
from typing import Any, Iterable, Iterator, Set


class Parented:
    """Reads and sets the parent types that bend a mesh."""

    #: The attribute of a node that says how its parent holds it, as Blender names it.
    SAID = "parentType"
    #: The parent types that bend, each the type of its modifier and of its parent.
    TYPES = ("ARMATURE", "LATTICE")

    @classmethod
    @contextlib.contextmanager
    def worn(cls, objects: Iterable[Any]) -> Iterator[Set[Any]]:
        """Those of *objects* their parenting bends, each hung as any other and wearing the
        modifier that is the same, for the block: one that bends by its vertex groups, and by the
        bones' envelopes the points none of them holds."""
        bent, undo = {obj: obj.parent_type for obj in objects if obj.parent is not None and obj.parent_type in cls.TYPES}, []
        try:
            for obj, kind in bent.items():
                modifier = obj.modifiers.new(kind.capitalize(), kind)
                undo.append((obj, modifier, kind))
                obj.modifiers.move(len(obj.modifiers) - 1, 0)
                modifier.object = obj.parent
                if kind == "ARMATURE":
                    modifier.use_bone_envelopes = True
                cls._hang(obj, "OBJECT")
            yield set(bent)
        finally:
            for obj, modifier, kind in undo:
                obj.modifiers.remove(modifier)
                cls._hang(obj, kind)

    @staticmethod
    def _hang(obj: Any, kind: str) -> None:
        """Hang *obj* by the parent type *kind* where it stands: Blender clears its parent's inverse with it."""
        held = obj.matrix_parent_inverse.copy()
        obj.parent_type = kind
        obj.matrix_parent_inverse = held

    @classmethod
    def land(cls, obj: Any) -> None:
        """Have the parenting of *obj* bend it where its node says so (:attr:`SAID`) and its first
        modifier is the one that does; what it says is no property of it else either."""
        kind, first = obj.pop(cls.SAID, None), next(iter(obj.modifiers), None)
        if kind in cls.TYPES and first is not None and first.type == kind and first.object is not None and first.object == obj.parent:
            obj.modifiers.remove(first)
            cls._hang(obj, kind)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
