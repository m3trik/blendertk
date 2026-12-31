# !/usr/bin/python
# coding=utf-8
"""The clips NLA tracks play as no layers do, for Maya's Time Editor (:class:`Laid`)."""

from dataclasses import replace
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import pythontk as ptk

from blendertk.anim_utils._anim_utils import AnimUtils
from blendertk.anim_utils.anim_layers import AnimLayers
from blendertk.core_utils._core_utils import CoreUtils
from blendertk.node_utils._node_utils import NodeUtils


class Laid:
    """The clips on the tracks of the data-blocks *blocks*, which play otherwise than layers do
    (``AnimLayers.unsaid``): strips in a row, repeated, stretched or faded. Read before a write
    plays them as keys, and then laid in the Time Editor, which plays each whose clips play
    there as those keys do. The others stay keys.

    Example:
        >>> laid = Laid(AnimLayers.unsaid(blocks))
        >>> laid.write(stating, sources, moved)
    """

    #: What Maya calls the first composition of a scene.
    COMPOSITION = "Composition1"

    def __init__(self, blocks: Sequence[Any]):
        self.held: Dict[Any, List[Tuple["ptk.LaidClip", bool]]] = {}  #: ``{data-block: its clips, averaged, each with whether it is muted}``.
        self.over: Dict[Any, str] = {}  #: ``{data-block: the action that plays over them, whose keys are the scene's}``.
        self.places: Dict[Any, Set[int]] = {}  #: ``{data-block: which of its tracks with strips they are on}``.
        self.name = next((str(data[NodeUtils.COMPOSITION_PROP]) for data in blocks if NodeUtils.COMPOSITION_PROP in data), self.COMPOSITION)
        for data in blocks:
            self._read(data)

    def _read(self, data: Any) -> None:
        import bpy

        ad, scene = data.animation_data, bpy.context.scene
        strips, has, waits, places = [], [], [], set()
        over = AnimLayers._curves(data, *CoreUtils._animating(ad)) if ad.action is not None else {}  # which play over them all
        for place, track in enumerate(track for track in ad.nla_tracks if len(track.strips)):
            clips = [self._clip(track, strip, place) for strip in track.strips]
            if track.mute:
                if track.lock or any(clip is None or clip.influence is not None or clip.blend_in or clip.blend_out or clip.holds == "NOTHING" for clip in clips):
                    continue  # it waits, with all it is set to
                waits += [(clip, True) for clip in clips]
            elif None in clips or track.is_solo:
                return
            else:
                strips += clips
                has += [AnimLayers._curves(data, strip.action, strip.action_slot).keys() for strip in track.strips]
            places.add(place)
        kinds = [{at for at, own in enumerate(has) if channel in own} for channel in set().union(*has) - over.keys()]
        clips = ptk.ClipTracks.average(strips, kinds, CoreUtils.played_range(scene)) if strips else []
        if clips is not None and places:
            if over:
                self.over[data] = ad.action.name
            self.held[data], self.places[data] = [*((clip, False) for clip in clips), *waits], places

    @staticmethod
    def _clip(track: Any, strip: Any, lane: int) -> Optional["ptk.LaidClip"]:
        """The clip *strip* is; ``None`` of one that plays otherwise than a clip can."""
        if strip.type != "CLIP" or strip.action is None or strip.action_slot is None or strip.mute or strip.blend_type != "REPLACE" or strip.use_reverse or strip.use_animated_time:
            return None
        weight = None
        if strip.use_animated_influence:
            curve = strip.fcurves.find("influence")
            weight = AnimUtils.get_key_curves([curve])[0] if curve is not None and len(curve.keyframe_points) else strip.influence
        first, last, lasts = strip.action_frame_start, strip.action_frame_end, strip.frame_end - strip.frame_start
        scale, repeat = float(f"{strip.scale:.7g}"), strip.repeat
        if last > first and abs((last - first) * scale * repeat - lasts) < 1e-4:  # rounded there, as its ends are not
            scale, repeat = (lasts / (last - first) / repeat, repeat) if repeat == round(repeat) else (scale, lasts / (last - first) / scale)
        return ptk.LaidClip(
            strip.action.name, strip.frame_start, first, last, scale, repeat, strip.name, track.name,
            lane=lane, end=strip.frame_end, holds=strip.extrapolation, blend_in=strip.blend_in, blend_out=strip.blend_out, influence=weight,
        )  # fmt: skip

    def write(self, stating: Any, sources: Mapping[str, Any], moved: Mapping[Tuple[Any, str], Collection[int]], names: Mapping[str, str]) -> Dict[Any, float]:
        """Have the file play them, where that plays as its keys do. Returns ``{each data-block it
        does so: how far, in degrees, it turns at most from where it does here}``.

        Parameters:
            sources: ``{action: the node that keeps its keys}`` (``ptk.MaClips``).
            moved: ``{(data-block, action): the ids of the nodes they move}``.
            names: ``{action: the name the file has it by}``."""
        if stating.span is None:
            return {}

        def told(clip: "ptk.LaidClip") -> "ptk.LaidClip":
            name = names.get(clip.clip, clip.clip)
            return replace(clip, clip=name, name=name if clip.name == clip.clip else clip.name)

        rows = {data: [(told(clip), sources.get(clip.clip), mute, moved.get((data, clip.clip))) for clip, mute in clips] for data, clips in self.held.items()}
        stating.kept.forget(wires=True)
        off = ptk.MaTimeEditor.play(stating.kept, {data: held for data, held in rows.items() if all(row[1] and row[3] for row in held)}, stating.span, self.name)
        stating.kept.forget(wires=True)
        return off


# -----------------------------------------------------------------------------

if __name__ == "__main__":
    pass
