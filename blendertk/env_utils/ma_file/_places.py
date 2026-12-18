# !/usr/bin/python
# coding=utf-8
"""What a ``.ma`` states of the open scene: where each object and each bone stands at
every frame, the mesh each draws, its weights and its own properties.

Every place is read at once at each frame, where Blender's exporters ask node by node in
Python, and only the frames that move what is stated are played.
"""

import contextlib
import math
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.env_utils.ma_file.ma_making import MaMaking
from blendertk.node_utils._node_utils import NodeUtils


class Stated:
    """One node to state: an object, or a bone of one."""

    def __init__(self, name: str, obj: Any, bone: Any = None):
        self.name, self.obj, self.bone = name, obj, bone
        self.leaf = name  # what the file names it, under what it hangs under
        self.shown: Any = None  # the object that only shows this one: a placed collection
        self.above: Optional["Stated"] = None
        self.world: Any = None  # where it stands, as the file draws it, at each frame; one row where it never moves
        self.place: Any = None  # (translations, rotations in degrees, scales, shears), a row a frame
        self.orient: Any = None  # a joint's rest over what it hangs under, in degrees: it turns from there
        self.order = "xyz"  # the order it turns in, Maya's spelling
        self.axis: Any = None  # its rotate axis, in degrees, where the up axis change stands there
        self.apart = False


