# !/usr/bin/python
# coding=utf-8
"""Hierarchy Sync: two hierarchies diffed, and the differences repaired (``HierarchySync``, mirror of mayatk's).

- ``HierarchyBaseline``, ``HierarchySyncSession``: the baseline a diff runs against, stored in the ``.blend``.
- ``SceneDataSidecar``: Blender's adapter for pythontk's scene-data sidecar.
- ``_fbx_stage_worker``: an FBX reference converted to a ``.blend`` in a fresh headless Blender.
"""
