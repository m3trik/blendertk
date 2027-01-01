# !/usr/bin/python
# coding=utf-8
"""Scene Exporter, FBX and USD, scene files, workspaces (shared with Maya), reference
manager, hierarchy sync, the DCC Bridge to Maya, the Unity bridge, the live WebXR preview, a docked script console.

- ``EnvUtils``, ``ReferenceManager``: scene files, linked libraries, and the workspace they are browsed in.
- ``FbxUtils``, ``UsdUtils``: FBX and USD in and out, with ``upstream_patches`` (defects in Blender's own Python
  corrected).
- ``WorkspaceMap``: Blender's adapter for pythontk's workspace map.
- ``MaterialRecords``, ``BridgeHost``: the ``materials`` record's producer, and the export hooks the hand-off bridges
  share.
- ``WebXrPreview``: the selection pushed to a live browser preview.
- ``LightmapWebExport``: a GLB by Blender's own exporter, finished as every deliverable is, its baked lightmaps in it.
- ``BlenderSceneFiles``: how a Blender is found, and the ``blender`` operation host the tooling runs.
- ``ScriptConsole``: Blender's script output, docked.
- :mod:`.maya_bridge`, :mod:`.unity_bridge`, :mod:`.scene_exporter`, :mod:`.hierarchy_sync`: the hand-offs, the
  export, the hierarchy diff.
"""
