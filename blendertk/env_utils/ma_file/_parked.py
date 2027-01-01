# !/usr/bin/python
# coding=utf-8
"""The keys that play nothing, as a ``.ma`` holds them (:class:`Parked`): those a person parked
beside what plays, and those of a muted channel."""

import math
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import numpy as np
import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.env_utils.ma_file._channels import Channels
from blendertk.env_utils.ma_file._places import Stated
from blendertk.node_utils._node_utils import NodeUtils
from blendertk.rig_utils._carried import Carried
from blendertk.rig_utils._own_limits import OwnLimits
from blendertk.rig_utils._rig_utils import RigUtils


class Parked(Channels):
    """Keys that play nothing, stated of the nodes a file was made with (``MaStating``): the
    clips of the scene's Key Stash, for ``ptk.MaKeyStash`` to keep there, and the muted
    curves, for ``ptk.MaMutes``. A curve goes over as it is where one
    channel of the file's plays it; where a turn or a place is parted otherwise there, the
    channels that play it are fitted at its keys (``ptk.KeyCurve.land``), as the scene's are.

    Example:
        >>> parked = Parked(stating)
        >>> clips = parked.clips(KeyStash.active())
    """

    #: Whether what keeps the curves plays Maya's own quaternion curves, the three together. A
    #: stash and a mute keep each channel's by itself.
    TOGETHER = False

    def __init__(self, stating: Any):
        super().__init__(stating)
        self._now = {was: is_ for is_, was in stating.known.items()}  # a write renames what it sends

    # ------------------------------------------------------------------ the whole
    def clips(self, store: Any) -> List["ptk.StashedClip"]:
        """Each clip of *store* (``KeyStash``) that holds keys of the nodes made, its curves as
        ``ptk.MaKeyStash.write`` takes them."""
        import bpy

        out = []
        for clip in store.clips:
            curves = self.rows([(bpy.data.objects.get(self._now.get(name, name)), *held) for name, *held in store.key_curves(clip.clip_id)])
            if curves:
                out.append(ptk.StashedClip(clip.clip_id, clip.label, [], curves, clip.created, clip.source_shot_id, dict(clip.metadata)))
        return out

    def rows(self, held: Iterable[Tuple[Any, str, int, Any]]) -> List[Dict[str, Any]]:
        """The curves *held*, each ``(object, data path, index, curve)``, by the ``node``
        and the ``plug`` of the file's they would play, those of no node sent left out."""
        curves: List[Dict[str, Any]] = []
        placed: Dict[Stated, Dict[Tuple[str, int], Any]] = {}
        for obj, path, index, curve in held:
            node, said = self.node(obj, path), self.PATH.match(path)
            made = self.stating.made.get(node)
            if made is None:
                continue  # not sent
            if said["setting"] in self.PLACES and node.owner is not None:
                if said["setting"].startswith("rotation_") and said["setting"] != NodeUtils.TURNED_BY.get(node.owner.rotation_mode, "rotation_euler"):
                    self.left[f"{self.stating.called(obj)}: {path}"] = None  # of a rotation mode it is not in, by which it would play nothing here either
                    continue
                placed.setdefault(node, {})[said["setting"], index] = curve
                continue
            found = self.of_its_own(node, made, path, index)
            if found is None:
                self.left[f"{self.stating.called(obj)}: {path}"] = None
            elif found[0] not in [row["plug"] for row in curves if row["node"] is made]:  # one switch, two flags
                plug, scale, offset = found
                curves.append({"node": made, "plug": plug, "curve": curve.with_values_mapped(scale, offset)})
        for node, channels in placed.items():
            curves += self._about(self._place(node, channels))
        self.stating.turned_aside.update(row["node"].id for row in curves if row["plug"].startswith("rotate"))
        return curves

    @staticmethod
    def muted(objects: Iterable[Any]) -> List[Tuple[Any, str, int, Any]]:
        """The curves of *objects* that are muted, as :meth:`rows` takes them."""
        curves = [(obj, curve) for obj in objects for curve in AnimUtils.get_fcurves([obj]) if curve.mute]
        return [(obj, curve.data_path, curve.array_index, keys) for obj, curve in curves for keys in AnimUtils.get_key_curves([curve])]

    # ------------------------------------------------------------------ a place
    def _about(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """*rows*, those of a turn of a joint an IK's rig split to bend about one of its axes
        (``ptk.MaEval.whole``) said of the axes it has now."""
        kept = self.stating.kept
        for joint, axis, held in kept.turns_kept(rows):
            way = next(iter(held.values())).get("turns") or 0
            stands = kept.turned_whole(joint, [float(kept.own(joint, f"rotate{axis_}") or 0.0) for axis_ in "XYZ"])  # as the bone holds what they leave out
            curves = kept.turned_curves(joint, ptk.MaMatrix.inverse(axis), {plug: row["curve"] for plug, row in held.items()}, way, stands)
            rows = [row for row in rows if row not in held.values()]
            said = {**({"turns": way} if way else {}), **({"axes": "".join(sorted(plug[-1] for plug in held))} if len(held) < 3 else {})}
            rows += [{**self._row(joint, 3 + at, curve), **said} for at, curve in enumerate(curves)]
        return rows

    def _place(self, node: Stated, channels: Mapping[Tuple[str, int], Any]) -> List[Dict[str, Any]]:
        """The curves the file plays *channels* of *node* by, ``{(path, index): curve}``."""
        made, times = self.stating.made[node], sorted({time for curve in channels.values() for time in curve.times()})
        at = sorted({*times, *((a + b) / 2.0 for a, b in zip(times, times[1:]))})
        found = self._as_they_are(made, channels)
        if found:
            expected = self._played(node, {}, at)
            for column, curve in found.items():
                expected[:, column] = curve.values_at(at)
            if self._near(self._played(node, channels, at), expected).all():
                return [self._row(made, column, curve) for column, curve in found.items()]
        return self._fitted(node, channels, times)

    def _as_they_are(self, made: Any, channels: Mapping[Tuple[str, int], Any]) -> Dict[int, Any]:
        """``{which of the file's nine channels: its curve}`` where each of *channels* is one
        of them, to all appearance (``MaStating.held``); ``{}`` where one is not."""
        found: Dict[int, Any] = {}
        for place, curve in channels.items():
            held = self.placed(made, *place)
            if held is None:
                return {}
            attr, scale, offset = held
            column = 3 * ("translate", "rotate", "scale").index(attr[:-1]) + "XYZ".index(attr[-1])
            found[column] = curve.with_values_mapped(scale, offset)
        return found if len(found) == len(channels) else {}

    def _fitted(self, node: Stated, channels: Mapping[Tuple[str, int], Any], times: List[float]) -> List[Dict[str, Any]]:
        """The curves of what *channels* play of *node*, each fitted at their keys."""
        made, out = self.stating.made[node], []
        frames = np.arange(math.floor(times[0]), math.ceil(times[-1]) + 2.0)  # one past: a curve is found by two
        played = self._played(node, channels, frames)
        some = np.unique(np.searchsorted(frames, [*times, *((a + b) / 2.0 for a, b in zip(times, times[1:]))]))  # where a channel moves, one of these tells
        moved = ~self._near(played[some], self._played(node, {}, frames[some])).all(axis=0)
        for first in (0, 3, 6):
            sources = [(self.PLACES[path][1] + index, curve) for (path, index), curve in channels.items() if self.PLACES[path][0] == first]
            columns = [column for column in range(first, first + 3) if sources or moved[column]]
            if not columns:
                continue
            turned = self._turned(node, channels, frames, played[:, 3:6]) if first == 3 else None
            if turned is not None:
                way, angles = turned
                out += [dict(self._row(made, column, curve), turns=way) for column, curve in zip((3, 4, 5), angles)]
                continue
            sources = sources or [(index, curve) for (_path, index), curve in channels.items()]  # a pivot that swings as it turns

            def write(which: int, curve: Any, columns: List[int] = columns) -> bool:
                if not ptk.MaParts.can_key(curve):
                    return False
                out.append(self._row(made, columns[which], curve))
                return True

            landed = ptk.KeyCurve.land(sources, [(column - first, True, frames.tolist(), played[:, column].tolist()) for column in columns], write)
            # All three keyed is all three said: one that holds, whose curve another took, too.
            for which, column in enumerate(columns if len({index for index, _curve in sources}) == 3 else ()):
                if not landed[which] and self._near(played[:, column], played[0, column]).all():
                    write(which, ptk.KeyCurve([ptk.CurveKey(times[0], float(played[0, column]), interpolation="step")]))
        return out

    @classmethod
    def _turned(cls, node: Stated, channels: Mapping[Tuple[str, int], Any], frames: Any, played: Any) -> Optional[Tuple[int, List[Any]]]:
        """``(rotationInterpolation, the three angles)`` that turn *node* as the four numbers of a
        quaternion, or of an axis and its angle, among *channels* do, as what plays is stated
        (``MaLanding``): Maya's own quaternion curves at their keys (:attr:`TOGETHER`), else (0)
        each angle by its own, at those and as few more as that takes (``ptk.TurnFit``). *played*: those
        angles at each of *frames*. ``None`` where no four do."""
        path = NodeUtils.TURNED_BY.get(node.owner.rotation_mode)
        four = [channels[path, index] for index in range(4) if (path, index) in channels]
        ends = {(curve.pre_infinity, curve.post_infinity) for curve in four}
        if len(four) < 4 or len(ends) > 1 or not {*next(iter(ends))} <= {"constant", "cycle", "oscillate"}:
            return None
        turns, order = ptk.TurnFit.reads(four, axis_angle=path == "rotation_axis_angle"), ptk.MaMatrix.ORDERS.index(node.order)
        pair = ptk.TurnFit.between(turns(frames), ptk.TurnFit.of_angles(np.radians(played), order))
        if pair is None:
            return None
        fit = ptk.TurnFit(turns, ptk.TurnFit.keys_of(four), order=order).past(pair)
        way, angles = (cls.TOGETHER and fit.own()) or (0, fit.angles(near=played[0]))
        return way, [curve.with_infinity(*next(iter(ends))) for curve in angles]

    @staticmethod
    def _near(played: Any, expected: Any) -> Any:
        """Whether each value is the other, as near as single precision holds one of its size."""
        reach = np.maximum(1.0, np.abs(expected).max(axis=0))
        return np.abs(played - expected) <= 1e-4 * np.ptp(expected, axis=0) + 1e-5 * reach

    def _row(self, made: Any, column: int, curve: Any) -> Dict[str, Any]:
        """*curve* as the clip's, on the channel *column* of *made*."""
        return {"node": made, "plug": ("translate", "rotate", "scale")[column // 3] + "XYZ"[column % 3], "curve": curve}

    def _played(self, node: Stated, channels: Mapping[Tuple[str, int], Any], times: Iterable[float]) -> Any:
        """What the file's nine channels of *node* hold at each of *times*, a row each, with
        *channels* played over what plays its own."""
        return np.hstack(self.places(node, channels, times)[:3])

    #: Each part of the shear an object carries (``Carried``), by the path its keys play, and its place among them.
    SHEARS = {f'["{name}"]': at for at, name in enumerate(ptk.MaNodes.CARRIED)}

    def live(self, node: Stated) -> Dict[Tuple[str, int], Any]:
        """``{(a channel that places *node*, its index): the curve that plays it}``, an object's
        carried shear among them (:attr:`SHEARS`)."""
        prefix = node.owner.path_from_id("location").rpartition("location")[0]
        curves = [curve for curve in AnimUtils.get_fcurves([node.obj]) if curve.data_path.startswith(prefix) and not curve.mute]
        named = {**self.PLACES, **(self.SHEARS if node.bone is None else {})}
        return {(curve.data_path[len(prefix) :], curve.array_index): curve for curve in curves if curve.data_path[len(prefix) :] in named}

    def places(self, node: Stated, channels: Mapping[Tuple[str, int], Any], times: Iterable[float], held: Optional[bool] = None) -> Any:
        """The place the file states *node* at (``Stated.place``) at each of *times*, a row each,
        with *channels* played over what plays its own: by its keys as they are set, or, where
        *held* says so, as its channels play, within its own limits or not."""
        owner, plays = node.owner, {**self.live(node), **channels}
        was = {path: list(getattr(owner, path)) for path in self.PLACES if any(path == played for played, _index in plays)}  # the others hold
        times, bases, angles = np.asarray(times, float), [], []
        carried = None if node.bone is not None else Carried.values(owner)
        told = {path: np.tile(np.array(values, float), (len(times), 1)) for path, values in was.items()}
        for (path, index), curve in plays.items():
            if path in told:
                if held is None and hasattr(curve, "modifiers") and OwnLimits.held_by(curve):  # the file states its keys, and the limits beside them
                    curve = AnimUtils.get_key_curves([curve])[0]
                told[path][:, index] = curve.values_at(times) if hasattr(curve, "values_at") else [curve.evaluate(time) for time in times]
        if carried is not None and any(path == "scale" or path in self.SHEARS for path, _index in plays):
            carried = np.tile(carried, (len(times), 1))
            for (path, _index), curve in plays.items():
                if path in self.SHEARS:
                    carried[:, self.SHEARS[path]] = [curve.evaluate(time) for time in times]
            carried[:, 3:] = told.get("scale", carried[:, 3:])
        try:
            for row in range(len(times)):
                for path, rows in told.items():
                    setattr(owner, path, rows[row])
                bases.append(np.array(RigUtils.own_basis(owner) if held else owner.matrix_basis))
                angles.append(list(owner.rotation_euler))
        finally:
            for path, values in was.items():
                setattr(owner, path, values)
        return self.stating.stated_by(node, bases, np.array(angles), carried, told.get("scale"))


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
