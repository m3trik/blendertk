# !/usr/bin/python
# coding=utf-8
"""``GameShader``, texture path editor, shader templates, render opacity, image to plane, emissive groups, the
Marmoset and Substance bridges.

- ``GameShader``: a Principled BSDF material built from a set of PBR textures.
- ``MatUpdater``, ``TexturePathEditor``, ``MatManifest``: materials updated with new textures, texture paths
  repaired, the material-to-texture manifest.
- ``TextureBaker``, ``EmissiveGroups``, ``BakeSet``: a shaded surface baked to a texture, emissive groups, the bake sets.
- ``ArnoldBridge``: Arnold's render bridge.
- :mod:`.marmoset_bridge`, :mod:`.substance_bridge`, :mod:`.shader_templates`, :mod:`.render_opacity`,
  :mod:`.image_to_plane`: the Toolbag and Painter bridges, shader templates, render effects, images on planes.
"""
