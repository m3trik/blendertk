# !/usr/bin/python
# coding=utf-8
"""What was made of a scene file, stood and played as the file says.

:class:`_NodeLanding` takes the objects and bones made of a file's nodes and the nodes
themselves (a ``ptk.PlacedNodes``: ``ptk.MaNodes``, ``ptk.FbxNodes``), and gives each its
place, its rest and its keys, whichever format the file is of.

Each node is one product. ``left @ local @ right`` is what its object or bone
holds, *local* the file's own place of it over its parent, *right* what Blender
draws it turned by (a camera's axis, a bone's direction, the size it was bound
at) and *left* its parent's *right* undone. Where the product only scales a
curve, or moves it to another axis, the file's curve lands with its keys; where
it mixes several, the mix is fitted at their keys.
"""

import logging
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils


class _Turns:
    """What the landing asks of a turn's 3 x 3 matrix."""

    @staticmethod
    def near(a: Any, b: Any, within: float = 1e-6) -> bool:
        return bool(np.abs(np.asarray(a) - np.asarray(b)).max(initial=0.0) <= within)

    @staticmethod
    def squared(turn: Any) -> Any:
        """*turn*'s axes at right angles and one long, as Blender squares a bone's: Y kept,
        then Z as near as it can be."""
        y = turn[:, 1] / np.linalg.norm(turn[:, 1])
        z = turn[:, 2] - y * (turn[:, 2] @ y)
        z /= np.linalg.norm(z)
        return np.stack([np.cross(y, z), y, z], axis=1)


class _Place:
    """How one node of the file lands on one object or pose bone."""

    def __init__(self, nodes: Any, path: List[int], left: Any, sizes: Any, right: Any):
        """*path* is the node and those between it and what its target hangs
        from, the nearest first; *left* takes the local place into the target's
        channels, *sizes* its turn and size alone (a bone that sets its parent's
        scale aside has the two apart); *right* turns what is drawn."""
        self.nodes, self.path = nodes, path
        self.left, self.sizes, self.right = left, sizes, right
        self._part = None

    def at(self, moves: Optional[Dict[int, Any]] = None) -> Any:
        """The target's matrix: ``(n, 4, 4)``, one at rest without *moves*
        (``{node: its sampled properties}``)."""
        place = np.eye(4)[None]
        for uid in self.path:
            held = (moves or {}).get(uid)
            here = self.nodes.local(uid, held)
            place = (here if held is not None else here[None]) @ place
        place = place @ self.right
        out = np.broadcast_to(np.eye(4), place.shape).copy()
        out[:, :3, 3] = place[:, :3, 3] @ self.left[:3, :3].T + self.left[:3, 3]
        out[:, :3, :3] = self.sizes @ place[:, :3, :3]
        return out

    @property
    def part(self) -> Optional[Tuple[Any, Any, Any]]:
        """``(turn before, turn after, size per axis as (file axis, factor))``
        where the file's turn and size stay apart in the target, else ``None``."""
        if self._part is None:
            self._part = self._parted() or ()
        return self._part or None

    def _parted(self):
        if len(self.path) != 1:
            return None
        size = np.cbrt(abs(np.linalg.det(self.sizes)))
        if size < 1e-12:
            return None
        before = self.sizes / size
        if not _Turns.near(before @ before.T, np.eye(3), 1e-5):
            return None
        turn = self.right[:3, :3]
        axes = np.abs(turn).argmax(axis=0)
        factors = turn[axes, range(3)]
        bare = np.zeros((3, 3))
        bare[axes, range(3)] = factors
        if sorted(axes) != [0, 1, 2] or not _Turns.near(turn, bare, 1e-5 * np.abs(factors).max()):
            return None
        after = bare / np.abs(factors)
        flip = np.sign(np.linalg.det(before) * np.linalg.det(after))
        return before, after * flip, [(int(a), float(size * abs(f) * flip)) for a, f in zip(axes, factors)]

    def split(self, moves: Optional[Dict[int, Any]] = None) -> Tuple[Any, Any, Any]:
        """``(locations, turns, sizes)`` of :meth:`at`, the turns as matrices."""
        place = self.at(moves)
        if self.part is not None:
            before, after, sizes = self.part
            uid, scale = self.path[0], self.nodes.MOVES[2]
            held = dict((moves or {}).get(uid) or {})
            size = held.get(scale)
            if size is None:
                size = np.repeat(self.nodes.setting(uid, scale)[None], len(place), axis=0)
            held[scale] = np.ones((len(place), 3))
            turns = before @ self.nodes.local(uid, held)[:, :3, :3] @ after
            return place[:, :3, 3], turns, np.stack([size[:, a] * f for a, f in sizes], axis=1)
        turns = place[:, :3, :3]
        sizes = np.linalg.norm(turns, axis=1) * np.where(np.linalg.det(turns) < 0, -1.0, 1.0)[:, None]
        safe = np.where(np.abs(sizes) < 1e-12, 1.0, sizes)
        return place[:, :3, 3], turns / safe[:, None, :], sizes

    def axes(self) -> List[Tuple[int, float]]:
        """``[(channel, sign)]`` per axis the file turns the node about, where the
        target is turned by the same amount about one of its own; ``[]`` where
        it rests turned from the file's zero, or an axis tilts on the way."""
        if self.part is None:
            return []
        before, after, _sizes = self.part
        uid, onto = self.path[0], []
        turn = 37.0
        degrees = np.vstack([np.zeros(3), np.eye(3) * turn])
        ones = np.ones((4, 3))
        _move, rotate, scale = self.nodes.MOVES
        turns = before @ self.nodes.local(uid, {rotate: degrees, scale: ones})[:, :3, :3] @ after
        if not _Turns.near(turns[0], np.eye(3), 1e-4):
            return []
        for place in turns[1:]:
            axis = np.array([place[2, 1] - place[1, 2], place[0, 2] - place[2, 0], place[1, 0] - place[0, 1]])
            axis /= 2.0 * np.sin(np.radians(turn))
            channel = int(np.abs(axis).argmax())
            if not _Turns.near(np.abs(axis), np.eye(3)[channel], 1e-4):
                return []
            onto.append((channel, float(np.sign(axis[channel]))))
        return onto if sorted(c for c, _s in onto) == [0, 1, 2] else []


