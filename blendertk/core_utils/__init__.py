# !/usr/bin/python
# coding=utf-8
"""Undo steps, units, edit mode, ``AutoInstancer``, live preview, script jobs over Blender's handlers,
diagnostics.

- ``CoreUtils``: the cross-cutting decorators and context helpers.
- ``Fcurves``: an action's curves found, removed, read and written as host-free key curves.
- ``Units``: Blender's lengths and angles, converted by the kind of value that holds them.
- ``ScriptJobManager``: Blender's events, subscribed in one place.
- ``Preview``: the tool panels' live preview.
- ``MeshRays``: rays through the scene's meshes.
- :mod:`.auto_instancer`, :mod:`.diagnostics`: identical meshes instanced, and the scene's checks and repairs.
"""
