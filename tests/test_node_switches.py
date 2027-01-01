# coding=utf-8
"""The tools that key, read and export an object's visibility, where more than one thing hides
it: its own switch stands on a property its hide flags read (``NodeSwitches``), and each tool
works on that and not on the flags, which a driver holds (``AnimUtils.visibility_channel``).

Run: blender -b --factory-startup --python blendertk/tests/test_node_switches.py
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


try:
    import bpy

    from blendertk.anim_utils._anim_utils import AnimUtils
    from blendertk.core_utils._core_utils import CoreUtils
    from blendertk.env_utils.fbx_utils import _FbxUtilsInternal
    from blendertk.mat_utils.render_opacity.render_effects import RenderEffects
    from blendertk.rig_utils._node_switches import NodeSwitches

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    def cube(name, over=None):
        bpy.ops.mesh.primitive_cube_add(size=1)
        made = bpy.context.object
        made.name = name
        made.parent = over
        return made

    def seen(obj):
        shown = []
        for frame in range(1, 26):
            scene.frame_set(frame)
            shown.append(int(not obj.hide_render))
        return "".join(map(str, shown))

    top = cube("top")
    mid = cube("mid", top)
    low = cube("low", mid)
    plain = cube("plain")
    AnimUtils.replay_visibility(top, [(1, 1), (10, 0), (20, 1)])
    NodeSwitches.compose([(top, "")])
    check("one switch alone stands on the flags", AnimUtils.visibility_channel(top) == (NodeSwitches.FLAGS, True), AnimUtils.visibility_channel(top))
    check("what hangs under it reads them", set(NodeSwitches.reads(mid)) == {"above"} and seen(low) == "1111111110000000000111111", seen(low))

    AnimUtils.set_visibility_keys([mid], visible=False, frame=5)
    AnimUtils.set_visibility_keys([mid], visible=True, frame=7)
    check("keying one that hides with another gives it a switch of its own", AnimUtils.visibility_channel(mid) == (('["visibility"]',), False) and set(NodeSwitches.reads(mid)) == {"above", "own"}, NodeSwitches.reads(mid))
    check("held between its keys", NodeSwitches.keys(mid) == [[5.0, 0.0], [7.0, 1.0]] and seen(mid) == "0000001110000000000111111", (NodeSwitches.keys(mid), seen(mid)))
    check("which hides what it holds", seen(low) == seen(mid), seen(low))
    check("its curve is one of visibility", [AnimUtils._is_visibility_fcurve(fc) for fc in AnimUtils.get_fcurves([mid])] == [True])
    for obj in (top, mid, low, plain):
        track = NodeSwitches.track(obj, flag="hide_render")
        told = "".join(str(int(not track(frame))) for frame in range(1, 26))
        check(f"{obj.name}: the keys tell what shows, unplayed", told == seen(obj), (told, seen(obj)))

    RenderEffects.ensure_opacity_prop(mid)
    RenderEffects.write_keys(mid, [(12, 0.0), (15, 1.0), (22, 1.0), (24, 0.0)])
    check("a fade's switch goes where the object's own stands", seen(mid) == "0000001110000000000111100", seen(mid))
    check("and is no record of its own beside the fade", [name for name, _fc, _how in RenderEffects._keyed_channels(mid)] == ["opacity"])

    drive = low.driver_add("hide_render") if low.driver_remove("hide_render") else None
    var = drive.driver.variables.new()
    var.targets[0].id, var.targets[0].data_path = top, "location[0]"
    drive.driver.expression = "var > 5"
    for frame, at in ((1, 0.0), (25, 10.0)):
        top.location.x = at
        top.keyframe_insert("location", index=0, frame=frame)
    scene.frame_set(3)
    want = {obj.name: seen(obj) for obj in (top, mid, low)}
    scene.frame_set(3)
    curves = _FbxUtilsInternal._visibility_curves([top, mid, low, plain], 1, 25)

    def played(keys):
        return "".join(str(int([on for at, on in keys if at <= frame][-1])) for frame in range(1, 26))

    check("an FBX carries what shows, a rig's own switch too", {name.decode().partition("\x00")[0] if isinstance(name, bytes) else name: played(keys) for name, keys in curves.items()} == want, (curves, want))
    check("and leaves the scene where it stood", scene.frame_current == 3, scene.frame_current)

    RenderEffects.remove([mid])
    check("removing the fade takes its switch and shows the object", NodeSwitches.keys(mid) == [] and mid["visibility"] == 1.0, NodeSwitches.keys(mid))

    driven = cube("driven")
    at, _path, _holder = NodeSwitches.place(driven, "", drawn=True)
    at["dial"] = 0.0
    at.driver_add('["dial"]').driver.expression = "2.0"
    NodeSwitches.key((driven, ""), [(1, True), (5, False)], CoreUtils.bag_of(at), drawn=True)
    NodeSwitches._onto_flags((driven, ""))
    check("what a shape draws goes onto the flags", NodeSwitches.plays(driven, "hide_render") is not None and seen(driven).startswith("11110"), seen(driven))
    check("and a driver beside it stays", at.animation_data is not None and len(at.animation_data.drivers) == 1)
except Exception as e:  # noqa: BLE001 - the suite reports it
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
