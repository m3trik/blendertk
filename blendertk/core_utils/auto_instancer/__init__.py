# !/usr/bin/python
# coding=utf-8
"""Scene auto-instancer: convert geometrically identical meshes to instances.

Twin of mayatk's ``core_utils.auto_instancer``; import ``btk.AutoInstancer``.
The run, the geometry match and the taking apart of combined meshes into their
repeated assemblies are pythontk's (``AutoInstancerBase``, ``GeometryMatcherBase``,
``AssemblyReconstructorBase``), bound here to Blender's scene by a host adapter each.
A Blender "instance" is a linked duplicate — objects sharing one mesh datablock.
"""
