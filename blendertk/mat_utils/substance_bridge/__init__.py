# !/usr/bin/python
# coding=utf-8
"""The Substance 3D Painter bridge: the Blender selection exported and handed to Painter (``SubstanceBridge``), over the
DCC-free engine that drives Painter (``SubstanceEngine``).

- ``SubstanceConnection``: the connection to a running Painter; :mod:`.substance_rpc`: its RPC client, installer
  and Painter-side plugin.
- ``Parameters``: what its panel exposes; :mod:`.templates`: the scripts run in Painter.
"""
