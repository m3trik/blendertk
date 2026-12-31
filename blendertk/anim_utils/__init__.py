# !/usr/bin/python
# coding=utf-8
"""Keys and curves, shots (Shot Sequencer, Shot Manifest), Smart Bake, Key Stash, Blendshape Animator, playblast.

- ``AnimUtils``: key-timing math over ``fcurve.keyframe_points``; whether objects still move as they did
  (``_motion_check``).
- ``ScaleKeys``, ``StaggerKeys``, ``SegmentKeys``: keys scaled, staggered, and read as segments.
- ``AnimLayers``: animation layers as NLA tracks, stacked and read back.
- ``Deformation``: the meshes an FBX would freeze (a wave, a hook, a simulation), found and sampled for the write.
- ``PlayblastExporter``: playblast capture and export.
- :mod:`.blendshape_animator`, :mod:`.key_stash`, :mod:`.shots`, :mod:`.smart_bake`: morph animation, parked keys,
  shots, and the bake before export.
"""
