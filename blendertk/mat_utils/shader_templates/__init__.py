# !/usr/bin/python
# coding=utf-8
"""Shader templates: a material's node graph saved as a template and rebuilt.

The root registers the public name (``btk.ShaderTemplates``), so this package
declares none of its own and importing it loads nothing:

    _shader_templates -- ``ShaderTemplates``: the template store, save and
                         restore, as the Shader Templates panel calls them
    graph_collector -- ``GraphCollector``: a material's graph captured as a
                       ``ptk.MaterialGraph`` document
    graph_restorer -- ``GraphRestorer``: a material built from one
"""
