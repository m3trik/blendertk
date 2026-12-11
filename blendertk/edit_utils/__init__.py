# !/usr/bin/python
# coding=utf-8
"""``EditUtils``, naming, snap, bevel, bridge, mirror, cut on axis, duplicate linear, duplicate radial, duplicate
grid, dynamic pipe, curtain, target weld.

- ``EditUtils``: a mesh reduced, dissolved, triangulated, subdivided.
- ``Bevel``, ``Bridge``, ``CutOnAxis``, ``TargetWeld``, ``Snap``: edges beveled and bridged, a mesh cut on an axis,
  vertices welded and snapped.
- ``DuplicateLinear``, ``DuplicateRadial``, ``DuplicateGrid``: copies in a line, a circle, a grid.
- ``Primitives``, ``DynamicPipe``, ``Components``: primitives, a pipe along a path, component-level edits.
- ``LodUtils``: LOD groups read, made and conformed to the one convention.
- ``Selection``: selection by type.
- :mod:`.naming`, :mod:`.curtain`, :mod:`.macros`: renaming, draped cloth, hotkey macros.
"""
