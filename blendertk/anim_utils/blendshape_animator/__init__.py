# !/usr/bin/python
# coding=utf-8
"""Morph animation on shape keys, with driven in-between shapes (:class:`BlendshapeAnimator`).

- ``_blendshape_animator``: pythontk's animator bound to Blender.
- ``blendshape_host``: what that animator asks of Blender: the shape key, its value's keys, the tween meshes.
- ``correctives``: the driven keys that stand in for a blendShape's in-between targets.
"""
