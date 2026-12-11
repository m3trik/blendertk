# !/usr/bin/python
# coding=utf-8
"""``BlenderUiHandler``, the marking-menu host, Qt in Blender, the dock, native menus as Qt menus, UI state,
style setter.

- ``QtRuntime``: a Qt binding provisioned, a ``QApplication`` stood up and pumped from Blender's loop; ``QtDock``,
  ``BlenderWindow``: Qt widgets docked into and around Blender's windows.
- ``BlenderUiHandler``, ``BlenderCancelProvider``, :mod:`.marking_menu_host`: uitk's contracts answered for Blender.
- ``UiUtils``, ``BlenderNativeMenus``, ``MenuHarvest``: Blender's editors opened, and its native menus wrapped as Qt
  menus.
- ``NodeIcons``, ``UiState``, ``CalculatorController``: object icons, UI visibility kept across sessions, the
  calculator's conversions.
- :mod:`.style_setter`: Blender's theme matched to another application's look.
"""
