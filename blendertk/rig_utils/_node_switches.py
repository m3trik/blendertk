# !/usr/bin/python
# coding=utf-8
"""What shows and hides a node of a scene, and where each switch that does it stands."""

from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Set, Tuple, Union

import pythontk as ptk

from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._rig_root import RigRoot

#: ``(object, bone name)``, the name ``""`` for the object itself.
Node = Tuple[Any, str]


class Hider(NamedTuple):
    """One thing the flags of a node read: what it is (:attr:`NodeSwitches.OWN` ...), the node
    it is of, and the number that says it."""

    kind: str
    node: Node
    block: Any
    path: str

    @property
    def test(self) -> str:
        """What of the variable that reads it hides the node: a flag as it is, a switch by
        Maya's name where it is off, a joint's *Draw Style* where it is none."""
        return NodeSwitches.STYLED if self.kind == NodeSwitches.STYLE else NodeSwitches.HIDDEN if self.said else "{}"

    def hides(self, value: float) -> bool:
        """:attr:`test` of the number of a property."""
        return ptk.MaNodes.UNDRAWN - 0.5 <= value < ptk.MaNodes.UNDRAWN + 0.5 if self.kind == NodeSwitches.STYLE else abs(value) < 0.5

    @property
    def said(self) -> str:
        """The property a switch stands on; ``""`` for a flag."""
        return NodeSwitches.named(self.path) if self.path.endswith('"]') and "[" in self.path else ""