class ScenePlaces:
    """*objects* as the open scene holds them, in the target's axes and centimeters."""

    #: The types with a mesh of their own.
    MESHED = frozenset(("MESH", "CURVE", "SURFACE", "FONT", "META"))
    #: How far a place may wander over the whole play and still stand, of its reach:
    #: what single precision leaves in one that never moves.
    STILL = 1e-6
    #: How many of the runs between keys are measured to stand still, the longest first.
    PROBED = 8
    #: A Blender axis as Maya's, at the file's root of a Y-up file: up is Y, and Blender's
    #: Y is Maya's Z (:meth:`stand_up`). Under a parent the axes are each other's.
    UP_AXES = str.maketrans("xyz", "xzy")

    def __init__(self, objects: Iterable[Any], span: Optional[Tuple[int, int]] = None, units: bool = True, up: str = "y"):
        """
        Parameters:
            objects: The objects to write, each armature with all its bones.
            span: The frames to play; ``None`` states one pose.
            units: One Blender unit is the length the scene says it is; off, a meter.
            up: Which of the target's axes is up, ``"y"`` or ``"z"``.
        """
        import bpy

        self.scene = bpy.context.scene
        unit = self.scene.unit_settings
        self.sent, self.span = list(objects), span
        self._sent = set(self.sent)
        self.scale = 100.0 * (1.0 if unit.system == "NONE" or not units else unit.scale_length)
        self.stand_up(up)
        #: By object, by (armature, bone name), and by (what shows it, object, which).
        self.nodes: Dict[Any, Stated] = {}

    # ------------------------------------------------------------------ the whole
    def stand_up(self, up: str) -> None:
        """State what follows with the target's *up* axis up."""
        self.up = up
        #: The scene's axes and meters as the target's: centimeters.
        self.upright = np.diag([self.scale, self.scale, self.scale, 1.0])
        if up != "z":
            self.upright = self.upright[[0, 2, 1, 3]]
            self.upright[2] *= -1.0

    def find(self, placed: bool = True) -> None:
        """Find every node, and what each hangs under; with *placed* off, the ones sent
        alone: what one of them only shows takes the scene worked out."""
        for obj in self.sent:
            if not self.is_world(obj):
                self.nodes[obj] = Stated(obj.name, obj)
            for bone in obj.data.bones if obj.type == "ARMATURE" else ():
                self.nodes[obj, bone.name] = Stated(bone.name, obj, bone)
        for key, _place in self._placed() if placed else ():
            node = self.nodes[key] = Stated(f"{key[0].name}_{key[1].name}", key[1])
            node.shown = key[0]
        for node in self.nodes.values():
            node.above = self._above(node)
            bone = node.bone and node.above and node.above.bone  # the size of a bone's parent alone is ever set aside
            node.apart = bool(bone) and node.bone.inherit_scale in ("NONE", "NONE_LEGACY")

    def play(self, nodes: Iterable[Stated]) -> Tuple[List[int], Dict[Any, Any]]:
        """Read where each of *nodes* stands: ``(the frames that move them, {what else of
        theirs plays: its values now and at each of those})``."""
        nodes = list(nodes)
        reads = self._reads(nodes)
        frames = self._moving(nodes, reads) if nodes and self.span else []
        return frames, self._read(nodes, reads, frames)

    def _placed(self) -> Iterator[Tuple[Any, Any]]:
        """``((what shows it, object, which), place)`` of each object that stands in the
        scene only through one sent: a collection an empty places, a mesh on points."""
        import bpy

        if any(obj.is_instancer for obj in self.sent):
            with CoreUtils.window_context_override():
                graph = bpy.context.evaluated_depsgraph_get()
            for held in graph.object_instances:
                over = held.parent.original if held.is_instance and held.parent else None
                if over in self._sent and held.instance_object.type != "ARMATURE":
                    yield (over, held.instance_object.original, tuple(held.persistent_id)), np.array(held.matrix_world)

    def _above(self, node: Stated) -> Optional[Stated]:
        """What *node* hangs under in the file."""
        if node.shown:
            return self.nodes[node.shown]
        if node.bone and node.bone.parent:
            return self.nodes[node.obj, node.bone.parent.name]
        if node.bone:
            return self.nodes.get(node.obj) or self._over(node.obj)
        if self._arms(node):  # a skinned mesh stands in the world: its joints move it
            return None
        return self._over(node.obj)

    def _over(self, obj: Any) -> Optional[Stated]:
        """What the object *obj* hangs under: its parent, or the bone of it that holds it.
        The armature that stands for Maya's world is no node: what hangs under it hangs
        under what it does."""
        above = obj.parent
        if above is None:
            return None
        if obj.parent_type == "BONE" and (above, obj.parent_bone) in self.nodes:
            return self.nodes[above, obj.parent_bone]
        return self._over(above) if self.is_world(above) else self.nodes.get(above)

    @staticmethod
    def is_world(obj: Any) -> bool:
        """Whether *obj* is the armature a ``.ma``'s root joints were hung under
        (``MaMaking.WORLD``): Maya's world, which no node of a file is."""
        return obj.type == "ARMATURE" and obj.get(NodeUtils.MAYA_NODE_TYPE_PROP) == MaMaking.WORLD

    def _arms(self, node: Stated) -> List[Any]:
        """The armatures sent that the object of *node* is skinned to."""
        worn = () if node.bone or node.shown else node.obj.modifiers
        return [m.object for m in worn if m.type == "ARMATURE" and m.object in self._sent and m.use_vertex_groups]

    # ------------------------------------------------------------------ places
    def _reads(self, nodes: List[Stated]) -> Dict[Any, Callable[[], Any]]:
        """What is read of *nodes* at each frame, each the numbers of one thing in one call."""
        import bpy

        def rows(held: Any, name: str, width: int) -> Callable[[], Any]:
            return lambda: self.rows(held, name, width, "f4")

        wanted = dict.fromkeys(node.obj for node in nodes)
        at = [i for i, obj in enumerate(bpy.data.objects) if obj in wanted]
        every = rows(bpy.data.objects, "matrix_world", 16)
        reads: Dict[Any, Callable[[], Any]] = {"world": lambda: every().reshape(-1, 16)[at].ravel()}
        for obj in wanted:
            keys = getattr(obj.data, "shape_keys", None)
            if obj.type == "ARMATURE":
                reads[obj] = rows(obj.pose.bones, "matrix", 16)
            elif obj.type == "CAMERA":
                reads[obj.data] = lambda lens=obj.data: np.array((lens.lens, lens.dof.focus_distance), "f4")
            elif keys:
                reads[keys] = rows(keys.key_blocks, "value", 1)
        shown = [key for key, node in self._shown(nodes)]
        if shown:

            def placed() -> Any:
                at = dict(self._placed())
                return np.stack([at.get(key, np.eye(4)) for key in shown]).astype("f4").transpose(0, 2, 1).ravel()

            reads["placed"] = placed
        return reads

    def _shown(self, nodes: Iterable[Stated]) -> List[Tuple[Any, Stated]]:
        """Those of *nodes* that stand only through what shows them, by their keys."""
        wanted = {node for node in nodes if node.shown}
        return [(key, node) for key, node in self.nodes.items() if node in wanted] if wanted else []

    def _moving(self, nodes: List[Stated], reads: Dict[Any, Callable[[], Any]]) -> List[int]:
        """The frames to play: those between two keys that differ, where *nodes* are
        measured to stand still at the others, else all of :attr:`span` (a curve that
        repeats, a driver that reads the frame, a simulation, strips)."""
        start, end = self.span
        every = list(range(start, end + 1))
        spans = self._keyed(nodes)
        if spans is None:
            return every
        busy = np.zeros(len(every), bool)
        for first, last in spans:
            busy[max(first - start, 0) : max(last - start + 1, 0)] = True
        edges = np.flatnonzero(np.diff(np.concatenate(([1], busy, [1])).astype("i1")))
        gaps = [(int(a), int(b) - 1) for a, b in zip(edges[::2], edges[1::2])]  # each still run's first and last

        def stands(at: int) -> Any:
            self.scene.frame_set(every[at])
            return np.concatenate([read() for read in reads.values()])

        here, part = self.scene.frame_current, self.scene.frame_subframe
        try:
            for first, last in sorted(gaps, key=lambda gap: gap[0] - gap[1])[: self.PROBED]:
                still = stands(first - 1 if first else last)
                for at in {first, first + (last - first) * 3 // 8, last}:
                    if not np.allclose(stands(at), still, rtol=1e-6, atol=1e-6, equal_nan=True):
                        return every
        finally:
            self.scene.frame_set(here, subframe=part)
        return [frame for frame, moves in zip(every, busy) if moves]

    def _behind(self, nodes: Iterable[Stated]) -> Set[Any]:
        """All the data *nodes* are made of and stand by: what they hang under, follow and
        read, what that does, and the actions of each."""
        import bpy

        reads: Dict[Any, List[Any]] = {}
        for held, users in bpy.data.user_map().items():
            for user in users:
                reads.setdefault(user, []).append(held)
        going = list({held for node in nodes for held in (node.obj, node.shown) if held})
        seen = set(going)
        while going:
            for held in reads.get(going.pop(), ()):
                if held not in seen:
                    seen.add(held)
                    going.append(held)
        return seen

    def _keyed(self, nodes: Iterable[Stated]) -> Optional[List[Tuple[int, int]]]:
        """``(first, last)`` frame of each change the keys behind *nodes* state; ``None``
        where something plays that no plain curve does."""
        import bpy

        behind = self._behind(nodes)
        played = (getattr(data, "animation_data", None) for data in behind)
        if any(track.strips for data in played if data for track in data.nla_tracks):
            return None
        spans = set()
        actions = (held for held in behind if isinstance(held, bpy.types.Action))
        for curve in (curve for action in actions for curve in AnimUtils._slot_fcurves(action)):
            keys = curve.keyframe_points
            if curve.mute or len(keys) < 2:
                continue
            if curve.extrapolation == "LINEAR" or len(curve.modifiers):
                return None
            at, before, after = (np.empty(len(keys) * 2, "f4") for _ in range(3))
            how = np.empty(len(keys), "i4")
            for name, rows in (("co", at), ("handle_left", before), ("handle_right", after), ("interpolation", how)):
                keys.foreach_get(name, rows)
            times, values = at[::2], at[1::2]
            # Constant, linear and Bezier are Blender's first three; its eases may swing between equals.
            swings = (how[:-1] > 2) | (how[:-1] == 2) & ((after[1:-2:2] != values[:-1]) | (before[3::2] != values[1:]))
            for i in np.flatnonzero((values[1:] != values[:-1]) | swings):
                last = math.ceil(times[i + 1])
                spans.add((last - 1 if how[i] == 0 else math.floor(times[i]), last))
        return list(spans)

    def _read(self, nodes: List[Stated], reads: Dict[Any, Callable[[], Any]], frames: List[int]) -> Dict[Any, Any]:
        """Read where each of *nodes* stands now and then at each of *frames*, and return what
        else plays, ``{what: its values at each}``."""
        import bpy

        here, part = self.scene.frame_current, self.scene.frame_subframe
        held: Dict[Any, List[Any]] = {what: [read()] for what, read in reads.items()}
        try:
            for frame in frames:
                self.scene.frame_set(frame)
                for what, read in reads.items():
                    held[what].append(read())
        finally:
            if frames:
                self.scene.frame_set(here, subframe=part)
        values = {what: np.stack(rows) for what, rows in held.items()}
        wanted = {node.obj for node in nodes}
        index = {obj: i for i, obj in enumerate(obj for obj in bpy.data.objects if obj in wanted)}
        shown = {node: i for i, (_key, node) in enumerate(self._shown(nodes))}

        def matrices(what: Any, which: int) -> Any:  # Blender gives each by its columns
            rows = values[what][:, which * 16 : which * 16 + 16]
            rows = rows if (rows[1:] != rows[0]).any() else rows[:1]
            return rows.reshape(-1, 4, 4).transpose(0, 2, 1).astype("f8")

        for node in nodes:
            world = matrices("placed", shown[node]) if node.shown else matrices("world", index[node.obj])
            if node.bone:
                world = world @ matrices(node.obj, node.obj.pose.bones.find(node.name))
            elif self._arms(node):  # its joints move it: it stays where it is bound
                world = world[:1]
            node.world = self.upright @ world
            if node.obj.type == "LIGHT":
                # Its size is its statement's (an area's reach), never its node's: a light
                # holds nothing a unit measures, so its node keeps the size it has here.
                node.world[:, :3, :3] /= self.scale
        return values

    def _stand(self) -> None:
        """Part each node's place over its parent into what the format states."""
        for node in self._down():
            if node.world is None:  # nothing hangs under it that is to be stated
                continue
            over = node.above if node.above and node.above.world is not None else None
            local = node.world if over is None else self._under(over.world, node.world)
            if node.apart:  # its parent's own size is not its own (InheritType 2)
                sizes = over.place[2][:, :, None]
                local = np.repeat(local, max(len(local), len(sizes)) // len(local), axis=0)
                local[:, :3, :3] *= sizes
            # What the scene's own single precision leaves in a place that never moves.
            reach = max(np.abs(held.world[:, :3, 3]).max() for held in (node, over or node))
            size = np.linalg.norm(local[:, :3, :3], axis=1)
            spread = np.ptp(local, axis=0)
            over_size = 1.0 if over is None else self._least(over.world)
            if (spread[:3, 3] <= self.STILL * reach / over_size).all() and (spread[:3, :3] <= self.STILL * size[0]).all():
                local, size = local[:1], size[:1]
            turn, shear, size = self._parted(local[:, :3, :3])
            if node.bone:  # a joint turns from its rest, as its bone is posed from it
                rest = self._rested(node, over)
                turn = rest.T @ turn
                node.orient = np.degrees(self._eulers(rest[None])[0])
            rooted = over is None and not node.bone and self.up != "z"  # the up axis change stands in its place
            node.order = self._order(node, rooted)
            if rooted and node.order[0] != "x":
                # The up axis change stands before the turn, and folds into a first turn
                # about X alone: in any other order it is the node's rotate axis.
                node.axis = np.array((-90.0, 0.0, 0.0))
                turn = turn @ self.upright[:3, :3].T / self.scale
            node.place = local[:, :3, 3], np.degrees(self._eulers(turn, node.order)), size, shear

    @staticmethod
    def _parted(frames: Any) -> Tuple[Any, Any, Any]:
        """``(turn, shear, size)`` of each of the 3 x 3 *frames*, as the format holds a place
        (``ptk.MaMatrix.parts``, for many at once): its size along each axis, what skews
        it (xy, xz, yz: under a size that is not even, a turned node stands skewed), then
        its turn. A mirrored one has every size below zero.

        Here and in :meth:`_eulers`, the reading ``ptk.MaMatrix`` holds one matrix at a
        time is done over every frame at once with numpy, which Blender bundles and a
        zero-dependency pythontk does not take; the tests hold the two to one answer."""
        columns, sizes = [], []
        for at in range(3):
            column = frames[:, :, at] - sum((unit * frames[:, :, at]).sum(1)[:, None] * unit for unit in columns)
            size = np.linalg.norm(column, axis=1)
            columns.append(column / np.where(size == 0.0, 1.0, size)[:, None])
            sizes.append(size)
        turn, size = np.stack(columns, 2), np.stack(sizes, 1)
        along = turn.transpose(0, 2, 1) @ frames  # each axis' share of each column
        shear = np.stack((along[:, 0, 1], along[:, 0, 2], along[:, 1, 2]), 1) / np.where(size == 0.0, 1.0, size)[:, [1, 2, 2]]
        flat = (size == 0.0).any(1)
        if flat.any():  # no size along an axis leaves it no turn: the one nearest what is left
            left, _sizes, right = np.linalg.svd(turn[flat])
            turn[flat], shear[flat] = left @ right, 0.0
        mirrored = np.linalg.det(turn) < 0.0
        turn[mirrored] *= -1.0
        size[mirrored] *= -1.0
        return turn, shear, size

    #: A size below this is none: a node scaled to nothing (to pop in) on a frame.
    NO_SIZE = 1e-9

    @classmethod
    def _least(cls, frames: Any) -> float:
        """The least size along any axis of the 4 x 4 *frames* where it has one, else 1."""
        sizes = np.linalg.norm(frames[:, :3, :3], axis=1).min(axis=1)
        sized = sizes[sizes > cls.NO_SIZE]
        return float(sized.min()) if sized.size else 1.0

    @classmethod
    def _under(cls, over: Any, world: Any) -> Any:
        """*world* over *over*, frame by frame (``inv(over) @ world``; either may be one
        frame). A frame where *over* has no size (scaled from nothing to pop in) leaves
        what is under it no place of its own: it holds the one of the nearest frame where
        *over* has a size, and with none at all, the nearest the pseudo-inverse reads."""
        sized = np.linalg.norm(over[:, :3, :3], axis=1).min(axis=1) > cls.NO_SIZE
        if sized.all():
            return np.linalg.inv(over) @ world
        if not sized.any():
            return np.linalg.pinv(over) @ world
        frames = max(len(over), len(world))
        world = np.broadcast_to(world, (frames, 4, 4))
        good = np.flatnonzero(sized)
        nearest = good[np.abs(good[None, :] - np.arange(frames)[:, None]).argmin(axis=1)]
        return np.linalg.inv(over[nearest]) @ world[nearest]

    def _rest(self, arm: Any, bone: Any) -> Any:
        """Where *bone*'s joint rests."""
        return self.upright @ np.array(arm.matrix_world) @ np.array(bone.matrix_local)

    def _rested(self, node: Stated, over: Optional[Stated]) -> Any:
        """The turn the bone of *node* rests at over what its joint hangs under, *over*: a
        bone of its own armature as that one rests, any other node where it stands now."""
        rest = self._rest(node.obj, node.bone)
        if over is not None:
            above = self._rest(over.obj, over.bone) if over.bone and over.obj is node.obj else over.world[0]
            rest = self._under(above[None], rest[None])[0]
        return self._parted(rest[None, :3, :3])[0][0]

    def _down(self) -> Iterator[Stated]:
        """Every node, each after the one it hangs under."""
        below: Dict[Optional[Stated], List[Stated]] = {}
        for node in self.nodes.values():
            below.setdefault(node.above, []).append(node)
        ready = below.get(None, [])
        while ready:
            yield from ready
            ready = [node for over in ready for node in below.get(over, ())]

    def _order(self, node: Stated, rooted: bool) -> str:
        """The order *node* turns in, as Maya spells it: its object's or its bone's rotation
        mode (``YXZ`` is ``yxz``; a quaternion's, ``xyz``), its axes Maya's where it is
        *rooted*: where the up axis change stands in its place (:attr:`UP_AXES`)."""
        held = node.obj.pose.bones[node.name] if node.bone else None if node.shown else node.obj
        mode = str(getattr(held, "rotation_mode", "XYZ")).lower()
        mode = mode if sorted(mode) == ["x", "y", "z"] else "xyz"
        return mode.translate(self.UP_AXES) if rooted else mode

    @classmethod
    def _eulers(cls, turn: Any, order: str = "xyz") -> Any:
        """The angles of each of the matrices *turn* in *order* (Maya's spelling: ``yxz``
        turns about Y first), each spelled nearest the last. Another order is XYZ's with its
        axes relabeled, and each angle's sense turned where the relabeling mirrors."""
        if order == "xyz":
            return cls._xyz(turn)
        at = ["xyz".index(axis) for axis in order]
        relabel = np.eye(3)[at]
        angles = cls._xyz(relabel @ turn @ relabel.T) * round(np.linalg.det(relabel))
        out = np.empty_like(angles)
        out[:, at] = angles
        return out

    @staticmethod
    def _xyz(turn: Any) -> Any:
        """The XYZ angles of each of the matrices *turn*, each spelled nearest the last."""
        flat = np.hypot(turn[:, 0, 0], turn[:, 1, 0])
        lean = np.arctan2(-turn[:, 2, 0], flat)
        one = np.stack((np.arctan2(turn[:, 2, 1], turn[:, 2, 2]), lean, np.arctan2(turn[:, 1, 0], turn[:, 0, 0])), 1)
        locked = flat <= 16.0 * np.finfo("f4").eps
        one[locked, 0] = np.arctan2(-turn[locked, 1, 2], turn[locked, 1, 1])
        one[locked, 2] = 0.0
        other = np.where(locked[:, None], one, np.stack((one[:, 0] + math.pi, math.pi - lean, one[:, 2] + math.pi), 1))
        whole = 2.0 * math.pi
        both = np.stack((one, (other + math.pi) % whole - math.pi), 1)  # (frame, spelling, axis)
        steps = (both[1:, None] - both[:-1, :, None] + math.pi) % whole - math.pi  # (frame, from, to, axis)
        nearest = np.abs(steps).sum(-1).argmin(-1)
        held = [int(np.abs(both[0]).sum(-1).argmin())]
        if (nearest[:, held[0]] == held[0]).all():
            held *= len(both)
        else:
            for to in nearest.tolist():
                held.append(to[held[-1]])
        row = np.arange(len(both))
        spelled = both[row, held]
        went = spelled[0] + np.cumsum(steps[row[:-1], held[:-1], held[1:]], axis=0)
        spelled[1:] += np.round((went - spelled[1:]) / whole) * whole
        return spelled

    # ------------------------------------------------------------------ what a node is
    @staticmethod
    def own(held: Any) -> Iterator[Tuple[str, Any]]:
        """``(name, value)`` of each property a person, or a tool, gave *held* that a
        file has a place for, less the node settings an import once left there. A list
        of three numbers stays one; any other is its words."""
        own = ptk.FbxFile.own_properties(held.keys())
        for name, value in held.items():
            if name in own or name == NodeUtils.MAYA_NODE_TYPE_PROP:  # what it stands for is stated as the node
                continue
            listed = getattr(value, "to_list", None)
            value = listed() if listed else value
            if isinstance(value, list) and value and not (len(value) == 3 and all(isinstance(v, (int, float)) for v in value)):
                value = str(value)
            if isinstance(value, (str, int, float, list)) and value != []:
                yield name, value

    @staticmethod
    def shaped(obj: Any) -> bool:
        """Whether *obj*'s modifiers, or its type, make its mesh its own."""
        return obj.type != "MESH" or any((m.show_render or m.show_viewport) and m.type != "ARMATURE" for m in obj.modifiers)

    @contextlib.contextmanager
    def mesh(self, obj: Any) -> Iterator[Any]:
        """The mesh *obj* draws as it stands undeformed."""
        import bpy

        if not self.shaped(obj):
            yield obj.data
            return
        off = [(m, m.show_viewport) for m in obj.modifiers if m.type == "ARMATURE"]
        for modifier, _shown in off:
            modifier.show_viewport = False
        try:
            with CoreUtils.window_context_override():
                graph = bpy.context.evaluated_depsgraph_get()
            graph.update()
            made = bpy.data.meshes.new_from_object(obj.evaluated_get(graph), preserve_all_data_layers=True, depsgraph=graph)
        finally:
            for modifier, shown in off:
                modifier.show_viewport = shown
        try:
            yield made
        finally:
            bpy.data.meshes.remove(made)

    @staticmethod
    def rows(held: Any, what: str, width: int, kind: str) -> Any:
        """The property *what* of every one of *held*, *width* numbers each, in one read."""
        rows = np.empty(len(held) * width, kind)
        held.foreach_get(what, rows)
        return rows

    @classmethod
    def moves(cls, mesh: Any) -> Iterator[Tuple[Any, Any, Any]]:
        """``(shape key, the points it moves, by how much)`` of each of *mesh*'s shape
        keys, less what it is told from. One that moves none is told by a point that stays."""
        held: Dict[str, Any] = {}

        def points(key: Any) -> Any:
            if key.name not in held:
                held[key.name] = cls.rows(key.points, "co", 3, "f4").reshape(-1, 3)
            return held[key.name]

        for key in mesh.shape_keys.key_blocks[1:] if mesh.shape_keys else ():
            moves = points(key).astype("f8") - points(key.relative_key)
            at = np.flatnonzero(moves.any(axis=1))
            at = at if len(at) else np.zeros(1, "i8")
            yield key, at, moves[at]

    @staticmethod
    def weights(obj: Any, mesh: Any, arm: Any) -> Dict[str, Tuple[List[int], List[float]]]:
        """``{bone of arm: (the points it moves, how much of each)}``."""
        names = {group.index: group.name for group in obj.vertex_groups if group.name in arm.data.bones}
        held: Dict[str, Tuple[List[int], List[float]]] = {}
        for vertex in mesh.vertices:
            for group in vertex.groups:
                if group.weight and group.group in names:
                    rows = held.setdefault(names[group.group], ([], []))
                    rows[0].append(vertex.index)
                    rows[1].append(group.weight)
        return held

    @staticmethod
    def volume(obj: Any, arm: Any) -> bool:
        """Whether *obj*'s skin to *arm* keeps its volume (dual quaternions)."""
        return any(m.type == "ARMATURE" and m.object == arm and m.use_deform_preserve_volume for m in obj.modifiers)
