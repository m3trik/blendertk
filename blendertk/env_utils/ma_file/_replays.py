# !/usr/bin/python
# coding=utf-8
"""What is worked out of a block's values, stated anew at each frame the scene plays: a
camera's lens, a light's level, a material's shader. Both ways: read off the scene and keyed
in a file, and read off a file and keyed in the scene."""

from functools import partial
from typing import Any, Callable, Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils


class Replays:
    """The statements of what the scene plays, read at each frame, and keyed in the file
    where they change: by the one rule that states a value, whichever it is, and by the
    keys that were set where they play it (``ptk.MaParts.replay``); and a file's, keyed on
    the scene's own data alike (:meth:`land`)."""

    def __init__(self) -> None:
        self.faults = ptk.Containment(strict=True)  #: The writer's own, which states its file again without what a fault leaves out.
        self._reads: Dict[Any, Callable[[], Any]] = {}  # {what: what states it now}
        self._said: Dict[Any, List[Any]] = {}  # {what: its statement at each frame}

    @staticmethod
    def _blocks(data: Any) -> Iterator[Any]:
        """*data*, and each node tree it is worked out by."""
        going, seen = [data], set()
        while going:
            block = going.pop()
            if block is None or block in seen:
                continue
            seen.add(block)
            yield block
            tree = getattr(block, "node_tree", None)
            going += [tree] if tree else [node.node_tree for node in getattr(block, "nodes", ()) if getattr(node, "node_tree", None)]

    @classmethod
    def plays(cls, data: Any) -> bool:
        """Whether something plays a value of *data*: a key, a driver, a strip; the object a
        camera is focused on, which does as either moves."""
        if getattr(getattr(data, "dof", None), "focus_object", None) is not None:
            return True
        held = (getattr(block, "animation_data", None) for block in cls._blocks(data))
        return any(anim.action or len(anim.drivers) or len(anim.nla_tracks) for anim in held if anim)

    @classmethod
    def keys(cls, data: Any, path: Optional[str] = None) -> List["ptk.KeyCurve"]:
        """The curves set on *data* and its node trees, as they were set: all, or that of
        its property *path*."""
        curves = []
        for block in cls._blocks(data):
            anim = getattr(block, "animation_data", None)
            if anim and anim.action and anim.action_slot:
                curves += [curve for curve in AnimUtils._slot_fcurves(anim.action, anim.action_slot) if not curve.mute]
        return AnimUtils.get_key_curves([curve for curve in curves if path in (None, curve.data_path)])

    def watch(self, reads: Iterable[Tuple[Any, Any, Callable[[], Any]]]) -> None:
        """Read each ``(what, the data it is worked out of, what states it now)`` as the scene
        plays, where something plays that data."""
        self._reads = {what: read for what, data, read in reads if self.plays(data) and ("played", what) not in self.faults.left}
        self._said = {}

    def now(self) -> Any:
        """Every number the statements hold now, in one row."""
        return np.array([number for what, read in self._reads.items() for number in self._numbers(self._contain(what, read))], "f4")

    def _contain(self, what: Any, run: Callable[..., Any], *args: Any) -> Any:
        """What *run* gives of *args*, which plays *what*: a fault in it leaves that one still."""
        named = what[0] if isinstance(what, tuple) else what
        return self.faults.step(("played", what), f"What plays of {getattr(named, 'name', named)} could not be stated: it stands still", run, *args)

    @classmethod
    def _numbers(cls, said: Any) -> Iterator[float]:
        if isinstance(said, dict):
            said = said.values()
        if isinstance(said, (int, float)):
            yield float(said)
        elif not isinstance(said, (str, bytes, type(None))):
            for held in said:
                yield from cls._numbers(held)

    def reads(self) -> Dict[Any, Callable[[], Any]]:
        """``{what: what states it now}`` of all that is watched."""
        return {what: partial(self._contain, what, read) for what, read in self._reads.items()}

    def keep(self, said: Mapping[Any, List[Any]]) -> None:
        """Take what each stated at each frame read (:meth:`said`)."""
        self._said = dict(said)

    def said(self, what: Any) -> List[Any]:
        """The statement *what* made at each frame read; none where nothing plays it."""
        return self._said.get(what) or []

    def key(self, parts: "ptk.MaParts", frames: Sequence[int], what: Any, data: Any, say: Callable[[Any], None]) -> None:
        """Key in the file what *say* sets of each statement *what* made of *data*."""
        said = self._said.get(what)
        if said and len(said) == len(frames):
            self._contain(what, parts.replay, frames, [lambda held=held: say(held) for held in said], self.keys(data))

    # ------------------------------------------------------------------ onto the scene
    @classmethod
    def _held(cls, data: Any) -> Dict[Tuple[Any, str, int], float]:
        """``{(a block *data* is worked out by, a property's path, its index): its number}`` of
        every number of theirs that can be keyed."""
        out: Dict[Tuple[Any, str, int], float] = {}

        def take(block: Any, path: str, value: Any) -> None:
            if isinstance(value, (bool, int, float)):
                out[block, path, -1] = value
            elif not isinstance(value, str) and hasattr(value, "__len__"):
                out.update({(block, path, i): v for i, v in enumerate(value) if isinstance(v, (bool, int, float))})

        for block in cls._blocks(data):
            for name, value in block.items():
                take(block, f'["{name}"]', value)
            for node in getattr(block, "nodes", ()):
                if getattr(node, "image_user", None) is not None:
                    take(block, node.image_user.path_from_id("frame_offset"), node.image_user.frame_offset)
                for socket in (*node.inputs, *(node.outputs if node.type in ("VALUE", "RGB") else ())):
                    if hasattr(socket, "default_value") and (socket.is_output or not socket.is_linked):
                        take(block, socket.path_from_id("default_value"), socket.default_value)
            if hasattr(block, "nodes"):
                continue
            for held, stem in ((block, ""), (getattr(block, "dof", None), "dof.")):
                for prop in held.bl_rna.properties if held is not None else ():
                    if prop.is_animatable and not prop.is_readonly and prop.type in ("BOOLEAN", "INT", "FLOAT"):
                        take(block, stem + prop.identifier, getattr(held, prop.identifier))
        return out

    @staticmethod
    def _put(block: Any, path: str, index: int, value: Any) -> None:
        if path.startswith('["'):  # a custom property
            name = path[2:-2]
            if index < 0:
                block[name] = value
            else:
                block[name][index] = value
            return
        stem, dot, name = path.rpartition(".")
        owner = block.path_resolve(stem) if dot else block
        if index < 0:
            setattr(owner, name, value)
        else:
            getattr(owner, name)[index] = value

    @staticmethod
    def _whole(curve: Any, keys: Sequence["ptk.KeyCurve"], frames: Sequence[float], values: Sequence[float]) -> bool:
        """Key *curve*, a property's that holds whole numbers alone, or is on or off, by the one of
        *keys* that plays *values* there (``ptk.KeyCurve.on_whole_numbers``); False where none does."""
        held = type(values[0])  # a switch is on by anything but nothing, a number loses what follows its point
        for key in keys:
            for moved in key.on_whole_numbers(frames, values):
                AnimUtils.set_key_curves({curve: moved})
                if all(held(curve.evaluate(frame)) == value for frame, value in zip(frames, values)):
                    return True
        return False

    @classmethod
    def land(
        cls,
        data: Any,
        replay: "ptk.MaReplay",
        say: Callable[[Any], None],
        bag: Callable[[Any], Any],
        offset: float = 0.0,
        but: Collection[str] = (),
    ) -> int:
        """Key on *data* what *say* sets otherwise of one statement of *replay* than of another.

        Parameters:
            data: The light, camera or material *say* sets, whose node trees are its own.
            say: Sets *data* to one statement. Data it has set is put back as it stood.
            bag: ``bag(block)``: the curves of the action that plays that data-block.
            offset: Frames each key is moved by.
            but: The properties to leave still, by their paths.

        Returns:
            How many curves were made; one the data has is left as it is. A vector's or a
            color's parts are keyed together, as Blender keys them: one that holds still
            beside one that moves holds at the same keys.
        """
        from blendertk.env_utils._node_landing import _NodeLanding

        stood, rows = cls._held(data), []
        for said in replay.said:
            say(said)
            rows.append(cls._held(data))
        frames, made = [frame + offset for frame in replay.frames], 0
        keys = [curve.with_keys_moved(range(len(curve.keys)), offset) if offset else curve for curve in replay.keys]
        moved: Dict[Tuple[Any, str], Any] = {}  # {(block, path): the curve of a part that moves}
        still: List[Tuple[Any, str, int, float]] = []
        for (block, path, index), stands in stood.items():
            values = [row.get((block, path, index), stands) for row in rows]
            if values[-1] != stands:
                cls._put(block, path, index, stands)
            if path in but:
                continue
            if max(values) - min(values) <= 1e-6 * max(1.0, abs(max(values)), abs(min(values))):
                still.append((block, path, index, stands))
                continue
            curves = bag(block).fcurves
            if curves.find(path, index=max(index, 0)) is not None:
                continue
            moved[block, path] = curve = curves.new(path, index=max(index, 0))
            curve.update_autoflags(block)  # a whole number rounds between its keys; a curve made from code cuts it
            made += 1
            if isinstance(stands, int) and cls._whole(curve, keys, frames, values):
                continue
            sources = [] if isinstance(stands, bool) else list(enumerate(keys))  # one on and off by turns goes by no slope
            if not ptk.KeyCurve.land(sources, [(0, True, frames, values)], lambda _at, fit, curve=curve: not AnimUtils.set_key_curves({curve: fit}))[0]:
                curve.keyframe_points.clear()
                _NodeLanding._key(curve, frames, values)
                if isinstance(stands, (bool, int)):
                    for point in curve.keyframe_points:
                        point.interpolation = "CONSTANT"
        for block, path, index, stands in still:
            beside = moved.get((block, path))
            if beside is not None and index >= 0 and bag(block).fcurves.find(path, index=index) is None:
                (keyed,) = AnimUtils.get_key_curves([beside])
                AnimUtils.set_key_curves({bag(block).fcurves.new(path, index=index): keyed.with_values_mapped(0.0, stands)})
                made += 1
        return made
