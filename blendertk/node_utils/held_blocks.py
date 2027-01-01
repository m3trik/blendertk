# !/usr/bin/python
# coding=utf-8
"""A datablock a tool's record means, held by itself instead of by its name (:class:`HeldBlocks`)."""

import re
import uuid
from typing import Any, Dict, Optional


class _HeldBlocksInternal(object):
    """Internal helpers for HeldBlocks."""

    #: The datablock whose driver holds the targets; a name saved in scenes.
    NAME = ".data_held"

    @classmethod
    def _held(cls, create: bool = False) -> Any:
        """The driver's variables, one per hold, or ``None``; made where *create*."""
        import bpy

        holder = bpy.data.speakers.get((cls.NAME, None))
        motion = holder.animation_data if holder else None
        if motion is None or not motion.drivers:
            if not create:
                return None
            holder = holder or bpy.data.speakers.new(cls.NAME)
            holder.use_fake_user = True
            holder.driver_add("volume").driver.type = "AVERAGE"
            motion = holder.animation_data
        return motion.drivers[0].driver.variables


class HeldBlocks(_HeldBlocksInternal):
    """Finds a datablock again whatever it is called by then: an object, an action, any ID.

    A record in a scene keeps the key :meth:`hold` gives, beside the name for a message; the
    link lasts through a rename, a save and a reopen, and as long as a string property of a
    scene, an object or its shape keys states the key: :meth:`prune` lets go of any other. An undo
    takes back a hold made since: one made in the tool's own step goes with its record, while one
    made outside a step (by a field of a panel) is gone at the next undo, and the caller holds
    what it means again.

    A driver variable's target is the one pointer Blender saves that is no user of what it points
    at, so a deleted datablock leaves the file and the pointer reads empty. A custom property that
    points at one is a user: a deleted object stayed in the file under its name, one made again
    was numbered (``Crate.001``), and a GLB's extras and an appended scene carried what was held
    (measured in 5.1). The driver is never evaluated and has no expression to run: it sits on a
    datablock no scene uses, so what a scene ships is untouched, and auto-run may be off.
    """

    @classmethod
    def hold(cls, block: Any) -> str:
        """Hold *block* and return the key to find it by: a new one each time, no other file's."""
        variable = cls._held(create=True).new()
        variable.name = key = f"held_{uuid.uuid4().hex}"
        variable.targets[0].id_type = block.id_type
        variable.targets[0].id = block
        return key

    @classmethod
    def find(cls, key: str) -> Optional[Any]:
        """The datablock held under *key*; ``None`` where it was deleted. An object in no
        collection is still in the file, so it is found.

        Raises:
            KeyError: This file holds nothing under *key*: it was let go or undone, or came in
                a record of another file.
        """
        held = cls._held()
        variable = held.get(key) if held else None
        if variable is None:
            raise KeyError(key)
        return variable.targets[0].id

    @classmethod
    def by_key(cls, owner: Any = None, own: Optional[str] = None) -> Dict[str, Optional[Any]]:
        """Every datablock held, by its key, as :meth:`find` gives it: one pass for a caller
        with many keys, which one by one take seconds from some thousands on.

        Parameters:
            owner: What the record that states the keys is on, a scene or shape keys.
            own: The key that record holds *owner* by. Where it finds another, or nothing, the
                record is a copy's, or came from an earlier version of this file, which holds
                its own under the same keys: none of them is the record's, and none is given.
        """
        blocks = {variable.name: variable.targets[0].id for variable in cls._held() or ()}
        return blocks if owner is None or blocks.get(own) == owner else {}

    @classmethod
    def prune(cls) -> None:
        """Let go of every key that no property in the file states, a deleted scene's too. With
        nothing held any more, nothing of it stays in the file.

        Called as a file is opened, or in the undo step that takes a record away: made outside
        one (at a save), it is not undone with a scene's deletion, and the scene comes back
        without what its records mean (measured in 5.1)."""
        import bpy

        held = cls._held()
        if held is None:
            return
        owners = [*bpy.data.scenes, *bpy.data.objects, *bpy.data.shape_keys]
        values = (value for owner in owners for value in owner.values())
        text = " ".join(str(value.to_dict() if hasattr(value, "to_dict") else value) for value in values)
        stated = set(re.findall(r"held_[0-9a-f]{32}", text))
        for variable in [variable for variable in held if variable.name not in stated]:
            held.remove(variable)
        if not held:
            bpy.data.speakers.remove(bpy.data.speakers[cls.NAME, None])
