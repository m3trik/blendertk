# coding=utf-8
"""A camera there and back: its film, and the side of it the view is fitted to, whatever the
shape of the image. What each app shows is held to the same window on the film.

Run: blender -b --factory-startup --python blendertk/tests/test_camera_trip.py

Added: 2026-12-21
"""

import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _repo in ("pythontk", "uitk", "blendertk"):
    sys.path.insert(0, os.path.join(ROOT, _repo))

lines = []


def check(name, cond, detail=""):
    lines.append(f"{'OK  ' if cond else 'FAIL'} {name}" + (f" -- {detail}" if detail != "" and not cond else ""))


tmp = tempfile.mkdtemp(prefix="btk_camera_trip_")
try:
    import bpy
    import pythontk as ptk

    from blendertk.env_utils.ma_file.ma_stating import MaStating
    from blendertk.env_utils.maya_bridge._scene_import import MayaSceneImport

    IMAGES = ((1920, 1080), (1000, 1000), (1080, 1920))
    #: The window on a film of 1.5 by 1 inches a 35 mm camera of Maya 2025's shows, moved by
    #: 0.3 and 0.1 inches (left, right, bottom, top): by its ``filmFit``, in each of IMAGES.
    MAYA = {
        0: ((-0.45, 1.05, -0.3219, 0.5219), (-0.2, 0.8, -0.4, 0.6), (0.0188, 0.5813, -0.4, 0.6)),
        1: ((-0.45, 1.05, -0.3219, 0.5219), (-0.45, 1.05, -0.65, 0.85), (-0.45, 1.05, -1.2333, 1.4333)),
        2: ((-0.5889, 1.1889, -0.4, 0.6), (-0.2, 0.8, -0.4, 0.6), (0.0188, 0.5813, -0.4, 0.6)),
        3: ((-0.5889, 1.1889, -0.4, 0.6), (-0.45, 1.05, -0.65, 0.85), (-0.45, 1.05, -1.2333, 1.4333)),
    }

    def scene(image=(1920, 1080)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        render = bpy.context.scene.render
        render.resolution_x, render.resolution_y = image
        return bpy.context.scene

    def window(camera):
        """What *camera* shows, on its film in inches (an orthographic one: in meters)."""
        corners = camera.view_frame(scene=bpy.context.scene)
        by = 1.0 if camera.type == "ORTHO" else camera.lens / 25.4 / -corners[0].z
        across, up = ([getattr(corner, axis) * by for corner in corners] for axis in "xy")
        return min(across), max(across), min(up), max(up)

    def near(a, b, within=2e-4):
        return all(abs(x - y) <= within for x, y in zip(a, b))

    def home(name, image):
        out = os.path.join(tmp, f"{name}.ma")
        MaStating(list(bpy.context.scene.objects)).write(out)
        scene(image)
        MayaSceneImport().import_scene(out)
        return ptk.MaText.load(out)

    def lens_of(text, name):
        shape = text.find(f"{name}Shape")[0]
        values = ptk.MaEval(text)
        return {short: values.get(shape, short) for short in ("filmFit", "horizontalFilmAperture", "verticalFilmAperture", "orthographicWidth")}

    # ---- made in Maya -------------------------------------------------------------------------
    for fit, windows in MAYA.items():
        for image, want in zip(IMAGES, windows):
            text = ptk.MaText.new()
            shape = text.make("camera", "camShape", text.make("transform", "cam"))
            text.put(shape, "cap", 1.5, 1.0, kind="double2")
            text.put(shape, "fio", 0.3, 0.1, kind="double2")
            text.put(shape, "ff", fit)
            text.put(text.find("defaultResolution")[0], "dar", image[0] / image[1])
            path = text.write(os.path.join(tmp, "from_maya.ma"))
            scene(image)
            MayaSceneImport().import_scene(path)
            camera = bpy.data.objects["cam"].data
            check(f"Maya's film fit {fit} shows the same in an image of {image}", near(window(camera), want), (window(camera), want))
            back = lens_of(home("maya", image), "cam")
            check(f"Maya's film fit {fit} returns as it was, by {image}", (back["filmFit"], round(back["horizontalFilmAperture"], 5), round(back["verticalFilmAperture"], 5)) == (fit, 1.5, 1.0), back)

    # ---- made in Blender ----------------------------------------------------------------------
    for kind in ("PERSP", "ORTHO"):
        for fit in ("AUTO", "HORIZONTAL", "VERTICAL"):
            for image in IMAGES:
                into = scene(image).collection
                camera = bpy.data.cameras.new("eye")
                into.objects.link(bpy.data.objects.new("eye", camera))
                camera.type, camera.sensor_fit, camera.lens, camera.ortho_scale = kind, fit, 50.0, 3.0
                camera.sensor_width, camera.sensor_height, camera.shift_x, camera.shift_y = 36.0, 20.0, 0.1, -0.05
                was, shown = [getattr(camera, name) for name in ("type", "sensor_fit", "sensor_width", "sensor_height", "shift_x", "shift_y", "ortho_scale")], window(camera)
                text = home("blender", image)
                camera = bpy.data.objects["eye"].data
                now = [getattr(camera, name) for name in ("type", "sensor_fit", "sensor_width", "sensor_height", "shift_x", "shift_y", "ortho_scale")]
                tall = fit == "VERTICAL" or fit == "AUTO" and image[1] > image[0]
                named = f"Blender's {kind.lower()} fit {fit} in an image of {image}"
                check(f"{named} is Maya's of the side it is", lens_of(text, "eye")["filmFit"] == (2 if tall else 1), lens_of(text, "eye"))
                same = now[:2] == was[:2] and near(now[2:6], was[2:6]) and (kind == "PERSP" or near(now[6:], was[6:]))
                check(f"{named} returns as it was", same and near(window(camera), shown), (was, now))
                check(f"{named}: nothing rides it", not list(camera.keys()), list(camera.keys()))
except Exception as e:  # noqa: BLE001 - reported as a failed suite
    lines.append(f"FAIL setup: {e!r}")
    lines.append(traceback.format_exc())
finally:
    shutil.rmtree(tmp, ignore_errors=True)

ok = all(line.startswith("OK") for line in lines)
for line in lines:
    print(line)
print(f"===RESULT: {'PASS' if ok else 'FAIL'}===")
