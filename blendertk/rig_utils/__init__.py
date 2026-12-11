# !/usr/bin/python
# coding=utf-8
"""Constraints, drivers, armatures; the Tube Rig, Wheel Rig, Telescope Rig, Shadow Rig and Articulated Rig.

Maya's joints and skin clusters have no faithful Blender analog (armatures and vertex groups, which the rigging
slots handle), so only the procedural rigs are here.

- ``RigUtils``, ``Controls``: what the rigs share, and control shapes.
- ``TelescopeRig``, ``WheelRig``: segments that telescope, wheels that roll as their control moves.
- ``RigGraphExtractor``, ``RigGraphBuilder``: a rig read into a ``RigGraph``, and one built from it, for rig transfer.
- :mod:`.articulated_rig`, :mod:`.shadow_rig`, :mod:`.tube_rig`: a prop of rigid parts on joints, a projected shadow
  for engine export, a tube-shaped mesh.
"""
