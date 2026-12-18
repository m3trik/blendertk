# !/usr/bin/python
# coding=utf-8
"""Maya-side import recipes for the Maya bridge.

Each ``*.py`` here is an executable Maya Python script with ``__KEY__`` placeholders that
:class:`MayaBridge` substitutes (the scene's path + parameter values) before launching Maya, which exec's
the rendered script via ``maya -command``. A ``# Mode:`` line in its header (``ptk.ScriptDeclaration``) declares the
supported modes. Underscore-prefixed files are ignored by template discovery.
"""
