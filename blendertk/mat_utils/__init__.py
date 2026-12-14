# !/usr/bin/python
# coding=utf-8
"""Game Shader, material converter, texture path editor, shader templates, render effects, image to plane, emissive
groups, the Marmoset Bridge and the Substance Bridge.

- ``GameShader``: a Principled BSDF material built from a set of PBR textures.
- ``MatConverter``, ``TexturePathEditor``, ``MatManifest``: materials converted to a target workflow, texture paths
  repaired, the material-to-texture manifest.
- ``TextureBaker``, ``EmissiveGroups``, ``BakeSet``: a shaded surface baked to a texture, emissive groups, the bake sets.
- ``ArnoldBridge``: Arnold's render bridge.
- :mod:`.marmoset_bridge`, :mod:`.substance_bridge`, :mod:`.shader_templates`, :mod:`.render_opacity`,
  :mod:`.image_to_plane`: the Toolbag and Painter bridges, shader templates, render effects, images on planes.
"""
