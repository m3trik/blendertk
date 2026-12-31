# !/usr/bin/python
# coding=utf-8
"""A *Bendy Bone* in a file of Maya's: what its curve follows, what is set of it, and where it
moves a skin, for the joints that stand along it there (``ptk.MaBendyBone``)."""

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pythontk as ptk


class BendyBones:
    """Reads the bones that bend, by Blender's own words for what each does."""

    #: What of the bone one end follows the curve heads by, by the type of its handle.
    WAYS = {"AUTO": "place", "ABSOLUTE": "place", "RELATIVE": "move", "TANGENT": "aim"}
    #: Each setting of an end by its word in ``ptk.MaBendyBone.SETTINGS``: Blender's name, and which
    #: number of it. A bone's own adds to its pose's, or is times it (a size).
    ADDED = {"ease": ("bbone_ease{0}", None), "roll": ("bbone_roll{0}", None), "curve_x": ("bbone_curve{0}x", None), "curve_z": ("bbone_curve{0}z", None)}
    TIMES = {"scale_x": 0, "scale_y": 1, "scale_z": 2}
    ENDS = (("in", "start"), ("out", "end"))

    @staticmethod
    def bends(bone: Any) -> bool:
        """Whether *bone* (a ``Bone``) moves a skin by its curve."""
        return bone.bbone_segments > 1

    @classmethod
    def follows(cls, pose: Any) -> List[Optional[Tuple[Any, str]]]:
        """``(the pose bone, how)`` the head and the tail of *pose* each head by
        (:attr:`WAYS`); ``None`` for an end that follows none."""
        bone, bones, out = pose.bone, pose.id_data.pose.bones, []
        joined = {"in": pose.parent if bone.use_connect else None, "out": pose.child}  # what an end is joined to
        for end, side in cls.ENDS:
            kind, named = getattr(bone, f"bbone_handle_type_{side}"), getattr(bone, f"bbone_custom_handle_{side}")
            held = joined[end] if kind == "AUTO" else bones.get(named.name) if named is not None else None
            out.append(None if held is None else (held, cls.WAYS[kind]))
        return out

    @classmethod
    def handles(cls, pose: Any, stands: Callable[[Any], "ptk.MaBendyBone.Stand"], frame: Any) -> List[Optional["ptk.MaBendyBone.Handle"]]:
        """What :meth:`follows` says of *pose*, as the law takes it (``ptk.MaBendyBone.Handle``):
        *stands* tells where a pose bone stands in what its skeleton hangs under, where the
        armature stands at *frame*, a matrix of columns."""
        out: List[Optional[ptk.MaBendyBone.Handle]] = []
        unit = float(np.linalg.norm(frame[:3, 0]))
        for held in cls.follows(pose):
            if held is None:
                out.append(None)
                continue
            bone, way = held[0].bone, held[1]
            rest = tuple((frame @ (*bone.head_local, 1.0))[:3].tolist())
            out.append(ptk.MaBendyBone.Handle(way, stands(held[0]), way == "place" and cls.bends(bone), bone.length * unit, rest))
        return out

    @classmethod
    def settings(cls, pose: Any, read: Callable[[Any, str, Optional[int]], str], unit: float) -> Dict[str, str]:
        """What is set of the bend of *pose*, by the law's words (``ptk.MaBendyBone.SETTINGS``), each
        a program's text: *read* gives that of a number of a pose bone, or ``""`` where it is as
        Blender makes it. Only what is not as Blender makes it."""
        bone, out = pose.bone, {}
        for (end, side), held in zip(cls.ENDS, cls.follows(pose)):
            # The size of what the head follows counts but where that bends too, from its place.
            sizes = held is not None and not (end == "in" and held[1] == "place" and cls.bends(held[0].bone))
            for word, (name, at) in cls.ADDED.items():
                name = name.format(end)
                still, played = getattr(bone, name), read(pose, name, at)
                by = unit if word.startswith("curve") else 1.0
                if by != 1.0 and played:
                    played = f"{played} * {by!r}"
                if word == "roll" and end == "in" and bone.use_endroll_as_inroll and held is not None:
                    still += held[0].bone.bbone_rollout
                    played = " + ".join(filter(None, (played, read(held[0], "bbone_rollout", None))))
                said = " + ".join(filter(None, (repr(still * by) if still or not played else "", played)))
                head, _under, axis = word.partition("_")
                key = f"{head}_{end}{_under}{axis}"
                if played or still * by != ptk.MaBendyBone.SETTINGS[key]:
                    out[key] = said
            swell, taken = [], getattr(bone, f"bbone_handle_use_scale_{side}")
            for word, axis in cls.TIMES.items():
                still, played = getattr(bone, f"bbone_scale{end}")[axis], read(pose, f"bbone_scale{end}", axis)
                said = [repr(still)] if still != 1.0 else []
                said += [played] if played else []
                if axis == 1 and bone.use_scale_easing:
                    swell += said
                if sizes and taken[axis]:
                    said.append(f"abs({read(held[0], 'scale', axis)})")
                if said:
                    out[f"scale_{end}_{'xyz'[axis]}"] = " * ".join(said)
            if sizes and getattr(bone, f"bbone_handle_use_ease_{side}"):
                swell.append(f"abs({read(held[0], 'scale', 1)})")
            if swell:
                out[f"swell_{end}"] = " * ".join(swell)
        return out

    @staticmethod
    def rests(pose: Any) -> List[Any]:
        """Where each place along the bone of *pose* rests, in the bone's own axes: head first,
        a matrix of columns each."""
        return [np.array(pose.bbone_segment_matrix(place, rest=True), "f8") for place in range(pose.bone.bbone_segments + 1)]

    @staticmethod
    def shares(pose: Any, points: Sequence[int], weights: Sequence[float], stands: Any, mesh: Any) -> List[Tuple[List[int], List[float]]]:
        """``(the points, how much of each)`` every place along the bone of *pose* moves, of the
        *points* of *mesh* the bone moves by *weights*: each point by the two it lies between.
        *stands*: where the mesh stands in the armature at rest."""
        from mathutils import Matrix

        stood = Matrix(stands.tolist())
        out: List[Tuple[List[int], List[float]]] = [([], []) for _place in range(pose.bone.bbone_segments + 1)]
        for index, weight in zip(points, weights):
            place, share = pose.bbone_segment_index(stood @ mesh.vertices[index].co)
            for at, part in ((place, weight * (1.0 - share)), (place + 1, weight * share)):
                if part:
                    out[at][0].append(index)
                    out[at][1].append(part)
        return out


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
