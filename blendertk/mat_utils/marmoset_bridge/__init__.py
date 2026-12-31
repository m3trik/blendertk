# !/usr/bin/python
# coding=utf-8
"""The Marmoset Toolbag bridge: Blender's glue (``MarmosetBridge``) over the engine that drives Toolbag from outside
(``MarmosetEngine``).

- ``MarmosetBake``: the tool the bake script names, what a bake is sent and its maps put back on the scene.
- ``ToolbagHelpers``, ``TemplateParams``, :mod:`.templates`: what the Toolbag template scripts share, their token
  values, and the scripts.
- ``ToolbagLog``: Toolbag's log found, classified and tailed live.
- ``Parameters``: what its panel exposes; :mod:`.marmoset_rpc`: the JSON-RPC bridge to a running Toolbag.
"""
