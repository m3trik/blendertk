# !/usr/bin/python
# coding=utf-8
"""What makes a landed rig one thing: the root it hangs from, an empty at rest that stands for its
file's world, and the collection it lies in.

A node at the top of a file hangs in nothing, so what its rig builds for it would stand in the
scene's own world: a helper beside it, a constraint that holds some of the world's axes alone, a
mean told along them. Put the rig under a group and those stay behind. Where a rig leaves any such
thing, the file's tops and their helpers hang from one empty instead, and what counted in the world
counts in that (RIG_GRAPH_SCHEMA 15.82). Each stands where it stood, by the channels it had: the
root has no turn and size 1, and a top hangs from it by no parent inverse, but for one that counts
its channels from a still frame of its own (Maya's offset parent matrix), which that inverse then is:
nothing holds one of an object that hangs in nothing. So the way home reads a top alike with a root
and without one (:meth:`RigRoot.above`).

A file whose rig is built lands in a collection of its own, its helpers in a child of that, where
each can be picked: that is what to duplicate, link, hide or delete, and Select All takes all of it.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Collection, Iterable, Iterator, List, Optional

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils

__all__ = ["RigRoot"]


class _RigRootInternal:
    """What of a top, and of what a build made for one, counts in the world."""

    #: The constraints that hold each of their owner's channels within limits.
    LIMITS = ("LIMIT_LOCATION", "LIMIT_ROTATION", "LIMIT_SCALE")
    #: Those that copy: each part of a place, or all of it.
    COPIES = ("COPY_LOCATION", "COPY_ROTATION", "COPY_SCALE", "COPY_TRANSFORMS")
    #: Those that end their owner off the point it turns about (``NodeTail``).
    ENDS = ("PIVOT", "TRANSFORM")

    @classmethod
    def _counts_in_world(cls, con: Any) -> bool:
        """Whether *con*, on what hangs in nothing, says something along the world's own axes: a
        limit, what ends its owner past its channels (``NodeTail``), a place it holds those on, a
        matrix set before them, or a copy that takes some axes alone, turns one over, adds to what
        its owner has, or gives a length as its owner's own size. Any other puts its target's whole place in its owner's, whatever the
        two hang in."""
        from blendertk.rig_utils._node_tail import NodeTail
        from blendertk.rig_utils._rig_utils import RigUtils

        if con.type in cls.LIMITS or con.type == "CHILD_OF":
            return con.owner_space == "WORLD"
        if con.type in cls.ENDS:  # any other of these is part of what it stands beside (an aim's offset)
            return con.owner_space == "WORLD" and NodeTail.holds(con.id_data, con)
        if con.type == "GEOMETRY_ATTRIBUTE":
            return con.owner_space == "WORLD" and con.mix_mode == "BEFORE_FULL"
        if con.type == "COPY_SCALE" and con.owner_space == "LOCAL":  # one a node tree tells counts in the root there
            return con.target_space == "WORLD" and not any(held.type == "GEOMETRY_ATTRIBUTE" for held in con.target.constraints)
        if con.type not in cls.COPIES or not con.owner_space == con.target_space == "WORLD":
            return False
        whole = all(getattr(con, f"use_{axis}", True) and not getattr(con, f"invert_{axis}", False) for axis in "xyz")
        power = con.type == "COPY_SCALE" and (con.power != 1.0 or "power" in RigUtils.settings_that_move(con))
        return not whole or power or getattr(con, "use_offset", False) or getattr(con, "mix_mode", "REPLACE") != "REPLACE"

    @classmethod
    def _count_in(cls, con: Any, root: Any) -> None:
        """Have *con* (:meth:`_counts_in_world`) say it along *root*'s axes: both its ends, where it
        copies one to the other. With its root gone it says it along the world's. What ends its
        owner counts as its owner's channels do."""
        if con.type in cls.ENDS:
            con.owner_space = "LOCAL"
            return
        con.space_object = root
        if con.owner_space == "WORLD":
            con.owner_space = "CUSTOM"
        if con.type in cls.COPIES:
            con.target_space = "CUSTOM"


