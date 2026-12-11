# !/usr/bin/python
# coding=utf-8
"""Curves, ``ImageTracer``, curve to tube.

Blender's curve bevel (a round profile swept) and 2D fill (a planar surface, holes included) do most of what
Maya's NURBS commands do, so the engine is small.

- ``NurbsUtils``: a curve built from points, a curve baked to a mesh.
- ``CurveToTube``: a tube swept along a curve.
- ``ImageTracer``: an image traced into curves and meshes.
"""