class _Bone:
    """One joint of the file as the bone an importer made of it."""

    def __init__(self, uid: int, name: str, above: Optional[int]):
        self.uid, self.name, self.above = uid, name, above
        self.children: List[int] = []
        self.leaves: List[int] = []  # joints under it the importer was told to leave out
        self.turn = np.eye(4)
        self.rest = np.eye(4)
        self.ends: List[Any] = []  # where the joints under it stand, in the armature
        self.length = 1.0
        self.apart = False  # sets its parent's scale aside
        self.right = np.eye(4)


class _NodeLanding:
    """Stands and plays the objects made of a file's nodes.

    A format fills in what it states its own way: what an object's data takes of its node
    (:meth:`_stand_data`), and :attr:`WEIGHT`.
    """

    #: The setting a shape's curve keys, and what one of it is on a key's slider.
    WEIGHT: Tuple[str, float] = ("weight", 1.0)
    #: ``{how a key leaves: the word a channel record has for it}``.
    INTERPOLATIONS = {"step": "step", "stepnext": "step", "linear": "linear", "bezier": "smooth"}

    def __init__(
        self,
        nodes: Any,
        objects: Mapping[int, Any],
        bones: Mapping[int, Tuple[Any, str]],
        shapes: Optional[Mapping[int, List[Tuple[Any, Optional[Callable]]]]] = None,
        *,
        align_bones: bool = False,
        global_scale: float = 1.0,
        anim_offset: float = 0.0,
        logger: Any = None,
    ):
        """
        Parameters:
            nodes: The file's, a ``ptk.PlacedNodes``.
            objects: The object made of each node.
            bones: The ``(armature, bone name)`` made of each joint.
            shapes: The key blocks made of each blend shape target, each with its share of
                the target's weight (``share(weights) -> values``; ``None`` for all of it).
            align_bones: Point each bone at its children, as *automatic bone
                orientation* does, where the file's axes point another way.
            global_scale: The import's own scale.
            anim_offset: Frames added to every key.
        """
        self.nodes, self.log = nodes, logger or logging.getLogger(__name__)
        self.align, self.offset = align_bones, float(anim_offset)
        self._sizes_keyed: Optional[set] = None  # the nodes a take keys the size of, read once
        self.upright = nodes.upright.copy()
        self.upright[:3, :3] *= self._scale(global_scale)
        #: What :meth:`play` keyed: ``{take: {object, mesh keys or camera: its action}}``.
        self.actions: Dict[str, Dict[Any, Any]] = {}
        self.objects: Dict[int, Any] = dict(objects)
        self.bones: Dict[int, Tuple[Any, str]] = dict(bones)
        self.shapes = dict(shapes or {})
        self._rights: Dict[int, Any] = {}
        self._skeletons: Dict[Any, Dict[int, _Bone]] = {}
        self._bound: Dict[Any, Any] = {}
        self._id_of = {obj: uid for uid, obj in self.objects.items()}

    @staticmethod
    def _scale(global_scale: float) -> float:
        """What a meter of the file is in the scene's units."""
        import bpy

        unit = bpy.context.scene.unit_settings
        return global_scale / (1.0 if unit.system == "NONE" else unit.scale_length)

    @staticmethod
    def keep_time(fps: float, own_fps: float, logger: Any = None) -> None:
        """Play the scene at *fps*, the rate a file is told in, and say so where its own,
        *own_fps*, is another: the scene keeps its rate then, and each key its second."""
        import bpy

        render = bpy.context.scene.render
        if abs(render.fps / render.fps_base - fps) > 1e-4:
            render.fps = max(1, round(fps))
            render.fps_base = render.fps / fps
        if logger is not None and abs(own_fps - fps) > 1e-4:
            logger.info(
                f"The scene keeps its {fps:g} frames a second: what came in at {own_fps:g} "
                "plays at the speed it had, its keys between whole frames where they fall there."
            )

    # -------------------------------------------------------------- at rest
    def stand(self, takes: Iterable[str] = ()) -> None:
        """Build every skeleton's rest, then stand each bone and object where the
        file does. A joint that slides in one of *takes* is held to its parent's
        end by nothing."""
        moving = [self.nodes.curves(take) for take in takes]
        for uid, obj in self.objects.items():
            self._rights[uid] = np.eye(4) if obj.type == "ARMATURE" or uid not in self.nodes.nodes else self.nodes.drawn(uid)
        for obj in self.objects.values():
            if obj.type == "ARMATURE":
                self._skeletons[obj] = self._measured(obj)
        for obj, bones in self._skeletons.items():
            self._build(obj, bones, moving)
            for uid, bone in bones.items():
                self._set(obj.pose.bones[bone.name], self.place_of(uid, bone=True))
        self._conceal()
        for uid, obj in self.objects.items():
            if uid not in self.nodes.nodes:  # the skeleton's own group: the file's axes
                self._set_matrix(obj, self.upright)
                continue
            obj.hide_viewport = not self.nodes.shown(uid)
            self._stand_data(uid, obj)
            if self._skinned(uid):
                self._stand_skin(uid, obj)
                continue
            obj.matrix_parent_inverse.identity()
            self._set(obj, self.place_of(uid))

    def _stand_data(self, uid: int, obj: Any) -> None:
        """Give what *obj* draws what only its node says of it."""

    @property
    def unit(self) -> float:
        """What one of the file's units is in the scene's."""
        return float(np.cbrt(abs(np.linalg.det(self.upright[:3, :3]))))

    def _conceal(self) -> None:
        """Hide each bone the file does not show: a joint switched off, or under a
        node that is (a node hides what hangs under it), and a group among joints,
        which is a bone here only to hold them."""
        from blendertk.rig_utils._rig_utils import RigUtils

        nodes = self.nodes.nodes
        for uid, (armature, name) in self.bones.items():
            above, shown = uid, nodes[uid].is_joint
            while shown and above is not None:
                shown = self.nodes.shown(above)
                above = nodes[above].parent if nodes[above].parent in nodes else None
            if not shown:
                RigUtils.hide_bone(armature, name)

    def _skinned(self, uid: int) -> bool:
        obj = self.objects[uid]
        return uid in self.nodes.skins and obj.parent is not None and obj.parent.type == "ARMATURE"

    def _path(self, uid: int, above: Optional[int]) -> List[int]:
        """Node *uid* and those over it, up to and without *above*."""
        path, at = [], uid
        while at is not None and at != above and at in self.nodes.nodes:
            path.append(at)
            at = self.nodes.nodes[at].parent
        return path

    def place_of(self, uid: int, bone: bool = False) -> _Place:
        """How node *uid* lands on its bone, or on its object."""
        if bone:
            obj, _name = self.bones[uid]
            held = self._skeletons[obj]
            this = held[uid]
            above = held.get(this.above)
            over = np.eye(4) if above is None else above.rest
            rest = np.linalg.inv(np.linalg.inv(over) @ this.rest)
            under = np.eye(4) if above is None else np.linalg.inv(above.right)
            left = rest @ under
            sizes = left[:3, :3]
            if this.apart:
                turn = np.eye(3) if above is None else above.right[:3, :3]
                sizes = rest[:3, :3] @ np.linalg.inv(turn / np.linalg.norm(turn, axis=0))
            stop = this.above if above is not None else self._id_of.get(obj)
            return _Place(self.nodes, self._path(uid, stop), left, sizes, this.right)
        obj = self.objects[uid]
        right = self._rights[uid]
        if obj.parent is None:
            return _Place(self.nodes, self._path(uid, None), self.upright, self.upright[:3, :3], right)
        holder = self._id_of.get(obj.parent)
        left = np.eye(4) if holder is None else np.linalg.inv(self._rights[holder])
        if obj.parent_type == "BONE":
            bones = self._skeletons[obj.parent]
            found = next(((u, b) for u, b in bones.items() if b.name == obj.parent_bone), None)
            if found is None:  # a bone its armature no longer holds: it hangs on the armature
                self.log.warning(f"{obj.name}: its parent bone {obj.parent_bone!r} is not in {obj.parent.name}.")
            else:
                holder, this = found
                left = np.linalg.inv(this.right)
                left = self.nodes.moved((0.0, -this.length, 0.0))[0] @ left
        return _Place(self.nodes, self._path(uid, holder), left, left[:3, :3], right)

    @staticmethod
    def _set_matrix(target: Any, place: Any) -> None:
        from mathutils import Matrix

        target.matrix_basis = Matrix(place.tolist())

    def _set(self, target: Any, place: _Place) -> None:
        """Give *target* its channels at rest."""
        from mathutils import Matrix

        at, turns, sizes = place.split()
        turn = Matrix(turns[0].tolist())
        target.location = at[0]
        if target.rotation_mode == "QUATERNION":
            target.rotation_quaternion = turn.to_quaternion()
        else:
            target.rotation_euler = turn.to_euler(target.rotation_mode)
        target.scale = sizes[0]

    def _stand_skin(self, uid: int, obj: Any) -> None:
        """Stand a skinned mesh in its armature as it was bound, its own channels
        where the node rests now."""
        from mathutils import Matrix

        arm = self._id_of.get(obj.parent)
        now = np.eye(4) if arm not in self.nodes.nodes else self.nodes.world(arm)
        drawn = self._rights[uid]
        bound = np.linalg.inv(self._bound[obj.parent]) @ self.nodes.skins[uid] @ drawn
        self._set_matrix(obj, np.linalg.inv(now) @ self.nodes.world(uid) @ drawn)
        obj.matrix_parent_inverse = Matrix(bound.tolist()) @ obj.matrix_basis.inverted_safe()

    # ------------------------------------------------------------ skeletons
    def _measured(self, obj: Any) -> Dict[int, _Bone]:
        """The bones of armature *obj*, each with its rest, its length and what
        its pose is turned and sized by."""
        ids = {name: uid for uid, (arm, name) in self.bones.items() if arm == obj}
        bones: Dict[int, _Bone] = {}
        for bone in obj.data.bones:  # parents first
            uid = ids.get(bone.name)
            if uid is None:
                continue
            above = ids.get(bone.parent.name) if bone.parent else None
            bones[uid] = _Bone(uid, bone.name, above)
            if above is not None:
                bones[above].children.append(uid)
        self._bound[obj] = frame = self._bind_of(self._id_of.get(obj), bones)
        inward = np.linalg.inv(frame)
        for uid, bone in bones.items():
            above = bones.get(bone.above)
            bone.leaves = [
                child
                for child in self.nodes.nodes[uid].children
                if self.nodes.nodes[child].is_joint and child not in self.bones
            ]
            if self.align:
                bone.turn = self._pointed(bone, bones, above)
            bound = inward @ self.nodes.bound(uid) @ bone.turn
            bone.rest = bound.copy()
            if abs(np.linalg.det(bound[:3, :3])) > 1e-18:
                bone.rest[:3, :3] = _Turns.squared(bound[:3, :3] * np.sign(np.linalg.det(bound[:3, :3])))
            bone.right = bone.turn @ np.linalg.inv(bound) @ bone.rest
            if _Turns.near(bone.right, bone.turn, 1e-5):
                bone.right = bone.turn
            bone.apart = self.nodes.nodes[uid].keeps_size and not self._sized_from_above(bone, bones)
            bone.ends = [(inward @ self.nodes.bound(uid))[:3, 3] for uid in bone.children + bone.leaves]
        for uid, bone in bones.items():
            if bone.above is None:
                self._lengthen(bone, bones, 1.0)
        return bones

    def _bind_of(self, uid: Optional[int], bones: Dict[int, _Bone]) -> Any:
        """Where an armature stood when its bones were bound: where the file says
        it did where a bone bound under it stands square and its own size there,
        however it is turned, else there at the size they were bound at (a writer
        states a group as it stands at the export, scaled since or not)."""
        stated = np.eye(4) if uid not in self.nodes.nodes else self.nodes.binds.get(uid, self.nodes.world(uid))
        first = next((b for b in bones if b in self.nodes.linked), None)
        if first is None:
            return stated if uid not in self.nodes.nodes else self.nodes.bound(uid)
        if abs(np.linalg.det(stated[:3, :3])) > 1e-18:
            own = (np.linalg.inv(stated) @ self.nodes.binds[first])[:3, :3]
            if _Turns.near(own.T @ own, np.eye(3), 1e-4):
                return stated
        scale = np.linalg.norm(stated[:3, :3], axis=0)
        frame = stated.copy()
        frame[:3, :3] = stated[:3, :3] / scale
        square = [_Turns.near(turn.T @ turn, np.eye(3), 1e-4) for turn in (
            (held[:3, :3] / np.linalg.norm(held[:3, :3], axis=0))
            for held in (self.nodes.binds[first], np.linalg.inv(frame) @ self.nodes.binds[first])
        )]
        if square == [True, False]:  # it came to lean since: no bone was bound leaning
            frame[:3, :3] = _Turns.squared(frame[:3, :3])
        size = np.linalg.norm((np.linalg.inv(frame) @ self.nodes.binds[first])[:3, :3], axis=0)
        if (np.abs(scale - size) <= 1e-4 * np.maximum(1.0, size)).all():
            return stated
        return frame @ self.nodes.sized(size)[0]

    def _sized_from_above(self, bone: _Bone, bones: Dict[int, _Bone]) -> bool:
        """Whether a bone that sets its parent's scale aside still takes the one
        its parent inherits: a parent of no scale of its own hands it on."""
        above = bones.get(bone.above)
        if above is None or self.nodes.nodes[above.uid].keeps_size or above.above is None:
            return False

        def sized(uid: int) -> bool:
            return not _Turns.near(self.nodes.setting(uid, self.nodes.MOVES[2]), np.ones(3), 1e-4) or uid in self._keyed_sizes

        return not sized(above.uid) and any(
            sized(uid) for uid in self._path(above.uid, None)[1:] if uid in bones
        )

    @property
    def _keyed_sizes(self) -> set:
        found = self._sizes_keyed
        if found is None:
            found = self._sizes_keyed = {
                uid
                for take in self.nodes.takes()
                for uid, moves in self.nodes.curves(take).items()
                if not all(c.holds() for c in (moves.get(self.nodes.MOVES[2]) or {}).values())
            }
        return found

    def _pointed(self, bone: _Bone, bones: Dict[int, _Bone], above: Optional[_Bone]) -> Any:
        """The quarter turns that take Blender's bone direction, Y, to the axis of
        the joint nearest to pointing at its children; its parent's where it has none."""
        from bpy_extras.io_utils import axis_conversion

        under = bone.children + bone.leaves
        if not under:
            return np.eye(4) if above is None else above.turn
        here = np.linalg.inv(self.nodes.bound(bone.uid))
        ways = [(here @ self.nodes.bound(child))[:3, 3] for child in under]

        def nearest(way):
            x, y, z = np.abs(way)
            axis = 2
            if x > y:
                axis = 0 if x > z else 2
            elif y > z:
                axis = 1
            return axis, 1.0 if way[axis] >= 0 else -1.0

        if len(ways) == 1:
            axis, sign = nearest(ways[0])
        else:
            ways = [way / np.linalg.norm(way) for way in ways if np.linalg.norm(way) > 0]
            (axis, sign), best = (0, 1.0), -1.0
            for way in ways:
                tried = nearest(way)
                least = min(1.0, min(other[tried[0]] * tried[1] for other in ways))
                if best < least:
                    best, (axis, sign) = least, tried
        up = ("" if sign > 0 else "-") + "XYZ"[axis]
        forward = "Y" if axis == 0 else "X"
        if (up, forward) == ("Y", "X"):
            return np.eye(4)
        turn = axis_conversion(from_forward="X", from_up="Y", to_forward=forward, to_up=up)
        return np.array(turn.to_4x4()).round(9)

    def _lengthen(self, bone: _Bone, bones: Dict[int, _Bone], above: float) -> None:
        """Draw *bone* and what hangs from it: as long as its children stand from
        it; one that ends its chain as long as its parent, or, with no joint
        over it, as wide as the file draws it; a group among joints, which
        draws nothing, as long as the shortest under it."""
        node = self.nodes.nodes[bone.uid]
        parent = bones.get(bone.above)
        size = above
        if bone.ends:
            size = float(np.mean([np.linalg.norm(end - bone.rest[:3, 3]) for end in bone.ends]))
        elif node.is_joint and (parent is None or not self.nodes.nodes[parent.uid].is_joint):
            size = self.nodes.girth(bone.uid) or above
        bone.length = max(0.01, size)
        for child in bone.children:
            self._lengthen(bones[child], bones, size)
        if bone.children and not node.is_joint:
            bone.length = min(bone.length, *(bones[c].length for c in bone.children))

    def _build(self, obj: Any, bones: Dict[int, _Bone], moving: List[Any]) -> None:
        """Rebuild armature *obj*'s rest as measured."""
        from mathutils import Matrix

        from blendertk.rig_utils._rig_utils import RigUtils

        if not bones:
            return
        ends = {
            uid: bone.rest[:3, 3] + bone.rest[:3, 1] * bone.length for uid, bone in bones.items()
        }
        held = set()
        for uid, bone in bones.items():
            above = bones.get(bone.above)
            if above is None or not _Turns.near(ends[above.uid], bone.rest[:3, 3], 1e-5 * max(1.0, above.length)):
                continue
            # A bake's own noise is no slide: a ten-thousandth of the parent's length.
            if self._slides(uid, moving) <= 1e-4 * above.length:
                held.add(uid)
        with RigUtils._active_mode(obj, "EDIT"):
            edit = obj.data.edit_bones
            for bone in bones.values():
                edit[bone.name].use_connect = False
            for uid, bone in bones.items():
                made = edit[bone.name]
                made.head, made.tail, made.roll = (0.0, 0.0, 0.0), (0.0, bone.length, 0.0), 0.0
                made.matrix = Matrix(bone.rest.tolist())
                made.inherit_scale = "NONE" if bone.apart else "FULL"
            for uid in held:
                edit[bones[uid].name].use_connect = True

    def _slides(self, uid: int, moving: List[Any]) -> float:
        """How far bone *uid* leaves its rest, posed or keyed in one of *moving*."""
        place = self.place_of(uid, bone=True)
        far = float(np.abs(place.at()[:, :3, 3]).max())
        for curves in moving:
            moves = {u: curves[u] for u in place.path if u in curves and any(p in curves[u] for p in self.nodes.MOVES)}
            if not moves:
                continue
            times = [c.times for m in moves.values() for prop in m.values() for c in prop.values()]
            at = np.unique(np.concatenate(times))
            far = max(far, float(np.abs(place.at({u: self.nodes.sampled(u, m, at) for u, m in moves.items()})[:, :3, 3]).max()))
        return far

    # ---------------------------------------------------------------- moving
    def play(self, takes: Iterable[str]) -> None:
        """Key what each of *takes* moves (:attr:`actions`), an action per object
        and take named ``<object>|<take>``; the first of *takes* plays."""
        for index, take in enumerate(takes):
            curves = self.nodes.curves(take)
            made = self.actions.setdefault(take, {})
            bags: Dict[Any, Any] = {}

            def bag(held: Any) -> Any:
                if held not in bags:
                    made[held], bags[held] = self._action(held, take, plays=not index)
                return bags[held]

            for uid, moves in curves.items():
                if any(prop in moves for prop in self.nodes.MOVES):
                    if uid in self.bones:
                        obj, name = self.bones[uid]
                        self._play_node(bag, obj, obj.pose.bones[name], self.place_of(uid, bone=True), moves)
                    if uid in self.objects and not self._skinned(uid):
                        self._play_node(bag, self.objects[uid], self.objects[uid], self.place_of(uid), moves)
            self._play_shapes(bag, curves)
            self._play_lenses(bag, curves)

    @staticmethod
    def _action(held: Any, take: str, plays: bool) -> Tuple[Any, Any]:
        """A new action of *held* for *take*, its own where that *plays*, and the
        curves it will hold."""
        import bpy
        from bpy_extras import anim_utils

        action = bpy.data.actions.new(f"{held.name}|{take}")
        action.use_fake_user = True
        slot = action.slots.new(held.id_type, "Slot")
        if plays:
            data = held.animation_data or held.animation_data_create()
            data.action, data.action_slot = action, slot
        return action, anim_utils.action_ensure_channelbag_for_slot(action, slot)

    def _frames(self, ticks: Any) -> Any:
        return np.asarray(ticks, dtype=np.float64) * (self.nodes.fps / self.nodes.ticks) + self.offset

    @staticmethod
    def _key(curve: Any, frames: Any, values: Any) -> None:
        """Key *curve* with straight lines between *values*."""
        import bpy

        points = curve.keyframe_points
        points.add(len(frames))
        both = np.empty(2 * len(frames), dtype=np.float32)
        both[0::2], both[1::2] = frames, values
        points.foreach_set("co", both)
        line = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
        points.foreach_set("interpolation", np.full(len(frames), line, dtype=np.int32))
        curve.update()

    def _direct(self, bag: Any, path: str, index: int, group: str, channel: Any, scale: float, shift: float = 0.0) -> Any:
        """Land one curve of the file on one channel, scaled and shifted."""
        curve = bag.fcurves.new(path, index=index, group_name=group)
        if channel.baked(self.nodes.fps):
            self._key(curve, self._frames(channel.times), channel.values * scale + shift)
            return curve
        keyed = channel.key_curve(self.nodes.fps, self.offset).with_values_mapped(scale, shift)
        if AnimUtils.set_key_curves({curve: keyed}):  # a step Blender's keys cannot state
            at = self.nodes.frames([channel], self.nodes.fps)
            played = channel.sample(at) * scale + shift
            ptk.KeyCurve.land(
                [(0, keyed)],
                [(0, True, self._frames(at), played)],
                lambda _index, fitted: not AnimUtils.set_key_curves({curve: fitted}),
            )
        return curve

    def _play_node(self, bag: Any, held: Any, target: Any, place: _Place, moves: Any) -> None:
        """Key *target*, an object or a pose bone of *held*, as *moves* move its node."""
        uid = place.path[0] if place.path else None
        if uid is None or not any(moves.get(prop) for prop in self.nodes.MOVES):
            return
        group, nodes = target.name, self.nodes
        keyed = {prop: dict(moves.get(prop) or {}) for prop in nodes.MOVES}
        move, rotate, scale = nodes.MOVES
        turns = bool(keyed[rotate])
        root = target.path_from_id("location").rpartition("location")[0]
        mixed: List[str] = []  # the families a curve of the file does not land on alone

        # ---- turns: the file's own angles, where the target turns about its axes
        blended = bool(keyed[scale]) and place.part is None
        axes = [] if blended else place.axes()
        if axes:
            target.rotation_mode = "".join("XYZ"[axes["XYZ".index(a)][0]] for a in nodes.order(uid))
            rest = np.radians(nodes.setting(uid, rotate))
            for axis, (channel, sign) in enumerate(axes):
                target.rotation_euler[channel] = rest[axis] * sign
            for axis, curve in keyed[rotate].items():
                channel, sign = axes[axis]
                self._direct(bag(held), root + "rotation_euler", channel, group, curve, np.radians(1.0) * sign)
        elif keyed[rotate] or blended:
            mixed.append(rotate)

        # ---- sizes
        if keyed[scale] or (turns and place.part is None):
            if place.part is None:
                mixed.append(scale)
            else:
                for index, (axis, factor) in enumerate(place.part[2]):
                    if axis in keyed[scale]:
                        self._direct(bag(held), root + "scale", index, group, keyed[scale][axis], factor)

        # ---- places: a pivot off the node's own point swings it as it turns
        swings = nodes.swings(uid) or not _Turns.near(place.right[:3, 3], 0.0)
        still = len(place.path) == 1 and not (swings and (keyed[rotate] or keyed[scale]))
        if not still:
            mixed.append(move)
        elif keyed[move]:
            ways = place.left[:3, :3]
            rest, here = nodes.setting(uid, move), place.at()[0, :3, 3]
            reach = np.abs(ways).max()
            drives = [[a for a in keyed[move] if abs(ways[i, a]) > 1e-6 * reach] for i in range(3)]
            if max(map(len, drives)) > 1:
                mixed.append(move)
            else:
                for index, axes in enumerate(drives):
                    for axis in axes:
                        factor = float(ways[index, axis])
                        shift = float(here[index] - factor * rest[axis])
                        if abs(shift) < 1e-6 * max(1.0, abs(factor) * reach):
                            shift = 0.0
                        self._direct(bag(held), root + "location", index, group, keyed[move][axis], factor, shift)
        if mixed:
            self._fit(bag, held, target, place, keyed, mixed, root, group)

    def _fit(self, bag, held, target, place, keyed, mixed, root, group) -> None:
        """Key the families *mixed* by what the file's curves make of them
        together: at their keys, or as baked where they are."""
        from mathutils import Matrix

        uid = place.path[0]
        move, rotate, scale = self.nodes.MOVES
        every = [c for family in keyed.values() for c in family.values()]
        at = self.nodes.frames(every, self.nodes.fps)
        baked = all(c.baked(self.nodes.fps) for c in every) and len(at) == max(len(c.times) for c in every)
        where, turns, sizes = place.split({uid: self.nodes.sampled(uid, keyed, at)})
        frames = self._frames(at)
        rows = {}
        if move in mixed:
            rows["location"] = (move, where)
        if scale in mixed:
            rows["scale"] = (scale, sizes)
        if rotate in mixed:
            mode, said = target.rotation_mode, []
            for turn in turns:
                turn = Matrix(turn.tolist())
                if mode == "QUATERNION":
                    now = turn.to_quaternion()
                    if said and now.dot(said[-1]) < 0:
                        now.negate()
                else:
                    now = turn.to_euler(mode, said[-1]) if said else turn.to_euler(mode)
                said.append(now)
            rows["rotation_quaternion" if mode == "QUATERNION" else "rotation_euler"] = (rotate, np.array(said))
        for tail, (family, values) in rows.items():
            made: Dict[int, Any] = {}

            def curve(index: int) -> Any:
                if index not in made:
                    made[index] = bag(held).fcurves.new(root + tail, index=index, group_name=group)
                return made[index]

            def moves(index: int) -> bool:
                line = values[:, index]
                return float(np.ptp(line)) > 1e-5 * max(1.0, float(np.abs(line).max()))

            whole = tail == "rotation_quaternion"
            if baked or not keyed[family]:
                for index in range(values.shape[1]):
                    if moves(index) or (whole and keyed[family]):
                        self._key(curve(index), frames, values[:, index])
            else:
                factor = np.radians(1.0) if family == rotate else 1.0
                # A curve that holds is told from no other by its values: each is given the
                # channel its axis lands on, which a place has (a turn or a size that is
                # mixed has none of its own).
                onto = np.abs(place.left[:3, :3]).argmax(axis=0) if family == move else range(3)
                sources = [
                    (int(onto[axis]), c.key_curve(self.nodes.fps, self.offset).with_values_mapped(factor))
                    for axis, c in sorted(keyed[family].items())
                ]
                ptk.KeyCurve.land(
                    sources,
                    [(i, not whole, frames, values[:, i]) for i in range(values.shape[1])],
                    lambda index, fitted: not AnimUtils.set_key_curves({curve(index): fitted}),
                )
            for index in range(values.shape[1]):
                if index not in made or not len(made[index].keyframe_points):
                    if index in made:
                        bag(held).fcurves.remove(made[index])
                    getattr(target, tail)[index] = values[0, index]

    # ------------------------------------------------------- shapes and lenses
    def _play_shapes(self, bag: Any, curves: Dict[int, Any]) -> None:
        """Key each shape's value, its slider opened to what the file plays."""
        prop, factor = self.WEIGHT
        for uid, moves in curves.items():
            channel = (moves.get(prop) or {}).get(0)
            for block, share in self.shapes.get(uid, ()) if channel is not None else ():
                path = block.path_from_id("value")
                if share is None:
                    values = channel.values * factor
                    self._direct(bag(block.id_data), path, 0, "Key", channel, factor)
                else:  # a step on the way to the target: its part of the weight at each frame
                    at = self.nodes.frames([channel], self.nodes.fps)
                    values = share(channel.sample(at) * factor)
                    self._key(bag(block.id_data).fcurves.new(path, index=0, group_name="Key"), self._frames(at), values)
                block.slider_min = max(-10.0, min(block.slider_min, float(values.min())))
                block.slider_max = min(10.0, max(block.slider_max, float(values.max())))

    def _play_lenses(self, bag: Any, curves: Dict[int, Any]) -> None:
        """Key each camera's focal length and the distance it is focused at."""
        for uid, obj in self.objects.items():
            if uid not in self.nodes.nodes or obj.type != "CAMERA":
                continue
            for name, (channel, factor) in self.nodes.lens(uid, curves).items():
                path, by = ("lens", factor) if name == "focal" else ("dof.focus_distance", factor * self.unit)
                self._direct(bag(obj.data), path, 0, "Camera", channel, by)

    # ---------------------------------------------- what shows, and what is noted
    def channels(self, take: str, properties: bool = True) -> Tuple[Dict[Any, list], Dict[Any, Dict[str, Dict[str, list]]]]:
        """What *take* keys of the objects besides where they stand: ``({object: visibility
        steps}, {object: channel records})``, for :meth:`play_channels`; no records without
        *properties*."""
        visibility, records = {}, {}
        for uid, moves in self.nodes.curves(take).items():
            obj = self.objects.get(uid)
            for prop, channel in moves.items() if obj is not None else ():
                if prop in self.nodes.MOVES or 0 not in channel:
                    continue
                frames, values = self._frames(channel[0].times), channel[0].values
                if prop == self.nodes.SHOWN:
                    visibility[obj] = self.visibility_steps(zip(frames, values))
                elif properties and prop in obj.keys() and not isinstance(obj[prop], str):
                    modes = [self.INTERPOLATIONS.get(key.interpolation, "smooth") for key in channel[0].curve.keys]
                    keys = [[float(f), float(v), m] for f, v, m in zip(frames, values, modes)]
                    records.setdefault(obj, {})[prop] = {"keys": keys}
        return visibility, records

    def play_channels(
        self, created: Iterable[Any], takes: Mapping[str, Tuple[Mapping, Mapping]], *, play: Optional[str] = None, hidden: Iterable[Any] = ()
    ) -> Tuple[set, set, int]:
        """Key what shows each object and what is noted on it, each take in its own action,
        so a take keying none of them gains none.

        * visibility: stepped ``hide_viewport`` / ``hide_render`` keys
          (``AnimUtils.replay_visibility``), each object's with its ancestors'
          (:meth:`inherited_visibility`).
        * a property a person gave: its fcurve, through
          ``RenderEffects.apply_channel_records``: the landing the bridge gives the same
          channels from its shot section.

        Static values stay as made: keying writes each property it keys, and a value only a
        take that plays nothing keys must not change the scene.

        Parameters:
            created: The objects made.
            takes: ``{take: ({object: visibility steps}, {object: channel records})}``.
            play: The take that plays; the others keep their keys to their actions.
            hidden: The objects the file switches off.

        Returns:
            The names of the objects keyed, of those that take their parent's, and how many
            property curves landed.
        """
        import bpy

        from blendertk.mat_utils.render_opacity.render_effects import RenderEffects

        created, shown, inheriting, curves = list(created), set(), set(), 0
        static: Dict[Any, Dict[str, Any]] = {}
        try:
            for take, (visibility, records) in takes.items():
                inherited = self.inherited_visibility(visibility, created, hidden)
                keyed = self.actions.setdefault(take, {})
                for obj in dict.fromkeys([*visibility, *inherited, *records]):
                    if obj not in static:
                        noted = {name: obj[name] for name in obj.keys() if not isinstance(obj[name], str)}
                        static[obj] = {k: v.to_list() if hasattr(v, "to_list") else v for k, v in noted.items() if not hasattr(v, "to_dict")}
                        static[obj].update({path: getattr(obj, path) for path in ("hide_viewport", "hide_render")})
                    action = keyed.get(obj)
                    if action is None:
                        action = keyed[obj] = bpy.data.actions.new(f"{obj.name}|{take}")
                        action.use_fake_user = True  # as every take's
                        action.slots.new("OBJECT", "Slot")
                    ad = obj.animation_data or obj.animation_data_create()
                    held = (ad.action, ad.action_slot)
                    ad.action, ad.action_slot = action, action.slots[0]
                    try:
                        track = inherited.get(obj) or visibility.get(obj)
                        if track:
                            AnimUtils.replay_visibility(obj, track)
                            (shown if obj in visibility else inheriting).add(obj.name)
                        if obj in records:
                            curves += RenderEffects.apply_channel_records(obj, records[obj])
                    finally:
                        if take != play:  # it plays nothing
                            ad.action = held[0]
                            if held[0] is not None and held[1] is not None:
                                ad.action_slot = held[1]
        finally:
            for obj, values in static.items():
                for name, value in values.items():
                    if name in ("hide_viewport", "hide_render"):
                        setattr(obj, name, value)
                    else:
                        obj[name] = value
        return shown, inheriting, curves

    @staticmethod
    def visibility_steps(keys) -> List[Tuple[float, bool]]:
        """``[(frame, visible)]`` reduced to what plays stepped: the first key,
        each change and the last key (the curve's extent) -- a baked curve
        keys every frame. A frame keyed twice holds the later value (a seam
        between two takes, kept once as the merged file keeps it)."""
        by_frame: Dict[float, bool] = {}
        for frame, visible in keys:
            by_frame[float(frame)] = bool(visible)
        frames = sorted(by_frame)
        steps: List[Tuple[float, bool]] = []
        for frame in frames:
            if not steps or steps[-1][1] != by_frame[frame]:
                steps.append((frame, by_frame[frame]))
        if frames and steps[-1][0] != frames[-1]:
            steps.append((frames[-1], by_frame[frames[-1]]))
        return steps

    @classmethod
    def inherited_visibility(
        cls, own, objects, hidden=()
    ) -> Dict[Any, List[Tuple[float, bool]]]:
        """``{object: steps}`` for each of *objects* that shows otherwise than
        its own curve says (*own*, ``{object: steps}``): visible while it and
        every ancestor is.

        Maya, and FBX, hide a node's whole subtree with it; Blender hides
        no child with its parent, so a group's curve alone would leave every
        mesh under it on screen, one with keys of its own included. An object
        without a curve plays its parent's; one nothing above hides is not
        returned, its own keys left as authored. What the file switches off
        with no keys (*hidden*) stays off, with all it holds: no track for it,
        one hidden throughout for what keys its own below it.
        """
        import bisect

        steps_of = cls.visibility_steps
        # Per object: the steps it shows by, None for always, False for never.
        shows: Dict[Any, Any] = {None: None}

        def played(track, times):
            frames = [f for f, _v in track]
            return [track[max(bisect.bisect_right(frames, t) - 1, 0)][1] for t in times]

        def both(mine, above):
            times = sorted({f for f, _v in (*mine, *above)})
            alone = played(mine, times)
            shown = [a and b for a, b in zip(alone, played(above, times))]
            return mine if shown == alone else steps_of(zip(times, shown))

        for obj in objects:
            chain = []
            while obj not in shows:
                chain.append(obj)
                obj = obj.parent
            for node in reversed(chain):
                above, mine = shows[node.parent], own.get(node)
                if not mine:
                    shows[node] = False if node in hidden else above
                elif above is False:
                    shows[node] = steps_of((f, False) for f, _v in mine)
                else:
                    shows[node] = both(mine, above) if above else mine
        return {
            obj: shows[obj]
            for obj in objects
            if shows[obj] and shows[obj] is not own.get(obj)
        }

    @staticmethod
    def hide_below(created) -> int:
        """Hide what hangs under each hidden node of *created*, and keep all of it
        out of a render; return how many objects that changed.

        A node switched off hides its whole subtree in Maya and in an FBX; Blender
        switches off the one object, in the viewport alone. A show/hide curve is
        inherited the same way (:meth:`inherited_visibility`).
        """
        arrived = set(created)
        changed = 0
        for obj in created:
            if not obj.hide_viewport:
                continue
            for part in (obj, *obj.children_recursive):
                if part in arrived and not (part.hide_viewport and part.hide_render):
                    part.hide_viewport = part.hide_render = True
                    changed += 1
        return changed
