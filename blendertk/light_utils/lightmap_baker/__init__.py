# !/usr/bin/python
# coding=utf-8
"""The Lightmap Baker's Blender half: the bake for game engines (``LightmapBaker``), the record it leaves in the scene
(``LightmapRecords``) and where its reflection probe stands (``ProbePlacement``). A committed bake ships in a GLB by
``env_utils/web_export.py`` (``LightmapWebExport``).

It has a subpackage of its own because it ships bundled data: the read-only ``presets/`` JSON that
:meth:`LightmapBaker.preset_store` loads. It mirrors mayatk's ``light_utils/lightmap_baker/``; its panel is
tentacle's Lightmap Baker (``slots/tools/lightmap_baker.py``).
"""
