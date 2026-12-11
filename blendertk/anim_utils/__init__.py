# !/usr/bin/python
# coding=utf-8
"""Keys and curves, the shots system (Shot Sequencer, Shot Manifest), Smart Bake, blendshape animation,
playblast.

- ``AnimUtils``: key-timing math over ``fcurve.keyframe_points``.
- ``ScaleKeys``, ``StaggerKeys``, ``SegmentKeys``: keys scaled, staggered, and read as segments.
- ``PlayblastExporter``: playblast capture and export.
- :mod:`.blendshape_animator`, :mod:`.key_stash`, :mod:`.shots`, :mod:`.smart_bake`: morph animation, parked keys,
  shots, and the bake before export.
"""
