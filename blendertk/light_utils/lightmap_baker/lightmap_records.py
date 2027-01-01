# !/usr/bin/python
# coding=utf-8
"""The scene record a lightmap bake leaves in Blender: markers, manifest, and the files they name.

:class:`LightmapRecords` binds ``ptk.LightmapRecordsBase``, which holds the rules, to
Blender's file
(:class:`~blendertk.light_utils.lightmap_baker._lightmap_host.BlenderLightmapHost`).
:class:`~blendertk.LightmapBaker` renders the maps; the Texture Path Editor, the Scene
Exporter and the FBX producer read the record here without building a baker. Imports
without ``bpy`` (deferred into the calls).
"""

import pythontk as ptk

from blendertk.light_utils.lightmap_baker._lightmap_host import BlenderLightmapHost


class LightmapRecords(ptk.LightmapRecordsBase, ptk.LoggingMixin):
    """Blender's lightmap markers and manifest, and the files they name."""

    HOST = BlenderLightmapHost()

    #: The marker's custom property, by Blender's word for one.
    LIGHTMAP_INFO_PROP: str = ptk.LightmapRecordsBase.LIGHTMAP_INFO_ATTR

    #: ``UvUtils.create_lightmap_uvs`` moves the layer it reuses to the second UV map, its
    #: UVs kept -- Blender's UV Maps panel cannot move one (measured 5.1.2) -- a layer
    #: renamed since the bake is found again under its old name alone, and one removed took
    #: the UVs the map was baked on.
    UV_SET_FIX = (
        "Re-run create_lightmap_uvs on them: it moves each lightmap layer to "
        "the second UV map, keeping its UVs and so the bake (rename a layer "
        "renamed since the bake back first; bake again an object whose layer "
        "was removed), then export again."
    )