class NodeSwitches:
    """What shows and hides a node, there and back.

    Maya hides a node by its own switch and with whatever holds it, and what the node draws
    by a switch of the shape's own, which hides nothing the node holds. Blender has one switch
    for all of it, the hide flags of an object or a bone, which hide that one alone. So:

    * Where one switch alone hides a node, its flags are that switch, its keys or its driver.
      Whose it is, the scene tells: that of what the node draws where something under the node
      shows without it (:meth:`alone`), else the node's own.
    * Where more than one thing hides a node, its flags read them all (:meth:`compose`), and
      each stands where it is said: the node's own on a property ``visibility`` of the node
      (Maya's name: 1 shows), that of what it draws on the same property of its data (a
      locator's, which has none, and a mesh's on ``drawn.visibility`` of the node: Blender 5.1
      reads freed memory, and may close, where an object it hides has a mesh whose own numbers
      play), and what holds the node on the flags of that. Nothing is copied from a node onto what it holds.
    * A joint's *Draw Style* that plays (:attr:`STYLE`) hides its bone alone, read off the property
      that rides there.
    """

    #: A node's visibility here: a flag for the viewport and one for a render, each saying
    #: HIDDEN where Maya says shown.
    FLAGS = ("hide_viewport", "hide_render")
    #: What such a flag is driven by: Maya reads a number as shown from a half on, either side
    #: of zero (measured on 2025).
    HIDDEN = "abs({}) < 0.5"
    #: The switches :meth:`lifted` now, each ``(the data-block, the path)``.
    _lifted: Set[Tuple[Any, str]] = set()
    #: The property a switch stands on, by Maya's name.
    SHOWS = f'["{ptk.MaNodes.SHOWN}"]'
    #: The one that of a locator, or a mesh, stands on.
    DRAWS = f'["{NodeUtils.LOCATOR_SHOWN}"]'
    #: What the flags of a node read, and the variable that reads it: its own switch, that of
    #: what it draws, and what holds it.
    OWN, DRAWN, ABOVE = "own", "drawn", "above"
    #: A joint's *Draw Style*, the property it rides on, and where it draws no bone.
    STYLE, STYLED = "style", f"{ptk.MaNodes.UNDRAWN - 0.5} <= {{}} < {ptk.MaNodes.UNDRAWN + 0.5}"
    STYLES = '["drawStyle"]'

    # ------------------------------------------------------------------ the parts of a scene
    @classmethod
    def flags(cls, obj: Any, bone: str = "") -> Tuple[Any, Tuple[str, ...]]:
        """``(the data-block, its hide flags)`` the node shows by: an object's own
        (:attr:`FLAGS`); a bone's, the switch that hides it where a rig is posed
        (``RigUtils.bone_hide_slot``; a bone renders nothing)."""
        from blendertk.rig_utils._rig_utils import RigUtils

        if not bone:
            return obj, cls.FLAGS
        block, path = RigUtils.bone_hide_slot(obj, bone)
        return block, (path,)

    @classmethod
    def shape(cls, obj: Any, bone: str) -> Any:
        """The object the bone is drawn by, its custom shape; ``None`` where it has none, or one
        a rig's build drew it by (:meth:`is_helper`)."""
        shape = obj.pose.bones[bone].custom_shape
        return None if shape is None or cls.is_helper(shape) else shape

    @classmethod
    def data(cls, obj: Any, bone: str = "") -> Any:
        """The data of what the node draws: its own, or that of the object its bone is drawn
        by (:meth:`shape`); ``None`` where it draws nothing."""
        if bone:
            obj = cls.shape(obj, bone)
        data = getattr(obj, "data", None)
        return None if data is None or obj.type == "ARMATURE" else data

    @classmethod
    def place(cls, obj: Any, bone: str = "", drawn: bool = False) -> Optional[Tuple[Any, str, Any]]:
        """``(the data-block, the path, what holds it)`` of the property the node's own switch
        stands on where its flags say more, or with *drawn* that of what it draws; ``None``
        where it draws nothing that could hold one."""
        import bpy

        data = cls.data(obj, bone) if drawn else None
        if data is not None and data.id_type != "MESH":
            return data, cls.SHOWS, data
        held = obj.data.bones[bone] if bone else obj
        if drawn and data is None and not (held.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "locator" or not bone and obj.type == "EMPTY" and cls._draws((obj, ""))):
            return None
        path = cls.DRAWS if drawn else cls.SHOWS
        if bone:
            return obj, f'pose.bones["{bpy.utils.escape_identifier(bone)}"]{path}', obj.pose.bones[bone]
        return obj, path, obj

    @staticmethod
    def named(path: str) -> str:
        """The property the data *path* of a switch ends in."""
        return path[path.rindex('["') + 2 : -2]

    @staticmethod
    def is_helper(node: Any) -> bool:
        """Whether *node* (an object, or a bone of an armature's data) is one a rig build made
        for itself: no part of the scene it was built from."""
        return bool(node.get("rig_graph"))

    @classmethod
    def above(cls, obj: Any, bone: str = "") -> Optional[Node]:
        """The node the scene hangs the node from: a bone's parent bone, else its armature; an
        object's parent, or the bone of it the object hangs from. ``None`` at the top. What a
        rig's build put between is no node."""
        while True:
            if bone:
                parent = obj.data.bones[bone].parent
                bone = parent.name if parent is not None else ""
            elif RigRoot.above(obj) is None:
                return None
            else:
                bones = obj.parent.data.bones if obj.parent.type == "ARMATURE" else {}
                bone = obj.parent_bone if obj.parent_type == "BONE" and obj.parent_bone in bones else ""
                obj = obj.parent
            if not cls.is_helper(obj.data.bones[bone] if bone else obj):
                return obj, bone

    @staticmethod
    def kids() -> Dict[Any, List[Any]]:
        """``{object: its children}``: each read of an object's own ``children`` scans every
        object of the file."""
        import bpy

        out: Dict[Any, List[Any]] = {}
        for obj in bpy.data.objects:
            if obj.parent is not None:
                out.setdefault(obj.parent, []).append(obj)
        return out

    @classmethod
    def under(cls, obj: Any, bone: str = "", kids: Optional[Mapping[Any, List[Any]]] = None) -> List[Node]:
        """The nodes the scene hangs right under the node: a bone's child bones and the
        objects hung from it; an object's children, and an armature's top bones (the objects
        hung from a bone are that bone's). What hangs under one a rig's build put between
        hangs under the node. *kids*: :meth:`kids`, where the caller read them once."""
        kids = cls.kids() if kids is None else kids
        out: List[Node] = []
        todo: List[Node] = [(obj, bone)]
        while todo:
            obj, bone = todo.pop()
            bones = obj.data.bones if obj.type == "ARMATURE" else {}
            hung: List[Node] = [(obj, kid.name) for kid in (bones[bone].children if bone else (b for b in bones if b.parent is None))] if bones else []
            hung += [(kid, "") for kid in kids.get(obj, ()) if (kid.parent_bone if kid.parent_type == "BONE" and kid.parent_bone in bones else "") == bone]
            for kid in hung:
                (todo if cls.is_helper(kid[0].data.bones[kid[1]] if kid[1] else kid[0]) else out).append(kid)
        return out

    # ------------------------------------------------------------------ what plays a switch
    @staticmethod
    def playing(block: Any) -> Any:
        """The curves of the action *block* plays; ``None`` where it plays none."""
        from bpy_extras import anim_utils

        anim = getattr(block, "animation_data", None)
        if anim is None or anim.action is None or anim.action_slot is None:
            return None
        return anim_utils.action_get_channelbag_for_slot(anim.action, anim.action_slot)

    @classmethod
    def plays(cls, block: Any, path: str) -> Any:
        """What plays *path* of *block*: its driver, else its keys (an F-curve either way);
        ``None`` where nothing does, and one that is muted does not, but for the ones
        :meth:`lifted`."""
        return next((curve for curve in cls._set_by(block, path) if not curve.mute or (block, path) in cls._lifted), None)

    @classmethod
    def _set_by(cls, block: Any, path: str) -> List[Any]:
        """The driver and the keys *path* of *block* has, the one that plays first."""
        anim, bag = getattr(block, "animation_data", None), cls.playing(block)
        held = [anim.drivers.find(path) if anim is not None else None, bag.fcurves.find(path) if bag is not None else None]
        return [curve for curve in held if curve is not None]

    @classmethod
    @contextmanager
    def lifted(cls, objects: Iterable[Any], flags: Iterable[str] = FLAGS[:1]) -> Iterator[None]:
        """What plays the *flags* of each of *objects*, by default the monitor's, muted meanwhile,
        so that Blender evaluates one it hides; :meth:`plays` still tells of it."""
        curves = [(obj, path, curve) for path in flags for obj in objects for curve in cls._set_by(obj, path) if not curve.mute]
        cls._lifted.update((obj, path) for obj, path, _curve in curves)
        try:
            for _obj, _path, curve in curves:
                curve.mute = True
            yield
        finally:
            for obj, path, curve in curves:
                curve.mute = False
                cls._lifted.discard((obj, path))

    @classmethod
    @contextmanager
    def showing(cls, objects: Iterable[Any]) -> Iterator[None]:
        """Each of *objects* that its keys hide at this frame and show at another shown
        meanwhile: Blender selects and writes nothing it hides, and the file says when each is
        seen. What no file would say of stays hidden: one a driver hides, one whose viewport
        flag alone is keyed, one no key shows."""
        import bpy

        now = bpy.context.scene.frame_current_final

        def shows(obj: Any, flag: str) -> bool:
            curve = cls.plays(obj, flag)
            return curve is not None and curve.driver is None and any(key.co[1] < 0.5 for key in curve.keyframe_points)

        def hides(obj: Any) -> bool:
            # By its keys too: the flag of one just brought in or keyed says so once Blender plays them.
            return obj.hide_viewport or cls.plays(obj, cls.FLAGS[0]).evaluate(now) >= 0.5

        hidden = {obj: obj.hide_viewport for obj in objects if all(shows(obj, flag) for flag in cls.FLAGS) and hides(obj)}
        layer = CoreUtils.active_view_layer()
        try:
            with cls.lifted(hidden):
                for obj in hidden:
                    CoreUtils.reveal(obj)
                if hidden:
                    layer.update()
                yield
        finally:
            if hidden:
                layer.update()  # the keys play again and hide each: one shown by hand is put back after
            by_hand = [obj for obj, was in hidden.items() if not was]
            for obj in by_hand:
                CoreUtils.reveal(obj)
            if by_hand:
                layer.update()

    @classmethod
    def _held(cls, node: Node, drawn: bool = False) -> bool:
        """Whether the property of :meth:`place` is there and something plays it."""
        at = cls.place(*node, drawn=drawn)
        return at is not None and cls.named(at[1]) in at[2].keys() and cls.plays(at[0], at[1]) is not None

    @classmethod
    def _off(cls, node: Node, drawn: bool = False) -> bool:
        """Whether that property is there, stands still and says hidden."""
        at = cls.place(*node, drawn=drawn)
        return at is not None and cls.named(at[1]) in at[2].keys() and cls.plays(at[0], at[1]) is None and abs(float(at[2][cls.named(at[1])])) < 0.5

    # ------------------------------------------------------------------ read
    @classmethod
    def reads(cls, obj: Any, bone: str = "", driver: Any = None) -> Optional[Dict[str, Hider]]:
        """``{variable: what it reads}`` of the driver :meth:`compose` gave the flags of the
        node (*driver*: that of one flag, by default the first's); ``None`` where they are
        driven another way, or by none."""
        block, flags = cls.flags(obj, bone)
        fc = driver if driver is not None else block.animation_data.drivers.find(flags[0]) if block.animation_data else None
        if fc is None or fc.driver is None or str(fc.driver.type) != "SCRIPTED" or not len(fc.driver.variables):
            return None
        known: Dict[Tuple[Any, str], Hider] = {}
        for kind, drawn in ((cls.OWN, False), (cls.DRAWN, True)):
            at = cls.place(obj, bone, drawn)
            if at is not None:
                known[at[:2]] = Hider(kind, (obj, bone), *at[:2])
        if bone:
            styled = cls._style((obj, bone))
            known[styled.block, styled.path] = styled
        node = cls.above(obj, bone)
        while node is not None:
            over, paths = cls.flags(*node)
            for at in ((over, paths[0]), cls.place(*node)[:2]):
                known[at] = Hider(cls.ABOVE, node, *at)
            node = cls.above(*node)
        said: Dict[str, Hider] = {}
        for var in fc.driver.variables:
            target = var.targets[0]
            held = known.get((target.id, str(target.data_path))) if var.type == "SINGLE_PROP" and target.id is not None else None
            if held is None:
                return None
            said[var.name] = held
        return said if sorted(fc.driver.expression.split(" or ")) == sorted(held.test.format(name) for name, held in said.items()) else None

    @classmethod
    def slot(cls, obj: Any, bone: str = "", drawn: bool = False) -> Tuple[Any, Tuple[str, ...], bool]:
        """``(the data-block, the paths, whether they say hidden)`` the node's own switch
        stands on, or with *drawn* that of what it draws: its property where that is read or
        played, else the flags."""
        node, at = (obj, bone), cls.place(obj, bone, drawn)
        kind = cls.DRAWN if drawn else cls.OWN
        if at is not None and (cls._held(node, drawn) or not drawn and cls._stands_apart(node) or any(held.kind == kind for held in (cls.reads(obj, bone) or {}).values())):
            return at[0], (at[1],), False
        return (*cls.flags(obj, bone), True)

    @classmethod
    def played(cls, obj: Any, bone: str = "", kids: Optional[Mapping[Any, List[Any]]] = None) -> Dict[str, Tuple[Any, str, bool]]:
        """``{what it is: (the data-block, the path, whether it says hidden)}`` of each switch
        of the node something plays: its own (:attr:`OWN`), and that of what it draws
        (:attr:`DRAWN`), its flags being either (:meth:`alone`) where they are one switch."""
        said: Dict[str, Tuple[Any, str, bool]] = {}
        for kind, drawn in ((cls.OWN, False), (cls.DRAWN, True)):
            block, paths, hides = cls.slot(obj, bone, drawn)
            path = next((path for path in paths if cls.plays(block, path) is not None), None)
            if path is None or hides and (drawn or cls.reads(obj, bone) is not None):
                continue
            said[cls.DRAWN if hides and cls.alone(obj, bone, kids) else kind] = block, path, hides
        return said

    @classmethod
    def own(cls, obj: Any, bone: str = "") -> Tuple[Any, Tuple[str, ...], bool]:
        """:meth:`slot` of the node's own switch, for a caller about to play it: where its flags
        say only what else hides it, they read a switch of its own from here on."""
        found = cls.slot(obj, bone)
        if found[2] and cls.reads(obj, bone) is not None:
            cls.compose([(obj, bone)])
            found = cls.slot(obj, bone)
        return found

    @classmethod
    def track(cls, obj: Any, bone: str = "", flag: str = "") -> Optional[Callable[[float], bool]]:
        """``frame -> whether the node is hidden`` by *flag* (by default its first), told from
        the keys behind it with nothing played. ``None`` where something else plays it, or a
        switch it reads: only the scene, played, tells."""
        block, flags = cls.flags(obj, bone)
        path = flag or flags[0]
        curve = cls.plays(block, path)
        if curve is None:
            still = bool(block.path_resolve(path))
            return lambda _frame: still
        if curve.driver is None:
            return lambda frame: curve.evaluate(frame) >= 0.5
        said: List[Callable[[float], bool]] = []
        for held in (cls.reads(obj, bone, curve) or {}).values():
            if held.said:
                switch = cls.plays(held.block, held.path)
                if switch is not None and switch.driver is not None:
                    return None
                still = held.hides(float(cls._holder(held.node).get(held.said, 0))) if held.kind == cls.STYLE else cls._off(held.node, held.kind == cls.DRAWN)
                said.append(lambda frame, switch=switch, still=still, held=held: still if switch is None else held.hides(switch.evaluate(frame)))
            else:
                over = cls.track(*held.node, held.path if not held.node[1] else "")
                if over is None:
                    return None
                said.append(over)
        return (lambda frame: any(hides(frame) for hides in said)) if said else None

    @classmethod
    def keys(cls, obj: Any, bone: str = "", drawn: bool = False) -> List[List[float]]:
        """``[[frame, 1 shown | 0 hidden], ...]`` the switch :meth:`slot` finds is keyed at;
        none where no keys play it."""
        block, paths, hides = cls.slot(obj, bone, drawn)
        curve = next((fc for fc in (cls.plays(block, path) for path in paths) if fc is not None and fc.driver is None), None)
        return sorted([float(k.co[0]), float((abs(k.co[1]) < 0.5) == hides)] for k in curve.keyframe_points) if curve is not None else []

    @classmethod
    def state(cls, obj: Any, bone: str = "", kids: Optional[Mapping[Any, List[Any]]] = None) -> Any:
        """What plays whether the node shows, as the writer of a Maya file is told it
        (``ptk.MaLanding.show``): the keys of its own switch (:meth:`keys`); ``{"above":
        keys}`` of a node that hides with what holds it as well, none where it has none of its
        own; ``{"drawn": keys}`` where they hide what it draws alone (:meth:`alone`), or beside
        its own a locator's or a mesh's, which no data holds. ``None`` where no keys play it."""
        keys, said = cls.keys(obj, bone), {}
        if any(held.kind == cls.ABOVE for held in (cls.reads(obj, bone) or {}).values()):
            said[cls.ABOVE] = keys
        elif keys:
            said[cls.DRAWN if cls.slot(obj, bone)[2] and cls.alone(obj, bone, kids) else cls.OWN] = keys
        block, paths, hides = cls.slot(obj, bone, drawn=True)
        if not hides and cls.named(paths[0]) == NodeUtils.LOCATOR_SHOWN:
            said[cls.DRAWN] = cls.keys(obj, bone, drawn=True)
        return (said[cls.OWN] if set(said) == {cls.OWN} else said) if any(said.values()) or cls.ABOVE in said else None

    @classmethod
    def alone(cls, obj: Any, bone: str = "", kids: Optional[Mapping[Any, List[Any]]] = None) -> bool:
        """Whether the flags of the node hide what it draws and nothing it holds, as they do
        here: something hung under it, however deep, shows where it does not. Maya says that of
        its shapes; the node's own switch hides all of it. False for one that draws nothing a
        switch could be said of."""
        if not (cls.data(obj, bone) is not None or not bone and obj.type == "ARMATURE" or cls._draws((obj, bone))):
            return False
        if bone and cls.shape(obj, bone) is None:
            return False
        return cls.holds_shown(obj, bone, kids)

    @classmethod
    def holds_shown(cls, obj: Any, bone: str = "", kids: Optional[Mapping[Any, List[Any]]] = None) -> bool:
        """Whether something hung under the node, however deep, shows where the node does not."""
        node = obj, bone
        hidden, todo = {node}, [node]
        kids = cls.kids() if kids is None else kids
        while todo:
            for kid in cls.under(*todo.pop(), kids=kids):
                if cls._hides_with(kid, hidden, node):
                    hidden.add(kid)
                elif cls._draws(kid):
                    return True
                todo.append(kid)
        return False

    @staticmethod
    def _draws(node: Node) -> bool:
        """Whether *node* draws something of its own: not a group's empty or bone, and not an
        armature, whose bones do."""
        obj, bone = node
        held = obj.data.bones[bone] if bone else obj
        return held.get(NodeUtils.MAYA_NODE_TYPE_PROP) != "group" and (bool(bone) or obj.type != "ARMATURE")

    @classmethod
    def _hides_with(cls, kid: Node, hidden: Set[Node], node: Node) -> bool:
        """Whether *kid* is hidden wherever *node* is, by what it reads of *hidden*, by being
        off, or by keys that say so; and a bone wherever its armature is."""
        if kid[1] and (kid[0], "") in hidden:
            return True
        said = cls.reads(*kid)
        if said is not None:
            return any(held.kind == cls.ABOVE and held.node in hidden for held in said.values())
        block, flags = cls.flags(*kid)
        if cls.plays(block, flags[0]) is None:
            return bool(block.path_resolve(flags[0]))
        mine, over = cls.keys(*kid), cls.keys(*node)
        if not mine or not over:
            return False

        def shown(keys: List[List[float]], frame: float) -> float:
            return next((on for at, on in reversed(keys) if at <= frame), keys[0][1])

        return not any(shown(mine, at) and not shown(over, at) for at, _on in (*mine, *over))

    # ------------------------------------------------------------------ written
    @classmethod
    def compose(
        cls,
        own: Iterable[Node] = (),
        drawn: Iterable[Node] = (),
        off: Iterable[Node] = (),
        bags: Optional[Callable[[Any], List[Any]]] = None,
        styled: Iterable[Node] = (),
    ) -> Set[Node]:
        """Have each node hide where anything that hides it in Maya does: all that hangs under
        a node whose own switch moves, and each node whose own, or whose shape's, does.

        Parameters:
            own: The nodes whose own switch something plays, or is about to (a rig's record).
            drawn: Those of which the switch of what they draw is.
            off: Those hidden whatever their switches say, for a reason no switch here tells (a
                display layer's): their flags stay as they stand.
            bags: Gives the curves of every action an object is keyed in (each take's); by
                default those of the one it plays.
            styled: The bones whose *Draw Style* plays, on the property of its name.

        Returns:
            The nodes whose flags read what hides them now."""
        from blendertk.rig_utils._rig_utils import RigUtils

        own, drawn, off, styled = list(own), list(drawn), list(off), set(styled)
        found: Dict[Node, None] = dict.fromkeys((*own, *drawn, *off, *styled))
        kids, todo, seen = cls.kids(), list(own), set()
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                hung = cls.under(*node, kids=kids)
                found.update(dict.fromkeys(hung))
                todo += hung
        own, drawn, off = set(own), set(drawn), set(off)

        def deep(node: Node) -> int:
            count, node = 0, cls.above(*node)
            while node is not None:
                count, node = count + 1, cls.above(*node)
            return count

        read: Set[Node] = set()
        for node in sorted(found, key=deep):  # each after what holds it
            if cls._compose(node, own, drawn, off, bags, kids, node in styled):
                read.add(node)
        if read:
            RigUtils.refresh_drivers(list(dict.fromkeys(cls.flags(*node)[0] for node in read)))
        return read

    @classmethod
    def _compose(cls, node: Node, own: Set[Node], drawn: Set[Node], off: Set[Node], bags: Any, kids: Mapping[Any, List[Any]], styled: bool = False) -> bool:
        block, flags = cls.flags(*node)
        styled = styled or cls._styled(node)
        playing = cls.plays(block, flags[0])
        native = playing is not None and cls.reads(*node) is None
        shape = native and node not in own and cls.alone(*node, kids=kids)  # its flags are its shape's switch
        mine = node in own or native and not shape or cls._held(node)
        if node in off or cls._stands_apart(node):
            if mine and cls._apart(node, bags):
                for flag in flags:
                    setattr(cls._holder(node), flag.rpartition(".")[2], True)
            return False
        if playing is None and not mine and block.path_resolve(flags[0]):
            return False  # off, whatever else hides it
        hiders = cls._hiders(node, own, drawn, off, mine, kids)
        if shape or node in drawn or cls._held(node, drawn=True) or mine and cls._off(node, drawn=True):
            if not mine and not hiders and cls.alone(*node, kids=kids):  # its flags say it whole
                cls._onto_flags(node)
                return False
            if shape and not cls._apart(node, bags, drawn=True):  # a driver is there: a person's
                return False
            hiders.insert(0, cls._hider(node, drawn=True))
        if styled:
            hiders.insert(0, cls._style(node))
        if not hiders:
            return False
        if mine:
            if native and not cls._apart(node, bags):
                return False
            hiders.insert(0, cls._hider(node))
        cls._read(block, flags, hiders)
        return True

    @classmethod
    def said_whole(cls, nodes: Iterable[Node]) -> None:
        """Take the property that says what each of *nodes* draws is off, and stands still,
        where its flags say it whole (:meth:`alone`)."""
        kids = cls.kids()
        for node in nodes:
            if cls._off(node, drawn=True) and cls.alone(*node, kids=kids):
                block, path, holder = cls.place(*node, drawn=True)
                if block is node[0] or block.users == 1:
                    del holder[cls.named(path)]

    @classmethod
    def _stands_apart(cls, node: Node) -> bool:
        """Whether the own switch of *node*, whose flags are off for a reason no switch here
        tells (:meth:`compose`, *off*; a group's bone, which is there only to hold others),
        stands on its property."""
        block, flags = cls.flags(*node)
        holder = cls._holder(node)
        if cls.plays(block, flags[0]) is not None or not block.path_resolve(flags[0]):
            return False
        return ptk.MaNodes.SHOWN in holder.keys() or bool(node[1]) and holder.bone.get(NodeUtils.MAYA_NODE_TYPE_PROP) == "group"

    @classmethod
    def _hider(cls, node: Node, drawn: bool = False) -> Hider:
        """The switch of *node* on its property, made where it is not there yet."""
        block, path, holder = cls.place(*node, drawn=drawn)
        if cls.named(path) not in holder.keys():
            holder[cls.named(path)] = 1.0
        return Hider(cls.DRAWN if drawn else cls.OWN, node, block, path)

    @classmethod
    def _style(cls, node: Node) -> Hider:
        """The *Draw Style* of the bone *node*, on the property that rides there."""
        import bpy

        return Hider(cls.STYLE, node, node[0], f'pose.bones["{bpy.utils.escape_identifier(node[1])}"]{cls.STYLES}')

    @classmethod
    def _styled(cls, node: Node) -> bool:
        """Whether the flag of *node* reads that style: it says more by it than what hides all it holds."""
        return bool(node[1]) and any(held.kind == cls.STYLE for held in (cls.reads(*node) or {}).values())

    @classmethod
    def _hiders(cls, node: Node, own: Set[Node], drawn: Set[Node], off: Set[Node], mine: bool, kids: Mapping[Any, List[Any]]) -> List[Hider]:
        """What above *node* hides it: the flags of the next node up that says no more by them
        than what hides all it holds (they read what is above that), and before it the own
        switch of each whose flags say something else as well, or a group's bone, whose flag
        says that nothing is drawn of it. One that stands still hides all it holds already, and
        is read only where *node* has a moving switch of its own (*mine*)."""
        out: List[Hider] = []
        at = cls.above(*node)
        while at is not None:
            block, flags = cls.flags(*at)
            playing = cls.plays(block, flags[0]) is not None
            mixed = at in off or at in drawn or cls._held(at, drawn=True) or cls._off(at, drawn=True) or cls._stands_apart(at) or cls._styled(at)
            if not mixed and playing and at not in own and cls.reads(*at) is None:
                mixed = cls.alone(*at, kids=kids)
            if not mixed:
                if at in own or playing or mine and block.path_resolve(flags[0]):
                    out.append(Hider(cls.ABOVE, at, block, flags[0]))
                break
            if at in own or cls._held(at) or mine and cls._off(at):
                out.append(cls._hider(at)._replace(kind=cls.ABOVE))
            at = cls.above(*at)
        return out

    @classmethod
    def _read(cls, block: Any, flags: Tuple[str, ...], hiders: List[Hider]) -> None:
        """Have each of *flags* hide where any of *hiders* says so."""
        from blendertk.rig_utils._rig_utils import RigUtils

        named: Dict[str, Hider] = {}
        for held in hiders:
            name = held.kind
            while name in named:
                name = f"{held.kind}{len(named)}"
            named[name] = held
        for flag in flags:
            drivers = getattr(block.animation_data, "drivers", None)
            fc = drivers.find(flag) if drivers is not None else None
            fc = fc or RigUtils._driver_add(block, flag)
            for var in list(fc.driver.variables):
                fc.driver.variables.remove(var)
            for name, held in named.items():
                RigUtils.add_prop_var(fc, name, held.block, held.path, id_type=held.block.id_type)
            fc.driver.type = "SCRIPTED"
            fc.driver.expression = " or ".join(held.test.format(name) for name, held in named.items())

    @staticmethod
    def _holder(node: Node) -> Any:
        return node[0].pose.bones[node[1]] if node[1] else node[0]

    @classmethod
    def _apart(cls, node: Node, bags: Any = None, drawn: bool = False) -> bool:
        """Move the keys on the flags of *node* to the property its own switch stands on, or
        with *drawn* that of what it draws. False where a driver plays the flags."""
        block, flags = cls.flags(*node)
        anim = block.animation_data
        if anim is not None and anim.drivers.find(flags[0]) is not None:
            return False
        steps = [(bag, curve) for bag in (bags(block) if bags is not None else [cls.playing(block)]) if bag is not None for curve in (bag.fcurves.find(flags[0]),) if curve is not None]
        at, path, holder = cls.place(*node, drawn=drawn)
        if cls.named(path) not in holder.keys():
            holder[cls.named(path)] = 1.0
        for bag, curve in steps:
            keys = [(float(k.co[0]), float(k.co[1] < 0.5)) for k in curve.keyframe_points]
            cls._key(bag if at is block else CoreUtils.bag_of(at), path, keys)
            for flag in flags:
                gone = bag.fcurves.find(flag)
                if gone is not None:
                    bag.fcurves.remove(gone)
        return True

    @classmethod
    def _onto_flags(cls, node: Node) -> None:
        """Move the keys of what *node* draws from their property to its flags, which say it
        whole; the property goes, but one a driver plays."""
        at, path, holder = cls.place(*node, drawn=True)
        curve = cls.plays(at, path)
        if curve is not None and curve.driver is not None:
            cls._read(*cls.flags(*node), [cls._hider(node, drawn=True)])
            return
        block, flags = cls.flags(*node)
        if curve is not None:
            keys = [(float(k.co[0]), float(abs(k.co[1]) < 0.5)) for k in curve.keyframe_points]
            for flag in flags:
                cls._key(CoreUtils.bag_of(block), flag, keys)
            bag = cls.playing(at)
            bag.fcurves.remove(curve)
            motion = at.animation_data
            if not len(bag.fcurves) and not len(motion.drivers) and not len(motion.nla_tracks):
                at.animation_data_clear()
        if cls.named(path) in holder.keys():
            del holder[cls.named(path)]

    @staticmethod
    def _key(bag: Any, path: str, keys: List[Tuple[float, float]]) -> None:
        """Key *path* in the curves *bag* at *keys*, ``[(frame, value)]``, held between them."""
        curve = bag.fcurves.find(path) or bag.fcurves.new(path)
        curve.keyframe_points.clear()
        curve.keyframe_points.add(len(keys))
        curve.keyframe_points.foreach_set("co", [number for key in keys for number in key])
        for key in curve.keyframe_points:
            key.interpolation = "CONSTANT"
        curve.update()

    @classmethod
    def key(cls, node: Node, steps: Iterable[Tuple[float, Union[bool, float]]], bag: Any, drawn: bool = False) -> None:
        """Key the own switch of *node* in the curves *bag*, where it stands (:meth:`slot`), or
        with *drawn* that of what it draws, on its property: shown or hidden from each frame of
        *steps*, ``[(frame, shown)]``."""
        paths, hides = ((cls._hider(node, drawn=True).path,), False) if drawn else cls.slot(*node)[1:]
        keys = [(float(frame), float(bool(shown) != hides)) for frame, shown in steps]
        for path in paths:
            cls._key(bag, path, keys)


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
