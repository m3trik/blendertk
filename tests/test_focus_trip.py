"""A camera focused on an object there and back.

Blender keeps the object, and measures how far it stands down the view. Maya keeps a distance,
which nodes work out of the same two things: so it stays focused on the object in either app,
as each moves, and comes back focused on it.

Run: blender --background --factory-startup --python blendertk/tests/test_focus_trip.py
"""

import os
import shutil
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for pkg in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, pkg))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = os.environ.get("BTK_KEEP") or tempfile.mkdtemp(prefix="btk_focus_trip_")
FRAMES = (1, 7, 20)
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.maya_bridge._maya_bridge import MayaBridge
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    scene = bpy.context.scene

    def build():
        """Cameras focused on an object, on a bone, from under a parent, and at another size."""
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 20

        def link(name, data=None, parent=None):
            obj = bpy.data.objects.new(name, data)
            scene.collection.objects.link(obj)
            obj.parent = parent
            return obj

        target, dolly, rig = link("target"), link("dolly"), link("rig", bpy.data.armatures.new("rig"))
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for name, head, tail, above in (("up", (0, 0, 0), (0, 0, 1), ""), ("tip", (0, 0, 1), (0, 1, 1), "up")):
            bone = rig.data.edit_bones.new(name)
            bone.head, bone.tail, bone.parent = head, tail, rig.data.edit_bones.get(above)
        bpy.ops.object.mode_set(mode="OBJECT")
        up = rig.pose.bones["up"]
        up.rotation_mode = "XYZ"
        for frame, by in ((1, 0.0), (20, 1.0)):
            target.location, dolly.location, dolly.rotation_euler, up.rotation_euler = (2 * by, 6 * by, by), (by, -by, 0), (0, 0, 0.2 * by), (by, 0, 0.3)
            for held, path in ((target, "location"), (dolly, "location"), (dolly, "rotation_euler"), (up, "rotation_euler")):
                held.keyframe_insert(path, frame=frame)
        for name, on, bone, parent, size in (("plain", target, "", None, 1.0), ("joint", rig, "tip", None, 1.0), ("ridden", target, "", dolly, 1.0), ("sized", target, "", None, 2.5)):
            cam = link(name, bpy.data.cameras.new(name), parent)
            cam.location, cam.rotation_euler, cam.scale = (3, -20, 4), (1.4, 0.1, 0.3), (size,) * 3
            cam.data.dof.use_dof, cam.data.dof.focus_object, cam.data.dof.focus_subtarget = True, on, bone
        return ("plain", "joint", "ridden", "sized")

    def focused(names):
        """How far each camera is focused at :data:`FRAMES`, in meters, and what on."""
        out, on = {name: [] for name in names}, {}
        for frame in FRAMES:
            bpy.context.scene.frame_set(frame)
            for name in names:
                cam = bpy.data.objects[name]
                dof, view = cam.data.dof, cam.matrix_world
                on[name] = (getattr(dof.focus_object, "name", None), dof.focus_subtarget)
                if dof.focus_object is not None:
                    at = dof.focus_object.matrix_world
                    at = at @ dof.focus_object.pose.bones[dof.focus_subtarget].matrix if dof.focus_subtarget else at
                    out[name].append(abs((at.translation - view.translation).dot(view.col[2].to_3d().normalized())))
                else:
                    out[name].append(dof.focus_distance)
        return out, on

    def in_file(path, names):
        text = ptk.MaText.load(path)
        values, out = ptk.MaEval(text), {name: [] for name in names}
        shapes = {text.nodes[node.parents[0]].name: node for node in text.nodes.values() if node.type == "camera"}
        for frame in FRAMES:
            values.go(frame)
            for name in names:
                out[name].append(values.number(shapes[name], "focusDistance") / 100.0)
        return out

    def off(a, b):
        return ptk.RigVerify.worst(abs(x - y) for name in a for x, y in zip(a[name], b[name]))

    build()
    grows = bpy.data.objects["sized"]
    for frame, size in ((1, 1.0), (20, 2.5)):
        grows.scale = (size,) * 3
        grows.keyframe_insert("scale", frame=frame)
    was, on = focused(["sized"])
    for lap in (1, 2):
        path = os.path.join(tmp, f"grows{lap}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        check(f"lap {lap}: one whose size plays is focused where Blender has it", off(in_file(path, ["sized"]), was) < 1e-4, (in_file(path, ["sized"]), was))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        check(f"lap {lap}: and here", off(focused(["sized"])[0], was) < 1e-4, (focused(["sized"]), was))

    names = build()
    was, on = focused(names)
    check("the test's cameras refocus as they play", all(max(row) - min(row) > 0.1 for row in was.values()), was)
    for lap in (1, 2):
        path = os.path.join(tmp, f"focus{lap}.ma")
        MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
        check(f"lap {lap}: the file focuses each where Blender does", off(in_file(path, names), was) < 1e-4, (in_file(path, names), was))
        check(f"lap {lap}: with no key on any camera", not any(node.name.endswith("focusDistance") and node.type.startswith("animCurve") for node in ptk.MaText.load(path).nodes.values()))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        MayaSceneImport().import_scene(path)
        now, here = focused(names)
        check(f"lap {lap}: home, each is focused on what it was", here == on, (here, on))
        check(f"lap {lap}: as far as it was", off(now, was) < 1e-4, (now, was))
        check(f"lap {lap}: by nothing of a rig's own", not any(obj.name.endswith(".place") for obj in bpy.data.objects), [obj.name for obj in bpy.data.objects])

    build()
    path = os.path.join(tmp, "baked.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "bake"})
    check("baked by choice, the distance is keyed as it plays", off(in_file(path, names), was) < 1e-3, (in_file(path, names), was))

    # A rig that works the distance out another way is a driver, not a focus object.
    build()
    cam = bpy.data.objects["plain"]
    cam.data.dof.focus_object = None
    driver = cam.data.driver_add("dof.focus_distance").driver
    for name, (var, at) in {"a": ("LOC_Y", "target"), "b": ("LOC_Y", "plain")}.items():
        held = driver.variables.new()
        held.name, held.type = name, "TRANSFORMS"
        held.targets[0].id, held.targets[0].transform_type, held.targets[0].transform_space = bpy.data.objects[at], var, "WORLD_SPACE"
    driver.expression = "a - b"
    path = os.path.join(tmp, "driven.ma")
    MayaBridge().write_transfer(path, params={"RIG_MODE": "rig"})
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MayaSceneImport().import_scene(path)
    held = bpy.data.objects["plain"].data
    check("one a rig works out another way stays a driver", held.dof.focus_object is None and held.animation_data is not None and len(held.animation_data.drivers) == 1, held.dof.focus_object)
except Exception:
    lines.append("FAIL raised -- " + traceback.format_exc().replace("\n", " | "))
finally:
    if "BTK_KEEP" not in os.environ:
        shutil.rmtree(tmp, ignore_errors=True)

print("\n".join(lines))
failed = [line for line in lines if line.startswith("FAIL")]
print(f"===RESULT: {'FAIL' if failed or not lines else 'PASS'}===")