class RigRoot(_RigRootInternal):
    """A landed file's one root.

    Example:
        >>> RigRoot.hang(landing.objects, tops, "hero")  # the rig needs one, or None
        >>> RigRoot.above(top) is None  # what hangs from it hangs in nothing
        True
    """

    #: The mark of a root, by which it is found whatever a person calls it.
    MARK = NodeUtils.RIG_ROOT_PROP
    #: The mark of a collection no person made: a landed file's own (:attr:`FILE`), or the one of a
    #: rig's helpers (:attr:`HELPERS`).
    HOME, FILE, HELPERS = NodeUtils.RIG_HOME_PROP, "file", "helpers"

    @classmethod
    def make(cls, name: str = "root") -> Any:
        """A new root called *name*, at rest, in its file's own collection (:meth:`home`), else the scene's."""
        import bpy

        root = bpy.data.objects.new(name, None)
        root.empty_display_type = "PLAIN_AXES"
        root[cls.MARK] = True
        home = bpy.context.collection
        (home if home.get(cls.HOME) == cls.FILE else bpy.context.scene.collection).objects.link(root)
        return root

    @classmethod
    def is_root(cls, obj: Any) -> bool:
        """Whether *obj* is a file's root, wherever it stands and whatever it is called."""
        return obj is not None and getattr(obj, "get", None) is not None and bool(obj.get(cls.MARK))

    @classmethod
    def at_rest(cls, obj: Any) -> bool:
        """Whether *obj* is a root that stands for the world on every frame, and so is no node of a file:
        one a person moved, keyed, drove, constrained or hung under something is a group as any other."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_utils import RigUtils

        return cls.is_root(obj) and obj.parent is None and obj.matrix_basis == Matrix.Identity(4) and not RigUtils.moves(obj)

    @classmethod
    def above(cls, obj: Any) -> Optional[Any]:
        """What the object *obj* hangs under: ``None`` for a root, whose place is its file's world."""
        return None if cls.is_root(obj.parent) else obj.parent

    @classmethod
    def in_world(cls, con: Any) -> bool:
        """Whether the constraint *con* reads its owner in the world, or in what stands for its file's."""
        return con.owner_space == "WORLD" or con.owner_space == "CUSTOM" and cls.is_root(con.space_object)

    @classmethod
    def space_of(cls, con: Any) -> str:
        """The space the constraint *con* reads its owner in, the world's where it is :meth:`in_world`."""
        return "WORLD" if cls.in_world(con) else con.owner_space

    @staticmethod
    def _goes_by_curve(obj: Any) -> bool:
        """Whether a Follow Path in full force takes *obj* along: whatever it has of its own is then
        in its curve, by that one's place, turn and size, and hung beside it would count a root twice."""
        from blendertk.rig_utils.rig_graph_extract import RigGraphExtractor

        return any(con.type == "FOLLOW_PATH" and not RigGraphExtractor._is_idle(obj, con) and not RigGraphExtractor._in_part(con) for con in obj.constraints)

    @staticmethod
    def take(obj: Any, root: Any, frame: Optional[Any] = None) -> None:
        """Hang the top *obj* from *root*, by the channels it has, counted from *frame* (a 4 x 4
        along the scene's axes) where it has a still one of its own; one that hangs there stays."""
        from mathutils import Matrix

        if obj.parent != root:
            obj.parent, obj.matrix_parent_inverse = root, Matrix.Identity(4) if frame is None else frame

    @classmethod
    def of(cls, home: Any) -> Optional[Any]:
        """The root of the file that lands in the collection *home*, where it has one by now."""
        return next((obj for obj in home.objects if cls.is_root(obj)), None) if home.get(cls.HOME) == cls.FILE else None

    @classmethod
    def hang(cls, objects: List[Any], names: Collection[str], helpers: Iterable[Any], name: str, root: Optional[Any] = None) -> Optional[Any]:
        """Hang a landing from one root, where its rig leaves something in the world.

        Parameters:
            objects: What the landing made; the root joins them.
            names: Those of *objects* that hold their file's own up axis and unit, by name: one made
                in Blender has the scene's, and hangs in nothing as it did.
            helpers: What the rig's build made beside them, one that only holds or tells a number
                not among them.
            name: What to call the root.
            root: The one the build made already, for what it works out in what a top hangs in.

        Returns:
            The root; ``None``, and nothing hung, where nothing asks for one.
        """
        from blendertk.rig_utils._node_tail import NodeTail
        from blendertk.rig_utils._rig_utils import RigUtils

        tops = [obj for obj in objects if obj.parent in (None, root) and obj.name in names]
        loose = [helper for helper in helpers if helper.parent is None and helper != root]
        counted = [con for obj in (*tops, *loose) for con in obj.constraints if cls._counts_in_world(con)]
        # A size is a length of the world's however deep its node hangs: its place and its turn go along with what that hangs in.
        below = [held for obj in {obj.name: obj for obj in (*objects, *helpers)}.values() for held in (obj, *(obj.pose.bones if obj.pose else ()))]
        counted += [con for held in below for con in held.constraints if con.type == "COPY_SCALE" and con not in counted and cls._counts_in_world(con)]
        if not tops or root is None and not loose and all(NodeTail.holds(con.id_data, con) for con in counted):  # what ends one asks for none
            return None
        if root is None:
            root = cls.make(name)
        elif root.pop("rig_graph", None):  # no helper any more: a person's to move
            RigUtils.lock_place(root, False)
        root.name = name
        for obj in (*tops, *loose):
            if not cls._goes_by_curve(obj):
                cls.take(obj, root)
        for con in counted:
            cls._count_in(con, root)
        objects.append(root)
        return root

    @classmethod
    @contextmanager
    def home(cls, name: str) -> Iterator[Any]:
        """A new collection called *name* in the active one, which it is meanwhile: what a landing makes
        lies in it. Its name is given last, so that a grouping the file has by it keeps it. Nothing
        is left of one nothing landed in."""
        import bpy

        layer, home = CoreUtils.active_view_layer(), bpy.data.collections.new("landing")
        home[cls.HOME], was = cls.FILE, layer.active_layer_collection.collection
        was.children.link(home)
        layer.active_layer_collection = CoreUtils.layer_collection(home, layer) or layer.active_layer_collection
        try:
            yield home
        finally:
            layer.active_layer_collection = CoreUtils.layer_collection(was, layer) or layer.active_layer_collection
            if home.all_objects:
                home.name = name
                for held in home.children:
                    if held.get(cls.HOME) == cls.HELPERS:
                        held.name = f"{home.name} helpers"
            else:
                bpy.data.collections.remove(home)
