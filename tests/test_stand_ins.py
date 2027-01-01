# !/usr/bin/python
# coding=utf-8
"""A bone that stands in for a joint of another armature (``StandIns``): a mesh worn in one armature is
moved by the joints of another as by its own, a skew with them.

Run: blender --background --factory-startup --python blendertk/tests/test_stand_ins.py
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
MONO = os.path.dirname(PKG)
for path in (PKG, os.path.join(MONO, "pythontk"), os.path.join(MONO, "uitk"), HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Euler, Matrix  # noqa: E402

from blendertk.rig_utils._node_switches import NodeSwitches  # noqa: E402
from blendertk.rig_utils._rig_utils import RigUtils  # noqa: E402
from blendertk.rig_utils._stand_ins import StandIns  # noqa: E402

lines = []


def check(name, passed, detail=""):
    lines.append(f"{'OK  ' if passed else 'FAIL'} {name}{'' if passed else f' | {detail}'}")


def armature(name, *bones):
    """An armature of *bones*, ``(name, head, tail)``, each the child of the one before."""
    arm = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    bpy.context.scene.collection.objects.link(arm)
    with RigUtils._active_mode(arm, "EDIT"):
        above = None
        for bone, head, tail in bones:
            made = arm.data.edit_bones.new(bone)
            made.head, made.tail, made.parent = head, tail, above
            above = made
    return arm


try:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    over = armature("over", ("hip", (0, 0, 3), (0, 0, 2)), ("leg", (0, 0, 2), (0, 1, 2)))
    leg = armature("leg", ("knee", (0, 0, 2), (0, 0.2, 1)), ("foot", (0, 0.2, 1), (0, 0, 0)))
    leg.scale, leg.rotation_euler = (1.0, 0.6, 1.4), Euler((0.2, 0.3, -0.4))
    over.location = (0.5, 0.0, 0.0)
    bpy.context.view_layer.update()
    # Each point is the foot's alone, bound where that stood leaning, as Maya's skin counts it.
    foot = np.array(leg.matrix_world @ leg.data.bones["foot"].matrix_local)
    stood = np.linalg.inv(np.array(over.matrix_world)) @ foot
    with RigUtils._active_mode(over, "EDIT"):
        over.data.edit_bones.new("foot").tail = (0, 1, 0)
    StandIns.stand(over, {"foot": (leg, "foot", stood)})
    corners = np.array([(0.1, 0, 0), (0, 0.2, 0.1), (0.3, -0.1, 0.8)])
    data = bpy.data.meshes.new("boot")
    data.from_pydata(corners.tolist(), [], [(0, 1, 2)])
    boot = bpy.data.objects.new("boot", data)
    bpy.context.scene.collection.objects.link(boot)
    boot.vertex_groups.new(name="foot").add(range(3), 1.0, "REPLACE")
    boot.parent = over
    boot.matrix_parent_inverse = over.matrix_world.inverted()
    boot.modifiers.new("skin", "ARMATURE").object = over

    def bent():
        """``(where the points are, where the foot has carried them from where it was bound)``."""
        bpy.context.view_layer.update()
        held = boot.evaluated_get(bpy.context.evaluated_depsgraph_get())
        world = np.array(held.matrix_world)
        out = np.array([v.co[:] for v in held.data.vertices]) @ world[:3, :3].T + world[:3, 3]
        moved = np.array(leg.matrix_world @ leg.pose.bones["foot"].matrix) @ np.linalg.inv(foot)
        return out, corners @ moved[:3, :3].T + moved[:3, 3]

    is_, wanted = bent()
    check("at rest nothing moves", np.abs(is_ - corners).max() < 1e-5 and np.abs(wanted - corners).max() < 1e-5, is_)
    leg.pose.bones["knee"].matrix_basis = Matrix.Translation((0.3, 0.1, 0)) @ Euler((0.7, -0.4, 0.5)).to_matrix().to_4x4() @ Matrix.Diagonal((1, 1.7, 0.6, 1))
    leg.pose.bones["foot"].matrix_basis = Euler((-0.5, 0.2, 0.3)).to_matrix().to_4x4()
    leg.location, leg.scale = (0.2, -0.7, 0.4), (1.3, 0.6, 0.9)
    is_, wanted = bent()
    check("the points go as the joint of the other armature carries them, a skew with it", np.abs(is_ - wanted).max() < 1e-5, (is_, wanted))
    check("which moved them", np.abs(is_ - corners).max() > 0.1, is_)
    check("such a bone is hidden, and no part of the scene", over.pose.bones["foot"].hide and NodeSwitches.is_helper(over.data.bones["foot"]))
    check("read back it is the joint it follows", StandIns.joint(over, "foot") == (leg, "foot"), StandIns.joint(over, "foot"))
    check("bound where that was", np.abs(StandIns.stood(over, "foot") - stood).max() < 1e-5, StandIns.stood(over, "foot"))
    check("any other bone is itself", StandIns.joint(over, "leg") == (over, "leg") and StandIns.joint(leg, "foot") == (leg, "foot"))
    # Bug, fixed 2026-12-30: a rig turned the joint's bone onto other axes, and the points went with those.
    turn, foot_pose = Euler((0.4, 1.2, -0.7)).to_matrix().to_4x4(), leg.pose.bones["foot"]
    own = foot_pose.matrix_basis.copy()
    with RigUtils._active_mode(leg, "EDIT"):
        leg.data.edit_bones["foot"].matrix = leg.data.edit_bones["foot"].matrix @ turn
    foot_pose = leg.pose.bones["foot"]
    foot_pose.matrix_basis = turn.inverted() @ own @ turn
    told = list(StandIns.turned(leg, {"foot": turn}))
    check("one follows it", [con.name for con, _inverse in told] == [over.pose.bones["foot"].constraints[0].name] and not list(StandIns.turned(leg, {"knee": turn})) and not list(StandIns.turned(over, {"foot": turn})), told)
    for con, inverse in told:
        con.inverse_matrix = inverse
    turned, _wanted = bent()
    check("a joint whose bone comes to rest on other axes carries the points as it did", np.abs(turned - is_).max() < 1e-5, (turned, is_))
    over.pose.bones["foot"].constraints[0].influence = 0.5
    check("and so is one a person has let go of the joint", StandIns.joint(over, "foot") == (over, "foot"), StandIns.joint(over, "foot"))
except Exception as e:
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
