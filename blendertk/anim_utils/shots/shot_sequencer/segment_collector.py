# !/usr/bin/python
# coding=utf-8
"""Segment collection and attribute extraction for the shot sequencer (Blender).

pythontk's ``SegmentCollector`` over Blender's fcurves, as mayatk's is over anim
curve nodes; the panel calls these directly.

``build_curve_preview`` is actually *simpler* here than in Maya: a Blender fcurve
keyframe already stores its bezier handles in (frame, value) space, so the control
points are the handles directly — no weighted/1-third-span reconstruction from
tangent angles is needed.
"""

from __future__ import annotations

from pythontk.core_utils.engines.shots.segment_collector import (
    SegmentCollector as _SegmentCollectorCore,
)

from blendertk.anim_utils._anim_utils import AnimUtils

_EPS = 1e-3

__all__ = ["SegmentCollector"]

# Readable per-channel labels, mirroring mayatk's ``translateX`` style so the
# shared widget's sub-rows read the same across DCCs.  Quaternions get their
# own base label ("quatRotate") — mapping them onto "rotate" collided with the
# euler labels, so a sub-row edit through ``curves_for_attr`` would move BOTH
# rotation families at once.
_PATH_LABELS = {
    "location": "translate",
    "rotation_euler": "rotate",
    "rotation_quaternion": "quatRotate",
    "scale": "scale",
}
_AXES = ("X", "Y", "Z")
_QUAT_AXES = ("W", "X", "Y", "Z")  # Blender stores quaternions W-first
# Channels that carry an axis: the transform properties (bare, on a pose bone,
# or their ``delta_*`` twins) plus axis-angle rotation. Anything else is a
# scalar -- ``hide_render``, a custom property -- and keys at array_index 0
# without there being an "X" to name.
_VECTOR_PATHS = tuple(_PATH_LABELS) + ("rotation_axis_angle",)
# Scalar channels that stand in for a Maya attribute of another name:
# ``hide_render`` is the deliverable visibility (what a Maya ``visibility``
# replay keys -- ``_BlenderShotTransfer._TRANSFER_LABEL_ALIASES``), so it reads as
# Maya's channel and takes its color.  ``hide_viewport`` is a viewport aid
# with no Maya twin and keeps its own name.
_SCALAR_LABELS = {"hide_render": "visibility"}


class SegmentCollector(_SegmentCollectorCore):
    """The shared collector, and what reads a Blender fcurve."""

    @staticmethod
    def label_for(data_path: str, array_index: int = -1) -> str:
        """``("location", 0)`` → ``translateX`` (mayatk-style channel label).

        The one label table, for a channel named by path rather than by a live
        fcurve (a ledger key names its channel that way); :meth:`attr_label` is
        this over an fcurve.  ``rotation_quaternion`` indexes W-first (``[0]``
        is W, not X), so it maps through :data:`_QUAT_AXES` — the shared X-first
        table mislabeled every quaternion channel by one axis.
        """
        base = _PATH_LABELS.get(data_path) or _SCALAR_LABELS.get(data_path, data_path)
        # A custom property is labeled by its name, as Maya spells the same
        # attribute (``["opacity"]`` -> ``opacity``).
        if base.startswith('["') and base.endswith('"]'):
            base = base[2:-2]
        vector = data_path.endswith(_VECTOR_PATHS)
        axes = _QUAT_AXES if data_path.endswith("rotation_quaternion") else _AXES
        if vector and 0 <= array_index < len(axes):
            return f"{base}{axes[array_index]}"
        return base

    @staticmethod
    def attr_label(fcurve) -> str:
        """``location[0]`` → ``translateX`` (mayatk-style channel label)."""
        return SegmentCollector.label_for(
            fcurve.data_path, getattr(fcurve, "array_index", -1)
        )

    @staticmethod
    def abbreviate_attrs(attrs) -> str:
        """Compact, sorted summary of channel labels (``translateX`` -> ``tx``).

        Twin of mayatk's ``SegmentCollector.abbreviate_attrs`` (its
        ``Attributes.abbreviate_attrs``) for the clip center label: first
        character + every following uppercase letter, lowercased.
        """
        out = set()
        for a in attrs:
            if not a:
                continue
            out.add((a[0] + "".join(c for c in a[1:] if c.isupper())).lower())
        return " ".join(sorted(out))

    @staticmethod
    def extract_attributes(segments) -> list:
        """Transform-channel labels (``translateX``…) keyed within the segments.

        Reads each segment's own ``curves`` (the fcurves ``SegmentKeys`` collected
        it from — mayatk reads the animCurve→plug connections); a segment
        without a curve list falls back to the object's transform fcurves.  A
        channel counts only if it carries a key inside the segment's time range.
        """
        attrs: set = set()
        for seg in segments:
            s, e = seg.get("start"), seg.get("end")
            if s is None or e is None:
                continue
            curves = seg.get("curves")
            if not curves:
                try:
                    import bpy
                except ImportError:
                    continue
                obj = bpy.data.objects.get(seg.get("obj"))
                if obj is None:
                    continue

                curves = list(AnimUtils.get_fcurves(obj))
            for fc in curves:
                try:
                    i0, i1 = AnimUtils.window_indices(
                        AnimUtils.key_times(fc), s - _EPS, e + _EPS
                    )
                    if i1 > i0:
                        attrs.add(SegmentCollector.attr_label(fc))
                except ReferenceError:
                    continue  # fcurve died with an undo / action swap
        return sorted(attrs)

    @staticmethod
    def has_key_at(curve, t: float) -> bool:
        """Whether *curve* carries a key at *t* (within 1e-3 frames):
        :meth:`summary_times`' reader."""
        try:
            i0, i1 = AnimUtils.window_indices(
                AnimUtils.key_times(curve), t - _EPS, t + _EPS
            )
        except ReferenceError:  # the fcurve died with an undo / action swap
            return False
        return i1 > i0

    @staticmethod
    def build_curve_preview(fcurve, t_start, t_end, hidden_times=()):
        """Bezier shape data for one Blender fcurve, clipped to ``[t_start, t_end]``.

        The fcurve read as a host-free ``pythontk.KeyCurve``
        (:meth:`AnimUtils.get_key_curves`, mirror of mayatk) and windowed by
        ``KeyCurve.to_preview``: the DCC-agnostic ``{keys, segments, broken,
        hidden, weighted, val_min, val_max}`` dict the shared widget painter
        renders.  A keyframe's ``handle_left`` / ``handle_right`` are the
        control points directly; an eased span (SINE/QUAD/BOUNCE...) is drawn
        through ``samples`` of the curve itself and stays a ``"linear"``
        segment (no handles to grab).  *None* when the curve has no usable
        data in range.  Keys on *hidden_times* are flagged ``hidden`` (part of
        the curve, no dot): the shot system's claimed bound samples.
        """
        if fcurve is None:
            return None
        curves = AnimUtils.get_key_curves([fcurve])
        if not curves:
            return None
        return curves[0].to_preview(t_start, t_end, hidden_times)
